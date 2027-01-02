"""Regression tests for P0 data reliability fixes & P1 quick wins (v2.7.0)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from paperforge import api, consistency, crypto, llm, orchestrator, runner, storage

ROOT = Path(__file__).resolve().parents[1]


def test_p0_1_outline_restore_remaps_citations_and_flags_legacy_snapshot():
    proj = storage.create_project({"title": "大纲恢复引用映射测试", "words": 1000})
    pid = proj["id"]
    refs = [
        storage.add_reference(pid, {"title": "文献甲", "authors": "A", "year": "2022", "selected": True}),
        storage.add_reference(pid, {"title": "文献乙", "authors": "B", "year": "2023", "selected": True}),
        storage.add_reference(pid, {"title": "文献丙", "authors": "C", "year": "2024", "selected": True}),
    ]
    ref_a, ref_b = refs[0]["id"], refs[1]["id"]
    body = "已有实验表明该算法在大规模数据集上具有显著优势[2]，且优于传统方法。" * 4
    storage.replace_sections(pid, [{"level": 1, "heading": "绪论", "target_words": 200, "content": body}])

    # Trigger outline backup while all 3 refs (A, B, C) are selected
    orchestrator._backup_outline(pid, storage.list_sections(pid), "before_change")
    # Uncheck A so B shifts from [2] to [1]
    storage.update_reference(ref_a, {"selected": False})
    restored = orchestrator.restore_outline_backup(pid)
    assert "[1]" in restored[0]["content"], restored[0]["content"]
    assert "[2]" not in restored[0]["content"], restored[0]["content"]

    # Now backup again with [1] pointing to B, then uncheck B -> must become [失效引用#<id8>] and block export
    orchestrator._backup_outline(pid, storage.list_sections(pid), "before_drop_b")
    storage.update_reference(ref_b, {"selected": False})
    restored2 = orchestrator.restore_outline_backup(pid)
    assert f"[失效引用#{ref_b[:8]}]" in restored2[0]["content"]
    chk_dead = orchestrator.quality_check(pid)
    assert chk_dead["can_export"] is False
    assert any(i["type"] == "引用" and i["severity"] == "error" for i in chk_dead["issues"])

    # Legacy backup missing ref_ids must set outline_restore_ref_unverified and block export until renumber
    legacy_snap = {
        "id": storage.new_id(),
        "reason": "legacy",
        "saved_at": 1.0,
        "sections": [{"id": restored2[0]["id"], "level": 1, "heading": "绪论", "target_words": 200, "intent": "", "content": body, "status": "done"}],
    }
    storage.update_project_meta(pid, {"outline_backups": [legacy_snap], "outline_backup": legacy_snap})
    orchestrator.restore_outline_backup(pid)
    assert storage.get_project(pid)["meta"].get("outline_restore_ref_unverified") is True
    chk_leg = orchestrator.quality_check(pid)
    assert chk_leg["can_export"] is False
    orchestrator.renumber_citations(pid)
    assert storage.get_project(pid)["meta"].get("outline_restore_ref_unverified") is False


def test_p0_2_exact_zero_credits_preserves_generated_prose_and_stops_next_stage(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "web_zero"))
    monkeypatch.setenv("APP_SECRET_KEY", "zero-credit-secret-0123456789abcdef")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "zero-credit-enc-key-0123456789abcdef")
    monkeypatch.setenv("REDIS_URL", "")
    storage.reset_engine()
    storage.init_db()

    # Exact reproduction: initial_credits=3, single write consumes exactly 3 -> balance=0, prose MUST be saved!
    u = storage.create_user("zero@example.com", "Z", crypto.hash_password("Pass123456!"), initial_credits=3)
    uid = u["id"]
    proj = storage.create_project({"title": "积分归零保稿测试", "words": 500}, user_id=uid)
    pid = proj["id"]
    secs = storage.replace_sections(pid, [{"level": 1, "heading": "一、绪论", "target_words": 200, "content": ""}])
    sid = secs[0]["id"]

    generated_prose = "这是一段恰好耗尽最后一点平台积分后由大模型正常返回的完整中文学术正文内容，绝对不能因为余额归零而被丢弃。" * 3
    calls = {"count": 0}

    async def fake_chat(self, messages, **kwargs):
        calls["count"] += 1
        return llm.LLMResult(
            content=f"### 一、绪论\n{generated_prose}",
            model="deepseek-chat",
            prompt_tokens=1000,
            completion_tokens=1000,
            total_tokens=2000,
            finish_reason="stop",
        )

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_chat)
    job = storage.create_job(pid, uid, ["write", "review"], {"section_ids": [sid], "group_size": 1}, status="running")
    ag = runner.AgentRunner(job, {"llm_base_url": "https://example.com/v1", "llm_api_key": "sk-test", "llm_model": "deepseek-chat"}, "platform")
    asyncio.run(ag.run())

    # Balance hit 0, write stage prose MUST be saved completely, review stage MUST NOT run
    assert int(storage.get_user_by_id(uid)["credit_balance"]) == 0
    saved_content = storage.get_section(sid)["content"]
    assert len(saved_content) >= 120
    assert "绝对不能因为余额归零而被丢弃" in saved_content
    assert calls["count"] == 1
    assert storage.get_job(job["id"])["status"] == "error"  # subsequent review stage stopped cleanly due to quota


def test_p0_3_stage_edit_preserves_human_edit_conflict_as_pending_draft(monkeypatch):
    proj = storage.create_project({"title": "返修并发冲突测试", "words": 1000})
    pid = proj["id"]
    orig = "这是初始草稿正文内容，篇幅足够触发审稿返修流程并用于测试并发人工编辑冲突保护机制。" * 3
    secs = storage.replace_sections(pid, [{"level": 1, "heading": "一、绪论", "target_words": 200, "content": orig}])
    sid = secs[0]["id"]
    human_latest = "这是用户在 AI 返修期间刚刚手动修改并保存的最新定稿文字，绝对不允许被覆盖！" * 3

    async def fake_revise_with_concurrent_edit(self, messages, **kwargs):
        # Simulate user manually saving right before AI response arrives
        storage.update_section(sid, {"content": human_latest}, snapshot_reason="manual")
        return llm.LLMResult(
            content="这是 AI 根据旧基线生成的返修版本内容，理应进入待确认候选稿而不能直接覆写最新手稿。" * 3,
            model="mock",
            finish_reason="stop",
        )

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_revise_with_concurrent_edit)
    job = storage.create_job(pid, "local", ["edit"], {"section_ids": [sid]}, status="running")
    ag = runner.AgentRunner(job, {"llm_base_url": "https://example.com/v1", "llm_api_key": "k", "llm_model": "m"}, "local")
    asyncio.run(ag.stage_edit())

    # Human edit MUST survive intact
    assert storage.get_section(sid)["content"] == human_latest
    pending = storage.get_project(pid)["meta"].get("pending_drafts") or []
    assert any(it.get("reason") == "edit_conflict" and it.get("target_id") == sid for it in pending)
    chk = orchestrator.quality_check(pid)
    assert chk["can_export"] is False
    assert any(i["type"] == "修改冲突" and i["severity"] == "error" for i in chk["issues"])


def test_p0_4_delivery_checks_placeholders_missing_figures_and_numbering():
    proj = {
        "id": "chk_proj_01",
        "user_id": "local",
        "title": "交付检查测试",
        "doc_type": "本科毕业论文",
        "degree": "本科",
        "words": 1000,
        "school_template": "通用",
        "meta": {"pending_drafts": [{"id": "pd1", "heading": "绪论", "reason": "edit_conflict", "content": "候选"}]},
    }
    secs = [{
        "id": "s1",
        "level": 1,
        "heading": "实验分析",
        "target_words": 200,
        "content": (
            "本节展示核心实验结果，准确率提升约 [待补充实验数据]，如下：\n\n"
            "![不存在的实验图](figure://missing_plot.png)\n\n"
            "图 1 架构图\n\n"
            "图 3 性能对比图\n\n"
            "补充文字以满足最小章节长度要求。" * 6
        ),
    }]
    res = consistency.check_consistency(proj, secs, [])
    issue_types = {i["type"] for i in res["issues"]}
    assert "修改冲突" in issue_types
    assert "插图" in issue_types
    assert "实测数据" in issue_types
    assert "图表编号" in issue_types
    assert res["can_export"] is False


def test_p1_sample_md_changelog_faq_and_github_link():
    with TestClient(api.app) as client:
        r_prev = client.get("/api/v1/sample/preview")
        assert r_prev.status_code == 200
        assert r_prev.json()["data"]["md_url"] == "/api/v1/sample/md"

        r_md = client.get("/api/v1/sample/md")
        assert r_md.status_code == 200
        assert "markdown" in r_md.headers.get("content-type", "")
        text = r_md.content.decode("utf-8")
        assert "面向多智能体协同" in text and "参考文献" in text

    changelog = (ROOT / "CHANGELOG.md").read_text("utf-8")
    assert "## [2.7.0]" in changelog

    html = (ROOT / "web" / "index.html").read_text("utf-8")
    assert "https://github.com/sj204413148-cpu/paperforge-web" in html
    assert 'id="sec-faq"' in html
    assert 'href="/api/v1/sample/md"' in html
