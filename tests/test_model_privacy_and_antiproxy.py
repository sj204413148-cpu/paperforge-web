"""Tests for hiding platform model details from non-admins and blocking third-party model abuse."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from paperforge import api, auth, config, crypto, llm, storage


def _setup_web(monkeypatch, tmp_path):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'privacy.db').as_posix()}")
    monkeypatch.setenv("APP_SECRET_KEY", "test-app-secret-key-0123456789abcdef")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-key-enc-secret-0123456789abcdef")
    monkeypatch.setenv("LLM_BASE_URL", "https://secret-upstream.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-platform-secret-key-xyz")
    monkeypatch.setenv("LLM_MODEL", "secret-upstream-v9")
    monkeypatch.setenv("LLM_MODEL_PLAN", "secret-plan-r1")
    monkeypatch.setenv("LLM_API_FORMAT", "responses")
    monkeypatch.setenv("PLATFORM_MODEL_ALIAS", "文枢智能引擎")
    monkeypatch.setenv("LLM_RUN_RATE_LIMIT_PER_HOUR", "2")
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("ENABLE_OPENAPI_DOCS", raising=False)
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    storage.reset_engine()
    storage.init_db()


def _auth_header(user_row: dict) -> dict[str, str]:
    tok = auth.create_access_token(auth._user_from_row(user_row))
    return {"Authorization": f"Bearer {tok}"}


def test_platform_model_hidden_from_non_admin_visible_to_admin(tmp_path, monkeypatch):
    _setup_web(monkeypatch, tmp_path)

    async def fake_chat(self, messages, *, stage="write", **kwargs):
        return llm.LLMResult(
            content="润色后的学术表达。",
            model="secret-upstream-v9" if stage != "plan" else "secret-plan-r1",
            prompt_tokens=20,
            completion_tokens=10,
            total_tokens=30,
            latency_ms=15,
            finish_reason="stop",
            api_format="responses",
        )

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_chat)

    normal = storage.create_user("user@example.com", "普通用户", crypto.hash_password("Pass12345!"), role="user", initial_credits=50000)
    admin = storage.create_user("admin@example.com", "管理员", crypto.hash_password("Pass12345!"), role="admin", initial_credits=50000)
    u_hdr = _auth_header(normal)
    a_hdr = _auth_header(admin)

    tc = TestClient(api.app)
    proj = storage.create_project({"title": "隐私脱敏验证项目", "words": 2000}, user_id=normal["id"])
    sec = storage.replace_sections(proj["id"], [{"heading": "绪论", "level": 1, "target_words": 500, "content": "原始正文内容。"}])[0]

    # Generate usage & credit ledger rows for normal user via polish (platform billing)
    r_pol = tc.post(
        f"/api/v1/sections/{sec['id']}/polish",
        headers=u_hdr,
        json={"selected_text": "原始正文内容。", "action": "polish"},
    )
    assert r_pol.status_code == 200, r_pol.text
    assert r_pol.json()["data"]["model"] == "文枢智能引擎"

    # Also record a plan-stage platform usage row & a queued job containing _auth_snapshot
    storage.record_usage(
        proj["id"], "plan", "secret-plan-r1", 50, 30, 80, 20, user_id=normal["id"], billing_mode="platform"
    )
    storage.create_job_atomic(
        proj["id"],
        normal["id"],
        ["plan"],
        {
            "_auth_snapshot": {
                "billing_mode": "platform",
                "base_url": "https://secret-upstream.example.com/v1",
                "llm_model": "secret-upstream-v9",
                "api_format": "responses",
                "key_fp": "deadbeef12345678",
            },
            "only_empty": True,
        },
        billing_mode="platform",
        status="done",
    )

    # Check ALL user-facing endpoints contain ZERO leaks
    user_payloads = [
        tc.get("/api/v1/config", headers=u_hdr).json(),
        tc.get("/api/v1/me", headers=u_hdr).json(),
        tc.get("/api/v1/me/llm-config", headers=u_hdr).json(),
        tc.post(f"/api/v1/projects/{proj['id']}/estimate", headers=u_hdr, json={"stages": ["plan", "write"]}).json(),
        tc.get("/api/v1/me/credits/ledger", headers=u_hdr).json(),
        tc.get(f"/api/v1/projects/{proj['id']}", headers=u_hdr).json(),
        tc.get(f"/api/v1/projects/{proj['id']}/pipeline", headers=u_hdr).json(),
        tc.get(f"/api/v1/projects/{proj['id']}/run", headers=u_hdr).json(),
    ]
    blob = json.dumps(user_payloads, ensure_ascii=False)
    for secret in ("secret-upstream-v9", "secret-plan-r1", "secret-upstream.example.com", "_auth_snapshot", "deadbeef12345678"):
        assert secret not in blob, f"Leaked {secret} to non-admin!"
    assert "文枢智能引擎" in blob
    assert user_payloads[0]["data"]["llm_base_url"] == ""
    assert user_payloads[0]["data"]["byok_model"] == ""
    # Project job still exposes non-internal options
    assert user_payloads[7]["data"]["options"] == {"only_empty": True}

    # Admin sees real model names in config, admin stats, and project manifest
    adm_cfg = tc.get("/api/v1/config", headers=a_hdr).json()["data"]
    assert adm_cfg["platform_model"] == "secret-upstream-v9"
    assert adm_cfg["llm_base_url"] == ""  # Platform base URL stays out of /config

    adm_stats = tc.get("/api/v1/admin/stats", headers=a_hdr).json()["data"]
    pe = adm_stats["platform_engine"]
    assert pe["primary_model"] == "secret-upstream-v9"
    assert pe["stages"]["plan"]["model"] == "secret-plan-r1"
    assert pe["primary_host"] == "https://secret-upstream.example.com"
    assert "sk-platform-secret-key-xyz" not in json.dumps(adm_stats)

    # Admin project usage breakdown retains real model names (own project or admin inspect)
    adm_proj = storage.create_project({"title": "管理员项目", "words": 2000}, user_id=admin["id"])
    storage.record_usage(
        adm_proj["id"], "plan", "secret-plan-r1", 10, 10, 20, 10, user_id=admin["id"], billing_mode="platform"
    )
    adm_manifest = tc.get(f"/api/v1/projects/{adm_proj['id']}/pipeline", headers=a_hdr).json()["data"]
    assert any(r["model"] == "secret-plan-r1" for r in adm_manifest["usage"]["breakdown"])
    storage.reset_engine()


def test_block_third_party_pat_cross_origin_docs_and_rate_limit(tmp_path, monkeypatch):
    _setup_web(monkeypatch, tmp_path)

    async def fake_start_job(pid, stages, options, user_id="local"):
        return {
            "id": "job_mock",
            "project_id": pid,
            "status": "queued",
            "options": {**(options or {}), "_auth_snapshot": {"llm_model": "secret-upstream-v9"}},
        }

    from paperforge import runner

    monkeypatch.setattr(runner, "start_job", fake_start_job)

    async def fake_chat(self, messages, *, stage="write", **kwargs):
        return llm.LLMResult(
            content="续写内容。",
            model="secret-upstream-v9",
            prompt_tokens=10,
            completion_tokens=10,
            total_tokens=20,
            latency_ms=10,
            finish_reason="stop",
        )

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_chat)

    user = storage.create_user("caller@example.com", "普通用户", crypto.hash_password("Pass12345!"), role="user", initial_credits=50000)
    proj = storage.create_project({"title": "防盗调验证", "words": 2000}, user_id=user["id"])
    sec = storage.replace_sections(proj["id"], [{"heading": "引言", "level": 1, "target_words": 500, "content": "正文。"}])[0]
    u_hdr = _auth_header(user)

    tc = TestClient(api.app)

    # Create PAT (pf_live_...)
    r_pat = tc.post("/api/v1/me/tokens", headers=u_hdr, json={"name": "外部助手"})
    assert r_pat.status_code == 200
    pat_hdr = {"Authorization": f"Bearer {r_pat.json()['data']['token']}"}

    # PAT CANNOT invoke platform LLM endpoints
    assert tc.post(f"/api/v1/projects/{proj['id']}/run", headers=pat_hdr, json={"stages": ["plan"]}).status_code == 403
    assert tc.post(f"/api/v1/sections/{sec['id']}/polish", headers=pat_hdr, json={"selected_text": "正文。"}).status_code == 403
    assert tc.post(f"/api/v1/sections/{sec['id']}/continue", headers=pat_hdr, json={"draft_text": "正文。"}).status_code == 403
    assert tc.post("/api/v1/me/llm-test", headers=pat_hdr, json={"use_byok": False}).status_code == 403

    # PAT STILL works for Mode B collaboration endpoints
    assert tc.get(f"/api/v1/projects/{proj['id']}/pipeline", headers=pat_hdr).status_code == 200
    assert tc.get(f"/api/v1/projects/{proj['id']}/stages/plan/prompt", headers=pat_hdr).status_code == 200

    # Cross-origin / cross-site third-party calls are blocked
    evil_origin = {**u_hdr, "Origin": "https://evil.example.org"}
    evil_sfs = {**u_hdr, "Sec-Fetch-Site": "cross-site"}
    assert tc.post(f"/api/v1/projects/{proj['id']}/run", headers=evil_origin, json={"stages": ["plan"]}).status_code == 403
    assert tc.post(f"/api/v1/sections/{sec['id']}/polish", headers=evil_sfs, json={"selected_text": "正文。"}).status_code == 403
    assert tc.post(f"/api/v1/sections/{sec['id']}/continue", headers=evil_origin, json={"draft_text": "正文。"}).status_code == 403

    # OpenAPI docs disabled by default in web mode
    assert tc.get("/docs").status_code == 404
    assert tc.get("/redoc").status_code == 404
    assert tc.get("/openapi.json").status_code == 404

    # Wildcard CORS_ORIGINS is ignored
    monkeypatch.setenv("CORS_ORIGINS", "*, https://app.example.com/")
    assert config.get_cors_origins() == ["https://app.example.com"]

    # Same-origin run succeeds and strips _auth_snapshot; exceeding hourly limit returns 429
    same_hdr = {**u_hdr, "Origin": "http://testserver"}
    r1 = tc.post(f"/api/v1/projects/{proj['id']}/run", headers=same_hdr, json={"stages": ["plan"]})
    assert r1.status_code == 200
    assert "_auth_snapshot" not in json.dumps(r1.json())
    r2 = tc.post(f"/api/v1/projects/{proj['id']}/run", headers=same_hdr, json={"stages": ["plan"]})
    assert r2.status_code == 200
    r3 = tc.post(f"/api/v1/projects/{proj['id']}/run", headers=same_hdr, json={"stages": ["plan"]})
    assert r3.status_code == 429
    storage.reset_engine()
