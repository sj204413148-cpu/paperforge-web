"""Tests for OpenAI Responses API (/v1/responses) adaptation and Chat Completions fallback."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from paperforge import api, billing, config, crypto, llm, storage


def _run_with_mock(handler, fn):
    orig = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return orig(*args, **kwargs)

    with patch.object(httpx, "AsyncClient", side_effect=patched):
        return fn()


def test_responses_payload_json_mode_usage_and_reasoning_filter():
    captured: list[tuple[str, dict]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        captured.append((str(req.url), json.loads(req.content.decode("utf-8"))))
        return httpx.Response(
            200,
            json={
                "id": "resp_test_01",
                "object": "response",
                "status": "completed",
                "model": "gpt-4.1",
                "output": [
                    {"type": "reasoning", "id": "rs_1", "summary": [{"type": "summary_text", "text": "内部思考"}]},
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": '{"ok": true, "score": 95}'}],
                    },
                ],
                "usage": {"input_tokens": 120, "output_tokens": 45, "total_tokens": 165},
            },
        )

    cli = llm.AsyncLLMClient({
        "llm_base_url": "https://api.openai.com/v1",
        "llm_api_key": "sk-resp-test",
        "llm_model": "gpt-4.1",
        "llm_api_format": "responses",
    })
    parsed, res = _run_with_mock(
        handler,
        lambda: asyncio.run(cli.chat_json([
            {"role": "system", "content": "你是学术助手"},
            {"role": "user", "content": "评估摘要质量"},
        ], max_tokens=500)),
    )
    assert len(captured) == 1
    url, body = captured[0]
    assert url == "https://api.openai.com/v1/responses"
    assert "你是学术助手" in body["instructions"]
    assert "json" in body["instructions"].lower()
    assert body["input"][0]["content"][0]["type"] == "input_text"
    assert body["max_output_tokens"] == 500
    assert body["store"] is False
    assert body["text"] == {"format": {"type": "json_object"}}
    assert body["temperature"] == 0.3

    assert parsed == {"ok": True, "score": 95}
    assert res.api_format == "responses"
    assert res.finish_reason == "stop"
    assert res.prompt_tokens == 120
    assert res.completion_tokens == 45
    assert res.total_tokens == 165
    assert res.usage_missing is False
    assert billing.calculate_credits(res.model, res.prompt_tokens, res.completion_tokens) >= 1


def test_responses_reasoning_model_omits_temperature_and_maps_incomplete():
    captured_body: dict = {}

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal captured_body
        captured_body = json.loads(req.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "resp_reason_01",
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "model": "gpt-5",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "部分正文被截断"}],
                    }
                ],
                "usage": {"input_tokens": 50, "output_tokens": 200, "total_tokens": 250},
            },
        )

    cli = llm.AsyncLLMClient({
        "llm_base_url": "https://relay.example.com/v1/responses",
        "llm_api_key": "sk-test",
        "llm_model": "gpt-5",
        "llm_api_format": "auto",
    })
    res = _run_with_mock(
        handler,
        lambda: asyncio.run(cli.chat([{"role": "user", "content": "写长段落"}], temperature=0.7, max_tokens=400)),
    )
    assert "temperature" not in captured_body
    assert captured_body["max_output_tokens"] == 800
    assert res.content == "部分正文被截断"
    assert res.finish_reason == "length"
    assert res.api_format == "responses"


def test_responses_sse_stream_fallback_parsing():
    sse_payload = "\n".join([
        'event: response.output_text.delta',
        'data: {"type":"response.output_text.delta","delta":"你好"}',
        '',
        'event: response.output_text.delta',
        'data: {"type":"response.output_text.delta","delta":"，文枢！"}',
        '',
        'event: response.completed',
        'data: {"type":"response.completed","response":{"id":"r1","status":"completed","model":"gpt-4.1","output":[{"type":"message","role":"assistant","content":[{"type":"output_text","text":"你好，文枢！"}]}],"usage":{"input_tokens":10,"output_tokens":6,"total_tokens":16}}}',
        '',
    ])

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=sse_payload)

    cli = llm.AsyncLLMClient({
        "llm_base_url": "https://sse-relay.example.com/v1",
        "llm_api_key": "sk-sse",
        "llm_model": "gpt-4.1",
        "llm_api_format": "responses",
    })
    res = _run_with_mock(handler, lambda: asyncio.run(cli.chat([{"role": "user", "content": "hi"}])))
    assert res.content == "你好，文枢！"
    assert res.total_tokens == 16
    assert res.finish_reason == "stop"
    assert res.api_format == "responses"


def test_auto_mode_fallback_to_chat_completions_and_no_fallback_on_401():
    llm._AUTO_FORMAT_CACHE.clear()
    called_urls: list[str] = []

    def handler_404_then_chat(req: httpx.Request) -> httpx.Response:
        called_urls.append(str(req.url))
        if str(req.url).endswith("/responses"):
            return httpx.Response(404, json={"error": "Not found"})
        return httpx.Response(
            200,
            json={
                "model": "legacy-model",
                "choices": [{"message": {"content": "CHAT_OK"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
            },
        )

    cli = llm.AsyncLLMClient({
        "llm_base_url": "https://legacy-gw.example.com/v1",
        "llm_api_key": "sk-legacy",
        "llm_model": "legacy-model",
        "llm_api_format": "auto",
    })
    res1 = _run_with_mock(handler_404_then_chat, lambda: asyncio.run(cli.chat([{"role": "user", "content": "hi"}])))
    assert called_urls == [
        "https://legacy-gw.example.com/v1/responses",
        "https://legacy-gw.example.com/v1/chat/completions",
    ]
    assert res1.content == "CHAT_OK"
    assert res1.api_format == "chat_completions"

    # Second call should hit cached chat_completions first without probing /responses again
    called_urls.clear()
    res2 = _run_with_mock(handler_404_then_chat, lambda: asyncio.run(cli.chat([{"role": "user", "content": "hi2"}])))
    assert called_urls == ["https://legacy-gw.example.com/v1/chat/completions"]
    assert res2.content == "CHAT_OK"

    # 401 auth failure must NOT trigger cross-protocol fallback
    auth_urls: list[str] = []

    def handler_401(req: httpx.Request) -> httpx.Response:
        auth_urls.append(str(req.url))
        return httpx.Response(401, json={"error": "invalid key"})

    cli2 = llm.AsyncLLMClient({
        "llm_base_url": "https://auth-check.example.com/v1",
        "llm_api_key": "sk-bad",
        "llm_model": "gpt-4.1",
        "llm_api_format": "auto",
    })
    try:
        _run_with_mock(handler_401, lambda: asyncio.run(cli2.chat([{"role": "user", "content": "hi"}], retries=0)))
        raise AssertionError("Expected LLMError on 401")
    except llm.LLMError as exc:
        assert "HTTP 401" in str(exc)
    assert auth_urls == ["https://auth-check.example.com/v1/responses"]


def test_local_and_web_config_persist_api_format(monkeypatch, tmp_path: Path):
    # Local persistence + test_connection returns api_format & uses max_output_tokens >= 16
    config.save_config({
        "llm_base_url": "https://api.openai.com/v1",
        "llm_api_key": "sk-local-resp-key",
        "llm_model": "gpt-4.1",
        "llm_api_format": "responses",
    })
    assert config.masked_config()["llm_api_format"] == "responses"

    def ok_resp(req: httpx.Request) -> httpx.Response:
        assert str(req.url) == "https://api.openai.com/v1/responses"
        body = json.loads(req.content.decode("utf-8"))
        assert body["max_output_tokens"] >= 16
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": "gpt-4.1",
                "output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "OK"}]}],
                "usage": {"input_tokens": 8, "output_tokens": 2, "total_tokens": 10},
            },
        )

    with TestClient(api.app) as client:
        test_res = _run_with_mock(
            ok_resp,
            lambda: client.post("/api/v1/me/llm-test", json={
                "use_byok": True,
                "base_url": "https://api.openai.com/v1",
                "api_key": "sk-local-resp-key",
                "llm_model": "gpt-4.1",
                "api_format": "responses",
            }),
        )
        assert test_res.status_code == 200
        assert test_res.json()["data"]["api_format"] == "responses"

    # Web BYOK persistence
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "web"))
    monkeypatch.setenv("APP_SECRET_KEY", "resp-test-secret-key-0123456789abcdef")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "resp-test-enc-key-0123456789abcdef")
    monkeypatch.setenv("REDIS_URL", "")
    storage.reset_engine()
    storage.init_db()

    u = storage.create_user("resp@example.com", "R", crypto.hash_password("Pass123456!"), initial_credits=100)
    storage.upsert_user_llm_config(
        u["id"],
        use_byok=True,
        base_url="https://api.openai.com/v1",
        api_key_encrypted=crypto.encrypt_secret("sk-byok-resp"),
        llm_model="gpt-4.1",
        api_format="responses",
        stage_models={},
    )
    with patch.object(crypto, "resolve_host_ips", return_value=["93.184.216.34"]):
        eff_cfg, mode = billing.resolve_effective_llm_config(u["id"])
    assert mode == "byok"
    assert eff_cfg["llm_api_format"] == "responses"
    masked = billing.masked_user_llm_config(u["id"])
    assert masked["api_format"] == "responses"
    assert masked["llm_api_format"] == "responses"
