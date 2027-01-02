"""Comprehensive tests for v2.5 P0/P1/P2 upgrades."""
from __future__ import annotations

import base64
import importlib
import inspect
import time
from io import BytesIO

import httpx
import pytest
from docx import Document
from docx.shared import Cm, Pt
from fastapi.testclient import TestClient

from paperforge import api as api_mod
from paperforge import auth, billing, config, crypto, llm, mailer, ratelimit, runner, storage, templates
from paperforge.api import app

# Minimal 1x1 valid PNG bytes
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _setup_web_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'v25.db').as_posix()}")
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-v25-1234567890-abcdef")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-fernet-key-v25-1234567890-abcdef")
    monkeypatch.setenv("ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "AdminPass123!")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-platform-test")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    monkeypatch.setenv("MIN_START_CREDITS", "500")
    monkeypatch.setenv("INITIAL_USER_CREDITS", "10000")
    storage.reset_engine()
    storage.init_db()
    ratelimit.reset_rate_limiters()
    api_mod.ensure_bootstrap_admin()


def test_reset_password_change_password_ban_and_cleanup(monkeypatch, tmp_path):
    _setup_web_env(monkeypatch, tmp_path)
    sent_codes: dict[str, str] = {}

    async def fake_send(to_email: str, code: str, ttl_minutes: int = 10, purpose: str = "register"):
        sent_codes[f"{purpose}:{to_email}"] = code

    monkeypatch.setattr(mailer, "send_verification_email", fake_send)

    admin_c = TestClient(app)
    assert admin_c.post("/api/v1/auth/login", json={"email": "admin@example.com", "password": "AdminPass123!"}).status_code == 200

    # Register normal user
    u_c = TestClient(app)
    assert u_c.post("/api/v1/auth/send-code", json={"email": "stu@example.com", "purpose": "register"}).status_code == 200
    reg = u_c.post("/api/v1/auth/register", json={
        "email": "stu@example.com",
        "username": "测试同学",
        "email_code": sent_codes["register:stu@example.com"],
        "password": "OldPassword1!",
    })
    assert reg.status_code == 200
    uid = reg.json()["data"]["user"]["id"]

    # Create PAT token for testing ban revocation
    pat = u_c.post("/api/v1/me/tokens", json={"name": "cli"}).json()["data"]["token"]

    # Unknown email reset must not reveal existence
    unk = u_c.post("/api/v1/auth/send-code", json={"email": "nobody@example.com", "purpose": "reset_password"})
    assert unk.status_code == 200
    assert unk.json()["data"]["sent"] is True
    assert "reset_password:nobody@example.com" not in sent_codes

    # Real user password reset
    assert u_c.post("/api/v1/auth/send-code", json={"email": "stu@example.com", "purpose": "reset_password"}).status_code == 200
    rst = u_c.post("/api/v1/auth/reset-password", json={
        "email": "stu@example.com",
        "email_code": sent_codes["reset_password:stu@example.com"],
        "new_password": "NewPassword2!",
    })
    assert rst.status_code == 200
    assert u_c.post("/api/v1/auth/login", json={"email": "stu@example.com", "password": "OldPassword1!"}).status_code == 401
    assert u_c.post("/api/v1/auth/login", json={"email": "stu@example.com", "password": "NewPassword2!"}).status_code == 200

    # Change password while logged in
    assert u_c.post("/api/v1/me/change-password", json={"old_password": "wrong", "new_password": "ThirdPassword3!"}).status_code == 400
    assert u_c.post("/api/v1/me/change-password", json={"old_password": "NewPassword2!", "new_password": "ThirdPassword3!"}).status_code == 200

    # Admin cannot ban self
    admin_me = admin_c.get("/api/v1/me").json()["data"]["user"]["id"]
    assert admin_c.patch(f"/api/v1/admin/users/{admin_me}/status", json={"is_active": False}).status_code == 400

    # Ban user -> PAT and login blocked
    assert admin_c.patch(f"/api/v1/admin/users/{uid}/status", json={"is_active": False}).status_code == 200
    assert TestClient(app).get("/api/v1/me", headers={"Authorization": f"Bearer {pat}"}).status_code == 401
    assert u_c.post("/api/v1/auth/login", json={"email": "stu@example.com", "password": "ThirdPassword3!"}).status_code == 403

    # Re-enable user
    assert admin_c.patch(f"/api/v1/admin/users/{uid}/status", json={"is_active": True}).status_code == 200
    assert u_c.post("/api/v1/auth/login", json={"email": "stu@example.com", "password": "ThirdPassword3!"}).status_code == 200

    # Cleanup endpoint succeeds
    cl = admin_c.post("/api/v1/admin/cleanup?days=30&export_days=7")
    assert cl.status_code == 200
    assert set(cl.json()["data"].keys()) >= {"refresh_tokens", "email_verifications", "job_events", "old_exports"}


def test_llm_no_redirects_and_test_connection(monkeypatch):
    # Ensure AsyncLLMClient explicitly disables HTTP redirects (prevents SSRF via 302)
    src = inspect.getsource(llm.AsyncLLMClient.chat)
    assert "follow_redirects=False" in src

    async def fake_chat(self, messages, **kwargs):
        return llm.LLMResult(content="OK", model="mock-chat", prompt_tokens=3, completion_tokens=1, total_tokens=4, latency_ms=12)

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_chat)

    client = TestClient(app)
    res = client.post("/api/v1/me/llm-test", json={
        "use_byok": True,
        "base_url": "https://mock.local/v1",
        "api_key": "sk-test",
        "llm_model": "mock-chat",
    })
    assert res.status_code == 200
    assert res.json()["data"]["ok"] is True
    assert res.json()["data"]["model"] == "mock-chat"


def test_section_revisions_reference_edit_and_estimate():
    client = TestClient(app)
    pid = client.post("/api/v1/projects", json={
        "title": "历史版本与文献在线编辑测试课题",
        "degree": "本科",
        "words": 6000,
    }).json()["data"]["id"]

    # Estimate cost before run
    est = client.post(f"/api/v1/projects/{pid}/estimate", json={"stages": ["plan", "write", "review"]})
    assert est.status_code == 200
    assert est.json()["data"]["estimated_tokens_max"] > est.json()["data"]["estimated_tokens_min"] > 0

    # Outline & section edits create revision snapshots
    assert client.post(f"/api/v1/projects/{pid}/outline/default").status_code == 200
    sid = client.get(f"/api/v1/projects/{pid}").json()["data"]["sections"][0]["id"]
    v1 = "第一版正文内容足够长以触发自动快照保存机制，用于验证章节历史版本回滚能力。"
    v2 = "第二版正文内容已大幅改写，用来测试恢复第一版后当前内容也会被自动备份。"
    assert client.patch(f"/api/v1/sections/{sid}", json={"content": v1}).status_code == 200
    assert client.patch(f"/api/v1/sections/{sid}", json={"content": v2}).status_code == 200

    revs = client.get(f"/api/v1/sections/{sid}/revisions").json()["data"]
    assert len(revs) >= 1
    assert any(r["content"] == v1 for r in revs)

    v1_rev = next(r for r in revs if r["content"] == v1)
    rst = client.post(f"/api/v1/sections/{sid}/revisions/{v1_rev['id']}/restore")
    assert rst.status_code == 200
    assert rst.json()["data"]["content"] == v1

    revs_after = client.get(f"/api/v1/sections/{sid}/revisions").json()["data"]
    assert any(r["reason"] == "before_restore" and r["content"] == v2 for r in revs_after)

    # Reference online edit normalizes DOI and leading-zero issue
    ref = client.post(f"/api/v1/projects/{pid}/references", json={
        "items": [{"title": "待补全页码期刊论文", "kind": "学术期刊", "year": "2024"}],
    }).json()["data"]["items"][0]
    upd = client.patch(f"/api/v1/references/{ref['id']}", json={
        "authors": "张三, 李四",
        "source": "计算机科学",
        "issue": "05",
        "pages": "10-18",
        "doi": "https://doi.org/10.1234/test.2024.05.",
    })
    assert upd.status_code == 200
    d = upd.json()["data"]
    assert d["issue"] == "5"
    assert d["pages"] == "10-18"
    assert d["doi"] == "10.1234/test.2024.05"


def test_figure_upload_isolation_latex_codeblock_docx_and_template_extract(monkeypatch, tmp_path):
    _setup_web_env(monkeypatch, tmp_path)
    sent_codes: dict[str, str] = {}

    async def fake_send(to_email: str, code: str, ttl_minutes: int = 10, purpose: str = "register"):
        sent_codes[to_email] = code

    monkeypatch.setattr(mailer, "send_verification_email", fake_send)

    # Register Alice & Bob
    alice = TestClient(app)
    alice.post("/api/v1/auth/send-code", json={"email": "alice@example.com", "purpose": "register"})
    alice.post("/api/v1/auth/register", json={"email": "alice@example.com", "email_code": sent_codes["alice@example.com"], "password": "Password1!"})

    bob = TestClient(app)
    bob.post("/api/v1/auth/send-code", json={"email": "bob@example.com", "purpose": "register"})
    bob.post("/api/v1/auth/register", json={"email": "bob@example.com", "email_code": sent_codes["bob@example.com"], "password": "Password1!"})

    pid = alice.post("/api/v1/projects", json={"title": "插图公式与代码导出验证", "degree": "本科", "words": 3000}).json()["data"]["id"]
    assert alice.post(f"/api/v1/projects/{pid}/outline/default").status_code == 200

    # Upload PNG figure
    up = alice.post(
        f"/api/v1/projects/{pid}/figures?caption=系统架构图",
        files={"file": ("arch.png", _TINY_PNG, "image/png")},
    )
    assert up.status_code == 200
    fig_data = up.json()["data"]
    assert fig_data["markdown"].startswith("![系统架构图](figure://")

    # Alice can fetch, Bob gets 404 (IDOR isolation)
    assert alice.get(fig_data["url"]).status_code == 200
    assert bob.get(fig_data["url"]).status_code == 404

    # Write content with figure://, LaTeX inline & block equation, and fenced code block
    sid = alice.get(f"/api/v1/projects/{pid}").json()["data"]["sections"][0]["id"]
    body = (
        "模型损失函数满足 $L = \\alpha x^2 + \\beta_1$ 且收敛稳定，价格约为 $100。\n\n"
        "$$\n\\frac{a}{b} = \\sum_{i=1}^{n} x_i^2 \\leq \\infty\n$$\n\n"
        f"{fig_data['markdown']}\n\n"
        "```python\ndef hello():\n    return 'ok'\n```"
    )
    assert alice.patch(f"/api/v1/sections/{sid}", json={"content": body}).status_code == 200

    # Export DOCX and verify embedded image, equation auto-number, inline math, and code block
    ex = alice.post(f"/api/v1/projects/{pid}/export", json={"format": "docx", "template": "通用"})
    assert ex.status_code == 200
    dl = alice.get(ex.json()["data"]["download"])
    assert dl.status_code == 200

    doc = Document(BytesIO(dl.content))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    all_table_text = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    body_xml = doc.element.body.xml
    assert "图 1-1 系统架构图" in all_text
    assert len(doc.inline_shapes) >= 1
    assert "def hello():" in all_text
    assert "oMath" in body_xml and "<m:f>" in body_xml and "<m:nary>" in body_xml
    assert "≤" in body_xml and "∑" in body_xml and "(1-1)" in all_table_text
    assert "α" in body_xml and "$100" in all_text

    # Build a synthetic sample .docx and verify extract-docx API
    sample = Document()
    sec = sample.sections[0]
    sec.top_margin = Cm(2.8)
    sec.bottom_margin = Cm(2.4)
    sec.left_margin = Cm(3.2)
    sec.right_margin = Cm(2.2)
    sample.styles["Normal"].font.size = Pt(11)
    p = sample.add_paragraph("这是一段用于测试样例文档格式提取功能的长正文内容，长度超过十二个字。")
    p.paragraph_format.line_spacing = 1.6
    p.paragraph_format.first_line_indent = Pt(22)
    buf = BytesIO()
    sample.save(buf)

    ext = alice.post(
        "/api/v1/templates/extract-docx",
        files={"file": ("my_school.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert ext.status_code == 200
    td = ext.json()["data"]
    assert abs(td["margin_top_cm"] - 2.8) < 0.1
    assert abs(td["margin_left_cm"] - 3.2) < 0.1
    assert abs(td["line"] - 1.6) < 0.05
    assert "页边距" in td["extracted_fields"]


@pytest.mark.asyncio
async def test_low_balance_serial_write_stops_on_quota(monkeypatch, tmp_path):
    _setup_web_env(monkeypatch, tmp_path)
    monkeypatch.setenv("MIN_START_CREDITS", "100")

    user = storage.create_user("low@example.com", "low", crypto.hash_password("Pass12345!"), initial_credits=150)
    proj = storage.create_project({"title": "低余额防超扣测试", "words": 2000}, user_id=user["id"])
    storage.replace_sections(proj["id"], [
        {"level": 1, "heading": "一、引言", "target_words": 300, "content": ""},
        {"level": 1, "heading": "二、方法", "target_words": 300, "content": ""},
    ])

    call_count = 0

    async def fake_chat(self, messages, **kwargs):
        nonlocal call_count
        call_count += 1
        return llm.LLMResult(
            content="### 一、引言\n这是一段足够长的测试正文内容，用于验证低余额顺序单并发写作机制生效并及时中止后续扣费。",
            model="deepseek-chat",
            prompt_tokens=100000,
            completion_tokens=100000,
            total_tokens=200000,
            latency_ms=10,
        )

    monkeypatch.setattr(llm.AsyncLLMClient, "chat", fake_chat)

    job = await runner.start_job(proj["id"], ["write"], {"group_size": 1}, user_id=user["id"])
    task = runner.ACTIVE_TASKS.get(job["id"])
    assert task is not None
    await task

    # Serial mode stops right after the 1st slice exhausts quota (must NOT call 2nd slice)
    assert call_count == 1
    finished = runner.get_job(proj["id"])
    assert finished is not None and finished["status"] == "error"
