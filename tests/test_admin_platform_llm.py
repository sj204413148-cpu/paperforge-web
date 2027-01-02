"""Tests for admin online platform LLM configuration, live hot-reload, encryption, and testing."""
from __future__ import annotations

import json

import httpx
from fastapi.testclient import TestClient

from paperforge import api, auth, billing, config, crypto, llm, storage


def _setup_web(monkeypatch, tmp_path):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'adm_llm.db').as_posix()}")
    monkeypatch.setenv("APP_SECRET_KEY", "test-app-secret-key-0123456789abcdef")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-key-enc-secret-0123456789abcdef")
    monkeypatch.setenv("LLM_BASE_URL", "https://env-default.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-env-default")
    monkeypatch.setenv("LLM_MODEL", "env-model-v1")
    monkeypatch.setenv("PLATFORM_MODEL_ALIAS", "旧别名引擎")
    monkeypatch.delenv("REDIS_URL", raising=False)
    storage.reset_engine()
    storage.init_db()


def _hdr(row: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {auth.create_access_token(auth._user_from_row(row))}"}


def test_admin_platform_llm_crud_encryption_live_override_and_test(tmp_path, monkeypatch):
    _setup_web(monkeypatch, tmp_path)
    normal = storage.create_user("u@example.com", "普通用户", crypto.hash_password("Pass12345!"), role="user", initial_credits=10000)
    admin = storage.create_user("a@example.com", "管理员", crypto.hash_password("Pass12345!"), role="admin", initial_credits=10000)
    u_hdr, a_hdr = _hdr(normal), _hdr(admin)
    tc = TestClient(api.app)

    # 1) Non-admin is strictly forbidden from all admin platform-llm endpoints
    assert tc.get("/api/v1/admin/platform-llm", headers=u_hdr).status_code == 403
    assert tc.put("/api/v1/admin/platform-llm", headers=u_hdr, json={"llm_model": "hack"}).status_code == 403
    assert tc.post("/api/v1/admin/platform-llm/test", headers=u_hdr, json={}).status_code == 403

    # 2) Admin initially sees env defaults
    r_init = tc.get("/api/v1/admin/platform-llm", headers=a_hdr)
    assert r_init.status_code == 200
    d_init = r_init.json()["data"]
    assert d_init["llm_model"] == "env-model-v1"
    assert d_init["alias"] == "旧别名引擎"
    assert d_init["has_override"] is False

    # 3) Cross-origin stage missing API key is rejected
    r_bad = tc.put(
        "/api/v1/admin/platform-llm",
        headers=a_hdr,
        json={
            "base_url": "https://relay-a.example.com/v1",
            "api_key": "sk-relay-a-secret",
            "stage_configs": {
                "plan": {
                    "base_url": "https://relay-b.example.com/v1",
                    "api_key": "",
                    "model": "plan-pro",
                }
            },
        },
    )
    assert r_bad.status_code == 400

    # 4) Admin updates alias, primary relay, 5-stage override, pricing, and hourly rate limit
    r_save = tc.put(
        "/api/v1/admin/platform-llm",
        headers=a_hdr,
        json={
            "alias": "文枢Pro引擎",
            "base_url": "https://relay-a.example.com/v1",
            "api_key": "sk-relay-a-secret",
            "llm_model": "writer-fast",
            "api_format": "chat_completions",
            "llm_timeout": 90,
            "llm_max_concurrency": 4,
            "stage_configs": {
                "plan": {
                    "base_url": "https://relay-b.example.com/v1",
                    "api_key": "sk-relay-b-plan-secret",
                    "model": "reasoner-x",
                    "api_format": "responses",
                },
                "review": {
                    "base_url": "",
                    "api_key": "",
                    "model": "reviewer-v2",
                    "api_format": "",
                },
            },
            "model_pricing": {
                "default": {"input": 1.5, "output": 3.0},
                "reasoner-x": {"input": 4.0, "output": 12.0},
            },
        },
    )
    assert r_save.status_code == 200, r_save.text
    saved = r_save.json()["data"]
    assert saved["has_override"] is True
    assert saved["alias"] == "文枢Pro引擎"
    assert saved["llm_model"] == "writer-fast"
    assert saved["has_api_key"] is True
    assert saved["stage_configs"]["plan"]["has_api_key"] is True
    assert "sk-relay-a-secret" not in json.dumps(saved)
    assert "sk-relay-b-plan-secret" not in json.dumps(saved)

    # DB stores ciphertext only, never plaintext keys
    raw_db = storage.get_system_setting(billing.PLATFORM_LLM_SETTING_KEY)
    raw_str = json.dumps(raw_db, ensure_ascii=False)
    assert "sk-relay-a-secret" not in raw_str
    assert "sk-relay-b-plan-secret" not in raw_str

    # Live effective config immediately reflects new settings without restart
    eff = billing.get_effective_platform_llm_config()
    assert config.resolve_stage_llm_config("write", eff) == {
        "base_url": "https://relay-a.example.com/v1",
        "api_key": "sk-relay-a-secret",
        "model": "writer-fast",
        "api_format": "chat_completions",
    }
    assert config.resolve_stage_llm_config("plan", eff) == {
        "base_url": "https://relay-b.example.com/v1",
        "api_key": "sk-relay-b-plan-secret",
        "model": "reasoner-x",
        "api_format": "responses",
    }
    assert config.resolve_stage_llm_config("review", eff)["model"] == "reviewer-v2"
    assert config.resolve_stage_llm_config("review", eff)["api_key"] == "sk-relay-a-secret"
    assert billing.calculate_credits("reasoner-x", 1000, 1000) == 16

    # Normal user immediately sees ONLY the new public alias and zero secrets
    u_cfg = tc.get("/api/v1/config", headers=u_hdr).json()["data"]
    assert u_cfg["llm_model"] == "文枢Pro引擎"
    assert u_cfg["platform_model"] == "文枢Pro引擎"
    u_blob = json.dumps(u_cfg, ensure_ascii=False)
    for sec in ("writer-fast", "reasoner-x", "reviewer-v2", "relay-a.example.com", "relay-b.example.com"):
        assert sec not in u_blob

    # Update rate limit dynamically via /api/v1/admin/settings
    r_lim = tc.put("/api/v1/admin/settings", headers=a_hdr, json={"llm_run_rate_limit_per_hour": 33})
    assert r_lim.status_code == 200
    assert r_lim.json()["data"]["llm_run_rate_limit_per_hour"] == 33
    assert billing.effective_llm_run_rate_limit_per_hour() == 33

    # 5) Admin test endpoint routes primary and plan stage accurately using saved encrypted keys
    hits: list[dict[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        hits.append({"url": str(req.url), "auth": req.headers.get("authorization", "")})
        if req.url.path.endswith("/responses"):
            return httpx.Response(200, json={
                "id": "r1", "model": "reasoner-x", "status": "completed",
                "output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "OK"}]}],
                "usage": {"input_tokens": 2, "output_tokens": 1, "total_tokens": 3},
            })
        return httpx.Response(200, json={
            "model": "writer-fast",
            "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
        })

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda *a, **kw: real_client(*a, **{**kw, "transport": transport}))

    t_prim = tc.post("/api/v1/admin/platform-llm/test", headers=a_hdr, json={})
    assert t_prim.status_code == 200, t_prim.text
    assert hits[0] == {"url": "https://relay-a.example.com/v1/chat/completions", "auth": "Bearer sk-relay-a-secret"}

    t_plan = tc.post("/api/v1/admin/platform-llm/test", headers=a_hdr, json={"stage": "plan"})
    assert t_plan.status_code == 200, t_plan.text
    assert hits[1] == {"url": "https://relay-b.example.com/v1/responses", "auth": "Bearer sk-relay-b-plan-secret"}

    # 6) Saving with blank keys preserves saved ciphertext; clear_api_key clears it
    r_keep = tc.put("/api/v1/admin/platform-llm", headers=a_hdr, json={"llm_model": "writer-v2"})
    assert r_keep.status_code == 200
    assert billing.get_effective_platform_llm_config()["llm_api_key"] == "sk-relay-a-secret"

    r_clr = tc.put(
        "/api/v1/admin/platform-llm",
        headers=a_hdr,
        json={"clear_api_key": True, "stage_configs": {"plan": {"base_url": "", "clear_api_key": True}}},
    )
    assert r_clr.status_code == 200
    assert billing.get_effective_platform_llm_config()["llm_api_key"] == ""
    assert billing.get_effective_platform_llm_config()["stage_configs"]["plan"]["api_key"] == ""
    storage.reset_engine()
