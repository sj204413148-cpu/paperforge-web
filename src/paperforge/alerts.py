"""Lightweight optional webhook alerting for production web deployments.

Configure via environment variables:
- ALERT_WEBHOOK_URL: optional HTTP(S) webhook endpoint (generic JSON / Feishu / DingTalk).
- ALERT_COOLDOWN_SECONDS: minimum interval per event_key (default 300s).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)

_LAST_SENT: dict[str, float] = {}


def _webhook_url() -> str:
    return os.getenv("ALERT_WEBHOOK_URL", "").strip()


def _cooldown_seconds() -> int:
    try:
        return max(0, int(os.getenv("ALERT_COOLDOWN_SECONDS", "300")))
    except ValueError:
        return 300


def _build_payload(event_key: str, title: str, detail: str, level: str) -> dict[str, Any]:
    text = f"[文枢告警][{level.upper()}] {title}\n事件: {event_key}\n详情: {detail}"
    return {
        "event_key": event_key,
        "level": level,
        "title": title,
        "detail": detail,
        "ts": int(time.time()),
        # Compatible with Feishu/DingTalk/Slack-style text webhooks
        "msg_type": "text",
        "content": {"text": text},
        "text": {"content": text},
    }


def reset_cooldowns() -> None:
    """Clear in-memory cooldown state (primarily for tests)."""
    _LAST_SENT.clear()


async def notify_alert(
    event_key: str,
    title: str,
    detail: str,
    *,
    level: str = "error",
    timeout: float = 5.0,
) -> bool:
    """Send an alert webhook without raising exceptions into callers."""
    url = _webhook_url()
    if not url:
        return False

    now = time.monotonic()
    cooldown = _cooldown_seconds()
    last = _LAST_SENT.get(event_key)
    if last is not None and cooldown > 0 and (now - last) < cooldown:
        return False

    _LAST_SENT[event_key] = now
    payload = _build_payload(event_key, title, (detail or "")[:800], level)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code >= 400:
                log.warning("Alert webhook returned HTTP %s for %s", resp.status_code, event_key)
                return False
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Alert webhook delivery failed for %s: %s", event_key, exc)
        return False


def notify_alert_sync(event_key: str, title: str, detail: str, *, level: str = "error") -> bool:
    """Best-effort synchronous wrapper when no event loop is running."""
    if not _webhook_url():
        return False
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(notify_alert(event_key, title, detail, level=level))
    asyncio.create_task(notify_alert(event_key, title, detail, level=level))
    return True
