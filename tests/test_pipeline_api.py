"""End-to-end API integration tests for both Mode B (external protocol) and Mode A (async runner)."""
from __future__ import annotations

import asyncio
import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from paperforge import llm, runner, scholar, storage
from paperforge.api import app


def test_mode_b_end_to_end_pipeline():
    client = TestClient(app)

    # Static Web UI served at /
    home = client.get("/")
    assert home.status_code == 200
    assert "文枢" in home.text

    # Create project
    r = client.post("/api/v1/projects", json={
        "title": "大语言模型驱动的文献综述质量评估",
        "doc_type": "文献综述",
        "degree": "硕士",
        "words": 3000,
        "material": "研究如何通过多智能体协作提升综述准确度与引用规范性。",
    })
    assert r.status_code == 200
    pid = r.json()["data"]["id"]

    # Upload .txt material (regression test for upload flow)
    up = client.post(
        f"/api/v1/projects/{pid}/uploads",
        files={"file": ("notes.txt", "补充材料：重点关注引用忠实度与术语一致性指标。".encode("utf-8"), "text/plain")},
    )
    assert up.status_code == 200
    assert up.json()["data"]["chars"] > 10

    # Stage 1: Plan prompt -> submit
    p_prompt = client.get(f"/api/v1/projects/{pid}/stages/plan/prompt")
    assert p_prompt.status_code == 200
    assert "大语言模型驱动的文献综述质量评估" in p_prompt.json()["data"]["prompt"]

    plan_payload = {
        "discipline": "图书情报学",
        "paradigm": "review",
        "gap": "现有研究缺乏对生成式综述跨章术语一致性的量化评估。",
        "innovations": ["构建多维引用与一致性评估框架"],
        "technical_route": ["界定范围", "文献梳理", "方法比较", "总结展望"],
        "glossary": [{"canonical": "引用忠实度", "variants": ["引文忠实性"], "definition": "引用表述与原文一致的程度"}],
        "invariants": ["只讨论公开学术数据库可核验文献"],
        "chapters": [
            {"level": 1, "heading": "一、引言", "words": 300, "intent": "背景与问题"},
            {"level": 1, "heading": "二、研究现状", "words": 500, "intent": "文献评述"},
        ],
    }
    assert client.post(f"/api/v1/projects/{pid}/stages/plan/submit", json=plan_payload).status_code == 200

    # Stage 2: Paste real references
    paste = client.post(f"/api/v1/projects/{pid}/references/paste", json={
        "text": (
            "张三. 学术综述自动生成方法综述[J]. 图书情报工作, 2024, 68(1): 10-20.\n"
            "李四. 引文忠实度评测框架研究[J]. 情报学报, 2025, 44(3): 55-66."
        ),
    })
    assert paste.status_code == 200
    assert paste.json()["data"]["added"] == 2

    # Stage 3: Fetch tasks alias -> merge alias (with variant, reversed cites [2] before [1], and invalid [99])
    tasks_r = client.get(f"/api/v1/projects/{pid}/tasks?group_size=2")
    assert tasks_r.status_code == 200
    assert tasks_r.json()["data"]["count"] == 1

    draft_md = (
        "### 一、引言\n"
        "近年来学术综述自动化工具快速发展，但其引文忠实性问题日益突出[2]。"
        "为了避免编造参考文献与跨章节口径冲突，系统必须依托可核验数据库并建立透明的质检与复核机制[99]。\n\n"
        "### 二、研究现状\n"
        "现有工作普遍围绕检索增强与多阶段流水线展开，在文献覆盖率与可读性方面取得了积极进展[1]。"
        "然而，跨章节术语一致性与引用顺序自动规整仍缺乏工程化支持，有待进一步系统验证。"
    )
    merge_r = client.post(f"/api/v1/projects/{pid}/merge", json={"results": [draft_md]})
    assert merge_r.status_code == 200
    assert merge_r.json()["data"]["filled"] == 2

    # Check quality detects variant, invalid citation [99], and non-sequential order
    q1 = client.get(f"/api/v1/projects/{pid}/quality").json()["data"]
    assert 99 in q1["bad_citations"]
    assert q1["non_sequential_citations"] is True
    assert any(i["type"] == "术语" for i in q1["issues"])

    # Stage 4: Review prompt -> submit
    rev_prompt = client.get(f"/api/v1/projects/{pid}/stages/review/prompt")
    assert rev_prompt.status_code == 200
    assert client.post(f"/api/v1/projects/{pid}/stages/review/submit", json={
        "verdict": "revise",
        "summary": "需统一术语并清理越界引用",
        "issues": [{"type": "术语", "section": "一、引言", "detail": "术语混用", "fix": "统一为引用忠实度", "severity": "warning"}],
    }).status_code == 200

    # Stage 5: Edit submit with revised section + abstract + auto_fix_terms
    edit_r = client.post(f"/api/v1/projects/{pid}/stages/edit/submit", json={
        "sections": {
            "一、引言": (
                "学术综述自动化工具需要兼顾生成效率与引用可核验性，其中引文忠实性是核心瓶颈之一[2]。"
                "依托公开学术数据库与多智能体分工机制，能够在结构规划、文献筛选和质量复核环节降低幻觉风险[99]。"
            ),
        },
        "abstract": {
            "abstract_zh": "本文综述了大语言模型驱动的文献综述质量评估方法。",
            "keywords_zh": "大语言模型；文献综述；引用忠实度",
            "abstract_en": "This review summarizes quality evaluation methods for LLM-driven literature reviews.",
            "keywords_en": "LLM; literature review; citation faithfulness",
        },
        "auto_fix_terms": True,
    })
    assert edit_r.status_code == 200

    q2 = client.get(f"/api/v1/projects/{pid}/quality").json()["data"]
    assert q2["bad_citations"] == []
    assert q2["non_sequential_citations"] is False
    assert not any(i["type"] == "术语" for i in q2["issues"])

    # Verify variant replaced and citations renumbered cleanly
    secs = client.get(f"/api/v1/projects/{pid}").json()["data"]["sections"]
    assert "引用忠实度" in secs[0]["content"]
    assert "引文忠实性" not in secs[0]["content"]
    assert "[1]" in secs[0]["content"]
    assert "[2]" in secs[1]["content"]

    # Export DOCX and MD & download
    for fmt in ("docx", "md"):
        ex = client.post(f"/api/v1/projects/{pid}/export", json={"format": fmt, "template": "通用"})
        assert ex.status_code == 200
        dl = client.get(ex.json()["data"]["download"])
        assert dl.status_code == 200
        assert len(dl.content) > 100


@pytest.mark.asyncio
async def test_mode_a_async_runner_end_to_end(monkeypatch):
    # Configure mock LLM endpoint (no real HTTP calls will occur)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/v1/config", json={
            "llm_base_url": "https://mock.local/v1",
            "llm_api_key": "sk-test-mock",
            "llm_model": "mock-model",
        })).status_code == 200

        async def fake_search_all(query, **kwargs):
            return [
                {
                    "title": f"Real Study for {query[:12]}",
                    "authors": "Alice Smith",
                    "source": "Journal of AI",
                    "year": "2025",
                    "doi": f"10.1000/{abs(hash(query)) % 100000}",
                    "abstract": "Empirical evaluation of multi-agent collaboration.",
                    "lang": "en",
                    "kind": "学术期刊",
                    "cites": 15,
                    "origin": "openalex",
                },
            ]

        async def fake_chat(self, messages, *, stage="write", json_mode=False, **kwargs):
            user_msg = messages[-1]["content"]
            if stage == "plan":
                content = json.dumps({
                    "discipline": "计算机科学",
                    "paradigm": "engineering",
                    "gap": "现有工具缺少跨章节动态术语一致性校验。",
                    "innovations": ["设计五阶段统一状态机与双模式协作协议"],
                    "technical_route": ["规划", "检索", "写作", "审稿", "统合"],
                    "glossary": [{"canonical": "状态机", "variants": ["状态引擎"], "definition": "管理阶段流转的控制器"}],
                    "invariants": ["所有参考文献必须来自检索入库记录"],
                    "chapters": [
                        {"level": 1, "heading": "一、绪论", "words": 300, "intent": "背景与目标"},
                        {"level": 1, "heading": "二、系统设计", "words": 400, "intent": "架构设计"},
                    ],
                }, ensure_ascii=False)
            elif stage == "literature":
                content = json.dumps({
                    "queries": ["multi-agent academic writing", "citation faithfulness"],
                    "keep_criteria": "有 DOI 且相关性高",
                    "drop_criteria": "非学术博客",
                }, ensure_ascii=False)
            elif stage == "write":
                headings = re.findall(r"^- (.+?)：约", user_msg, flags=re.M)
                blocks = []
                for h in headings:
                    blocks.append(
                        f"### {h}\n"
                        f"围绕「{h}」，本文采用状态引擎与真实文献驱动的写作流程进行设计[1]。"
                        f"每个分片任务均在相互独立的上下文中执行，从而避免长篇文本生成中常见的观点重复与术语漂移现象。"
                        f"此外，系统会在审稿阶段对引用编号与篇幅偏差进行统一核查，以确保输出结果具备可核验性。"
                    )
                content = "\n\n".join(blocks)
            elif stage == "review":
                content = json.dumps({
                    "verdict": "revise",
                    "summary": "整体结构合理，建议统一术语。",
                    "issues": [{
                        "type": "术语",
                        "section": "一、绪论",
                        "detail": "使用了非规范表述状态引擎",
                        "fix": "替换为状态机",
                        "severity": "warning",
                    }],
                }, ensure_ascii=False)
            elif stage == "edit" and json_mode:
                content = json.dumps({
                    "abstract_zh": "本文提出了一种通用的多智能体学术写作工作台。",
                    "keywords_zh": "多智能体；状态机；文献核验",
                    "abstract_en": "This paper presents a general-purpose multi-agent academic writing workbench.",
                    "keywords_en": "multi-agent; state machine; citation verification",
                }, ensure_ascii=False)
            else:
                content = (
                    "围绕「一、绪论」，本文基于统一的状态机与真实文献检索机制设计协作流水线[1]。"
                    "各阶段通过结构化数据契约交接，显著提升了长文写作过程中的一致性与可追踪性，"
                    "并通过确定性校验消除越界角标与重复段落，为学术初稿整理提供可靠支撑。"
                )
            return llm.LLMResult(
                content=content,
                model="mock-model",
                prompt_tokens=100,
                completion_tokens=80,
                total_tokens=180,
                latency_ms=5,
            )

        monkeypatch.setattr(scholar, "search_all", fake_search_all)
        monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_chat)

        pid = (await client.post("/api/v1/projects", json={
            "title": "通用多智能体协作写作系统研究",
            "degree": "本科",
            "words": 2000,
        })).json()["data"]["id"]

        run_resp = await client.post(f"/api/v1/projects/{pid}/run", json={
            "stages": ["plan", "literature", "write", "review", "edit"],
        })
        assert run_resp.status_code == 200

        job = runner.get_job(pid)
        assert job is not None
        task = runner.ACTIVE_TASKS.get(job["id"])
        assert task is not None
        await asyncio.wait_for(task, timeout=15.0)
        job = runner.get_job(pid)
        assert job is not None and job["status"] == "done", f"job failed: {job and job.get('error')}"

        detail = (await client.get(f"/api/v1/projects/{pid}")).json()["data"]
        assert detail["manifest"]["usage"]["calls"] >= 5
        assert detail["project"]["meta"]["abstract"]["abstract_zh"]
        assert all(st["status"] == "done" for st in detail["manifest"]["stages"] if st["key"] != "literature")
        assert len(detail["references"]) >= 1
        assert "状态机" in detail["sections"][0]["content"]
        assert "状态引擎" not in detail["sections"][0]["content"]

        ex = await client.post(f"/api/v1/projects/{pid}/export", json={"format": "docx"})
        assert ex.status_code == 200
        dl = await client.get(ex.json()["data"]["download"])
        assert dl.status_code == 200
        assert len(dl.content) > 500


def test_cnki_import_file_and_gbt7714_endpoint():
    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={
        "title": "知网规范导入与国标导出测试项目",
        "degree": "本科",
        "words": 5000,
    }).json()["data"]["id"]

    cnki_rw = (
        "RT Journal Article\n"
        "A1 张三; 李四;\n"
        "T1 基于大语言模型的高校文献检索教学实践\n"
        "JF 现代教育技术\n"
        "YR 2025\n"
        "IS 04\n"
        "OP 45-52\n"
        "AB 本文结合高校信息素养教学，验证了大语言模型在检索词构造中的作用。\n"
    ).encode("gb18030")

    imp = client.post(
        f"/api/v1/projects/{pid}/references/import-file",
        files={"file": ("cnki_export.txt", cnki_rw, "text/plain")},
    )
    assert imp.status_code == 200
    data = imp.json()["data"]
    assert data["format"] == "CNKI RefWorks"
    assert data["parsed"] == 1
    assert data["added"] == 1
    assert data["with_abstract"] == 1

    # Add an incomplete manual entry to test warnings audit
    assert client.post(f"/api/v1/projects/{pid}/references", json={
        "items": [{"title": "缺少必要著录项的待核验期刊论文", "kind": "学术期刊", "selected": True}],
    }).status_code == 200

    gbt = client.get(f"/api/v1/projects/{pid}/references/gbt7714?selected_only=true")
    assert gbt.status_code == 200
    gd = gbt.json()["data"]
    assert gd["count"] == 2
    assert "[1] 张三, 李四. 基于大语言模型的高校文献检索教学实践[J]. 现代教育技术, 2025(4): 45-52." in gd["text"]
    assert gd["items"][0]["warnings"] == []
    assert "缺作者" in gd["items"][1]["warnings"]
    assert "缺页码" in gd["items"][1]["warnings"]


def test_tongfang_cnki_end_to_end_import_to_docx():
    from io import BytesIO
    from docx import Document

    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={
        "title": "同方知网多格式文献导入与贵州师大Word导出复测",
        "doc_type": "毕业初稿",
        "degree": "本科",
        "words": 5000,
        "school_template": "贵州师范大学本科（理工农类）",
    }).json()["data"]["id"]

    # 1. Import GB18030 CNKI RefWorks file (journal + AD thesis)
    rw_bytes = (
        "SR 1\n"
        "RT Journal Article\n"
        "A1 李明; 王华;\n"
        "T1 面向本科毕业论文的知识图谱文献推荐方法\n"
        "JF 情报学报\n"
        "YR 2025\n"
        "VO 44\n"
        "IS 03\n"
        "OP 215-228\n"
        "AB 本文构建了融合引用关系的文献推荐模型。\n\n"
        "SR 2\n"
        "RT Dissertation/Thesis\n"
        "A1 赵静;\n"
        "T1 学术参考文献规范核验系统设计与实现\n"
        "AD 贵州师范大学;\n"
        "PP 贵阳\n"
        "YR 2024\n"
        "AB 设计并实现了一套支持GB/T 7714的核验平台。\n"
    ).encode("gb18030")
    imp = client.post(
        f"/api/v1/projects/{pid}/references/import-file",
        files={"file": ("tongfang_cnki.txt", rw_bytes, "text/plain")},
    )
    assert imp.status_code == 200
    assert imp.json()["data"]["added"] == 2
    assert imp.json()["data"]["with_abstract"] == 2

    # 2. Paste real-world CNKI GB/T 7714 variants (conference [C]//, [J/OL], newspaper [N])
    paste = client.post(
        f"/api/v1/projects/{pid}/references/paste",
        json={
            "text": (
                "序号\t题名\t作者\t来源\t发表时间\t数据库\n"
                "[1]李明, 王华. 面向本科毕业论文的知识图谱文献推荐方法[J]. 情报学报, 2025, 44(03): 215-228.\n"
                "[2]VASWANI A,SHAZEER N,PARMAR N,et al.Attention Is All You Need[C]//Proceedings of NeurIPS,2017:5998-6008.\n"
                "[3]钱伟. 学术大模型可控引用研究[J/OL].科研管理,1-12[2025-03-15].https://doi.org/10.19571/j.cnki.1000-2995.2025.001.\n"
                "[4]记者李. 数字学术评价改革持续深化[N].光明日报,2024-05-12(006).\n"
            ),
        },
    )
    assert paste.status_code == 200
    # Entry [1] deduplicates against RefWorks entry #1 -> only 3 new added
    assert paste.json()["data"]["added"] == 3

    refs = client.get(f"/api/v1/projects/{pid}/references?selected_only=true").json()["data"]
    assert len(refs) == 5
    # Verify real CNKI abstract is preserved into writer LLM context
    ctx = scholar.format_ref_context(refs)
    assert "融合引用关系的文献推荐模型" in ctx
    assert "GB/T 7714的核验平台" in ctx

    # 3. Verify GB/T 7714 endpoint formatting
    gbt = client.get(f"/api/v1/projects/{pid}/references/gbt7714?selected_only=true").json()["data"]
    assert gbt["count"] == 5
    assert "[1] 李明, 王华. 面向本科毕业论文的知识图谱文献推荐方法[J]. 情报学报, 2025, 44(3): 215-228." in gbt["text"]
    assert "[2] 赵静. 学术参考文献规范核验系统设计与实现[D]. 贵阳: 贵州师范大学, 2024." in gbt["text"]
    assert "[C]//Proceedings of NeurIPS, 2017: 5998-6008." in gbt["text"]
    assert "[J/OL]." in gbt["text"]
    assert "[N]. 光明日报, 2024-05-12(6)." in gbt["text"]

    # 4. Build outline, cite all 5 refs out of order, renumber, and export DOCX
    assert client.post(f"/api/v1/projects/{pid}/outline/default").status_code == 200
    secs = client.get(f"/api/v1/projects/{pid}").json()["data"]["sections"]
    assert client.patch(
        f"/api/v1/sections/{secs[0]['id']}",
        json={"content": "研究背景参考相关工作[5][3][1][2][4]，确保所有引用均来源可核验。"},
    ).status_code == 200
    assert client.post(f"/api/v1/projects/{pid}/renumber").status_code == 200

    ex = client.post(
        f"/api/v1/projects/{pid}/export",
        json={"format": "docx", "template": "贵州师范大学本科（理工农类）"},
    )
    assert ex.status_code == 200
    dl = client.get(ex.json()["data"]["download"])
    assert dl.status_code == 200

    doc = Document(BytesIO(dl.content))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "面向本科毕业论文的知识图谱文献推荐方法[J]. 情报学报, 2025, 44(3): 215-228." in full_text
    assert "学术参考文献规范核验系统设计与实现[D]. 贵阳: 贵州师范大学, 2024." in full_text
    assert "[C]//Proceedings of NeurIPS, 2017: 5998-6008." in full_text
    assert "学术大模型可控引用研究[J/OL]. 科研管理, 2025: 1-12." in full_text
    assert "数字学术评价改革持续深化[N]. 光明日报, 2024-05-12(6)." in full_text
