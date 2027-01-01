"""Persistent job event bus supporting both in-process Condition (local/tests) and Redis Pub/Sub (web)."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, AsyncIterator

from . import storage
from .config import get_redis_url

log = logging.getLogger(__name__)

TERMINAL_EVENTS = {"job_done", "job_error", "job_cancelled"}
TERMINAL_STATUSES = {"done", "error", "cancelled"}
_MAX_COND_CACHE = 1000


class JobEventBus:
    def __init__(self) -> None:
        self._conds: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Condition]] = {}
        self._cancel_flags: set[str] = set()
        self._redis_clients: dict[int, tuple[asyncio.AbstractEventLoop, str, Any]] = {}

    def reset_local(self) -> None:
        self._conds.clear()
        self._cancel_flags.clear()
        self._redis_clients.clear()

    def _prune_stale_conds(self) -> None:
        dead_keys = [k for k, (lp, _c) in self._conds.items() if lp.is_closed()]
        for k in dead_keys:
            self._conds.pop(k, None)
        if len(self._conds) > _MAX_COND_CACHE:
            overflow = len(self._conds) - _MAX_COND_CACHE
            for k in list(self._conds.keys())[:overflow]:
                self._conds.pop(k, None)

    def _get_cond(self, job_id: str) -> asyncio.Condition:
        loop = asyncio.get_running_loop()
        self._prune_stale_conds()
        entry = self._conds.get(job_id)
        if entry is None or entry[0] is not loop:
            cond = asyncio.Condition()
            self._conds[job_id] = (loop, cond)
            return cond
        return entry[1]

    def _get_redis_client(self, redis_url: str) -> Any:
        import redis.asyncio as aioredis

        loop = asyncio.get_running_loop()
        key = id(loop)
        entry = self._redis_clients.get(key)
        if entry is not None and entry[0] is loop and not loop.is_closed() and entry[1] == redis_url:
            return entry[2]
        # Clean closed loops
        for lk, (lp, _u, _c) in list(self._redis_clients.items()):
            if lp.is_closed():
                self._redis_clients.pop(lk, None)
        client = aioredis.from_url(redis_url, decode_responses=True, socket_timeout=2.0)
        self._redis_clients[key] = (loop, redis_url, client)
        return client

    async def publish(self, job_id: str, event_name: str, **data: Any) -> dict[str, Any]:
        ev = storage.append_job_event(job_id, event_name, data)
        # Notify any in-process SSE listener
        entry = self._conds.get(job_id)
        loop = asyncio.get_running_loop()
        if entry is not None and entry[0] is loop:
            async with entry[1]:
                entry[1].notify_all()
        if event_name in TERMINAL_EVENTS:
            self._conds.pop(job_id, None)
            self._cancel_flags.discard(job_id)

        # Fan out across containers via pooled Redis Pub/Sub client if configured
        redis_url = get_redis_url()
        if redis_url:
            try:
                r = self._get_redis_client(redis_url)
                await r.publish(f"pf:job:{job_id}", json.dumps(ev, ensure_ascii=False, default=str))
            except Exception as exc:
                log.debug("Redis publish failed for job %s: %s", job_id, exc)
                self._redis_clients.pop(id(loop), None)
        return ev

    async def request_cancel(self, job_id: str) -> bool:
        self._cancel_flags.add(job_id)
        marked = storage.mark_job_cancel_requested(job_id)
        redis_url = get_redis_url()
        if redis_url:
            try:
                r = self._get_redis_client(redis_url)
                await r.setex(f"pf:cancel:{job_id}", 3600, "1")
            except Exception as exc:
                log.debug("Redis cancel flag failed for job %s: %s", job_id, exc)
                self._redis_clients.pop(id(asyncio.get_running_loop()), None)
        return marked

    def is_cancel_requested(self, job_id: str) -> bool:
        if job_id in self._cancel_flags:
            return True
        job = storage.get_job(job_id)
        return bool(job and job.get("cancel_requested"))

    async def stream(
        self,
        job_id: str,
        *,
        after_seq: int = -1,
        heartbeat: float = 15.0,
    ) -> AsyncIterator[dict[str, Any]]:
        cursor = int(after_seq)
        redis_url = get_redis_url()
        pubsub = None
        redis_client = None
        if redis_url:
            try:
                import redis.asyncio as aioredis

                redis_client = aioredis.from_url(redis_url, decode_responses=True, socket_timeout=5.0)
                pubsub = redis_client.pubsub()
                await pubsub.subscribe(f"pf:job:{job_id}")
            except Exception as exc:
                log.warning("Redis pubsub subscribe failed for job %s, polling DB: %s", job_id, exc)
                pubsub = None
                if redis_client is not None:
                    try:
                        await redis_client.aclose()
                    except Exception:
                        pass
                    redis_client = None

        try:
            while True:
                batch = storage.list_job_events(job_id, after_seq=cursor)
                saw_terminal = False
                for ev in batch:
                    seq = int(ev.get("seq", cursor + 1))
                    if seq <= cursor:
                        continue
                    cursor = seq
                    yield ev
                    if ev.get("event") in TERMINAL_EVENTS:
                        saw_terminal = True
                if saw_terminal:
                    return

                job = storage.get_job(job_id)
                if not job or job.get("status") in TERMINAL_STATUSES:
                    # Loop-drain all remaining pages so long jobs (>1000 events) never lose terminal events
                    while True:
                        tail = storage.list_job_events(job_id, after_seq=cursor, limit=500)
                        if not tail:
                            break
                        advanced = False
                        for ev in tail:
                            seq = int(ev.get("seq", cursor + 1))
                            if seq > cursor:
                                cursor = seq
                                advanced = True
                                yield ev
                        if not advanced or len(tail) < 500:
                            break
                    return

                if pubsub is not None:
                    try:
                        msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=heartbeat)
                        if msg is None:
                            yield {"event": "ping", "ts": time.time()}
                        elif msg.get("type") == "message":
                            # Loop back to read ordered events strictly from DB (no gaps / no dupes)
                            continue
                    except Exception:
                        await asyncio.sleep(min(heartbeat, 1.0))
                        yield {"event": "ping", "ts": time.time()}
                else:
                    cond = self._get_cond(job_id)
                    try:
                        async with cond:
                            await asyncio.wait_for(cond.wait(), timeout=min(heartbeat, 1.0))
                    except asyncio.TimeoutError:
                        # Periodic DB check supports multi-process SQLite/PostgreSQL fallback without Redis
                        yield {"event": "ping", "ts": time.time()}
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(f"pf:job:{job_id}")
                    await pubsub.aclose()
                except Exception:
                    pass
            if redis_client is not None:
                try:
                    await redis_client.aclose()
                except Exception:
                    pass


event_bus = JobEventBus()


def reset_local_bus() -> None:
    event_bus.reset_local()
