"""Regression tests for v2.6.4: abnormal finish protection, continuation routing, partial job state, and llm-test."""
from __future__ import annotations

import asyncio
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from paperforge import api, billing, config, consistency, llm, orchestrator, runner, storage


def _run_with_mock_http(handler, fn):
    orig = httpx.AsyncClient

    def patched(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return orig(*args, **kwargs)

    with patch.object(httpx, "AsyncClient", side_effect=patched):
        return fn()


# ------------------------------------------------------------------ P1-1: Abnormal finish protects manuscript & blocks quality pass
def test_p1_1_abnormal_finish_in_write_and_edit_never_overwrites_and_blocks_quality(monkeypatch):
    proj = storage.create_project({"title": "异常结束防覆盖测试", "words": 1000})
    pid = proj["id"]
    orig_body = "这是人工已经定稿保存的原始章节正文内容，字数充足且包含完整论证逻辑与实验说明。" * 3
    secs = storage.replace_sections(pid, [
        {"level": 1, "heading": "一、绪论", "target_words": 200, "content": orig_body},
    ])
    sid = secs[0]["id"]

    # 1. Abnormal finish_reason='content_filter' in stage_write must NOT overwrite original prose
    async def fake_filter(self, messages, **kwargs):
        return llm.LLMResult(
            content="### 一、绪论\n" + "被内容安全过滤截断的半成品内容。" * 5,
            model="mock",
            finish_reason="content_filter",
        )

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_filter)
    job = storage.create_job(pid, "local", ["write"], {"section_ids": [sid]}, status="running")
    ag = runner.AgentRunner(job, {"llm_base_url": "https://example.com/v1", "llm_api_key": "k", "llm_model": "m"}, "local")
    try:
        asyncio.run(ag.stage_write())
        raise AssertionError("All-failed write stage should raise RuntimeError")
    except RuntimeError:
        pass

    assert storage.get_section(sid)["content"] == orig_body
    # Quality check MUST block pass / final export while unresolved truncated drafts exist
    chk = orchestrator.quality_check(pid)
    assert chk["ok"] is False
    assert chk["can_export"] is False
    assert any(i["type"] == "生成完整性" and i["severity"] == "error" for i in chk["issues"])

    # 2. Abnormal finish_reason='incomplete' in stage_edit must NOT overwrite original prose
    async def fake_incomplete(self, messages, **kwargs):
        return llm.LLMResult(
            content="返修中途异常中断的内容片段。" * 6,
            model="mock",
            finish_reason="incomplete",
        )

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_incomplete)
    job2 = storage.create_job(pid, "local", ["edit"], {"section_ids": [sid]}, status="running")
    ag2 = runner.AgentRunner(job2, {"llm_base_url": "https://example.com/v1", "llm_api_key": "k", "llm_model": "m"}, "local")
    res_edit = asyncio.run(ag2.stage_edit())
    assert storage.get_section(sid)["content"] == orig_body
    assert sid in res_edit["pending_revisions"]
    assert ag2._has_partial_issue is True


# ------------------------------------------------------------------ P1-2: Continuation truncated again keeps original & draft
def test_p1_2_continue_truncated_again_preserves_original_and_keeps_draft(monkeypatch):
    proj = storage.create_project({"title": "续写再次截断保护", "words": 800})
    pid = proj["id"]
    orig = "原始完整章节内容，绝不能被再次截断的续写残稿覆盖掉。" * 4
    secs = storage.replace_sections(pid, [
        {"level": 1, "heading": "一、背景", "target_words": 400, "content": orig},
    ])
    sid = secs[0]["id"]
    draft = orchestrator.append_truncated_draft(
        pid, job_id="j1", task_id="T1", sections=secs, content="### 一、背景\n前半截残稿。", stage="write"
    )
    config.save_config({"llm_base_url": "https://example.com/v1", "llm_api_key": "k", "llm_model": "m"})

    async def fake_len(self, messages, **kwargs):
        return llm.LLMResult(content="第二截仍然被截断的文字。" * 4, model="m", finish_reason="length")

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_len)
    with TestClient(api.app) as client:
        res = client.post(f"/api/v1/sections/{sid}/continue", json={
            "draft_text": draft["content"],
            "draft_id": draft["id"],
            "section_ids": [sid],
            "apply": True,
        })
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["truncated"] is True
        assert data["applied"] is False
        assert data["draft_kept"] is True

    assert storage.get_section(sid)["content"] == orig
    kept = (storage.get_project(pid)["meta"] or {}).get("truncated_drafts") or []
    assert len(kept) == 1
    assert kept[0]["id"] == draft["id"]
    assert "第二截仍然被截断" in kept[0]["content"]


# ------------------------------------------------------------------ P1-3: Multi-section continuation routes each section cleanly
def test_p1_3_multi_section_continuation_splits_into_correct_sections(monkeypatch):
    proj = storage.create_project({"title": "多章节续写分流测试", "words": 1600})
    pid = proj["id"]
    secs = storage.replace_sections(pid, [
        {"level": 1, "heading": "一、绪论", "target_words": 400, "content": ""},
        {"level": 1, "heading": "二、方法", "target_words": 400, "content": ""},
    ])
    s1, s2 = secs[0]["id"], secs[1]["id"]
    init_draft = "### 一、绪论\n" + "这是第一节已经写好的前半部分内容描述。" * 3
    draft = orchestrator.append_truncated_draft(
        pid, job_id="j2", task_id="T1", sections=secs, content=init_draft, stage="write"
    )
    config.save_config({"llm_base_url": "https://example.com/v1", "llm_api_key": "k", "llm_model": "m"})

    async def fake_multi_finish(self, messages, **kwargs):
        return llm.LLMResult(
            content=(
                "这是第一节补全后的收尾句。" * 3
                + "\n\n### 二、方法\n"
                + "这是第二节独立完整的研究方法设计内容。" * 4
            ),
            model="m",
            finish_reason="stop",
        )

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_multi_finish)
    with TestClient(api.app) as client:
        res = client.post(f"/api/v1/sections/{s1}/continue", json={
            "draft_text": draft["content"],
            "draft_id": draft["id"],
            "section_ids": [s1, s2],
            "apply": True,
        })
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["applied"] is True
        assert data["partial"] is False
        assert data["draft_kept"] is False

    c1 = storage.get_section(s1)["content"]
    c2 = storage.get_section(s2)["content"]
    assert "第一节补全后的收尾句" in c1
    assert "第二节独立完整的研究方法" not in c1
    assert "第二节独立完整的研究方法" in c2
    assert (storage.get_project(pid)["meta"] or {}).get("truncated_drafts") == []


# ------------------------------------------------------------------ P1-4: Partial completion persisted on job for reconnect
def test_p1_4_partial_completion_persisted_in_job_record(monkeypatch):
    proj = storage.create_project({"title": "断线部分完成状态持久化", "words": 1600})
    pid = proj["id"]
    secs = storage.replace_sections(pid, [
        {"level": 1, "heading": "一、绪论", "target_words": 400, "content": ""},
        {"level": 1, "heading": "二、实验", "target_words": 400, "content": ""},
    ])
    calls = {"n": 0}

    async def fake_partial(self, messages, **kwargs):
        calls["n"] += 1
        prompt_text = messages[-1]["content"]
        if "一、绪论" in prompt_text:
            return llm.LLMResult(content="### 一、绪论\n" + "第一节正常生成的完整论证段落内容。" * 6, model="m", finish_reason="stop")
        return llm.LLMResult(content="### 二、实验\n" + "第二节被截断的实验残稿。" * 4, model="m", finish_reason="length")

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_partial)
    job = storage.create_job(pid, "local", ["write"], {"group_size": 1, "section_ids": [secs[0]["id"], secs[1]["id"]]}, status="queued")
    ag = runner.AgentRunner(job, {"llm_base_url": "https://example.com/v1", "llm_api_key": "k", "llm_model": "m"}, "local")
    asyncio.run(ag.run())

    latest = storage.get_job(job["id"])
    assert latest["status"] == "done"
    assert latest["partial"] is True
    assert "部分完成" in latest["summary_message"]


# ------------------------------------------------------------------ P1-5: Empty reply or error payload fails test_connection
def test_p1_5_empty_or_failed_model_response_fails_llm_test():
    # 1. Empty text reply
    def empty_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "status": "completed",
            "model": "gpt-4.1",
            "output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "   "}]}],
            "usage": {"input_tokens": 5, "output_tokens": 0, "total_tokens": 5},
        })

    # 2. HTTP 200 with Responses status='failed'
    def failed_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "status": "failed",
            "model": "gpt-4.1",
            "error": {"message": "upstream internal error"},
        })

    # 3. Chat Completions abnormal finish_reason='content_filter'
    def filter_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "model": "legacy-chat",
            "choices": [{"message": {"content": "partial"}, "finish_reason": "content_filter"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
        })

    # 4. HTTP 200 with JSON error body
    def err_body_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {"message": "model quota exhausted"}})

    with TestClient(api.app) as client:
        for idx, h in enumerate((empty_handler, failed_handler, filter_handler, err_body_handler)):
            fmt = "chat_completions" if idx == 2 else "responses"
            resp = _run_with_mock_http(
                h,
                lambda f=fmt: client.post("/api/v1/me/llm-test", json={
                    "use_byok": True,
                    "base_url": "https://api.example.com/v1",
                    "api_key": "sk-test",
                    "llm_model": "mock-model",
                    "api_format": f,
                }),
            )
            assert resp.status_code == 502, f"Case {idx} must fail with 502, got {resp.status_code}: {resp.text}"


# ------------------------------------------------------------------ P2-7: Config payloads include fields for consistent topbar signature
def test_p2_7_config_payloads_expose_signature_fields(monkeypatch, tmp_path):
    assert config.masked_config()["effective_mode"] == "local"

    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "web"))
    monkeypatch.setenv("APP_SECRET_KEY", "sig-test-secret-key-0123456789abcdef")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "sig-test-enc-key-0123456789abcdef")
    monkeypatch.setenv("LLM_BASE_URL", "https://platform.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-plat")
    monkeypatch.setenv("LLM_MODEL", "gpt-4.1")
    storage.reset_engine()
    storage.init_db()
    u = storage.create_user("sig@example.com", "S", "hash", initial_credits=1000)
    masked = billing.masked_user_llm_config(u["id"])
    assert "llm_base_url" in masked
    assert masked["effective_mode"] == "platform"
    assert consistency.count_chars("测试") == 2
