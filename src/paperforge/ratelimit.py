"""Sliding-window rate limiter supporting Redis (production web) and in-memory fallback (local/tests)."""
from __future__ import annotations

import ipaddress
import logging
import os
import threading
import time
from collections import deque
from typing import Callable

from fastapi import HTTPException, Request

from .config import get_redis_url, is_web_mode

log = logging.getLogger(__name__)

# Atomic Redis sliding-window script: only ZADD when under the limit so rejected retries
# cannot keep extending the lockout window.
_REDIS_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
local ttl = tonumber(ARGV[5])

redis.call('ZREMRANGEBYSCORE', key, 0, now_ms - window_ms)
local count = redis.call('ZCARD', key)
if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local oldest_score = oldest[2] or now_ms
    return {0, oldest_score}
end
redis.call('ZADD', key, now_ms, member)
redis.call('EXPIRE', key, ttl)
return {1, 0}
"""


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
        self._script = self._client.register_script(_REDIS_SLIDING_WINDOW_LUA)

    def allow(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now_ms = int(time.time() * 1000)
        window_ms = window_seconds * 1000
        rkey = f"pf:rl:{key}"
        member = f"{now_ms}-{time.perf_counter_ns()}"
        res = self._script(
            keys=[rkey],
            args=[now_ms, window_ms, limit, member, window_seconds + 5],
        )
        allowed = int(res[0]) == 1
        if not allowed:
            oldest_ms = float(res[1]) if len(res) > 1 else float(now_ms)
            retry_after = max(1, int((oldest_ms + window_ms - now_ms) / 1000))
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


_TRUSTED_PROXY_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
)


def _is_trusted_proxy(host: str) -> bool:
    env_flag = os.getenv("TRUST_PROXY_HEADERS", "").strip().lower()
    if env_flag in ("0", "false", "no", "off"):
        return False
    if env_flag in ("1", "true", "yes", "on"):
        return True
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return any(ip in net for net in _TRUSTED_PROXY_NETS)
    except ValueError:
        return False


def client_ip(request: Request) -> str:
    peer_host = request.client.host if request.client else ""
    if _is_trusted_proxy(peer_host):
        real = (request.headers.get("X-Real-IP") or "").strip()
        if real:
            return real
        fwd = request.headers.get("X-Forwarded-For") or ""
        if fwd:
            # Trust only the rightmost hop appended by our reverse proxy, never client-controlled leftmost values.
            parts = [p.strip() for p in fwd.split(",") if p.strip()]
            if parts:
                return parts[-1]
    return peer_host or "unknown"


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
