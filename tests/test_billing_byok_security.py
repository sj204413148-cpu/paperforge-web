"""Tests for admin-controlled dynamic initial credits, BYOK Fernet encryption, SSRF guard, and billing."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from paperforge import api, billing, crypto, llm, storage


def _setup_web_with_admin(monkeypatch):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("APP_SECRET_KEY", "test-jwt-secret-key-at-least-32-chars")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-fernet-encryption-key-32-chars")
    monkeypatch.setenv("REQUIRE_EMAIL_VERIFICATION", "false")
    monkeypatch.setenv("INITIAL_USER_CREDITS", "50000")
    monkeypatch.setenv("MIN_START_CREDITS", "500")
    monkeypatch.setenv("LLM_BASE_URL", "https://platform.mock/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-platform-key")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    monkeypatch.setenv("ADMIN_EMAIL", "admin@test.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "AdminPass123!")
    storage.reset_engine()
    storage.init_db()
    api.ensure_bootstrap_admin()


def test_ssrf_guard_blocks_private_and_allows_public_https(monkeypatch):
    # Private / loopback / metadata / http blocked
    for bad in (
        "http://api.openai.com/v1",
        "https://localhost/v1",
        "https://127.0.0.1/v1",
        "https://10.0.0.5/v1",
        "https://192.168.1.1/v1",
        "https://169.254.169.254/latest/meta-data/",
        "https://user:pass@api.openai.com/v1",
        "https://internal.local/v1",
    ):
        with pytest.raises(ValueError):
            crypto.validate_external_base_url(bad, allow_private=False)

    # DNS resolving to private IP blocked
    monkeypatch.setattr(crypto, "resolve_host_ips", lambda host, port: ["10.1.2.3"])
    with pytest.raises(ValueError):
        crypto.validate_external_base_url("https://evil.example.com/v1", allow_private=False)

    # DNS resolving to public IP allowed
    monkeypatch.setattr(crypto, "resolve_host_ips", lambda host, port: ["104.18.7.192"])
    assert crypto.validate_external_base_url("https://api.deepseek.com/v1", allow_private=False) == "https://api.deepseek.com/v1"


def test_admin_dynamic_initial_credits_and_user_management(monkeypatch):
    _setup_web_with_admin(monkeypatch)
    admin = TestClient(api.app)
    assert admin.post("/api/v1/auth/login", json={"email": "admin@test.com", "password": "AdminPass123!"}).status_code == 200

    # Admin updates initial_user_credits dynamically from 50000 -> 12345
    r_upd = admin.put("/api/v1/admin/settings", json={
        "initial_user_credits": 12345,
        "min_start_credits": 200,
    })
    assert r_upd.status_code == 200
    assert r_upd.json()["data"]["initial_user_credits"] == 12345

    # Newly registered user immediately receives 12345 credits (no restart)
    u_client = TestClient(api.app)
    reg = u_client.post("/api/v1/auth/register", json={"email": "newbie@test.com", "password": "Password123!"})
    assert reg.status_code == 200
    new_user = reg.json()["data"]["user"]
    assert new_user["credit_balance"] == 12345

    # Normal user cannot access admin endpoints
    assert u_client.get("/api/v1/admin/stats").status_code == 403
    assert u_client.put("/api/v1/admin/settings", json={"initial_user_credits": 999999}).status_code == 403
    assert u_client.get("/api/v1/admin/users").status_code == 403

    # Admin grants extra credits and checks user list
    r_grant = admin.post(f"/api/v1/admin/users/{new_user['id']}/credits", json={"delta": 5000, "reason": "活动赠送"})
    assert r_grant.status_code == 200
    assert r_grant.json()["data"]["credit_balance"] == 17345
    users = admin.get("/api/v1/admin/users?q=newbie").json()["data"]
    assert len(users) == 1 and users[0]["credit_balance"] == 17345


def test_byok_encryption_and_platform_vs_byok_billing(monkeypatch):
    _setup_web_with_admin(monkeypatch)
    monkeypatch.setattr(crypto, "resolve_host_ips", lambda host, port: ["104.18.7.192"])
    client = TestClient(api.app)
    reg = client.post("/api/v1/auth/register", json={"email": "writer@test.com", "password": "Password123!"})
    uid = reg.json()["data"]["user"]["id"]
    pid = client.post("/api/v1/projects", json={"title": "计费测试论文", "words": 3000}).json()["data"]["id"]

    # Charge platform usage -> balance reduced and ledger entry written
    res = llm.LLMResult(content="ok", model="deepseek-chat", prompt_tokens=1000, completion_tokens=500, total_tokens=1500, latency_ms=10)
    bal_after = billing.charge_usage(uid, pid, "job1", "plan", res, "platform")
    # 1000/1000 * 1.0 + 500/1000 * 2.0 = 2 credits
    assert bal_after == 50000 - 2
    ledger = client.get("/api/v1/me/credits/ledger").json()["data"]
    assert any(row["delta"] == -2 for row in ledger)

    # Save BYOK key -> stored encrypted in DB, never plaintext
    secret_key = "sk-user-super-secret-byok-value"
    r_byok = client.put("/api/v1/me/llm-config", json={
        "use_byok": True,
        "base_url": "https://api.deepseek.com/v1",
        "api_key": secret_key,
        "llm_model": "deepseek-chat",
    })
    assert r_byok.status_code == 200
    assert r_byok.json()["data"]["effective_mode"] == "byok"
    row = storage.get_user_llm_config(uid)
    assert row is not None and secret_key not in row["api_key_encrypted"]
    assert crypto.decrypt_secret(row["api_key_encrypted"]) == secret_key

    # Charge under BYOK mode -> balance unchanged
    assert billing.charge_usage(uid, pid, "job2", "write", res, "byok") is None
    assert storage.get_user_by_id(uid)["credit_balance"] == bal_after

    # Insufficient credits returns HTTP 402 when switching back to platform mode
    assert client.put("/api/v1/me/llm-config", json={"use_byok": False, "base_url": "https://api.deepseek.com/v1"}).status_code == 200
    storage.adjust_user_credits(uid, -bal_after, "清零测试")
    r_run = client.post(f"/api/v1/projects/{pid}/run", json={"stages": ["plan"]})
    assert r_run.status_code == 402
