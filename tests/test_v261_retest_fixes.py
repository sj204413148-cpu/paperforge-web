"""Regression tests for pre-release retest fixes (v2.6.1).

Covers frontend module symbol integrity, concurrent credit redemptions,
truncated draft safety across write/edit/polish, multi-level outline undo,
academic proper-noun citations, snapshot citation remapping, export locking,
criteria filtering, config layer precedence, and template extraction fidelity.
"""
from __future__ import annotations

import asyncio
import io
import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import docx
import httpx
import pytest
from docx.enum.text import WD_LINE_SPACING
from docx.shared import Pt
from fastapi.testclient import TestClient

from paperforge import (
    api as api_mod,
    billing,
    config,
    consistency,
    orchestrator,
    runner,
    scholar,
    storage,
    templates,
)
from paperforge.llm import LLMResult


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("PAPERFORGE_MODE", "local")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "data"))
    config._DOTENV_CACHE = None
    storage.reset_engine()
    storage.init_db()
    return TestClient(api_mod.app)


def test_frontend_es_modules_no_undeclared_symbols():
    """Guard R01 / #62: ensure no ES module exports or calls undeclared identifiers."""
    repo = Path(__file__).resolve().parents[1]
    script = r"""
const fs = require('fs');
const files = [
  'web/js/app.js',
  'web/js/utils.js',
  'web/js/modules/onboarding.js',
  'web/js/modules/literature.js',
  'web/js/modules/account_admin.js',
  'web/js/modules/editor_tools.js',
  'web/js/modules/bindings_editor.js',
  'web/js/modules/dialog.js',
  'web/js/modules/landing.js',
];
const builtins = new Set(['S','$','$$','esc','U','api','toast','openModal','closeModal','isWeb','window','document','localStorage','console','fetch','FormData','URLSearchParams','EventSource','Event','Promise','Number','String','Boolean','Array','Object','Set','Map','Math','Date','JSON','RegExp','Error','encodeURIComponent','decodeURIComponent','parseInt','parseFloat','isNaN','isFinite','setTimeout','clearTimeout','setInterval','clearInterval','confirm','prompt','alert','navigator','ctx','_ctx','global']);
const keywords = new Set(['if','for','while','switch','catch','return','typeof','await','async','function','export','import','new']);
const errors = [];
for (const f of files) {
  const src = fs.readFileSync(f, 'utf8');
  const clean = src
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .replace(/(^|[^:\\])\/\/.*$/gm, '$1 ')
    .replace(/`(?:\\[\s\S]|[^`\\])*`/g, '""')
    .replace(/'(?:\\.|[^'\\])*'/g, '""')
    .replace(/"(?:\\.|[^"\\])*"/g, '""');
  const defs = new Set(builtins);
  for (const m of clean.matchAll(/\bfunction\s+([A-Za-z_$][\w$]*)/g)) defs.add(m[1]);
  for (const m of clean.matchAll(/\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=/g)) defs.add(m[1]);
  for (const m of clean.matchAll(/\b(?:const|let|var)\s*\{([^{};]+)\}\s*=/g)) {
    for (const part of m[1].split(',')) {
      const p = part.trim().split(':').pop().split('=')[0].trim();
      if (p && /^[A-Za-z_$][\w$]*$/.test(p)) defs.add(p);
    }
  }
  for (const m of clean.matchAll(/import\s*\{([^{};]+)\}\s*from/g)) {
    for (const part of m[1].split(',')) {
      const p = part.trim().split(/\s+as\s+/).pop().trim();
      if (p) defs.add(p);
    }
  }
  for (const m of clean.matchAll(/\(\s*\{([^{};]+)\}\s*=/g)) {
    for (const part of m[1].split(',')) {
      const p = part.trim().split(':').pop().trim();
      if (p) defs.add(p);
    }
  }
  for (const m of clean.matchAll(/(?<![.\w$])([A-Za-z_$][\w$]*)\s*\(/g)) {
    const id = m[1];
    if (!keywords.has(id) && !defs.has(id)) errors.push(f + ':call:' + id);
  }
  for (const m of clean.matchAll(/return\s*\{([^{};]+)\}/g)) {
    for (const part of m[1].split(',')) {
      const v = part.trim().split(':').pop().trim();
      if (v && /^[A-Za-z_$][\w$]*$/.test(v) && !defs.has(v)) errors.push(f + ':return:' + v);
    }
  }
}
if (errors.length) {
  console.error(errors.join('\n'));
  process.exit(1);
}
"""
    proc = subprocess.run(["node", "-e", script], cwd=str(repo), capture_output=True, text=True)
    assert proc.returncode == 0, f"Frontend undeclared symbols found:\n{proc.stderr}\n{proc.stdout}"


def test_r04_concurrent_redeem_codes_atomic_balance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Guard R04: redeeming two different codes concurrently must add both atomically."""
    monkeypatch.setenv("PAPERFORGE_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "data"))
    storage.reset_engine()
    storage.init_db()

    user = storage.create_user("race@example.com", "racer", "hash_dummy", role="user", initial_credits=120)
    codes = storage.create_redemption_codes(credits=120, count=2, created_by=user["id"])
    assert len(codes) == 2

    barrier = threading.Barrier(2)
    results: list[dict] = []
    errors: list[Exception] = []

    def _redeem(code_str: str) -> None:
        try:
            barrier.wait(timeout=5)
            results.append(storage.redeem_code_atomic(user["id"], code_str))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=_redeem, args=(codes[0]["code"],))
    t2 = threading.Thread(target=_redeem, args=(codes[1]["code"],))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert not errors, f"Concurrent redeem errors: {errors}"
    assert len(results) == 2
    refreshed = storage.get_user_by_id(user["id"])
    assert refreshed is not None
    assert int(refreshed["credit_balance"]) == 360
    ledger = storage.list_credit_ledger(user["id"], limit=20)
    assert sum(int(r["delta"]) for r in ledger) == 360


def test_n01_r05_r06_r03_truncated_and_pending_draft_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Guard N01, R05, R06, R03: edit truncation preserves original, T1 drafts append, single draft delete."""
    client = _make_client(tmp_path, monkeypatch)
    proj = client.post("/api/v1/projects", json={"title": "截断保护测试", "doc_type": "毕业初稿"}).json()["data"]
    pid = proj["id"]
    client.put(f"/api/v1/projects/{pid}/outline", json={
        "outline": [
            {"level": 1, "heading": "绪论", "target_words": 800},
            {"level": 1, "heading": "方法", "target_words": 800},
        ],
    })
    secs = storage.list_sections(pid)
    orig_text = "这是原有的完整章节正文内容。" * 12
    storage.update_section(secs[0]["id"], {"content": orig_text, "status": "done"})
    storage.update_section(secs[1]["id"], {"content": orig_text, "status": "done"})

    # R06: Two independent T1 truncated drafts coexist
    orchestrator.append_truncated_draft(pid, job_id="J1", task_id="T1", sections=[secs[0]], content="残稿一")
    orchestrator.append_truncated_draft(pid, job_id="J2", task_id="T1", sections=[secs[1]], content="残稿二")
    p_data = client.get(f"/api/v1/projects/{pid}").json()["data"]["project"]
    trunc = p_data["meta"]["truncated_drafts"]
    assert isinstance(trunc, list) and len(trunc) == 2
    assert trunc[0]["id"] != trunc[1]["id"]
    assert trunc[0]["section_id"] == secs[0]["id"]
    assert trunc[1]["section_id"] == secs[1]["id"]

    # R03: Delete only one draft by draft_id
    d_del = client.delete(f"/api/v1/projects/{pid}/drafts?kind=truncated&draft_id={trunc[0]['id']}").json()["data"]
    assert d_del["remaining"]["truncated_drafts"] == 1
    p_after = client.get(f"/api/v1/projects/{pid}").json()["data"]["project"]
    assert len(p_after["meta"]["truncated_drafts"]) == 1
    assert p_after["meta"]["truncated_drafts"][0]["id"] == trunc[1]["id"]

    # Legacy dict migration on GET /projects/{pid}
    storage.update_project_meta(pid, {"truncated_drafts": {"T1": {"sections": ["绪论"], "content": "旧残稿", "ts": time.time()}}})
    migrated = client.get(f"/api/v1/projects/{pid}").json()["data"]["project"]["meta"]["truncated_drafts"]
    assert isinstance(migrated, list) and migrated[0]["section_id"] == secs[0]["id"]

    # N01: stage_edit with finish_reason="length" must NOT overwrite original prose
    job = storage.create_job(pid, stages=["edit"], options={"section_ids": [secs[0]["id"]]}, user_id="local", billing_mode="local")
    ag = runner.AgentRunner(job, {"llm_base_url": "https://example.com/v1", "llm_api_key": "sk-test", "llm_model": "mock"}, "local")
    trunc_res = LLMResult(content="被截断的短内容" * 8, model="mock", prompt_tokens=10, completion_tokens=20, finish_reason="length")
    with patch.object(ag, "_chat_text_result", new=AsyncMock(return_value=trunc_res)), \
         patch.object(ag, "_chat_json", new=AsyncMock(return_value={"abstract_zh": "摘要", "keywords_zh": "测试", "abstract_en": "Abs", "keywords_en": "test"})):
        out = asyncio.run(ag.stage_edit())
    assert secs[0]["id"] in out["truncated_revisions"]
    assert storage.get_section(secs[0]["id"])["content"] == orig_text


def test_n02_n03_n11_n15_citations_and_terms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Guard N02, N03, N11, N15, #06: proper-noun citations, interval guard, tag restore, snapshot remap, term check."""
    # N02 + #06
    sample = "对比研究[2]与ResNet[2]，但不要动`arr[1]`、A[0]和统计[1, 100]的频数。"
    assert consistency.extract_citations(sample) == [2, 2]
    remapped = consistency.remap_citations(sample, {2: 1})
    assert "ResNet[1]" in remapped
    assert "研究[1]" in remapped
    assert "`arr[1]`" in remapped
    assert "A[0]" in remapped
    assert "统计[1, 100]的频数" in remapped

    client = _make_client(tmp_path, monkeypatch)
    proj = client.post("/api/v1/projects", json={"title": "引文锚定测试"}).json()["data"]
    pid = proj["id"]
    client.put(f"/api/v1/projects/{pid}/outline", json={"outline": [{"level": 1, "heading": "绪论", "target_words": 500}]})
    sid = storage.list_sections(pid)[0]["id"]

    r1 = storage.add_reference(pid, {"title": "文献甲", "authors": "甲", "year": "2023", "selected": True})
    r2 = storage.add_reference(pid, {"title": "文献乙", "authors": "乙", "year": "2024", "selected": True})
    storage.add_reference(pid, {"title": "文献丙", "authors": "丙", "year": "2025", "selected": True})

    # Snapshot saved when [r1, r2, r3] are selected and [2] points to r2
    storage.update_section(sid, {"content": "根据文献乙[2]的方法进行验证。"})
    storage.add_section_revision(sid, reason="manual")
    rev_id = storage.list_section_revisions(sid)[0]["id"]

    # N11: Uncheck r2 -> leaves recoverable [失效引用#...]; re-check r2 -> restores [2]
    client.patch(f"/api/v1/references/{r2['id']}", json={"selected": False})
    after_uncheck = storage.get_section(sid)["content"]
    assert f"[失效引用#{r2['id'][:8]}]" in after_uncheck
    client.patch(f"/api/v1/references/{r2['id']}", json={"selected": True})
    after_recheck = storage.get_section(sid)["content"]
    sel_after = storage.list_references(pid, selected_only=True)
    r2_idx = [r["id"] for r in sel_after].index(r2["id"]) + 1
    assert f"[{r2_idx}]" in after_recheck and "失效引用" not in after_recheck

    # N03: Uncheck r1 -> r2 shifts; restoring old rev_id must remap [2] to r2's CURRENT index and mark review_stale
    client.patch(f"/api/v1/references/{r1['id']}", json={"selected": False})
    sel_no_r1 = storage.list_references(pid, selected_only=True)
    r2_idx2 = [r["id"] for r in sel_no_r1].index(r2["id"]) + 1
    assert f"[{r2_idx2}]" in storage.get_section(sid)["content"]
    restored = client.post(f"/api/v1/sections/{sid}/revisions/{rev_id}/restore").json()["data"]
    assert f"[{r2_idx2}]" in restored["content"]
    assert storage.get_project(pid)["meta"].get("review_stale") is True

    # N15: Term check must not report already-canonical "智能推荐系统" for variant "推荐系统"
    storage.update_project_meta(pid, {"plan": {"glossary": [{"canonical": "智能推荐系统", "variants": ["推荐系统"]}]}})
    storage.update_section(sid, {"content": "本文构建了面向高校的智能推荐系统，提升了检索精度。"})
    chk = orchestrator.quality_check(pid)
    term_issues = [i for i in chk["issues"] if i["type"] == "术语"]
    assert term_issues == []


def test_n04_n05_n07_n09_h4_outline_protections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Guard N04, N05, N07, N09, #40."""
    client = _make_client(tmp_path, monkeypatch)
    proj = client.post("/api/v1/projects", json={"title": "大纲保护测试", "doc_type": "毕业初稿"}).json()["data"]
    pid = proj["id"]

    # #40: Level 4 heading preserved (not clamped to 3)
    res = client.put(f"/api/v1/projects/{pid}/outline", json={
        "outline": [
            {"level": 1, "heading": "绪论", "target_words": 500},
            {"level": 4, "heading": "细分研究指标", "target_words": 300},
        ],
    })
    assert res.status_code == 200
    secs = res.json()["data"]
    assert secs[1]["level"] == 4

    # N05: Adding duplicate heading row without id must succeed (no PK 500)
    res_dup = client.put(f"/api/v1/projects/{pid}/outline", json={
        "outline": [
            {"id": secs[0]["id"], "level": 1, "heading": "绪论", "target_words": 500},
            {"level": 1, "heading": "绪论", "target_words": 400},
            {"id": secs[1]["id"], "level": 4, "heading": "细分研究指标", "target_words": 300},
        ],
    })
    assert res_dup.status_code == 200
    secs2 = res_dup.json()["data"]
    assert len(secs2) == 3 and len({s["id"] for s in secs2}) == 3

    # N07: Deleting written section without confirm_delete returns 409; with confirm saves orphan
    storage.update_section(secs2[0]["id"], {"content": "绪论已撰写的正文内容。" * 6})
    resp_block = client.put(f"/api/v1/projects/{pid}/outline", json={
        "outline": [{"id": secs2[2]["id"], "level": 4, "heading": "细分研究指标", "target_words": 300}],
    })
    assert resp_block.status_code == 409
    resp_ok = client.put(f"/api/v1/projects/{pid}/outline", json={
        "outline": [{"id": secs2[2]["id"], "level": 4, "heading": "细分研究指标", "target_words": 300}],
        "confirm_delete": True,
    })
    assert resp_ok.status_code == 200
    assert len(storage.get_project(pid)["meta"]["orphaned_sections"]) >= 1

    # N04: Multi-level outline backup stack survives consecutive default outline calls
    orchestrator.apply_default_outline(pid, confirm=True)
    orchestrator.apply_default_outline(pid, confirm=True)
    backups = storage.get_project(pid)["meta"]["outline_backups"]
    assert len(backups) >= 2
    orchestrator.restore_outline_backup(pid)
    assert len(storage.get_project(pid)["meta"]["outline_backups"]) >= 1

    # N09: Mutually exclusive headings ("登录" vs "注册") must NOT auto-match
    assert orchestrator._heading_similarity("用户登录模块设计", "用户注册模块设计") == 0.0


def test_r11_r12_r13_n06_n08_13_17_22_23_54_55(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Guard R11, R12, R13, #42, #51, N06, N08, #13, #17, #22, #23, #54, #55."""
    client = _make_client(tmp_path, monkeypatch)
    proj = client.post("/api/v1/projects", json={"title": "综合回归测试", "school_template": "通用", "doc_type": "毕业初稿"}).json()["data"]
    pid = proj["id"]
    client.put(f"/api/v1/projects/{pid}/outline", json={"outline": [{"level": 1, "heading": "绪论", "target_words": 500}]})
    sid = storage.list_sections(pid)[0]["id"]
    storage.update_section(sid, {"content": "手稿"})

    # N06: Estimate with only_empty=True treats short draft as non-empty (0 write budget)
    est = billing.estimate_run_cost(storage.get_project(pid), storage.list_sections(pid), ["write"], only_empty=True)
    assert est["estimated_tokens_min"] == 0 and est["estimated_tokens_max"] == 0

    # #23: Batch validation rejects invalid entry with 0 partial writes
    bad_batch = client.post(f"/api/v1/projects/{pid}/references", json={
        "items": [{"title": "合法论文题目一"}, {"title": ""}],
    })
    assert bad_batch.status_code == 400
    assert len(storage.list_references(pid)) == 0

    # #22: DOI-first dedup merges abstract and preserves distinct DOIs with same title
    client.post(f"/api/v1/projects/{pid}/references", json={"items": [{"title": "Same Title", "doi": "10.1000/a"}]})
    client.post(f"/api/v1/projects/{pid}/references", json={"items": [{"title": "Same Title", "doi": "10.1000/b"}]})
    client.post(f"/api/v1/projects/{pid}/references", json={"items": [{"title": "Same Title", "doi": "10.1000/a", "abstract": "补充摘要"}]})
    refs = storage.list_references(pid)
    assert len(refs) == 2
    assert any(r.get("doi") == "10.1000/a" and r.get("abstract") == "补充摘要" for r in refs)

    # R11 + #42 + #51: Temporary GZNU template export checks cover info & includes declaration in MD
    storage.update_section(sid, {"content": "这是一段足够长的正文内容用于导出检查。" * 12})
    exp = client.post(f"/api/v1/projects/{pid}/export", json={
        "format": "md", "template": "贵州师范大学本科（理工农类）",
    }).json()["data"]
    assert any("学号" in x for x in exp["delivery_checklist"]["recommended"])
    md_path = client.get(exp["download"]).content.decode("utf-8")
    assert "诚信声明" in md_path

    # R12: Concurrent exports assign distinct versions and both downloads return 200
    outs: list[dict] = []
    def _exp(fmt: str) -> None:
        r = client.post(f"/api/v1/projects/{pid}/export", json={"format": fmt})
        assert r.status_code == 200
        outs.append(r.json()["data"])
    t1 = threading.Thread(target=_exp, args=("docx",))
    t2 = threading.Thread(target=_exp, args=("md",))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert len({o["version"] for o in outs}) == 2
    for o in outs:
        assert client.get(o["download"]).status_code == 200

    # N08: Extract 0pt indent & EXACTLY 20pt line spacing from docx
    d = docx.Document()
    p = d.add_paragraph("这是一段用于模板提取测试的中文正文段落内容，长度大于十二字。")
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    p.paragraph_format.line_spacing = Pt(20)
    buf = io.BytesIO()
    d.save(buf)
    tpl = templates.extract_template_from_docx(buf.getvalue())
    assert tpl["indent"] == 0.0
    assert tpl.get("body_line_rule") == "exact" and tpl.get("body_line_pt") == 20.0

    # #17: Criteria filter for "仅保留2023年以后中文期刊" rejects missing year and report
    flt = orchestrator._parse_criteria_filters("仅保留2023年以后中文期刊", "")
    assert orchestrator._matches_criteria({"year": "2024", "lang": "zh", "kind": "学术期刊"}, flt) is True
    assert orchestrator._matches_criteria({"year": "", "lang": "zh", "kind": "学术期刊"}, flt) is False
    assert orchestrator._matches_criteria({"year": "2025", "lang": "zh", "kind": "报告"}, flt) is False

    # #54: Strict layer precedence (os.environ LLM_BASE_URL > OPENAI_BASE_URL; config.json never overrides env)
    config.save_config({"llm_base_url": "https://from-json.example.com/v1"})
    monkeypatch.setenv("OPENAI_BASE_URL", "https://from-openai-env.example.com/v1")
    monkeypatch.setenv("LLM_BASE_URL", "https://from-llm-env.example.com/v1")
    assert config.load_config()["llm_base_url"] == "https://from-llm-env.example.com/v1"

    # #55: Separate contact emails for OpenAlex vs Crossref
    cfg_m = {"openalex_mailto": "oa@example.com", "crossref_mailto": ""}
    assert scholar._mailto(cfg_m, "openalex") == "oa@example.com"
    assert scholar._mailto(cfg_m, "crossref") == ""

    # #13: Rate limit (429) surfaces as rate_limited in search_all_with_meta
    req = httpx.Request("GET", "https://api.openalex.org/works")
    resp_429 = httpx.Response(429, request=req)
    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=resp_429)):
        sres = asyncio.run(scholar.search_all_with_meta("ResNet", limit=5))
    assert sres["items"] == []
    assert sres["sources"]["openalex"]["status"] == "rate_limited"


def test_r13_47_r14_export_pruning_proposal_missing_fig_and_preview_cites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Guard R13 (disk pruning >20 versions), #47 (proposal table missing figure), and R14 (preview citations)."""
    client = _make_client(tmp_path, monkeypatch)
    proj = client.post(
        "/api/v1/projects",
        json={"title": "归档清理与缺图测试", "doc_type": "开题报告", "school_template": "贵州师范大学开题报告（表格标准版）"},
    ).json()["data"]
    pid = proj["id"]
    client.put(f"/api/v1/projects/{pid}/outline", json={"outline": [{"level": 1, "heading": "选题依据", "target_words": 500}]})
    sid = storage.list_sections(pid)[0]["id"]
    storage.update_section(
        sid,
        {"content": "这是开题报告正文段落。\n\n![系统架构图](figure://missing_test.png)\n\n继续描述研究路线。"},
    )

    # #47: GZNU proposal table records missing figure and inserts readable placeholder instead of raw figure://
    exp_docx = client.post(
        f"/api/v1/projects/{pid}/export",
        json={"format": "docx", "template": "贵州师范大学开题报告（表格标准版）"},
    )
    assert exp_docx.status_code == 200
    exp_data = exp_docx.json()["data"]
    assert "系统架构图" in exp_data["missing_figures"]
    docx_bytes = client.get(exp_data["download"]).content
    parsed_doc = docx.Document(io.BytesIO(docx_bytes))
    all_tbl_text = "\n".join(c.text for t in parsed_doc.tables for r in t.rows for c in r.cells)
    assert "【插图缺失：系统架构图】" in all_tbl_text
    assert "figure://missing_test.png" not in all_tbl_text

    # R13: Exporting 22 versions keeps only latest 20 archived files on disk
    last_exp = None
    for _ in range(22):
        r = client.post(f"/api/v1/projects/{pid}/export", json={"format": "md"})
        assert r.status_code == 200
        last_exp = r.json()["data"]
    assert last_exp is not None
    assert len(last_exp["export_history"]) == 20
    export_dir = tmp_path / "data" / "exports" / "local" / pid
    archived_files = [p for p in export_dir.iterdir() if p.is_file() and f"{pid}_v" in p.name]
    assert len(archived_files) == 20
    assert (export_dir / f"{pid}.md").exists()

    # R14: utils.js renderPaperPreview skips inline code & lowercase subscripts, expands [1-3] and ResNet[2]
    repo = Path(__file__).resolve().parents[1]
    js_check = r"""
const fs = require('fs');
const vm = require('vm');
const code = fs.readFileSync('web/js/utils.js', 'utf8');
const sandbox = { window: {}, localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} }, Date, console };
vm.runInNewContext(code, sandbox);
const html = sandbox.window.WenshuUtils.renderPaperPreview('对比`arr[1]`、a[2]与ResNet[2]及组合引文[1-3]', 'p1');
const citeButtons = [...html.matchAll(/<button[^>]*class="pv-cite"[^>]*>.*?<\/button>/g)].map(m => m[0]);
if (citeButtons.length !== 2) {
  console.error('Expected 2 pv-cite buttons, got:', citeButtons, 'HTML:', html);
  process.exit(1);
}
if (!citeButtons[0].includes('data-cite-nums="2"') || !citeButtons[0].includes('[2]')) {
  console.error('ResNet[2] button mismatch:', citeButtons[0]);
  process.exit(1);
}
if (!citeButtons[1].includes('data-cite-nums="1,2,3"') || !citeButtons[1].includes('[1-3]')) {
  console.error('[1-3] button mismatch:', citeButtons[1]);
  process.exit(1);
}
if (!html.includes('<code>arr[1]</code>') || !html.includes('a[2]')) {
  console.error('Protected code/subscript mangled:', html);
  process.exit(1);
}
console.log('PREVIEW_OK');
"""
    proc = subprocess.run(["node", "-e", js_check], cwd=str(repo), capture_output=True, text=True)
    assert proc.returncode == 0, f"Preview citation check failed:\n{proc.stderr}\n{proc.stdout}"
    assert "PREVIEW_OK" in proc.stdout

