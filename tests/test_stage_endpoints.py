"""Tests for per-stage independent LLM endpoints, keys, models, and protocols."""
from __future__ import annotations

import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from paperforge import api, auth, billing, config, crypto, llm, runner, storage


def test_local_stage_configs_encrypt_mask_preserve_clear_and_session(tmp_path, monkeypatch):
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path))
    config._SESSION_SECRETS.clear()
    config._SESSION_STAGE_SECRETS.clear()
    storage.init_db()

    client = TestClient(api.app)

    # 1) Save primary + independent plan & write stage configs
    resp = client.post(
        "/api/v1/config",
        json={
            "llm_base_url": "https://primary.example.com/v1",
            "llm_api_key": "sk-primary-secret",
            "llm_model": "gpt-4.1",
            "llm_api_format": "chat_completions",
            "stage_configs": {
                "plan": {
                    "base_url": "https://planner.example.com/v1",
                    "api_key": "sk-plan-secret-12345",
                    "model": "o3-mini",
                    "api_format": "responses",
                },
                "write": {
                    "base_url": "https://writer.example.com/v1",
                    "api_key": "sk-write-secret-67890",
                    "model": "deepseek-chat",
                    "api_format": "chat_completions",
                },
            },
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["stage_configs"]["plan"] == {
        "base_url": "https://planner.example.com/v1",
        "model": "o3-mini",
        "api_format": "responses",
        "has_api_key": True,
    }
    assert "api_key" not in data["stage_configs"]["plan"]
    assert "sk-plan-secret-12345" not in json.dumps(data)

    # On-disk config.json must encrypt stage keys
    raw_disk = (tmp_path / "config.json").read_text("utf-8")
    assert "sk-plan-secret-12345" not in raw_disk
    assert "sk-write-secret-67890" not in raw_disk
    disk_obj = json.loads(raw_disk)
    assert disk_obj["stage_configs"]["plan"]["api_key"].startswith("enc:")
    assert disk_obj["stage_configs"]["write"]["api_key"].startswith("enc:")

    # 2) Saving again with blank api_key preserves saved key
    resp2 = client.post(
        "/api/v1/config",
        json={
            "stage_configs": {
                "plan": {
                    "base_url": "https://planner.example.com/v1",
                    "api_key": "",
                    "model": "o4-mini",
                    "api_format": "responses",
                }
            }
        },
    )
    assert resp2.status_code == 200
    assert resp2.json()["data"]["stage_configs"]["plan"]["has_api_key"] is True
    resolved_plan = config.resolve_stage_llm_config("plan")
    assert resolved_plan["api_key"] == "sk-plan-secret-12345"
    assert resolved_plan["model"] == "o4-mini"

    # 3) Clearing key while keeping cross-origin URL is rejected
    bad_clear = client.post(
        "/api/v1/config",
        json={
            "stage_configs": {
                "plan": {
                    "base_url": "https://planner.example.com/v1",
                    "clear_api_key": True,
                }
            }
        },
    )
    assert bad_clear.status_code == 400

    # 4) Clearing both key and URL succeeds and falls back to primary
    ok_clear = client.post(
        "/api/v1/config",
        json={
            "stage_configs": {
                "plan": {
                    "base_url": "",
                    "clear_api_key": True,
                    "model": "",
                    "api_format": "",
                }
            }
        },
    )
    assert ok_clear.status_code == 200
    assert ok_clear.json()["data"]["stage_configs"]["plan"]["has_api_key"] is False
    fallback_plan = config.resolve_stage_llm_config("plan")
    assert fallback_plan["base_url"] == "https://primary.example.com/v1"
    assert fallback_plan["api_key"] == "sk-primary-secret"

    # 5) session_only stage key is kept in memory only, never persisted
    sess_resp = client.post(
        "/api/v1/config",
        json={
            "session_only": True,
            "stage_configs": {
                "review": {
                    "base_url": "https://reviewer.example.com/v1",
                    "api_key": "sk-session-only-review",
                    "model": "deepseek-reasoner",
                }
            },
        },
    )
    assert sess_resp.status_code == 200
    assert sess_resp.json()["data"]["stage_configs"]["review"]["has_api_key"] is True
    assert "sk-session-only-review" not in (tmp_path / "config.json").read_text("utf-8")
    assert "api_key" not in json.loads((tmp_path / "config.json").read_text("utf-8"))["stage_configs"]["review"]
    assert config.resolve_stage_llm_config("review")["api_key"] == "sk-session-only-review"
    config._SESSION_STAGE_SECRETS.clear()


def test_cross_origin_stage_never_leaks_primary_key(tmp_path, monkeypatch):
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path))
    config._SESSION_SECRETS.clear()
    config._SESSION_STAGE_SECRETS.clear()
    storage.init_db()

    cfg = {
        "llm_base_url": "https://primary.example.com/v1",
        "llm_api_key": "sk-primary-do-not-leak",
        "llm_model": "gpt-4.1",
        "llm_api_format": "chat_completions",
        "stage_configs": {
            "plan": {
                "base_url": "https://other-vendor.example.com/v1",
                "api_key": "",
                "model": "other-model",
                "api_format": "responses",
            },
            "write": {
                "base_url": "https://primary.example.com/v1",
                "api_key": "",
                "model": "gpt-4.1-mini",
                "api_format": "",
            },
        },
    }
    plan_res = config.resolve_stage_llm_config("plan", cfg)
    assert plan_res["base_url"] == "https://other-vendor.example.com/v1"
    assert plan_res["api_key"] == ""
    assert config.llm_ready(cfg, stage="plan") is False

    # Same-origin stage inherits primary key safely
    write_res = config.resolve_stage_llm_config("write", cfg)
    assert write_res["api_key"] == "sk-primary-do-not-leak"
    assert config.llm_ready(cfg, stage="write") is True

    # API rejects cross-origin stage without explicit key
    client = TestClient(api.app)
    r = client.post(
        "/api/v1/config",
        json={
            "llm_base_url": "https://primary.example.com/v1",
            "llm_api_key": "sk-primary-do-not-leak",
            "stage_configs": {
                "plan": {
                    "base_url": "https://other-vendor.example.com/v1",
                    "api_key": "",
                    "model": "other-model",
                }
            },
        },
    )
    assert r.status_code == 400
    assert "API Key" in r.json()["detail"]


def test_async_llm_client_routes_stages_and_tests_stage_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path))
    config._SESSION_SECRETS.clear()
    config._SESSION_STAGE_SECRETS.clear()
    storage.init_db()

    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append({
            "url": str(request.url),
            "auth": request.headers.get("authorization", ""),
            "body": request.content.decode("utf-8"),
        })
        if request.url.path.endswith("/responses"):
            return httpx.Response(
                200,
                json={
                    "id": "resp_1",
                    "model": "plan-model-v1",
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": "OK"}],
                        }
                    ],
                    "usage": {"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
                },
            )
        return httpx.Response(
            200,
            json={
                "model": "write-model-v1",
                "choices": [{"message": {"content": "WRITE_OK"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 6, "completion_tokens": 3, "total_tokens": 9},
            },
        )

    mock_transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def patched_async_client(*args, **kwargs):
        kwargs["transport"] = mock_transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(llm.httpx, "AsyncClient", patched_async_client)

    cfg = {
        "llm_base_url": "https://primary.example.com/v1",
        "llm_api_key": "sk-primary",
        "llm_model": "primary-model",
        "llm_api_format": "chat_completions",
        "stage_configs": {
            "plan": {
                "base_url": "https://planner.example.com/v1",
                "api_key": "sk-plan-only",
                "model": "plan-model-v1",
                "api_format": "responses",
            },
            "write": {
                "base_url": "https://writer.example.com/v1",
                "api_key": "sk-write-only",
                "model": "write-model-v1",
                "api_format": "chat_completions",
            },
        },
    }
    client = llm.AsyncLLMClient(cfg)

    r_plan = asyncio.run(client.chat([{"role": "user", "content": "hi"}], stage="plan"))
    r_write = asyncio.run(client.chat([{"role": "user", "content": "hi"}], stage="write"))
    assert r_plan.content == "OK" and r_plan.api_format == "responses"
    assert r_write.content == "WRITE_OK" and r_write.api_format == "chat_completions"

    assert captured[0]["url"] == "https://planner.example.com/v1/responses"
    assert captured[0]["auth"] == "Bearer sk-plan-only"
    assert captured[1]["url"] == "https://writer.example.com/v1/chat/completions"
    assert captured[1]["auth"] == "Bearer sk-write-only"

    # Primary test_connection must NOT be hijacked by write stage override
    r_primary = asyncio.run(client.test_connection())
    assert r_primary["ok"] is True
    assert captured[2]["url"] == "https://primary.example.com/v1/chat/completions"
    assert captured[2]["auth"] == "Bearer sk-primary"

    # HTTP endpoint /api/v1/me/llm-test with stage reuses saved stage key
    config.save_config(cfg)
    tc = TestClient(api.app)
    tr = tc.post("/api/v1/me/llm-test", json={"stage": "plan"})
    assert tr.status_code == 200, tr.text
    assert tr.json()["data"]["stage"] == "plan"
    assert tr.json()["data"]["api_format"] == "responses"
    assert captured[3]["url"] == "https://planner.example.com/v1/responses"
    assert captured[3]["auth"] == "Bearer sk-plan-only"


def test_web_byok_stage_configs_ssrf_encryption_and_job_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'web.db').as_posix()}")
    monkeypatch.setenv("APP_SECRET_KEY", "test-app-secret-key-0123456789abcdef")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-key-enc-secret-0123456789abcdef")
    monkeypatch.delenv("REDIS_URL", raising=False)
    def _fake_validate(url, allow_private=False):
        if not url.startswith("https://") or "127.0.0.1" in url or "169.254." in url:
            raise ValueError("禁止内网或非 HTTPS 地址")
        return url.rstrip("/")

    monkeypatch.setattr(crypto, "validate_external_base_url", _fake_validate)
    monkeypatch.setattr(billing, "validate_external_base_url", _fake_validate)

    storage.reset_engine()
    storage.init_db()

    user = storage.create_user("stage@example.com", "stage_user", crypto.hash_password("Password123!"), role="user")
    headers = {"Authorization": f"Bearer {auth.create_access_token(auth._user_from_row(user))}"}
    tc = TestClient(api.app)

    # Reject private/http stage URL
    r_ssrf = tc.put(
        "/api/v1/me/llm-config",
        headers=headers,
        json={
            "use_byok": True,
            "base_url": "https://primary.example.com/v1",
            "api_key": "sk-web-primary",
            "stage_configs": {
                "plan": {
                    "base_url": "http://127.0.0.1:8080/v1",
                    "api_key": "sk-evil",
                }
            },
        },
    )
    assert r_ssrf.status_code in (400, 422)

    # Reject cross-origin stage missing key
    r_nokey = tc.put(
        "/api/v1/me/llm-config",
        headers=headers,
        json={
            "use_byok": True,
            "base_url": "https://primary.example.com/v1",
            "api_key": "sk-web-primary",
            "stage_configs": {
                "plan": {
                    "base_url": "https://planner.example.com/v1",
                    "api_key": "",
                }
            },
        },
    )
    assert r_nokey.status_code == 400

    # Save valid encrypted multi-stage BYOK config
    r_ok = tc.put(
        "/api/v1/me/llm-config",
        headers=headers,
        json={
            "use_byok": True,
            "base_url": "https://primary.example.com/v1",
            "api_key": "sk-web-primary",
            "llm_model": "gpt-4.1",
            "api_format": "chat_completions",
            "stage_configs": {
                "plan": {
                    "base_url": "https://planner.example.com/v1",
                    "api_key": "sk-web-plan",
                    "model": "o3-mini",
                    "api_format": "responses",
                }
            },
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    masked = r_ok.json()["data"]
    assert masked["effective_mode"] == "byok"
    assert masked["stage_configs"]["plan"]["has_api_key"] is True
    assert "sk-web-plan" not in json.dumps(masked)

    db_row = storage.get_user_llm_config(user["id"])
    assert db_row is not None
    assert db_row["stage_configs"]["plan"]["api_key_encrypted"] != "sk-web-plan"
    assert db_row["stage_configs"]["plan"]["api_key_encrypted"]

    eff_cfg, mode = billing.resolve_effective_llm_config(user["id"])
    assert mode == "byok"
    assert config.resolve_stage_llm_config("plan", eff_cfg) == {
        "base_url": "https://planner.example.com/v1",
        "api_key": "sk-web-plan",
        "model": "o3-mini",
        "api_format": "responses",
    }

    # Queued job snapshot rejects execution if a stage key changes while queued
    proj = storage.create_project({"title": "Web多阶段快照测试", "words": 2000}, user_id=user["id"])
    snap_src = "|".join(
        f"{s}:{r['base_url']}:{crypto.sha256_hex(r['api_key'])[:16] if r['api_key'] else ''}:{r['model']}:{r['api_format']}"
        for s in runner.STAGE_ORDER
        for r in (config.resolve_stage_llm_config(s, eff_cfg),)
    )
    job = storage.create_job_atomic(
        proj["id"],
        user["id"],
        ["plan"],
        {
            "_auth_snapshot": {
                "billing_mode": "byok",
                "base_url": "https://primary.example.com/v1",
                "llm_model": "gpt-4.1",
                "api_format": "chat_completions",
                "key_fp": crypto.sha256_hex("sk-web-primary")[:16],
                "stage_fp": crypto.sha256_hex(snap_src)[:24],
            }
        },
        billing_mode="byok",
        status="queued",
    )
    # Rotate only the plan stage key
    tc.put(
        "/api/v1/me/llm-config",
        headers=headers,
        json={
            "use_byok": True,
            "base_url": "https://primary.example.com/v1",
            "llm_model": "gpt-4.1",
            "api_format": "chat_completions",
            "stage_configs": {
                "plan": {
                    "base_url": "https://planner.example.com/v1",
                    "api_key": "sk-web-plan-rotated",
                    "model": "o3-mini",
                    "api_format": "responses",
                }
            },
        },
    )
    asyncio.run(runner.execute_job(job["id"]))
    after = storage.get_job(job["id"])
    assert after is not None and after["status"] == "error"
    assert "分阶段密钥" in after["error"]
    storage.reset_engine()
