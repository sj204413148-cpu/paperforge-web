"""Tests for Web SaaS auth, email verification, preset admin bootstrap, PAT, and IDOR isolation."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from paperforge import api, config, mailer, ratelimit, storage


def _enable_web(monkeypatch):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("APP_SECRET_KEY", "test-jwt-secret-key-at-least-32-chars")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-fernet-encryption-key-32-chars")
    monkeypatch.setenv("REQUIRE_EMAIL_VERIFICATION", "true")
    monkeypatch.setenv("INITIAL_USER_CREDITS", "50000")
    monkeypatch.setenv("MIN_START_CREDITS", "500")
    storage.reset_engine()
    storage.init_db()


def _capture_mailer(monkeypatch):
    sent: list[dict] = []

    async def fake_send(to_email: str, code: str, ttl_minutes: int = 10):
        sent.append({"to": to_email, "code": code, "ttl": ttl_minutes})

    monkeypatch.setattr(mailer, "send_verification_email", fake_send)
    return sent


def test_web_startup_rejects_missing_secrets(monkeypatch):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.delenv("APP_SECRET_KEY", raising=False)
    monkeypatch.delenv("KEY_ENCRYPTION_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        config.validate_startup_config()

    monkeypatch.setenv("APP_SECRET_KEY", "long-enough-secret-value-12345")
    with pytest.raises(RuntimeError, match="KEY_ENCRYPTION_SECRET"):
        config.validate_startup_config()


def test_email_verification_and_register_flow(monkeypatch):
    _enable_web(monkeypatch)
    sent = _capture_mailer(monkeypatch)
    client = TestClient(api.app)

    # Unauthenticated access rejected
    assert client.get("/api/v1/projects").status_code == 401
    assert client.get("/api/v1/me").status_code == 401

    # Meta exposes web mode flags without leaking secrets
    meta = client.get("/api/v1/meta").json()["data"]
    assert meta["auth_required"] is True
    assert meta["require_email_verification"] is True

    # Register without code fails
    r_bad = client.post("/api/v1/auth/register", json={
        "email": "alice@example.com", "password": "Password123!", "email_code": "",
    })
    assert r_bad.status_code == 400

    # Send code succeeds
    r_send = client.post("/api/v1/auth/send-code", json={"email": "alice@example.com"})
    assert r_send.status_code == 200
    assert len(sent) == 1
    code = sent[0]["code"]
    assert re.fullmatch(r"\d{6}", code)

    # Cooldown blocks immediate resend
    r_cd = client.post("/api/v1/auth/send-code", json={"email": "alice@example.com"})
    assert r_cd.status_code == 429

    # Wrong code fails
    r_wrong = client.post("/api/v1/auth/register", json={
        "email": "alice@example.com", "password": "Password123!", "email_code": "000000" if code != "000000" else "111111",
    })
    assert r_wrong.status_code == 400

    # Correct code succeeds and issues HttpOnly session cookies + initial credits
    r_reg = client.post("/api/v1/auth/register", json={
        "email": "alice@example.com", "username": "Alice", "password": "Password123!", "email_code": code,
    })
    assert r_reg.status_code == 200
    assert r_reg.json()["data"]["user"]["credit_balance"] == 50000

    # Code cannot be reused
    r_dup = client.post("/api/v1/auth/register", json={
        "email": "alice@example.com", "password": "Password123!", "email_code": code,
    })
    assert r_dup.status_code == 409

    # /me works via cookie
    me = client.get("/api/v1/me")
    assert me.status_code == 200
    assert me.json()["data"]["user"]["email"] == "alice@example.com"

    # Refresh rotates cookie
    assert client.post("/api/v1/auth/refresh").status_code == 200

    # Logout clears access
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.get("/api/v1/me").status_code == 401


def test_email_code_invalidated_after_five_attempts(monkeypatch):
    _enable_web(monkeypatch)
    sent = _capture_mailer(monkeypatch)
    client = TestClient(api.app)
    assert client.post("/api/v1/auth/send-code", json={"email": "bob@example.com"}).status_code == 200
    real_code = sent[0]["code"]
    wrong = "999999" if real_code != "999999" else "888888"
    for _ in range(5):
        r = client.post("/api/v1/auth/register", json={
            "email": "bob@example.com", "password": "Password123!", "email_code": wrong,
        })
        assert r.status_code == 400
    # Reset IP rate limiter so we specifically verify the code itself is invalidated in DB
    ratelimit.reset_rate_limiters()
    # Even the real code is now rejected
    r_final = client.post("/api/v1/auth/register", json={
        "email": "bob@example.com", "password": "Password123!", "email_code": real_code,
    })
    assert r_final.status_code == 400


def test_preset_admin_bootstrap_and_cross_tenant_idor_isolation(monkeypatch):
    _enable_web(monkeypatch)
    sent = _capture_mailer(monkeypatch)
    monkeypatch.setenv("ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "AdminPass123!")
    monkeypatch.setenv("ADMIN_USERNAME", "系统管理员")

    # Idempotent bootstrap
    a1 = api.ensure_bootstrap_admin()
    a2 = api.ensure_bootstrap_admin()
    assert a1 is not None and a2 is not None and a1["id"] == a2["id"]
    assert a1["role"] == "admin"

    # Admin logs in via separate client
    admin_c = TestClient(api.app)
    assert admin_c.post("/api/v1/auth/login", json={
        "email": "admin@example.com", "password": "AdminPass123!",
    }).status_code == 200

    # Alice & Bob register
    alice_c = TestClient(api.app)
    assert alice_c.post("/api/v1/auth/send-code", json={"email": "alice2@example.com"}).status_code == 200
    assert alice_c.post("/api/v1/auth/register", json={
        "email": "alice2@example.com", "password": "Password123!", "email_code": sent[-1]["code"],
    }).status_code == 200

    bob_c = TestClient(api.app)
    assert bob_c.post("/api/v1/auth/send-code", json={"email": "bob2@example.com"}).status_code == 200
    assert bob_c.post("/api/v1/auth/register", json={
        "email": "bob2@example.com", "password": "Password123!", "email_code": sent[-1]["code"],
    }).status_code == 200

    # Alice creates project, outline, reference, custom template, PAT token
    proj = alice_c.post("/api/v1/projects", json={"title": "Alice 的机密研究", "words": 3000}).json()["data"]
    pid = proj["id"]
    secs = alice_c.post(f"/api/v1/projects/{pid}/outline/default").json()["data"]
    sid = secs[0]["id"]
    assert alice_c.patch(f"/api/v1/sections/{sid}", json={"content": "Alice 正文内容足够长" * 10}).status_code == 200
    ref = alice_c.post(f"/api/v1/projects/{pid}/references", json={"items": [{"title": "Alice 专属文献"}]}).json()["data"]["items"][0]
    assert alice_c.post("/api/v1/templates", json={"name": "Alice专属模板", "body_font": "宋体"}).status_code == 200
    assert alice_c.post(f"/api/v1/projects/{pid}/export", json={"format": "md"}).status_code == 200

    # Bob cannot see or touch any of Alice's resources (all 404)
    assert bob_c.get("/api/v1/projects").json()["data"] == []
    assert bob_c.get(f"/api/v1/projects/{pid}").status_code == 404
    assert bob_c.patch(f"/api/v1/projects/{pid}", json={"title": "hacked"}).status_code == 404
    assert bob_c.delete(f"/api/v1/projects/{pid}").status_code == 404
    assert bob_c.patch(f"/api/v1/sections/{sid}", json={"content": "hacked"}).status_code == 404
    assert bob_c.patch(f"/api/v1/references/{ref['id']}", json={"selected": False}).status_code == 404
    assert bob_c.get(f"/api/v1/projects/{pid}/export/download?format=md").status_code == 404
    assert bob_c.get(f"/api/v1/projects/{pid}/run/events").status_code == 404
    bob_tpl_names = [t["name"] for t in bob_c.get("/api/v1/templates").json()["data"]]
    assert "Alice专属模板" not in bob_tpl_names

    # PAT token allows external Mode B access for Alice only
    pat = alice_c.post("/api/v1/me/tokens", json={"name": "ExternalCLI"}).json()["data"]
    assert pat["token"].startswith("pf_live_")
    anon = TestClient(api.app)
    r_pat = anon.get(
        f"/api/v1/projects/{pid}/stages/plan/prompt",
        headers={"Authorization": f"Bearer {pat['token']}"},
    )
    assert r_pat.status_code == 200
    # Revoke PAT blocks further access
    assert alice_c.delete(f"/api/v1/me/tokens/{pat['id']}").status_code == 200
    assert anon.get(
        f"/api/v1/projects/{pid}/stages/plan/prompt",
        headers={"Authorization": f"Bearer {pat['token']}"},
    ).status_code == 401
