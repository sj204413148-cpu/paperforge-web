"""Sliding-window rate limiter supporting Redis (production web) and in-memory fallback (local/tests)."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Callable

from fastapi import HTTPException, Request

from .config import get_redis_url, is_web_mode

log = logging.getLogger(__name__)


class MemoryRateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now_ts = time.time()
        cutoff = now_ts - window_seconds
        with self._lock:
            dq = self._buckets.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(dq[0] + window_seconds - now_ts))
                return False, retry_after
            dq.append(now_ts)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


class RedisRateLimiter:
    def __init__(self, redis_url: str) -> None:
        import redis

        self._client = redis.Redis.from_url(redis_url, decode_responses=True, socket_timeout=2.0)

    def allow(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now_ms = int(time.time() * 1000)
        window_ms = window_seconds * 1000
        rkey = f"pf:rl:{key}"
        pipe = self._client.pipeline(transaction=True)
        pipe.zremrangebyscore(rkey, 0, now_ms - window_ms)
        pipe.zcard(rkey)
        pipe.zadd(rkey, {f"{now_ms}-{time.perf_counter_ns()}": now_ms})
        pipe.expire(rkey, window_seconds + 5)
        res = pipe.execute()
        current_count = int(res[1])
        if current_count >= limit:
            oldest = self._client.zrange(rkey, 0, 0, withscores=True)
            retry_after = window_seconds
            if oldest:
                retry_after = max(1, int((oldest[0][1] + window_ms - now_ms) / 1000))
            return False, retry_after
        return True, 0


_MEMORY_LIMITER = MemoryRateLimiter()
_REDIS_LIMITER: RedisRateLimiter | None = None
_REDIS_URL_CACHED: str = ""


def _get_limiter():
    global _REDIS_LIMITER, _REDIS_URL_CACHED
    url = get_redis_url()
    if url:
        if _REDIS_LIMITER is None or _REDIS_URL_CACHED != url:
            try:
                _REDIS_LIMITER = RedisRateLimiter(url)
                _REDIS_URL_CACHED = url
            except Exception as exc:
                log.warning("Redis rate limiter init failed, falling back to memory: %s", exc)
                _REDIS_LIMITER = None
        if _REDIS_LIMITER is not None:
            return _REDIS_LIMITER
    return _MEMORY_LIMITER


def reset_rate_limiters() -> None:
    global _REDIS_LIMITER, _REDIS_URL_CACHED
    _MEMORY_LIMITER.reset()
    _REDIS_LIMITER = None
    _REDIS_URL_CACHED = ""


def client_ip(request: Request) -> str:
    fwd = request.headers.get("X-Forwarded-For")
    if fwd:
        return fwd.split(",")[0].strip()
    real = request.headers.get("X-Real-IP")
    if real:
        return real.strip()
    return request.client.host if request.client else "unknown"


def check_rate_limit(key: str, limit: int, window_seconds: int) -> None:
    limiter = _get_limiter()
    try:
        allowed, retry_after = limiter.allow(key, limit, window_seconds)
    except Exception as exc:
        log.warning("Rate limiter error (%s), falling back to memory", exc)
        allowed, retry_after = _MEMORY_LIMITER.allow(key, limit, window_seconds)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"请求过于频繁，请 {retry_after} 秒后再试",
            headers={"Retry-After": str(retry_after)},
        )


def rate_limit(scope: str, limit: int, window_seconds: int, *, by: str = "ip") -> Callable:
    """FastAPI dependency enforcing sliding-window rate limits in web mode."""

    async def _dep(request: Request) -> None:
        if not is_web_mode():
            return
        if by == "user":
            ident = getattr(request.state, "rate_user_id", "") or client_ip(request)
        else:
            ident = client_ip(request)
        check_rate_limit(f"{scope}:{ident}", limit, window_seconds)

    return _dep
