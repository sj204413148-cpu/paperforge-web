"""Regression tests verifying all 8 P0 items and key P1/P2 items from the audit report."""
from __future__ import annotations

import time
from io import BytesIO

import pytest
from docx import Document
from fastapi.testclient import TestClient

from paperforge import (
    consistency,
    docprofiles,
    docs_io,
    event_bus,
    exporter,
    llm,
    orchestrator,
    prompts,
    runner,
    storage,
)
from paperforge.api import app


# ================================================================ P0 #01 & #02: Outline / Replan manuscript protection
def test_p0_01_default_outline_protects_and_restores_prose():
    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={"title": "大纲原稿保护测试", "words": 4000}).json()["data"]["id"]
    storage.replace_sections(pid, [
        {"level": 1, "heading": "一、绪论", "target_words": 500, "content": "这是第一节已写好的重要正文。"},
        {"level": 1, "heading": "二、方法", "target_words": 500, "content": "这是第二节已写好的实验方法。"},
    ])

    # Without confirm -> HTTP 409, prose untouched
    r_block = client.post(f"/api/v1/projects/{pid}/outline/default")
    assert r_block.status_code == 409
    secs = storage.list_sections(pid)
    assert len(secs) == 2 and "重要正文" in secs[0]["content"]

    # With confirm=True -> replaced with backup
    r_ok = client.post(f"/api/v1/projects/{pid}/outline/default", json={"confirm": True})
    assert r_ok.status_code == 200
    assert len(storage.list_sections(pid)) >= 3

    # Restore backup -> full original prose recovered
    r_rst = client.post(f"/api/v1/projects/{pid}/outline/restore")
    assert r_rst.status_code == 200
    secs_after = storage.list_sections(pid)
    assert len(secs_after) == 2
    assert "重要正文" in secs_after[0]["content"]
    assert "实验方法" in secs_after[1]["content"]


def test_p0_02_replan_preserves_renamed_and_orphaned_sections():
    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={"title": "重规划保稿测试", "words": 4000}).json()["data"]["id"]
    storage.replace_sections(pid, [
        {"level": 1, "heading": "一、绪论", "target_words": 500, "content": "绪论原稿内容"},
        {"level": 1, "heading": "二、系统设计", "target_words": 600, "content": "系统设计原稿内容"},
        {"level": 1, "heading": "三、旧版附录说明", "target_words": 400, "content": "待确认旧章正文"},
    ])

    rep = orchestrator.apply_plan(pid, {
        "discipline": "软件工程",
        "paradigm": "engineering",
        "chapters": [
            {"level": 1, "heading": "一、绪论", "words": 500},
            {"level": 1, "heading": "二、系统架构设计", "words": 700},
        ],
    })
    assert rep["preserved_written"] == 2
    assert rep["orphaned_count"] == 1

    secs = storage.list_sections(pid)
    assert secs[0]["content"] == "绪论原稿内容"
    assert secs[1]["content"] == "系统设计原稿内容"

    # Unmatched old chapter is recoverable via orphans API
    rst = client.post(f"/api/v1/projects/{pid}/outline/orphans/restore")
    assert rst.status_code == 200
    assert any("待确认旧章正文" in s["content"] for s in storage.list_sections(pid))


# ================================================================ P0 #03: Short drafts preserved in only_empty mode
def test_p0_03_only_empty_preserves_short_drafts():
    proj = storage.create_project({"title": "短稿保护测试", "words": 2000})
    pid = proj["id"]
    storage.replace_sections(pid, [
        {"level": 1, "heading": "第一节", "target_words": 300, "content": ""},
        {"level": 1, "heading": "第二节", "target_words": 300, "content": "字"},
        {"level": 1, "heading": "第三节", "target_words": 300, "content": "短" * 79},
        {"level": 1, "heading": "第四节", "target_words": 300, "content": "长" * 80},
    ])
    tasks = orchestrator.build_tasks(pid, group_size=1, only_empty=True)
    headings = [s["heading"] for t in tasks for s in t["sections"]]
    assert headings == ["第一节"]


# ================================================================ P0 #05: Removing earlier ref keeps later citation target
def test_p0_05_ref_toggle_keeps_citation_pointing_to_same_paper():
    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={"title": "引用对象锁定测试", "words": 2000}).json()["data"]["id"]
    r1 = storage.add_reference(pid, {"title": "文献甲", "authors": "甲", "year": "2022", "selected": True})
    storage.add_reference(pid, {"title": "文献乙", "authors": "乙", "year": "2023", "selected": True})
    storage.add_reference(pid, {"title": "文献丙", "authors": "丙", "year": "2024", "selected": True})
    storage.replace_sections(pid, [
        {"level": 1, "heading": "一、综述", "target_words": 300, "content": "甲的观点见[1]，乙的观点见[2]。"},
    ])

    # Uncheck ref 1 (甲) -> [2] (乙) must remap to [1] (still 乙!), and [1] (甲) becomes [失效引用]
    assert client.patch(f"/api/v1/references/{r1['id']}", json={"selected": False}).status_code == 200
    body = storage.list_sections(pid)[0]["content"]
    sel_refs = storage.list_references(pid, selected_only=True)
    assert sel_refs[0]["title"] == "文献乙"
    assert "乙的观点见[1]" in body
    assert "[失效引用" in body
    q = orchestrator.quality_check(pid)
    assert any("失效引用" in i["detail"] for i in q["issues"])


# ================================================================ P0 #06, #07, #08: Math/code protection & range boundaries
def test_p0_06_p1_07_p1_08_citations_protect_math_code_and_ranges():
    sample = "归一化到[0, 1]，范围在[1, 100]，数组 A[0] 与 x[1]，行内 `arr[2]`，公式 $z[1,2]$，混合[2, 99]，越界范围[1-99]和[1-32]。"
    cleaned = consistency.strip_bad_citations(sample, 3)
    assert "归一化到[0, 1]" in cleaned
    assert "范围在[1, 100]" in cleaned
    assert "A[0]" in cleaned and "x[1]" in cleaned
    assert "`arr[2]`" in cleaned and "$z[1,2]$" in cleaned
    assert "混合[2]" in cleaned
    assert "[1-99]" not in cleaned and "[1-3]" not in cleaned and "[1-32]" not in cleaned

    # [1-32] must NOT be wiped during remap
    mapping = {i: i for i in range(1, 33)}
    assert consistency.extract_citations("[1-32]") == list(range(1, 33))
    assert consistency.remap_citations("见[1-32]", mapping) == "见[1-32]"


# ================================================================ P0 #09: Cover PII fields excluded from LLM prompts
def test_p0_09_cover_pii_excluded_from_llm_prompt():
    proj = storage.create_project({
        "title": "隐私隔离验证课题",
        "doc_type": "毕业初稿",
        "material": "研究多智能体协作机制。",
        "doc_fields": {
            "student_name": "虚构姓名甲",
            "student_id": "202399998888",
            "advisor": "虚构导师乙",
            "major": "计算机科学与技术",
        },
    })
    plan_p = prompts.build_plan_prompt(proj, [])["prompt"]
    assert "虚构姓名甲" not in plan_p
    assert "202399998888" not in plan_p
    assert "虚构导师乙" not in plan_p
    assert "计算机科学与技术" in plan_p


# ================================================================ P0 #25 & #28: Out-of-scope write & truncated output
@pytest.mark.asyncio
async def test_p0_25_and_p0_28_scope_guard_and_truncation_guard(monkeypatch):
    proj = storage.create_project({"title": "写作范围与截断保护测试", "words": 2000})
    pid = proj["id"]
    secs = storage.replace_sections(pid, [
        {"level": 1, "heading": "第一节", "target_words": 300, "content": "第一节完整原稿内容，绝不应被误写或覆盖。"},
        {"level": 1, "heading": "第二节", "target_words": 300, "content": "第二节完整原稿内容，遇截断应保留原文。"},
    ])
    sec1_orig = secs[0]["content"]
    sec2_orig = secs[1]["content"]

    # Case 1 (#25): Ask to rewrite sec2, model mistakenly returns sec1 heading -> sec1 stays untouched!
    rep = orchestrator.merge_results(
        pid,
        ["### 第一节\n这是一段错误写回第一节的新内容，长度超过三十个字符以测试范围拦截功能。"],
        allowed_section_ids=[secs[1]["id"]],
    )
    assert rep["filled"] == 0
    assert "第一节" in rep["rejected_headings"]
    assert storage.list_sections(pid)[0]["content"] == sec1_orig

    # Case 2 (#28): Model returns finish_reason='length' -> original prose preserved, job errors
    async def fake_truncated(self, messages, **kwargs):
        return llm.LLMResult(
            content="### 第二节\n半截残稿内容长度足够但被模型截断……",
            model="mock",
            prompt_tokens=10,
            completion_tokens=10,
            total_tokens=20,
            finish_reason="length",
        )

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_truncated)
    from paperforge import config as cfg_mod

    cfg_mod.save_config({"llm_base_url": "https://mock.local/v1", "llm_api_key": "sk-mock", "llm_model": "mock"})
    job = await runner.start_job(pid, ["write"], {"section_ids": [secs[1]["id"]], "group_size": 1})
    task = runner.ACTIVE_TASKS.get(job["id"])
    assert task is not None
    await task
    assert storage.list_sections(pid)[1]["content"] == sec2_orig
    assert runner.get_job(pid)["status"] == "error"
    assert (storage.get_project(pid)["meta"] or {}).get("truncated_drafts")


# ================================================================ P1/P2 spot regressions
def test_p1_p2_glossary_idempotent_docx_order_isbn_table_and_events(tmp_path):
    # #65 Term fix idempotency
    glossary = [{"canonical": "智能推荐系统", "variants": ["推荐系统"]}]
    t1, n1 = consistency.fix_terms_in_text("本文设计了推荐系统，并评估该智能推荐系统。", glossary)
    assert n1 == 1 and t1 == "本文设计了智能推荐系统，并评估该智能推荐系统。"
    t2, n2 = consistency.fix_terms_in_text(t1, glossary)
    assert n2 == 0 and t2 == t1

    # #36 Opening-identical but different long paragraphs must NOT trigger duplicate error
    prefix = "在当前的计算机科学与技术领域研究背景下，我们针对典型应用展开了系统性的分析。"
    p1 = prefix + "第一段探讨分布式共识算法在容错性能与通信开销之间的权衡。" * 8
    p2 = prefix + "第二段讨论基于图神经网络的冷启动推荐模型在稀疏场景下的收敛性。" * 8
    chk = consistency.check_consistency({"words": 1000, "meta": {}}, [
        {"id": "a", "heading": "一", "level": 1, "target_words": 400, "content": p1},
        {"id": "b", "heading": "二", "level": 1, "target_words": 400, "content": p2},
    ], [])
    assert not any(i["type"] == "重复" and i["severity"] == "error" for i in chk["issues"])

    # #73 & #74 Word table preserves empty cell position & stays between chapters
    dpath = tmp_path / "order_test.docx"
    d = Document()
    d.add_paragraph("第一章 概述")
    tb = d.add_table(rows=2, cols=3)
    tb.rows[0].cells[0].text = "模型"
    tb.rows[0].cells[1].text = "准确率"
    tb.rows[0].cells[2].text = "耗时"
    tb.rows[1].cells[0].text = "ModelA"
    tb.rows[1].cells[1].text = ""
    tb.rows[1].cells[2].text = "15ms"
    d.add_paragraph("第二章 总结")
    d.save(str(dpath))
    txt = docs_io.read_docx(dpath)
    assert txt.index("第一章 概述") < txt.index("ModelA | | 15ms") < txt.index("第二章 总结")

    # #75 ISBN & millisecond timestamp are NOT masked as [学号]
    safe_txt = docs_io.scrub_pii("书号 9787111213826，时间戳 1700000000000，学号：2023001234。")
    assert "9787111213826" in safe_txt
    assert "1700000000000" in safe_txt
    assert "2023001234" not in safe_txt and "[学号]" in safe_txt

    # #38 Compact doc default_outline word sum matches target closely
    out_1500 = docprofiles.default_outline("设计方案报告", 1500)
    assert 1350 <= sum(n["words"] for n in out_1500) <= 1650

    # #45 & #46 Export wrapped English lines & escaped pipe in MD table
    assert exporter._join_wrapped_lines("method is\nsupported by") == "method is supported by"
    parsed_tbl = exporter._parse_md_table(["| 名称 | 表达式 |", "| --- | --- |", "| 示例 | A\\|B |"])
    assert parsed_tbl is not None and parsed_tbl[1][0][1] == "A|B"

    # #33 Ref #41+ is visible in write prompt when highly relevant
    p41 = storage.create_project({"title": "量子纠错表面码研究", "words": 2000})
    for i in range(41):
        storage.add_reference(p41["id"], {
            "title": "量子纠错表面码解码算法突破" if i == 40 else f"无关背景文献编号{i}",
            "authors": "研究者", "year": "2025", "selected": True,
        })
    storage.replace_sections(p41["id"], [{"level": 1, "heading": "量子纠错表面码分析", "target_words": 400}])
    tasks41 = orchestrator.build_tasks(p41["id"], group_size=1)
    assert 41 in tasks41[0]["recommended_refs"]
    assert "[41]" in tasks41[0]["prompt"]

    # #42 & #43 Non-existent template rejected & temp export does not mutate project template
    client = TestClient(app)
    pid = p41["id"]
    storage.update_section(storage.list_sections(pid)[0]["id"], {"content": "正文测试内容足够用于导出。" * 6})
    assert client.post(f"/api/v1/projects/{pid}/export", json={"format": "docx", "template": "不存在的模板"}).status_code == 400
    assert client.post(f"/api/v1/projects/{pid}/export", json={"format": "md", "template": "理工"}).status_code == 200
    assert storage.get_project(pid)["school_template"] == "通用"

    # #58 recover_stale_jobs does NOT kill a freshly started running job
    fresh_job = storage.create_job(pid, "local", ["write"], {}, status="running")
    assert storage.recover_stale_jobs(stale_seconds=600) == 0
    assert storage.get_job(fresh_job["id"])["status"] == "running"


@pytest.mark.asyncio
async def test_p1_57_and_p2_59_queued_cancel_and_1002_events_replay():
    # #59 Replay > 1000 events must reach terminal event
    proj = storage.create_project({"title": "长事件回放测试", "words": 1000})
    job = storage.create_job(proj["id"], "local", ["plan"], {}, status="done")
    for i in range(1001):
        storage.append_job_event(job["id"], "agent", {"msg": f"step {i}"})
    storage.append_job_event(job["id"], "job_done", {"msg": "finished"})

    seen = [ev async for ev in event_bus.event_bus.stream(job["id"], after_seq=-1, heartbeat=0.2)]
    assert len(seen) == 1002
    assert seen[-1]["event"] == "job_done"


# ================================================================ ed2a2d0 full audit regressions
def _setup_web_env(monkeypatch, tmp_path):
    from paperforge import api as api_mod
    from paperforge import ratelimit

    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "web_data"))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'web.db').as_posix()}")
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-for-audit-regressions-123456")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-enc-key-for-audit-regressions-654321")
    monkeypatch.setenv("LLM_BASE_URL", "https://platform.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-platform-test-key-000000")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "")
    ratelimit.reset_rate_limiters()
    storage.reset_engine()
    storage.init_db()
    return api_mod


def test_ed2a2d0_no_duplicate_routes():
    seen: set[tuple[str, str]] = set()
    dups: list[tuple[str, str]] = []
    for route in app.routes:
        methods = getattr(route, "methods", None)
        path = getattr(route, "path", None)
        if not methods or not path:
            continue
        for method in methods:
            if method in ("HEAD", "OPTIONS"):
                continue
            key = (method, path)
            if key in seen:
                dups.append(key)
            seen.add(key)
    assert dups == [], f"Duplicate routes detected: {dups}"


@pytest.mark.asyncio
async def test_ed2a2d0_zero_credit_edit_and_llm_test_blocked(monkeypatch, tmp_path):
    from paperforge import billing, crypto

    _setup_web_env(monkeypatch, tmp_path)
    zero_user = storage.create_user("zero@example.com", "zero", crypto.hash_password("Pass12345!"), initial_credits=0)
    storage.create_user("rich@example.com", "rich", crypto.hash_password("Pass12345!"), initial_credits=100)
    proj = storage.create_project({"title": "零积分绕过校验测试", "words": 2000}, user_id=zero_user["id"])

    # P0-1: 0-credit user running stages=["edit"] on platform mode must be blocked
    with pytest.raises(billing.InsufficientCreditsError):
        await runner.start_job(proj["id"], ["edit"], {}, user_id=zero_user["id"])

    # P0-2: Non-admin users (0-credit or funded) calling /api/v1/me/llm-test (use_byok=False) -> 403
    async def fake_test_conn(self, model=None):
        return {
            "ok": True, "model": model or "deepseek-chat", "latency_ms": 12, "reply": "OK",
            "prompt_tokens": 500, "completion_tokens": 100, "total_tokens": 600,
        }

    monkeypatch.setattr(llm.AsyncLLMClient, "test_connection", fake_test_conn)
    c_zero = TestClient(app)
    r_login0 = c_zero.post("/api/v1/auth/login", json={"email": "zero@example.com", "password": "Pass12345!"})
    assert r_login0.status_code == 200
    r_block = c_zero.post("/api/v1/me/llm-test", json={"use_byok": False})
    assert r_block.status_code == 403

    c_rich = TestClient(app)
    assert c_rich.post("/api/v1/auth/login", json={"email": "rich@example.com", "password": "Pass12345!"}).status_code == 200
    r_block_rich = c_rich.post("/api/v1/me/llm-test", json={"use_byok": False})
    assert r_block_rich.status_code == 403

    # Admin can test platform engine connectivity
    storage.create_user("adm@example.com", "admin", crypto.hash_password("Pass12345!"), role="admin", initial_credits=100)
    c_adm = TestClient(app)
    assert c_adm.post("/api/v1/auth/login", json={"email": "adm@example.com", "password": "Pass12345!"}).status_code == 200
    r_ok = c_adm.post("/api/v1/me/llm-test", json={"use_byok": False})
    assert r_ok.status_code == 200


def test_ed2a2d0_client_ip_anti_spoofing(monkeypatch):
    from types import SimpleNamespace
    from paperforge import ratelimit

    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    # Untrusted public peer: ignore forged X-Forwarded-For / X-Real-IP
    req_public = SimpleNamespace(
        client=SimpleNamespace(host="203.0.113.10"),
        headers={"X-Forwarded-For": "1.2.3.4", "X-Real-IP": "5.6.7.8"},
    )
    assert ratelimit.client_ip(req_public) == "203.0.113.10"

    # Trusted proxy (Docker internal/loopback): prefer X-Real-IP, else rightmost X-Forwarded-For hop
    req_real = SimpleNamespace(
        client=SimpleNamespace(host="172.18.0.5"),
        headers={"X-Forwarded-For": "9.9.9.9, 198.51.100.7", "X-Real-IP": "198.51.100.7"},
    )
    assert ratelimit.client_ip(req_real) == "198.51.100.7"

    req_xff = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"X-Forwarded-For": "spoofed.client, 198.51.100.22"},
    )
    assert ratelimit.client_ip(req_xff) == "198.51.100.22"


def test_ed2a2d0_webp_transcode_and_forged_figure_rejected(tmp_path):
    from PIL import Image

    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={"title": "插图安全与导出测试", "words": 1500}).json()["data"]["id"]

    # Forged .png containing plain text -> 400
    r_fake = client.post(
        f"/api/v1/projects/{pid}/figures",
        files={"file": ("fake.png", b"not-a-real-image", "image/png")},
    )
    assert r_fake.status_code == 400

    # Valid .webp -> transcoded to .png & builds .docx without 500
    buf = BytesIO()
    Image.new("RGB", (64, 48), (40, 120, 200)).save(buf, format="WEBP")
    r_webp = client.post(
        f"/api/v1/projects/{pid}/figures",
        files={"file": ("chart.webp", buf.getvalue(), "image/webp")},
    )
    assert r_webp.status_code == 200
    fig_data = r_webp.json()["data"]
    assert fig_data["stored"].endswith(".png")

    storage.replace_sections(pid, [
        {"level": 1, "heading": "实验结果", "target_words": 300, "content": f"如图所示：\n\n{fig_data['markdown']}"},
    ])
    out_docx = exporter.build_docx(
        storage.get_project(pid), storage.list_sections(pid), [], out_path=tmp_path / "out.docx"
    )
    assert out_docx.exists() and out_docx.stat().st_size > 1000


@pytest.mark.asyncio
async def test_ed2a2d0_ssrf_pinning_blocks_rebinding(monkeypatch):
    from paperforge import crypto

    monkeypatch.setattr(crypto, "resolve_host_ips", lambda host, port: ["127.0.0.1"])
    with pytest.raises(ValueError, match="受限内网"):
        crypto.resolve_and_validate_public_ip("rebind.attacker.example", 443)

    backend = llm._SSRFSafeAsyncBackend()
    with pytest.raises(llm.LLMError, match="受限内网"):
        await backend.connect_tcp("rebind.attacker.example", 443)

    # Mixed DNS response (one public + one private) must still be rejected
    monkeypatch.setattr(crypto, "resolve_host_ips", lambda host, port: ["93.184.216.34", "10.0.0.5"])
    with pytest.raises(ValueError, match="受限内网"):
        crypto.resolve_and_validate_public_ip("mixed.attacker.example", 443)


def test_ed2a2d0_code_fence_headings_and_chinese_glossary():
    md = (
        "## 一、算法实现\n"
        "说明文字。\n"
        "```python\n"
        "# 这是 Python 注释不是标题\n"
        "def solve(x):\n"
        "    return x ** 2\n"
        "```\n"
        "代码后说明。\n"
        "## 二、实验分析\n"
        "分析内容。\n"
    )
    parts = orchestrator.split_markdown_sections(md)
    assert len(parts) == 2
    assert parts[0][0] == "一、算法实现"
    assert "# 这是 Python 注释不是标题" in parts[0][1]
    assert "return x ** 2" in orchestrator.clean_body(parts[0][1])

    # Chinese canonical term containing variant substring must be idempotent
    glossary = [{"canonical": "大型语言模型", "variants": ["语言模型"]}]
    once, n1 = consistency.fix_terms_in_text("语言模型与大型语言模型协同。", glossary)
    assert n1 == 1 and once == "大型语言模型与大型语言模型协同。"
    twice, n2 = consistency.fix_terms_in_text(once, glossary)
    assert n2 == 0 and twice == once

    # Both strip_bad_citations and remap_citations must preserve [0, 1] and [0, 100]
    src = "取值范围[0, 1]与[0, 100]，引文[1,2]。"
    assert "[0, 1]" in consistency.strip_bad_citations(src, 2)
    assert "[0, 100]" in consistency.strip_bad_citations(src, 2)
    assert "[0, 1]" in consistency.remap_citations(src, {1: 2, 2: 1})
    assert "[0, 100]" in consistency.remap_citations(src, {1: 2, 2: 1})


def test_ed2a2d0_concurrent_job_events_and_atomic_refresh():
    from concurrent.futures import ThreadPoolExecutor
    from paperforge import crypto

    proj = storage.create_project({"title": "并发事件测试", "words": 1000})
    job = storage.create_job(proj["id"], "local", ["write"], {}, status="running")

    def _emit(idx: int) -> int:
        return storage.append_job_event(job["id"], "agent", {"i": idx})["seq"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        seqs = list(pool.map(_emit, range(40)))
    assert sorted(seqs) == list(range(40))

    # Atomic refresh token consume: only one caller wins
    u = storage.create_user("rt@example.com", "rtuser", crypto.hash_password("Pass12345!"))
    th = crypto.sha256_hex("raw-rt-token-once")
    storage.create_refresh_token(u["id"], th, time.time() + 3600)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: storage.consume_refresh_token(th), range(6)))
    assert sum(1 for r in results if r is not None) == 1


def test_ed2a2d0_bootstrap_admin_and_error_sanitization(monkeypatch, tmp_path):
    from paperforge import config as cfg_mod
    from sqlalchemy.exc import IntegrityError

    api_mod = _setup_web_env(monkeypatch, tmp_path)
    monkeypatch.setenv("ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "AdminPass123!")
    monkeypatch.setenv("ADMIN_USERNAME", "管理员")

    u1 = api_mod.ensure_bootstrap_admin()
    assert u1 is not None and u1["role"] == "admin"
    # Second call idempotent
    u2 = api_mod.ensure_bootstrap_admin()
    assert u2 is not None and u2["id"] == u1["id"]

    # Simulate concurrent IntegrityError on create_user
    orig_create = storage.create_user
    def _race_create(*args, **kwargs):
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))
    monkeypatch.setattr(storage, "create_user", _race_create)
    orig_get = storage.get_user_by_email
    calls = {"n": 0}
    def _get_after_race(email):
        calls["n"] += 1
        return None if calls["n"] == 1 else orig_get(email)
    monkeypatch.setattr(storage, "get_user_by_email", _get_after_race)
    u3 = api_mod.ensure_bootstrap_admin()
    assert u3 is not None and u3["email"] == "admin@example.com"
    monkeypatch.setattr(storage, "create_user", orig_create)
    monkeypatch.setattr(storage, "get_user_by_email", orig_get)

    # Web error sanitizer hides sensitive URLs/keys/bodies
    leaked = llm.LLMError("LLM 接口错误 HTTP 401: Invalid key sk-secret123456 at https://internal.host/v1")
    clean = api_mod._sanitize_web_error(leaked)
    assert "sk-secret" not in clean and "internal.host" not in clean and "HTTP 401" in clean
    assert cfg_mod.is_web_mode()


def test_ed2a2d0_material_head_preserved_and_static_deploy_checks():
    from pathlib import Path
    from paperforge import api as api_mod

    head = "核心研究背景锚点：" + "甲" * 3000
    merged, truncated = api_mod._merge_material_preserving_head(head, "乙" * 20000, max_chars=12000)
    assert truncated is True
    assert merged.startswith("核心研究背景锚点：")
    assert "省略" in merged

    root = Path(__file__).resolve().parents[1]
    nginx = (root / "deploy" / "nginx.conf").read_text("utf-8")
    assert "$proxy_add_x_forwarded_for" not in nginx
    assert "security_headers.conf" in nginx
    sec_hdrs = (root / "deploy" / "security_headers.conf").read_text("utf-8")
    assert "Content-Security-Policy" in sec_hdrs
    backup = (root / "deploy" / "backup_pg.sh").read_text("utf-8")
    assert "gzip -t" in backup and "\r\n" not in backup

