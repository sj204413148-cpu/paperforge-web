"""ARQ distributed worker entry point for public Web mode.

Start with:
    arq paperforge.worker.WorkerSettings
"""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
import socket
import time
from typing import Any

import redis
import redis.asyncio as aioredis
from arq.connections import RedisSettings
from sqlalchemy import text

from . import alerts, runner, storage
from .config import get_redis_url, validate_startup_config

log = logging.getLogger(__name__)

WORKER_ID = f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(4)}"
WORKER_HEARTBEAT_KEY = "paperforge:worker:heartbeat"
WORKER_HEARTBEAT_TTL = 45
WORKER_HEARTBEAT_INTERVAL = 15
WORKER_HEARTBEAT_STALE_SECONDS = 60


async def _heartbeat_loop(ctx: dict[str, Any]) -> None:
    redis_url = get_redis_url() or "redis://127.0.0.1:6379/0"
    client = aioredis.from_url(redis_url, socket_timeout=5)
    try:
        while True:
            try:
                await client.set(WORKER_HEARTBEAT_KEY, str(time.time()), ex=WORKER_HEARTBEAT_TTL)
            except Exception as exc:  # noqa: BLE001
                log.warning("Worker heartbeat update failed: %s", exc)
            await asyncio.sleep(WORKER_HEARTBEAT_INTERVAL)
    except asyncio.CancelledError:
        try:
            await client.delete(WORKER_HEARTBEAT_KEY)
        except Exception:
            pass
        raise
    finally:
        await client.aclose()


def check_worker_health(*, max_stale_seconds: float = WORKER_HEARTBEAT_STALE_SECONDS) -> dict[str, Any]:
    """Verify Redis connectivity, live worker heartbeat freshness, and DB connectivity."""
    redis_url = get_redis_url()
    if not redis_url:
        raise RuntimeError("REDIS_URL is not configured")
    client = redis.from_url(redis_url, socket_timeout=3)
    try:
        if not client.ping():
            raise RuntimeError("Redis ping failed")
        raw_ts = client.get(WORKER_HEARTBEAT_KEY)
        if not raw_ts:
            raise RuntimeError("worker heartbeat missing")
        hb_ts = float(raw_ts.decode("utf-8") if isinstance(raw_ts, (bytes, bytearray)) else raw_ts)
    finally:
        client.close()

    age = max(0.0, time.time() - hb_ts)
    if age > max_stale_seconds:
        raise RuntimeError(f"worker heartbeat stale ({age:.1f}s > {max_stale_seconds:.1f}s)")

    with storage.get_engine().connect() as conn:
        conn.execute(text("SELECT 1")).scalar_one()

    return {"ok": True, "heartbeat_age_s": round(age, 2), "db": True, "redis": True}


async def run_paperforge_job(_ctx: dict, job_id: str) -> None:
    log.info("Executing PaperForge job %s on worker %s", job_id, WORKER_ID)
    try:
        await runner.execute_job(job_id, worker_id=WORKER_ID)
    except Exception as exc:
        await alerts.notify_alert(
            "worker_job_error",
            "后台写作任务执行异常",
            f"worker={WORKER_ID}, job_id={job_id}, error={exc.__class__.__name__}: {exc}",
        )
        raise


async def on_startup(ctx: dict) -> None:
    validate_startup_config()
    storage.init_db()
    recovered = storage.recover_stale_jobs(stale_seconds=120, force_all=False, worker_id=WORKER_ID)
    if recovered:
        log.warning("Recovered %d stale running job(s) on worker startup", recovered)
        await alerts.notify_alert(
            "worker_stale_recovered",
            "检测到并恢复僵死运行任务",
            f"worker={WORKER_ID}, recovered={recovered}",
            level="warning",
        )
    redis_url = get_redis_url() or "redis://127.0.0.1:6379/0"
    r = aioredis.from_url(redis_url, socket_timeout=5)
    try:
        await r.set(WORKER_HEARTBEAT_KEY, str(time.time()), ex=WORKER_HEARTBEAT_TTL)
    except Exception as exc:  # noqa: BLE001
        log.warning("Initial worker heartbeat write failed: %s", exc)
    finally:
        await r.aclose()
    ctx["_heartbeat_task"] = asyncio.create_task(_heartbeat_loop(ctx))


async def on_shutdown(ctx: dict) -> None:
    task = ctx.pop("_heartbeat_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


class WorkerSettings:
    functions = [run_paperforge_job]
    on_startup = on_startup
    on_shutdown = on_shutdown
    max_jobs = 10
    job_timeout = 1800
    keep_result = 300
    redis_settings = RedisSettings.from_dsn(get_redis_url() or "redis://127.0.0.1:6379/0")
