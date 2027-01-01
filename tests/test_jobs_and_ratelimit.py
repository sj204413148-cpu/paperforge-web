"""Tests for persistent jobs/events, after=seq reconnection, concurrency cap, and rate limiting."""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from paperforge import api, ratelimit, storage
from paperforge.event_bus import event_bus


@pytest.mark.asyncio
async def test_event_bus_persistence_and_after_seq_reconnect():
    pid = storage.create_project({"title": "事件重连测试"}, user_id="local")["id"]
    job = storage.create_job(pid, "local", ["plan"], status="running")
    jid = job["id"]

    e0 = await event_bus.publish(jid, "job_start", stages=["plan"])
    e1 = await event_bus.publish(jid, "agent", stage="plan", status="start", message="step 1")
    assert e0["seq"] == 0 and e1["seq"] == 1

    storage.update_job(jid, status="done")
    await event_bus.publish(jid, "job_done", ok=True)

    replayed = [ev async for ev in event_bus.stream(jid, after_seq=0)]
    assert [ev["seq"] for ev in replayed] == [1, 2]
    assert replayed[-1]["event"] == "job_done"


@pytest.mark.asyncio
async def test_job_cancel_flag_persisted():
    pid = storage.create_project({"title": "取消任务测试"}, user_id="local")["id"]
    job = storage.create_job(pid, "local", ["plan"], status="running")
    assert event_bus.is_cancel_requested(job["id"]) is False
    assert await event_bus.request_cancel(job["id"]) is True
    assert event_bus.is_cancel_requested(job["id"]) is True
    assert storage.get_job(job["id"])["cancel_requested"] is True


def test_rate_limiter_triggers_429(monkeypatch):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("APP_SECRET_KEY", "test-jwt-secret-key-at-least-32-chars")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-fernet-encryption-key-32-chars")
    monkeypatch.setenv("REQUIRE_EMAIL_VERIFICATION", "false")
    storage.reset_engine()
    storage.init_db()
    client = TestClient(api.app)

    # Register endpoint limited to 5/hour/IP
    codes = []
    for i in range(6):
        r = client.post("/api/v1/auth/register", json={
            "email": f"u{i}@rltest.com", "password": "Password123!",
        })
        codes.append(r.status_code)
    assert codes[:5] == [200, 200, 200, 200, 200]
    assert codes[5] == 429
