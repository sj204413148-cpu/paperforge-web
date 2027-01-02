"""Regression tests for v2.6.6 retest fixes (SSE truncation, form-config LLM test, SEO, Nginx, A11y)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from paperforge import api, auth, billing, config, crypto, llm, orchestrator, runner, storage

ROOT = Path(__file__).resolve().parents[1]


def _run_with_mock(handler, fn):
    orig = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return orig(*args, **kwargs)

    with patch.object(httpx, "AsyncClient", side_effect=patched):
        return fn()


def test_responses_sse_truncation_returns_incomplete_and_protects_original(tmp_path: Path):
    truncated_sse = "\n".join([
        "event: response.output_text.delta",
        'data: {"type":"response.output_text.delta","delta":"半截断流内容"}',
        "",
    ])

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=truncated_sse)

    cli = llm.AsyncLLMClient({
        "llm_base_url": "https://sse-drop.example.com/v1",
        "llm_api_key": "sk-drop",
        "llm_model": "gpt-4.1",
        "llm_api_format": "responses",
    })
    res = _run_with_mock(handler, lambda: asyncio.run(cli.chat([{"role": "user", "content": "写一段"}], retries=0)))
    assert res.content == "半截断流内容"
    assert res.finish_reason == "incomplete"
    assert llm.is_abnormal_finish_reason(res.finish_reason) is True

    # test_connection must NOT report success on truncated SSE
    try:
        _run_with_mock(handler, lambda: asyncio.run(cli.test_connection()))
        raise AssertionError("Expected LLMError on truncated SSE stream")
    except llm.LLMError as exc:
        assert "异常结束" in str(exc) or "incomplete" in str(exc)

    # End-to-end runner stage_write must preserve original prose and mark quality failed
    orig_text = "这是用户已经仔细撰写的原始学术正文内容，绝对不能被断流半截输出覆盖。" * 4
    p = storage.create_project({"title": "SSE 断流保护测试", "doc_type": "本科毕业论文", "degree": "本科", "words": 1000, "school_template": "通用"})
    pid = p["id"]
    secs = storage.replace_sections(pid, [{"level": 1, "heading": "绪论", "target_words": 400, "content": orig_text}])
    sec_id = secs[0]["id"]

    job = storage.create_job(pid, "local", ["write"], {"section_ids": [sec_id]}, status="running")
    ag = runner.AgentRunner(job, {
        "llm_base_url": "https://sse-drop.example.com/v1",
        "llm_api_key": "sk-drop",
        "llm_model": "gpt-4.1",
        "llm_api_format": "responses",
        "llm_timeout": 15,
        "llm_max_concurrency": 1,
    }, "local")

    try:
        _run_with_mock(handler, lambda: asyncio.run(ag.stage_write()))
        raise AssertionError("All-failed write stage should raise RuntimeError on truncated SSE")
    except RuntimeError:
        pass

    assert storage.get_section(sec_id)["content"] == orig_text
    chk = orchestrator.quality_check(pid)
    assert chk["ok"] is False
    assert chk["can_export"] is False
    assert any(i["type"] == "生成完整性" and i["severity"] == "error" for i in chk["issues"])


def test_admin_platform_llm_test_uses_unsaved_form_config(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "web_adm"))
    monkeypatch.setenv("APP_SECRET_KEY", "v266-test-secret-key-0123456789abcdef")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "v266-test-enc-key-0123456789abcdef")
    monkeypatch.setenv("REDIS_URL", "")
    storage.reset_engine()
    storage.init_db()

    admin_row = storage.create_user(
        "admin@example.com", "Admin", crypto.hash_password("Pass123456!"), role="admin", initial_credits=1000
    )
    billing.save_admin_platform_llm_config({
        "base_url": "https://old-primary.example.com/v1",
        "api_key": "sk-old-primary",
        "llm_model": "old-primary-model",
        "api_format": "chat_completions",
        "stage_configs": {
            "write": {
                "base_url": "https://old-write.example.com/v1",
                "api_key": "sk-old-write",
                "model": "old-write-model",
                "api_format": "responses",
            }
        },
    }, updated_by="admin@example.com")

    seen: list[tuple[str, str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        seen.append((str(req.url), str(req.headers.get("authorization") or ""), str(body.get("model") or "")))
        return httpx.Response(200, json={
            "model": body.get("model"),
            "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
        })

    tok = auth.create_access_token(auth._user_from_row(admin_row))
    headers = {"Authorization": f"Bearer {tok}"}
    with TestClient(api.app) as client:
        # 1) Unsaved primary model change; test inheriting stage ("plan") -> must use new form primary model
        r1 = _run_with_mock(handler, lambda: client.post(
            "/api/v1/admin/platform-llm/test",
            headers=headers,
            json={
                "stage": "plan",
                "use_form_config": True,
                "base_url": "",
                "api_key": "",
                "llm_model": "",
                "api_format": "",
                "primary_base_url": "https://old-primary.example.com/v1",
                "primary_api_key": "",
                "primary_model": "new-unsaved-primary",
                "primary_api_format": "chat_completions",
            },
        ))
        assert r1.status_code == 200, r1.text
        assert seen[-1] == ("https://old-primary.example.com/v1/chat/completions", "Bearer sk-old-primary", "new-unsaved-primary")

        # 2) Cleared saved stage ("write") in form without saving -> must NOT fall back to old-write-model
        r2 = _run_with_mock(handler, lambda: client.post(
            "/api/v1/admin/platform-llm/test",
            headers=headers,
            json={
                "stage": "write",
                "use_form_config": True,
                "base_url": "",
                "api_key": "",
                "llm_model": "",
                "api_format": "",
                "primary_base_url": "https://old-primary.example.com/v1",
                "primary_api_key": "",
                "primary_model": "new-unsaved-primary",
                "primary_api_format": "chat_completions",
            },
        ))
        assert r2.status_code == 200, r2.text
        assert seen[-1] == ("https://old-primary.example.com/v1/chat/completions", "Bearer sk-old-primary", "new-unsaved-primary")

        # 3) Cross-origin stage URL with empty key -> must reject (400), never reuse primary key
        r3 = _run_with_mock(handler, lambda: client.post(
            "/api/v1/admin/platform-llm/test",
            headers=headers,
            json={
                "stage": "review",
                "use_form_config": True,
                "base_url": "https://third-party.example.org/v1",
                "api_key": "",
                "llm_model": "other-model",
                "api_format": "chat_completions",
                "primary_base_url": "https://old-primary.example.com/v1",
                "primary_api_key": "sk-new-primary",
                "primary_model": "new-unsaved-primary",
                "primary_api_format": "chat_completions",
            },
        ))
        assert r3.status_code == 400


def test_user_byok_and_local_llm_test_use_unsaved_form_config(monkeypatch, tmp_path: Path):
    # Local mode
    config.save_config({
        "llm_base_url": "https://local-old.example.com/v1",
        "llm_api_key": "sk-local-old",
        "llm_model": "local-old-model",
        "llm_api_format": "chat_completions",
        "stage_configs": {
            "write": {
                "base_url": "https://local-stage-old.example.com/v1",
                "api_key": "sk-local-stage-old",
                "model": "local-stage-old-model",
                "api_format": "responses",
            }
        },
    })
    seen: list[tuple[str, str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        seen.append((str(req.url), str(req.headers.get("authorization") or ""), str(body.get("model") or "")))
        return httpx.Response(200, json={
            "model": body.get("model"),
            "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
        })

    with TestClient(api.app) as client:
        rl = _run_with_mock(handler, lambda: client.post("/api/v1/me/llm-test", json={
            "stage": "write",
            "use_byok": True,
            "use_form_config": True,
            "base_url": "",
            "api_key": "",
            "llm_model": "",
            "api_format": "",
            "primary_base_url": "https://local-old.example.com/v1",
            "primary_api_key": "",
            "primary_model": "local-new-primary",
            "primary_api_format": "chat_completions",
        }))
        assert rl.status_code == 200, rl.text
        assert seen[-1] == ("https://local-old.example.com/v1/chat/completions", "Bearer sk-local-old", "local-new-primary")

    # Web BYOK mode
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "web_byok"))
    monkeypatch.setenv("APP_SECRET_KEY", "v266-byok-secret-key-0123456789abcdef")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "v266-byok-enc-key-0123456789abcdef")
    monkeypatch.setenv("REDIS_URL", "")
    storage.reset_engine()
    storage.init_db()
    u = storage.create_user("byok@example.com", "B", crypto.hash_password("Pass123456!"), initial_credits=100)
    storage.upsert_user_llm_config(
        u["id"],
        use_byok=True,
        base_url="https://user-old.example.com/v1",
        api_key_encrypted=crypto.encrypt_secret("sk-user-old"),
        llm_model="user-old-model",
        api_format="chat_completions",
        stage_models={"write": "user-old-write"},
        stage_configs={
            "write": {
                "base_url": "https://user-write-old.example.com/v1",
                "api_key_encrypted": crypto.encrypt_secret("sk-user-write-old"),
                "model": "user-old-write",
                "api_format": "responses",
            }
        },
    )
    tok = auth.create_access_token(auth._user_from_row(u))
    with patch.object(crypto, "validate_external_base_url", side_effect=lambda url, allow_private=False: url):
        with TestClient(api.app) as client:
            rw = _run_with_mock(handler, lambda: client.post(
                "/api/v1/me/llm-test",
                headers={"Authorization": f"Bearer {tok}"},
                json={
                    "stage": "write",
                    "use_byok": True,
                    "use_form_config": True,
                    "base_url": "",
                    "api_key": "",
                    "llm_model": "",
                    "api_format": "",
                    "primary_base_url": "https://user-old.example.com/v1",
                    "primary_api_key": "",
                    "primary_model": "user-new-primary",
                    "primary_api_format": "chat_completions",
                },
            ))
            assert rw.status_code == 200, rw.text
            assert seen[-1] == ("https://user-old.example.com/v1/chat/completions", "Bearer sk-user-old", "user-new-primary")


def test_nginx_soft404_seo_assets_and_ui_accessibility():
    nginx_conf = (ROOT / "deploy" / "nginx.conf").read_text("utf-8")
    assert r"location ~ /\." in nginx_conf
    assert nginx_conf.count(r"location ~ /\.") >= 2
    assert "location = / {" in nginx_conf
    assert "try_files $uri $uri/ =404;" in nginx_conf
    assert "try_files $uri $uri/ /index.html;" not in nginx_conf

    assert (ROOT / "web" / "robots.txt").exists()
    fav = ROOT / "web" / "favicon.ico"
    og = ROOT / "web" / "og-cover.png"
    assert fav.exists() and fav.stat().st_size > 200
    assert og.exists() and og.stat().st_size > 5000
    with Image.open(og) as im:
        assert im.size == (1200, 630)

    html = (ROOT / "web" / "index.html").read_text("utf-8")
    for token in (
        'name="description"',
        'property="og:title"',
        'property="og:description"',
        'property="og:image"',
        'name="twitter:card"',
        'href="/favicon.ico"',
        'id="bootErrorView"',
        'id="btnBootRetry"',
        'id="btnOpenArchModal"',
        'id="modalArchInfo"',
    ):
        assert token in html, f"missing {token} in index.html"
    assert 'data-focus-auth="1">了解双模式架构' not in html

    css = "\n".join(p.read_text("utf-8") for p in sorted((ROOT / "web" / "css").glob("*.css")))
    assert ".boot-error-view" in css
    assert "min-height: 36px;" in css
    assert "min-height: 40px;" in css
