"""Comprehensive regression tests for PaperForge / Wenshu v2.6 UX & fidelity upgrades."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient

from paperforge import (
    consistency,
    crypto,
    exporter,
    llm,
    omml,
    orchestrator,
    prompts,
    ratelimit,
    scholar,
    storage,
)
from paperforge.api import app


def _setup_web_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "web_data"))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'web.db').as_posix()}")
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-for-v26-upgrades-1234567890")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-enc-key-for-v26-upgrades-0987654321")
    monkeypatch.setenv("LLM_BASE_URL", "https://platform.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-platform-test-key-v26")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    ratelimit.reset_rate_limiters()
    storage.reset_engine()
    storage.init_db()


# ================================================================ 1. Native OMML Word Equations
def test_v26_native_omml_equations_export(tmp_path):
    expr = r"\hat{y}_i = \frac{\sqrt{a^2 + b^2}}{\sum_{j=1}^{n} x_j} + \begin{pmatrix} 1 & 0 \\ 0 & 1 \end{pmatrix}"
    el = omml.latex_to_omml(expr)
    xml = el.tag
    assert xml.endswith("oMath")
    from lxml import etree

    s = etree.tostring(el, encoding="unicode")
    for token in ("<m:acc>", "<m:f>", "<m:rad>", "<m:nary>", "<m:m>", "∑", "√" if False else "<m:radPr>"):
        assert token in s, f"Missing {token} in OMML XML"

    proj = storage.create_project({"title": "OMML公式导出验证", "words": 1500})
    storage.replace_sections(proj["id"], [
        {"level": 1, "heading": "一、模型推导", "target_words": 400, "content": f"行内公式 $\\hat{{y}}_i$ 如下：\n\n$$\n{expr}\n$$"},
    ])
    out = exporter.build_docx(storage.get_project(proj["id"]), storage.list_sections(proj["id"]), [], out_path=tmp_path / "omml.docx")
    doc = Document(str(out))
    body_xml = doc.element.body.xml
    assert body_xml.count("oMath") >= 2
    assert "<m:f>" in body_xml and "<m:m>" in body_xml and "<m:nary>" in body_xml


# ================================================================ 2. Template heading numbering & Level-4 headings
def test_v26_template_heading_numbering_and_level4(tmp_path):
    proj = storage.create_project({
        "title": "模板编号解耦测试",
        "school_template": "贵州师范大学本科（理工农类）",
        "words": 3000,
    })
    storage.replace_sections(proj["id"], [
        {"level": 1, "heading": "一、绪论", "target_words": 300, "content": "内容一。" * 20},
        {"level": 2, "heading": "（一）研究背景", "target_words": 300, "content": "内容二。" * 20},
        {"level": 3, "heading": "1. 国内现状", "target_words": 300, "content": "内容三。" * 20},
        {"level": 4, "heading": "（1）细分方向", "target_words": 300, "content": "内容四。" * 20},
    ])
    out_num = exporter.build_docx(
        storage.get_project(proj["id"]),
        storage.list_sections(proj["id"]),
        [],
        template_name="贵州师范大学本科（理工农类）",
        out_path=tmp_path / "num.docx",
    )
    h_num = [p.text for p in Document(str(out_num)).paragraphs if p.style.name.startswith("Heading")]
    assert "1 绪论" in h_num
    assert "1.1 研究背景" in h_num
    assert "1.1.1 国内现状" in h_num
    assert "1.1.1.1 细分方向" in h_num

    # Repeat export with cn_arts template must produce clean Chinese hierarchy without stacking
    out_cn = exporter.build_docx(
        storage.get_project(proj["id"]),
        storage.list_sections(proj["id"]),
        [],
        template_name="贵州师范大学本科（人文社科/艺体类）",
        out_path=tmp_path / "cn.docx",
    )
    h_cn = [p.text for p in Document(str(out_cn)).paragraphs if p.style.name.startswith("Heading")]
    assert "一、绪论" in h_cn
    assert "（一）研究背景" in h_cn
    assert "1. 国内现状" in h_cn
    assert "（1）细分方向" in h_cn


# ================================================================ 3. Delivery checklist & versioned exports
def test_v26_delivery_checklist_and_versioned_export_links():
    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={
        "title": "导出版本与体检单测试",
        "school_template": "贵州师范大学本科（理工农类）",
        "words": 2000,
    }).json()["data"]["id"]
    secs = storage.replace_sections(pid, [
        {"level": 1, "heading": "一、初稿", "target_words": 400, "content": "第一版独特正文锚点_ALPHA_" + "字" * 100},
    ])

    r1 = client.post(f"/api/v1/projects/{pid}/export", json={"format": "md"})
    assert r1.status_code == 200
    d1 = r1.json()["data"]
    assert d1["version"] == 1
    cl = d1["delivery_checklist"]
    assert any("中文摘要" in x for x in cl["recommended"])
    assert any("学号" in x for x in cl["recommended"])
    assert len(cl["manual_checks"]) >= 2

    # Update prose and export v2
    storage.update_section(secs[0]["id"], {"content": "第二版独特正文锚点_BETA_" + "字" * 100})
    r2 = client.post(f"/api/v1/projects/{pid}/export", json={"format": "md"})
    assert r2.status_code == 200
    d2 = r2.json()["data"]
    assert d2["version"] == 2
    assert len(d2["export_history"]) == 2

    # Old v1 download URL must STILL return v1 content!
    v1_body = client.get(d1["download"]).text
    v2_body = client.get(d2["download"]).text
    assert "第一版独特正文锚点_ALPHA_" in v1_body
    assert "第二版独特正文锚点_BETA_" in v2_body


# ================================================================ 4. Scholar credibility, dedup, criteria & round-trip
@pytest.mark.asyncio
async def test_v26_scholar_credibility_dedup_roundtrip_and_criteria(monkeypatch):
    # Kind mapping & language detection
    assert scholar._kind_from_type("preprint") == "预印本"
    assert scholar._kind_from_type("dataset") == "数据集"
    assert scholar._kind_from_type("report") == "报告"
    assert scholar._kind_from_type("", venue="CVPR") == "会议论文"
    assert scholar._detect_lang("ja", "日本語テスト", "") == "ja"
    assert scholar._detect_lang("", "汉字かな混じり", "") == "ja"

    # Unverified plain title placeholder -> verified=False, selected=False
    _, parsed_plain = scholar.parse_references_import("纯题名占位测试文献标题甲")
    assert len(parsed_plain) == 1
    assert parsed_plain[0]["verified"] is False
    assert parsed_plain[0]["selected"] is False

    # Round-trip idempotency for conference & EB/OL references
    conf_ref = {
        "title": "Deep Residual Learning",
        "authors": "He K",
        "kind": "会议论文",
        "container": "Proceedings of CVPR",
        "year": "2016",
        "pages": "770-778",
        "doi": "10.1109/CVPR.2016.90",
    }
    gbt1 = scholar.format_gbt7714(conf_ref)
    reparsed = scholar.parse_pasted_references(gbt1)[0]
    gbt2 = scholar.format_gbt7714(reparsed)
    assert gbt2 == gbt1
    assert gbt2.count("770-778") == 1
    assert gbt2.count("10.1109/CVPR.2016.90") == 1

    # API DOI-first dedup & abstract enrichment
    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={"title": "DOI去重与补全测试", "words": 2000}).json()["data"]["id"]
    client.post(f"/api/v1/projects/{pid}/references", json={"items": [
        {"title": "Old Title A", "authors": "Zhang", "year": "2024", "doi": "10.1000/abc", "abstract": ""},
    ]})
    # Same title, DIFFERENT DOI -> must be added as a distinct record
    r_diff = client.post(f"/api/v1/projects/{pid}/references/paste", json={
        "text": "RT Journal Article\nT1 Old Title A\nA1 Li\nYR 2024\nDO 10.1000/xyz\nAB Different paper\n",
    })
    assert r_diff.json()["data"]["added"] == 1
    # Different title, SAME DOI -> must enrich abstract without duplicating
    r_same = client.post(f"/api/v1/projects/{pid}/references/paste", json={
        "text": "RT Journal Article\nT1 Renamed Title A\nA1 Zhang\nYR 2024\nDO 10.1000/abc\nAB Enriched abstract content\n",
    })
    assert r_same.json()["data"]["added"] == 0
    assert r_same.json()["data"]["updated"] == 1
    refs_now = storage.list_references(pid)
    assert len(refs_now) == 2
    abc = next(r for r in refs_now if r["doi"] == "10.1000/abc")
    assert "Enriched abstract content" in abc["abstract"]

    # Executable keep_criteria / drop_criteria filtering
    async def fake_search(q, limit=25):
        return [
            {"title": "2024 中文期刊论文", "authors": "王五", "year": "2024", "lang": "zh", "kind": "学术期刊", "source": "软件学报"},
            {"title": "2018 会议论文", "authors": "Zhao", "year": "2018", "lang": "en", "kind": "会议论文", "source": "CVPR"},
        ]

    monkeypatch.setattr(scholar, "search_all", fake_search)
    res_flt = await orchestrator.run_literature_search(
        pid, ["测试词"], limit=10, respect_user_selection=False,
        keep_criteria="仅保留 2022 年以后中文期刊", drop_criteria="排除会议论文",
    )
    assert res_flt["selected_added"] == 1
    assert res_flt["filtered_out"] == 1


# ================================================================ 5. Long paper evidence & Mode B manual
def test_v26_long_paper_mid_evidence_and_mode_b_manual():
    proj = storage.create_project({"title": "长论文证据保留测试", "words": 30000})
    mid_marker = "实验结果表明模型准确率达到94.7%显著优于基线12.3%。"
    long_content = "背景介绍。" * 2500 + mid_marker + "结尾总结。" * 1500
    secs = storage.replace_sections(proj["id"], [
        {"level": 1, "heading": "实验分析", "target_words": 15000, "content": long_content},
    ])
    rev_p = prompts.build_review_prompt(proj, secs, {"issues": [], "sections": []})["prompt"]
    abs_p = prompts.build_abstract_prompt(proj, secs)
    assert "94.7%" in rev_p
    assert "94.7%" in abs_p

    # Mode B manual mode includes actual chapter prose
    man_p = orchestrator.stage_prompt(proj["id"], "edit", mode="manual")["prompt"]
    assert "【当前章节正文】" in man_p
    assert "背景介绍" in man_p


# ================================================================ 6. Polish, Continue, Pagination & Redeem Codes
@pytest.mark.asyncio
async def test_v26_polish_continue_billing_and_redeem(monkeypatch, tmp_path):
    _setup_web_env(monkeypatch, tmp_path)
    admin = storage.create_user("adm@example.com", "admin", crypto.hash_password("Admin1234!"), role="admin", initial_credits=0)
    zero_u = storage.create_user("z@example.com", "zero", crypto.hash_password("Pass12345!"), initial_credits=0)
    rich_u = storage.create_user("r@example.com", "rich", crypto.hash_password("Pass12345!"), initial_credits=500)

    proj = storage.create_project({"title": "微调与续写测试", "words": 2000}, user_id=zero_u["id"])
    sec_z = storage.replace_sections(proj["id"], [{"level": 1, "heading": "一", "target_words": 400, "content": "原始口语化段落内容。"}])[0]
    proj_r = storage.create_project({"title": "有积分微调项目", "words": 2000}, user_id=rich_u["id"])
    sec_r = storage.replace_sections(proj_r["id"], [{"level": 1, "heading": "一", "target_words": 400, "content": "原始口语化段落内容。"}])[0]

    # 0-credit polish blocked with 402
    c_zero = TestClient(app)
    assert c_zero.post("/api/v1/auth/login", json={"email": "z@example.com", "password": "Pass12345!"}).status_code == 200
    assert c_zero.post(f"/api/v1/sections/{sec_z['id']}/polish", json={"selected_text": "原始口语化段落内容。", "action": "polish"}).status_code == 402

    # Mock LLM for rich user polish + continue
    async def fake_chat(self, messages, **kwargs):
        return llm.LLMResult(
            content="经过学术化润色后的严谨表述。",
            model="deepseek-chat", prompt_tokens=200, completion_tokens=100, total_tokens=300, finish_reason="stop",
        )

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_chat)
    c_rich = TestClient(app)
    assert c_rich.post("/api/v1/auth/login", json={"email": "r@example.com", "password": "Pass12345!"}).status_code == 200
    r_pol = c_rich.post(f"/api/v1/sections/{sec_r['id']}/polish", json={"selected_text": "原始口语化段落内容。", "action": "polish"})
    assert r_pol.status_code == 200
    assert r_pol.json()["data"]["revised"] == "经过学术化润色后的严谨表述。"
    assert storage.get_user_by_id(rich_u["id"])["credit_balance"] < 500

    r_cont = c_rich.post(f"/api/v1/sections/{sec_r['id']}/continue", json={"draft_text": "前半段未完。"})
    assert r_cont.status_code == 200
    assert "前半段未完。" in r_cont.json()["data"]["merged_text"]

    # Redemption code generation & concurrent atomic redemption
    codes = storage.create_redemption_codes(1000, count=1, created_by=admin["email"], note="测试卡密")
    code = codes[0]["code"]
    with ThreadPoolExecutor(max_workers=6) as pool:
        def _try(_):
            try:
                return storage.redeem_code_atomic(zero_u["id"], code)
            except ValueError:
                return None
        results = list(pool.map(_try, range(6)))
    assert sum(1 for x in results if x is not None) == 1
    assert storage.get_user_by_id(zero_u["id"])["credit_balance"] == 1000

    # Project search & pagination with 105 projects
    for i in range(105):
        storage.create_project({"title": f"分页测试课题_{i:03d}", "words": 1000}, user_id=rich_u["id"])
    r_page = c_rich.get("/api/v1/projects?paginated=true&limit=20&offset=0")
    assert r_page.status_code == 200
    assert r_page.json()["data"]["total"] == 106
    assert len(r_page.json()["data"]["items"]) == 20
    r_search = c_rich.get("/api/v1/projects?paginated=true&q=分页测试课题_000")
    assert r_search.json()["data"]["total"] == 1
    assert r_search.json()["data"]["items"][0]["title"] == "分页测试课题_000"
