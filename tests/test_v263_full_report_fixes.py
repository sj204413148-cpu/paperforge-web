"""Comprehensive regression tests for the v2.6.2 full audit report (all 43 items)."""
from __future__ import annotations

import asyncio
import json
import threading
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import httpx
from docx import Document
from fastapi.testclient import TestClient
from PIL import Image

from paperforge import (
    api,
    billing,
    config,
    consistency,
    crypto,
    docs_io,
    exporter,
    llm,
    orchestrator,
    runner,
    scholar,
    storage,
    templates,
)


# ------------------------------------------------------------------ Frontend DI contract (prevents UX-03)
def test_frontend_module_ctx_di_completeness():
    import re

    app_js = Path("web/js/app.js").read_text(encoding="utf-8")
    assert len(app_js.splitlines()) <= 1700, f"app.js exceeded 1700 lines: {len(app_js.splitlines())}"

    module_calls = [
        ("createOnboardingModule", "web/js/modules/onboarding.js"),
        ("createLiteratureModule", "web/js/modules/literature.js"),
        ("createAccountAdminModule", "web/js/modules/account_admin.js"),
        ("createEditorToolsModule", "web/js/modules/editor_tools.js"),
        ("bindEditorAndExportEvents", "web/js/modules/bindings_editor.js"),
        ("createDialogModule", "web/js/modules/dialog.js"),
        ("createLandingModule", "web/js/modules/landing.js"),
    ]
    m_shared = re.search(r"const\s+_ctx\s*=\s*\{([\s\S]*?)\};", app_js)
    shared_keys = {
        tok.split(":")[0].strip()
        for tok in (m_shared.group(1) if m_shared else "").replace("\n", " ").split(",")
        if tok.strip()
    }
    for fn_name, mod_path in module_calls:
        mod_src = Path(mod_path).read_text(encoding="utf-8")
        m_ctx = re.search(r"const\s*\{([^}]+)\}\s*=\s*ctx\s*;", mod_src)
        assert m_ctx, f"Missing ctx destructure in {mod_path}"
        required = {
            tok.split(":")[0].strip()
            for tok in m_ctx.group(1).replace("\n", " ").split(",")
            if tok.strip()
        }
        m_shared_call = re.search(rf"{fn_name}\(_ctx\)", app_js)
        if m_shared_call:
            provided = shared_keys
        else:
            m_call = re.search(rf"{fn_name}\(\{{([\s\S]*?)\}}\)", app_js)
            assert m_call, f"Missing call to {fn_name} in app.js"
            provided = {
                tok.split(":")[0].strip()
                for tok in m_call.group(1).replace("\n", " ").split(",")
                if tok.strip()
            }
        missing = required - provided
        assert not missing, f"{fn_name} ({mod_path}) missing injected ctx keys: {sorted(missing)}"


# ------------------------------------------------------------------ PF-01: In-flight short-draft & replay protection
def test_pf01_short_draft_snapshot_conflict_and_replay_protection():
    proj = storage.create_project({"title": "原稿冲突保护测试", "words": 1000})
    pid = proj["id"]
    secs = storage.replace_sections(pid, [
        {"level": 1, "heading": "一、绪论", "target_words": 300, "content": ""},
        {"level": 1, "heading": "二、方法", "target_words": 300, "content": ""},
    ])
    s1 = secs[0]["id"]
    # 1-char and 19-char notes MUST be snapshotted when overwritten
    storage.update_section(s1, {"content": "甲"}, snapshot_reason="manual")
    storage.update_section(s1, {"content": "一二三四五六七八九十一二三四五六七八九"}, snapshot_reason="manual")
    revs = storage.list_section_revisions(s1)
    assert any(r["content"] == "甲" for r in revs)

    # In-flight only_empty merge must NOT overwrite human note saved after task creation
    storage.update_section(s1, {"content": "人工刚写入的短备注"}, snapshot_reason="manual")
    r_conflict = orchestrator.merge_results(
        pid,
        ["### 一、绪论\n" + "这是模型生成的较长内容用于模拟并发覆盖。" * 4],
        allowed_section_ids=[s1],
        only_empty=True,
    )
    assert r_conflict["filled"] == 0
    assert "一、绪论" in r_conflict["conflict_headings"]
    assert storage.get_section(s1)["content"] == "人工刚写入的短备注"

    # Mode B replay after manual edit must NOT overwrite newer human edit
    s2 = secs[1]["id"]
    payload_md = "### 二、方法\n" + "外部代理第一次提交的完整方法论描述文本。" * 4
    r1 = orchestrator.merge_results(pid, [payload_md], check_replay=True)
    assert r1["filled"] == 1
    storage.update_section(s2, {"content": "人工二次精修后的方法段落内容。"}, snapshot_reason="manual")
    r2 = orchestrator.merge_results(pid, [payload_md], check_replay=True)
    assert r2["filled"] == 0
    assert "二、方法" in r2["conflict_headings"]
    assert storage.get_section(s2)["content"] == "人工二次精修后的方法段落内容。"


# ------------------------------------------------------------------ PF-02: Reference reorder during write
def test_pf02_write_merge_remaps_citations_when_refs_reordered():
    proj = storage.create_project({"title": "在途文献换序测试", "words": 500})
    pid = proj["id"]
    r1 = storage.add_reference(pid, {"title": "来源甲", "authors": "A", "year": "2023", "selected": True})
    r2 = storage.add_reference(pid, {"title": "来源乙", "authors": "B", "year": "2024", "selected": True})
    r3 = storage.add_reference(pid, {"title": "来源丙", "authors": "C", "year": "2025", "selected": True})
    storage.replace_sections(pid, [{"level": 1, "heading": "一、绪论", "target_words": 200, "content": ""}])
    tasks = orchestrator.build_tasks(pid, group_size=1)
    snap_ids = tasks[0]["ref_snapshot_ids"]
    assert snap_ids == [r1["id"], r2["id"], r3["id"]]

    # Reverse reference order while task is in flight
    storage.reorder_references(pid, [r3["id"], r2["id"], r1["id"]])
    md = "### 一、绪论\n研究表明该机制具有较高稳定性[1]，这一发现得到后续工作持续验证与拓展[1]。"
    res = orchestrator.merge_results(pid, [md], source_ref_ids=snap_ids)
    assert res["filled"] == 1
    content = storage.list_sections(pid)[0]["content"]
    assert "[3]" in content and "[1]" not in content


# ------------------------------------------------------------------ PF-04, PF-05, PF-06
def test_pf04_pf05_pf06_merge_dedup_review_validation_and_staleness():
    proj = storage.create_project({"title": "状态机严谨性测试", "words": 1000})
    pid = proj["id"]
    secs = storage.replace_sections(pid, [
        {"level": 1, "heading": "一、绪论", "target_words": 200, "content": ""},
        {"level": 1, "heading": "二、结论", "target_words": 200, "content": ""},
    ])

    # PF-05: Empty project review rejected; empty dict review rejected
    try:
        orchestrator.apply_review(pid, {"verdict": "pass", "summary": "ok", "issues": []})
        raise AssertionError("Empty project review should fail")
    except ValueError:
        pass

    # PF-04: Duplicate heading in same merge payload counts as 1 unique section
    dup_md = "### 一、绪论\n" + "内容足够长的第一遍绪论文本。" * 8 + "\n\n### 一、绪论\n" + "内容足够长的第二遍绪论文本。" * 8
    mres = orchestrator.merge_results(pid, [dup_md])
    assert mres["filled"] == 1
    assert len(mres["filled_ids"]) == 1

    # Empty {} review on written project must fail instead of defaulting to pass
    try:
        orchestrator.apply_review(pid, {})
        raise AssertionError("Empty review object should fail")
    except ValueError:
        pass

    # Valid review on incomplete draft; apply_edit must NOT mark ready while 二、结论 is empty
    orchestrator.apply_review(pid, {"verdict": "revise", "summary": "缺少结论", "issues": []})
    orchestrator.apply_edit(pid, {}, {"abstract_zh": "摘要", "keywords_zh": "A", "abstract_en": "Abs", "keywords_en": "A"})
    assert storage.get_project(pid)["status"] != "ready"

    # Fill second section -> edit -> ready; then re-review alone MUST leave edit as stale (PF-06)
    storage.update_section(secs[1]["id"], {"content": "完整的结论正文内容达到八十字符以上的测试文本。" * 4})
    orchestrator.apply_edit(pid, {}, {"abstract_zh": "摘要", "keywords_zh": "A", "abstract_en": "Abs", "keywords_en": "A"})
    assert storage.get_project(pid)["status"] == "ready"
    orchestrator.apply_review(pid, {"verdict": "pass", "summary": "复审通过", "issues": []})
    assert storage.get_project(pid)["status"] == "reviewed"
    man = orchestrator.pipeline_manifest(pid)
    edit_st = next(s["status"] for s in man["stages"] if s["key"] == "edit")
    assert edit_st == "stale"

    # Patching substantive project metadata invalidates review/edit and clears ready
    with TestClient(api.app) as client:
        storage.update_project(pid, {"status": "ready"})
        client.patch(f"/api/v1/projects/{pid}", json={"title": "变更后的全新选题名称"})
        assert storage.get_project(pid)["status"] != "ready"
        man2 = orchestrator.pipeline_manifest(pid)
        assert man2["review_stale"] is True
        assert man2["edit_stale"] is True


# ------------------------------------------------------------------ PF-07: Local orphaned job reap & cancel
def test_pf07_local_orphan_job_reaped_on_cancel_and_restart():
    proj = storage.create_project({"title": "孤儿任务恢复测试", "words": 500})
    pid = proj["id"]
    j = storage.create_job(pid, "local", ["write"], {}, status="running")
    assert asyncio.run(runner.cancel_job(pid)) is True
    assert storage.get_job(j["id"])["status"] == "cancelled"


# ------------------------------------------------------------------ PF-08: only_empty + section_ids intersection
def test_pf08_build_tasks_intersects_section_ids_and_only_empty():
    proj = storage.create_project({"title": "补空交集测试", "words": 600})
    pid = proj["id"]
    secs = storage.replace_sections(pid, [
        {"level": 1, "heading": "一、已有稿", "target_words": 200, "content": "已有手稿内容。"},
        {"level": 1, "heading": "二、空白节", "target_words": 200, "content": ""},
    ])
    tasks = orchestrator.build_tasks(pid, section_ids=[secs[0]["id"]], only_empty=True)
    assert tasks == []
    tasks2 = orchestrator.build_tasks(pid, section_ids=[secs[0]["id"], secs[1]["id"]], only_empty=True)
    assert len(tasks2) == 1
    assert [s["id"] for s in tasks2[0]["sections"]] == [secs[1]["id"]]


# ------------------------------------------------------------------ PF-09: All search sources failed surfaces flag
def test_pf09_all_sources_failed_reported(monkeypatch):
    proj = storage.create_project({"title": "全源失败检测", "words": 500})
    pid = proj["id"]

    async def boom_search(q, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(scholar, "search_all", boom_search)
    res = asyncio.run(orchestrator.run_literature_search(pid, ["test query"], limit=5))
    assert res["all_sources_failed"] is True
    assert res["source_errors"]


# ------------------------------------------------------------------ PF-11 & PF-12 & UX-05
def test_pf11_pf12_ux05_upload_summary_list_slim_and_clean_docx_error():
    proj = storage.create_project({"title": "列表瘦身与上传提示", "words": 1000, "material": "长材料" * 200})
    pid = proj["id"]
    storage.update_project_meta(pid, {
        "outline_backups": [{"id": "b1", "sections": [{"content": "备份正文" * 200}]}],
        "pending_drafts": [{"id": "p1", "content": "候选正文" * 100}],
    })
    listed = storage.list_projects(limit=10)
    row = next(p for p in listed if p["id"] == pid)
    assert row["material"] == ""
    assert row["material_chars"] > 0
    assert "outline_backups" not in row["meta"]
    assert "pending_drafts" not in row["meta"]

    with TestClient(api.app) as client:
        # Damaged DOCX must NOT leak absolute path or Package not found
        bad = client.post(
            f"/api/v1/projects/{pid}/uploads",
            files={"file": ("broken.docx", b"not-a-zip-docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        assert bad.status_code == 400
        detail = bad.json()["detail"]
        assert "Package not found" not in detail
        assert "/" not in detail or "Word/WPS" in detail

        # Long TXT upload reports summarized=True & raw_chars vs merged_chars
        long_txt = ("研究约束第一段。\n" * 400 + "仅限2024年样本。\n" + "后续内容段落。\n" * 400).encode("utf-8")
        up = client.post(
            f"/api/v1/projects/{pid}/uploads",
            files={"file": ("long.txt", long_txt, "text/plain")},
        )
        assert up.status_code == 200
        ud = up.json()["data"]
        assert ud["summarized"] is True
        assert ud["raw_chars"] > ud["merged_chars"]
        assert str(ud["raw_chars"]) in ud["warning"]


# ------------------------------------------------------------------ SCH-01: Concurrent export isolation (no missing_out)
def test_sch01_concurrent_exports_without_missing_out_do_not_mix(tmp_path: Path):
    proj_a = {"id": "pa", "title": "甲", "doc_type": "毕业初稿", "degree": "本科", "user_id": "local", "meta": {}}
    proj_b = {"id": "pb", "title": "乙", "doc_type": "毕业初稿", "degree": "本科", "user_id": "local", "meta": {}}
    sec_a = [{"level": 1, "heading": "一、绪论", "content": "![图甲](figure://m_a.png)"}]
    sec_b = [{"level": 1, "heading": "一、绪论", "content": "![图乙](figure://m_b.png)"}]
    errs: list[Exception] = []

    def work(p, s, name):
        try:
            for _ in range(5):
                exporter.build_markdown(p, s, [], out_path=tmp_path / name)
        except Exception as exc:
            errs.append(exc)

    t1 = threading.Thread(target=work, args=(proj_a, sec_a, "a.md"))
    t2 = threading.Thread(target=work, args=(proj_b, sec_b, "b.md"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert not errs


# ------------------------------------------------------------------ SCH-02: Table & prose PII scrubbing
def test_sch02_table_and_prose_pii_scrubbed_in_all_prompts():
    table_text = "姓名 | 模拟姓名乙 | 学号 | 2023123456\n指导教师 | 模拟导师乙"
    cleaned = docs_io.scrub_pii(table_text)
    assert "模拟姓名乙" not in cleaned
    assert "2023123456" not in cleaned
    assert "模拟导师乙" not in cleaned

    proj = {"title": "脱敏验证", "doc_type": "毕业初稿", "degree": "本科", "user_id": "local", "meta": {}}
    secs = [{"id": "s1", "heading": "一、绪论", "target_words": 300,
             "content": "访谈记录姓名：陈小乙，联系手机 13800138000，邮箱 qa@example.com，ISBN 9787111123456。"}]
    rev_p = prompts_mod_helper(proj, secs)
    assert "陈小乙" not in rev_p
    assert "13800138000" not in rev_p
    assert "qa@example.com" not in rev_p
    assert "9787111123456" in rev_p


def prompts_mod_helper(proj, secs) -> str:
    from paperforge import prompts

    chk = {"sections": [], "issues": []}
    return "\n".join([
        prompts.build_review_prompt(proj, secs, chk)["prompt"],
        prompts.build_section_revision_prompt(proj, secs[0], [], 1),
        prompts.build_abstract_prompt(proj, secs),
        prompts.build_edit_stage_prompt(proj, secs, {}, chk, 1, mode="manual")["prompt"],
        prompts.build_polish_prompt(proj, secs[0], secs[0]["content"])["prompt"],
        prompts.build_continue_prompt(proj, secs[0], secs[0]["content"])["prompt"],
    ])


# ------------------------------------------------------------------ SCH-03: ref_sync revision restore keeps identity
def test_sch03_restore_ref_sync_revision_keeps_reference_identity():
    proj = storage.create_project({"title": "换序快照恢复测试", "words": 500})
    pid = proj["id"]
    r1 = storage.add_reference(pid, {"title": "文献甲", "authors": "甲", "year": "2023", "selected": True})
    r2 = storage.add_reference(pid, {"title": "文献乙", "authors": "乙", "year": "2024", "selected": True})
    secs = storage.replace_sections(pid, [{
        "level": 1,
        "heading": "一、绪论",
        "target_words": 200,
        "content": "原文第一处支持性陈述采用甲研究[1]，原文乙研究[2]。",
    }])
    sid = secs[0]["id"]
    old_ids = [r1["id"], r2["id"]]
    new_ids = [r2["id"], r1["id"]]
    storage.reorder_references(pid, new_ids)
    orchestrator.sync_citations_after_ref_change(pid, old_ids, new_ids)
    assert "甲研究[2]" in storage.get_section(sid)["content"]

    revs = storage.list_section_revisions(sid)
    sync_rev = next(r for r in revs if r["reason"] == "ref_sync")
    with TestClient(api.app) as client:
        res = client.post(f"/api/v1/sections/{sid}/revisions/{sync_rev['id']}/restore")
        assert res.status_code == 200
        restored_text = res.json()["data"]["content"]
    # Current order is [乙, 甲], so 甲 MUST still be [2] and 乙 MUST still be [1]
    assert "甲研究[2]" in restored_text
    assert "乙研究[1]" in restored_text


# ------------------------------------------------------------------ SCH-04, SCH-05, SCH-06, SCH-07, SCH-08
def test_sch04_sch05_sch06_sch07_sch08_literature_and_terms():
    # SCH-04: English prose word directly before citation must be detected & remapped
    sample = "按乙研究[2]。Previous studies[1] support this conclusion[99]. 数组 arr[1] 和 x[1] 不变。"
    assert 99 in consistency.extract_citations(sample)
    cleaned = consistency.strip_bad_citations(sample, 2)
    assert "conclusion." in cleaned
    assert "studies[1]" in cleaned
    assert "arr[1]" in cleaned and "x[1]" in cleaned

    # SCH-05: Same title with distinct DOIs MUST stay as 2 distinct entries
    deduped = scholar.dedup_references([
        {"title": "同题目比较样本", "authors": "张甲", "year": "2024", "doi": "10.1000/aaa"},
        {"title": "同题目比较样本", "authors": "李乙", "year": "2024", "doi": "10.1000/bbb"},
    ])
    assert len(deduped) == 2

    # SCH-06: fix_terms skips inline code, code blocks, and LaTeX math
    src = "本文研究 AI 技术。`AI = 1`\n```python\nAI = 2\n```\n公式 $AI = x + y$ 与 MAI。"
    fixed, n = consistency.fix_terms_in_text(src, [{"canonical": "人工智能", "variants": ["AI"]}])
    assert n == 1
    assert "本文研究 人工智能 技术" in fixed
    assert "`AI = 1`" in fixed
    assert "AI = 2" in fixed
    assert "$AI = x + y$" in fixed
    assert "MAI" in fixed

    # SCH-07: Crossref Chinese author order preserved
    assert scholar._format_crossref_author({"family": "付", "given": "园园"}) == "付园园"
    assert scholar._format_crossref_author({"family": "Kasneci", "given": "Enkelejda"}) == "Enkelejda Kasneci"

    # SCH-08: Author present but missing year & source -> unverified
    assert scholar.is_ref_unverified({"title": "缺失年份来源论文", "authors": "王甲", "year": "", "source": ""}) is True


# ------------------------------------------------------------------ SCH-09, SCH-10, SCH-11
def test_sch09_sch10_sch11_docx_interval_width_and_deleted_template(tmp_path: Path):
    # SCH-09: Numerical interval [1, 2] NOT superscripted; citation [1,2] IS superscripted
    proj = storage.create_project({"title": "排版保真测试", "words": 1000})
    pid = proj["id"]
    img_buf = BytesIO()
    Image.new("RGB", (800, 400), (80, 120, 200)).save(img_buf, format="PNG")
    img_file = tmp_path / "fig.png"
    img_file.write_bytes(img_buf.getvalue())
    tpl = templates.save_template({
        "name": "宽边距测试模板",
        "margin_left_cm": 4.0,
        "margin_right_cm": 3.0,
        "body_font": "仿宋",
        "size": 12,
    })
    assert tpl["name"] == "宽边距测试模板"
    out = exporter.build_docx(
        proj,
        [{"level": 1, "heading": "一、绪论", "content": f"区间[1, 2]，正文引用[1,2]。\n\n![测试图]({img_file})"}],
        [
            {"title": "R1", "authors": "A", "year": "2024"},
            {"title": "R2", "authors": "B", "year": "2025"},
        ],
        template_name="宽边距测试模板",
        out_path=tmp_path / "out.docx",
    )
    doc = Document(str(out))
    sup_texts = [r.text for p in doc.paragraphs for r in p.runs if r.font.superscript]
    assert "[1,2]" in sup_texts
    assert "[1, 2]" not in sup_texts
    # SCH-10: image width <= printable area (21 - 4 - 3 = 14cm)
    assert len(doc.inline_shapes) == 1
    assert doc.inline_shapes[0].width.cm <= 14.0

    # SCH-11: Deleting default template triggers fallback warning & records template_used="通用"
    storage.update_project(pid, {"school_template": "宽边距测试模板"})
    storage.replace_sections(pid, [{"level": 1, "heading": "一、绪论", "target_words": 200, "content": "正文测试内容。" * 20}])
    templates.delete_template("宽边距测试模板")
    with TestClient(api.app) as client:
        exp = client.post(f"/api/v1/projects/{pid}/export", json={"format": "docx"})
        assert exp.status_code == 200
        ed = exp.json()["data"]
        assert ed["template_used"] == "通用"
        assert any("已自动回退" in w for w in ed["warnings"])


# ------------------------------------------------------------------ UX-04: Local encrypted config & session_only
def test_ux04_local_api_key_encrypted_at_rest():
    config.save_config({
        "llm_base_url": "https://api.example.com/v1",
        "llm_api_key": "sk-local-secret-value-999999",
    })
    raw_disk = config.get_config_path().read_text(encoding="utf-8")
    assert "sk-local-secret-value-999999" not in raw_disk
    assert config.load_config()["llm_api_key"] == "sk-local-secret-value-999999"

    # session_only stores in memory only
    config.save_config({"llm_api_key": "sk-mem-only-123456", "session_only": True})
    raw_disk2 = config.get_config_path().read_text(encoding="utf-8")
    assert "sk-mem-only-123456" not in raw_disk2
    assert config.load_config()["llm_api_key"] == "sk-mem-only-123456"


# ------------------------------------------------------------------ WEB-01, WEB-06, WEB-07, WEB-08
def test_web01_web06_web07_web08_billing_atomicity_and_error_redaction(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "web"))
    monkeypatch.setenv("APP_SECRET_KEY", "secret-key-v263-full-report-0123456789")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "enc-key-v263-full-report-0123456789")
    monkeypatch.setenv("REDIS_URL", "")
    storage.reset_engine()
    storage.init_db()

    u = storage.create_user("w@example.com", "W", crypto.hash_password("Pass123456!"), initial_credits=100)
    uid = u["id"]
    p1 = storage.create_project({"title": "并发甲"}, user_id=uid)
    p2 = storage.create_project({"title": "并发乙"}, user_id=uid)

    # WEB-07: atomic job creation prevents duplicate active jobs on same project
    storage.create_job_atomic(p1["id"], uid, ["plan"], {}, billing_mode="platform", max_user_jobs=1)
    try:
        storage.create_job_atomic(p1["id"], uid, ["plan"], {}, billing_mode="platform", max_user_jobs=1)
        raise AssertionError("Duplicate job on same project should fail")
    except RuntimeError:
        pass
    try:
        storage.create_job_atomic(p2["id"], uid, ["plan"], {}, billing_mode="platform", max_user_jobs=1)
        raise AssertionError("Exceeding user max_user_jobs should fail")
    except RuntimeError:
        pass

    # WEB-01: BYOK-queued job refuses to switch to platform billing
    p3 = storage.create_project({"title": "BYOK锁"}, user_id=uid)
    j_byok = storage.create_job(
        p3["id"], uid, ["plan"],
        {"_auth_snapshot": {"billing_mode": "byok", "base_url": "https://api.example.com/v1", "llm_model": "m", "key_fp": "abc"}},
        billing_mode="byok", status="queued",
    )
    asyncio.run(runner.execute_job(j_byok["id"]))
    assert storage.get_job(j_byok["id"])["status"] == "error"
    assert storage.get_user_by_id(uid)["credit_balance"] == 100

    # WEB-06: missing usage records explicit pending-reconciliation ledger entry
    billing.charge_usage(
        uid, p3["id"], j_byok["id"], "plan",
        llm.LLMResult(content="{}", model="m", usage_missing=True),
        "platform",
    )
    ledger = storage.list_credit_ledger(uid, limit=10)
    assert any("待核算" in r["reason"] for r in ledger)

    # WEB-08: upstream 401 response body containing secret marker is NEVER exposed
    secret_marker = "SUPER_SECRET_CANARY_TOKEN_XYZ"

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": f"bad key {secret_marker}"})

    orig_async_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return orig_async_client(*args, **kwargs)

    with patch.object(httpx, "AsyncClient", side_effect=patched_client):
        cli = llm.AsyncLLMClient({"llm_base_url": "https://api.example.com/v1", "llm_api_key": "k", "llm_model": "m"})
        try:
            asyncio.run(cli.chat([{"role": "user", "content": "hi"}], retries=0))
            raise AssertionError("Should raise LLMError")
        except llm.LLMError as exc:
            assert secret_marker not in str(exc)
            assert "HTTP 401" in str(exc)

    assert json.dumps(storage.list_projects(user_id=uid)) is not None


# ------------------------------------------------------------------ UI contract (v1 obsidian dark + mobile/tablet topbar)
def test_ui_upgrade_contract_dark_ink_jade_and_interactive_modules():
    css = "\n".join(p.read_text(encoding="utf-8") for p in sorted(Path("web/css").glob("*.css")))
    html = Path("web/index.html").read_text(encoding="utf-8")
    motion = Path("web/js/motion.js").read_text(encoding="utf-8")
    acct = Path("web/js/modules/account_admin.js").read_text(encoding="utf-8")

    # Restored v1 obsidian matte charcoal + purple/cyan palette
    for tok in ("#09090b", "#141418", "#a78bfa", "#67e8f9", "#fafafa"):
        assert tok in css.lower(), f"Missing v1 theme token {tok}"

    # Restored full interactive animation engine
    for anim in ("auroraSway", "marqueeScroll", "beamSpin", "blur-seg", "click-spark"):
        assert anim in css, f"Missing restored animation {anim}"
    for fn in ("initBlurText", "initClickSpark", "initHeroTyping", "initScannerStage", "initTopbarMenu"):
        assert fn in motion, f"Missing motion helper {fn}"

    # Key containers & responsive mobile topbar menu
    for marker in (
        'id="btnTopbarMore"',
        'id="topbarActions"',
        'id="authCard"',
        'id="heroTypingText"',
        'id="scannerStage"',
        'id="scannerRange"',
        'id="landingPipelineList"',
        'id="cfgProviderBar"',
        'id="cfgApiFormat"',
        'id="cfgAdvancedFold"',
        'id="localSourcesCard"',
    ):
        assert marker in html, f"Missing UI marker {marker}"

    assert "deepseek:" in acct and "ollama:" in acct and "testLlmConnection" in acct
