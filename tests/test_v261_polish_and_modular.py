"""Regression tests for v2.6.1 UX bug fixes, modular architecture, and engineering gates."""
from __future__ import annotations

import json
import shutil
import subprocess
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient
from lxml import etree
from PIL import Image

from paperforge import crypto, exporter, llm, omml, storage
from paperforge.api import app

ROOT = Path(__file__).resolve().parents[1]


# ================================================================ 1. LCS Line Diff & Inline Code Protection (JS)
def test_v261_js_lcs_diff_and_inline_code_preview():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")

    script = r"""
const fs = require('fs');
const vm = require('vm');
const win = {};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), { window: win });
const U = win.WenshuUtils;

// 1) Inserting a line at the top must keep all subsequent unchanged lines as 'eq'
const oldText = ['第一行不变', '第二行不变', '第三行不变', '第四行不变'].join('\n');
const newText = ['顶部新增段落', '第一行不变', '第二行不变', '第三行不变', '第四行不变'].join('\n');
const diff = U.computeLineDiff(oldText, newText);
const eqLines = diff.filter(r => r.type === 'eq').map(r => r.text);
const addLines = diff.filter(r => r.type === 'add').map(r => r.text);
const delLines = diff.filter(r => r.type === 'del');

// 2) Inline code containing [1] and * must NOT be corrupted with <button> or <em>
const md = '正常引文[1]，行内代码 `arr[1]` 与 `a * b * c`，以及普通 *斜体*。';
const html = U.renderPaperPreview(md, 'p1');

console.log(JSON.stringify({ eqLines, addLines, delCount: delLines.length, html }));
"""
    proc = subprocess.run(
        [node, "-e", script, str(ROOT / "web" / "js" / "utils.js")],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout.strip())
    assert out["delCount"] == 0
    assert out["addLines"] == ["顶部新增段落"]
    assert out["eqLines"] == ["第一行不变", "第二行不变", "第三行不变", "第四行不变"]
    assert "<code>arr[1]</code>" in out["html"]
    assert "<code>a * b * c</code>" in out["html"]
    assert "<em>斜体</em>" in out["html"]
    assert out["html"].count('class="pv-cite"') == 1


# ================================================================ 2. No-DOI -> DOI merge & enrichment
def test_v261_ref_merge_no_doi_then_with_doi():
    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={"title": "先无DOI后补DOI合并测试", "words": 2000}).json()["data"]["id"]

    # First import: NO DOI
    r1 = client.post(f"/api/v1/projects/{pid}/references/paste", json={
        "text": "Vaswani A, Shazeer N. Attention Is All You Need[C]//Advances in Neural Information Processing Systems, 2017: 5998-6008.",
    })
    assert r1.status_code == 200 and r1.json()["data"]["added"] == 1

    # Second import: SAME paper WITH DOI & abstract -> MUST enrich instead of duplicating!
    r2 = client.post(f"/api/v1/projects/{pid}/references/paste", json={
        "text": (
            "RT Conference Proceedings\n"
            "T1 Attention Is All You Need\n"
            "A1 Vaswani A; Shazeer N;\n"
            "YR 2017\n"
            "DO 10.48550/arXiv.1706.03762\n"
            "AB The dominant sequence transduction models are based on complex recurrent or convolutional neural networks.\n"
        ),
    })
    assert r2.status_code == 200
    d2 = r2.json()["data"]
    assert d2["added"] == 0
    assert d2["updated"] == 1
    refs = storage.list_references(pid)
    assert len(refs) == 1
    assert refs[0]["doi"] == "10.48550/arXiv.1706.03762"
    assert "dominant sequence transduction" in refs[0]["abstract"]


# ================================================================ 3. OMML \begin{cases} piecewise function
def test_v261_omml_cases_piecewise_and_docx(tmp_path):
    latex = r"f(x) = \begin{cases} 1, & x \ge 0 \\ 0, & x < 0 \end{cases}"
    el = omml.latex_to_omml(latex)
    xml = etree.tostring(el, encoding="unicode")
    assert "<m:d>" in xml and 'm:val="{"' in xml
    assert "<m:m>" in xml and "<m:mPr>" in xml
    assert "≥" in xml and r"\ge" not in xml and r"\begin{cases}" not in xml

    proj = storage.create_project({"title": "分段函数OMML测试", "words": 1500})
    storage.replace_sections(proj["id"], [
        {"level": 1, "heading": "一、激活函数", "target_words": 300, "content": f"$$\n{latex}\n$$"},
    ])
    out = exporter.build_docx(storage.get_project(proj["id"]), storage.list_sections(proj["id"]), [], out_path=tmp_path / "cases.docx")
    body_xml = Document(str(out)).element.body.xml
    assert "oMath" in body_xml and "<m:m>" in body_xml and "≥" in body_xml


# ================================================================ 4. Markdown figure base64 & md_zip archive
def test_v261_markdown_base64_and_zip_figures():
    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={"title": "Markdown图文导出测试", "words": 1500}).json()["data"]["id"]

    buf = BytesIO()
    Image.new("RGB", (32, 32), (30, 144, 255)).save(buf, format="PNG")
    up = client.post(
        f"/api/v1/projects/{pid}/figures?caption=测试图",
        files={"file": ("fig.png", buf.getvalue(), "image/png")},
    )
    assert up.status_code == 200
    fig_md = up.json()["data"]["markdown"]
    stored = up.json()["data"]["stored"]

    storage.replace_sections(pid, [
        {"level": 1, "heading": "实验", "target_words": 300, "content": f"如图：\n\n{fig_md}\n\n结束。"},
    ])

    # Default .md embeds base64 data URI (zero broken figure:// links)
    r_md = client.post(f"/api/v1/projects/{pid}/export", json={"format": "md"})
    assert r_md.status_code == 200
    md_text = client.get(r_md.json()["data"]["download"]).text
    assert "figure://" not in md_text
    assert "data:image/png;base64," in md_text

    # md_zip bundles ./figures/<stored> relative link + actual image inside archive
    r_zip = client.post(f"/api/v1/projects/{pid}/export", json={"format": "md_zip"})
    assert r_zip.status_code == 200
    dl_zip = client.get(r_zip.json()["data"]["download"])
    assert dl_zip.status_code == 200
    with zipfile.ZipFile(BytesIO(dl_zip.content)) as zf:
        names = zf.namelist()
        md_entries = [n for n in names if n.endswith(".md")]
        assert len(md_entries) == 1
        assert f"figures/{stored}" in names
        inner_md = zf.read(md_entries[0]).decode("utf-8")
        assert f"./figures/{stored}" in inner_md
        assert "figure://" not in inner_md


# ================================================================ 5. Async DNS pinning (non-blocking)
@pytest.mark.asyncio
async def test_v261_ssrf_backend_uses_async_to_thread(monkeypatch):
    called = {"to_thread": False}
    orig_to_thread = llm.asyncio.to_thread

    async def spy_to_thread(func, *args, **kwargs):
        called["to_thread"] = True
        return await orig_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(llm.asyncio, "to_thread", spy_to_thread)
    monkeypatch.setattr(crypto, "resolve_host_ips", lambda host, port: ["127.0.0.1"])
    backend = llm._SSRFSafeAsyncBackend()
    with pytest.raises(llm.LLMError, match="受限内网"):
        await backend.connect_tcp("rebind.test.example", 443)
    assert called["to_thread"] is True


# ================================================================ 6. Modularity & engineering config gates
def test_v261_modularity_size_gates_and_configs():
    for rel, max_lines in [
        ("src/paperforge/api.py", 350),
        ("src/paperforge/storage.py", 1100),
        ("src/paperforge/scholar.py", 800),
        ("web/js/app.js", 1700),
    ]:
        cnt = len((ROOT / rel).read_text("utf-8").splitlines())
        assert cnt <= max_lines, f"{rel} has {cnt} lines (limit {max_lines})"

    assert "Pillow" in (ROOT / "requirements.txt").read_text("utf-8")
    env_ex = (ROOT / ".env.web.example").read_text("utf-8")
    assert "TRUST_PROXY_HEADERS" in env_ex and "PAPERFORGE_DATA_DIR" in env_ex
    assert (ROOT / ".github" / "workflows" / "ci.yml").exists()
    assert "10001:10001" in (ROOT / "deploy" / "DEPLOY.md").read_text("utf-8")
    # Ensure SSE single-flight refreshSession & keepalive exist in app.js
    app_js = (ROOT / "web" / "js" / "app.js").read_text("utf-8")
    assert "function refreshSession()" in app_js
    assert "sseKeepaliveTimer" in app_js
