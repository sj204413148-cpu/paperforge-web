"""Regression tests for v2.6.3 audit hardening (BUG-001 through BUG-016)."""
from __future__ import annotations

import threading
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from paperforge import api, auth, crypto, docs_io, exporter, orchestrator, scholar, storage


# ------------------------------------------------------------------ BUG-001: Citation range integrity & order
def test_bug001_range_out_of_bounds_never_fabricates_and_preserves_order():
    proj = storage.create_project({"title": "范围引用完整性测试", "words": 1000})
    pid = proj["id"]
    storage.add_reference(pid, {"title": "Ref One", "authors": "A", "year": "2023", "selected": True})
    storage.add_reference(pid, {"title": "Ref Two", "authors": "B", "year": "2024", "selected": True})
    storage.add_reference(pid, {"title": "Ref Three", "authors": "C", "year": "2025", "selected": True})
    storage.replace_sections(pid, [
        {
            "level": 1,
            "heading": "一、绪论",
            "target_words": 300,
            "content": "已有研究[3, 1]与[1-3]以及越界组合[2, 99]和[1-99]。",
        }
    ])

    orchestrator.finalize_text(pid, auto_fix_terms=False)
    body = storage.list_sections(pid)[0]["content"]
    refs = storage.list_references(pid, selected_only=True)

    # [1-99] must be removed entirely rather than truncated into fabricated [1-3]
    assert body.count("[1-3]") == 1
    assert "[1-99]" not in body
    # [3, 1] appeared with Ref Three before Ref One, so Ref Three becomes [1] and Ref One becomes [2]
    assert "已有研究[1,2]" in body
    assert [r["title"] for r in refs] == ["Ref Three", "Ref One", "Ref Two"]


# ------------------------------------------------------------------ BUG-002 & BUG-007 & BUG-012 (backend)
def _enable_web_env(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DEPLOY_MODE", "web")
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(tmp_path / "web_data"))
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-for-v263-audit-0123456789")
    monkeypatch.setenv("KEY_ENCRYPTION_SECRET", "test-enc-key-for-v263-audit-0123456789")
    monkeypatch.setenv("ALLOW_SIGNUP", "true")
    monkeypatch.setenv("REQUIRE_EMAIL_VERIFICATION", "false")
    monkeypatch.setenv("REDIS_URL", "")
    storage.reset_engine()
    storage.init_db()


def test_bug002_token_version_invalidates_old_jwt_immediately(monkeypatch, tmp_path: Path):
    _enable_web_env(monkeypatch, tmp_path)
    with TestClient(api.app) as client:
        # Unauthenticated /meta reports authenticated=False (BUG-012)
        m0 = client.get("/api/v1/meta")
        assert m0.status_code == 200
        assert m0.json()["data"]["authenticated"] is False

        # Register user A
        r_reg = client.post("/api/v1/auth/register", json={
            "email": "alice_v263@example.com",
            "password": "OldPassword123!",
            "username": "Alice",
        })
        assert r_reg.status_code == 200
        old_token = r_reg.json()["data"]["access_token"]
        old_headers = {"Authorization": f"Bearer {old_token}"}

        # Authenticated /meta reports authenticated=True
        assert client.get("/api/v1/meta", headers=old_headers).json()["data"]["authenticated"] is True
        assert client.get("/api/v1/me", headers=old_headers).status_code == 200

        # Change password -> old Bearer JWT MUST immediately return 401; new session cookie stays valid
        r_chg = client.post("/api/v1/me/change-password", json={
            "old_password": "OldPassword123!",
            "new_password": "NewPassword456!",
        }, headers=old_headers)
        assert r_chg.status_code == 200
        assert client.get("/api/v1/me", headers=old_headers).status_code == 401
        assert client.get("/api/v1/me").status_code == 200

        # Save token from login with new password, then disable account via admin -> JWT returns 401
        r_login = client.post("/api/v1/auth/login", json={
            "email": "alice_v263@example.com",
            "password": "NewPassword456!",
        })
        assert r_login.status_code == 200
        new_token = r_login.json()["data"]["access_token"]
        user_id = r_login.json()["data"]["user"]["id"]
        storage.set_user_active(user_id, False)
        assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 401

        # Re-enable, reset password flow increments token_version too
        storage.set_user_active(user_id, True)
        r_login2 = client.post("/api/v1/auth/login", json={
            "email": "alice_v263@example.com",
            "password": "NewPassword456!",
        })
        tok2 = r_login2.json()["data"]["access_token"]
        code_hash = crypto.sha256_hex("alice_v263@example.com:reset_password:123456")
        storage.create_email_verification("alice_v263@example.com", "reset_password", code_hash, 600)
        r_rst = client.post("/api/v1/auth/reset-password", json={
            "email": "alice_v263@example.com",
            "email_code": "123456",
            "new_password": "ResetPassword789!",
        })
        assert r_rst.status_code == 200
        assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {tok2}"}).status_code == 401


def test_bug007_web_mode_post_config_returns_405(monkeypatch, tmp_path: Path):
    _enable_web_env(monkeypatch, tmp_path)
    admin_row = storage.create_user(
        "admin_v263@example.com", "Admin", crypto.hash_password("AdminPass123!"), role="admin"
    )
    tok = auth.create_access_token(auth._user_from_row(admin_row))
    with TestClient(api.app) as client:
        resp = client.post(
            "/api/v1/config",
            json={"llm_model": "gpt-4o"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert resp.status_code == 405


# ------------------------------------------------------------------ BUG-003: fix-terms & renumber locked during running job
def test_bug003_fix_terms_and_renumber_blocked_while_running():
    proj = storage.create_project({"title": "运行中锁测试", "words": 500})
    pid = proj["id"]
    storage.replace_sections(pid, [{"level": 1, "heading": "一、绪论", "target_words": 200, "content": "测试正文。"}])

    with TestClient(api.app) as client:
        storage.create_job(pid, "local", ["write"], {}, billing_mode="local", status="running")
        assert client.post(f"/api/v1/projects/{pid}/fix-terms").status_code == 409
        assert client.post(f"/api/v1/projects/{pid}/renumber").status_code == 409


# ------------------------------------------------------------------ BUG-004: real health probe
def test_bug004_health_endpoint_real_db_probe():
    with TestClient(api.app) as client:
        ok_resp = client.get("/api/v1/health")
        assert ok_resp.status_code == 200
        assert ok_resp.json()["data"]["db"] is True

        with patch.object(storage, "get_engine", side_effect=RuntimeError("db down")):
            fail_resp = client.get("/api/v1/health")
            assert fail_resp.status_code == 503
            assert fail_resp.json()["data"]["db"] is False


# ------------------------------------------------------------------ BUG-005: worker lease recovery
def test_bug005_recover_stale_jobs_respects_fresh_heartbeat():
    proj_alive = storage.create_project({"title": "活跃节点任务", "words": 500})
    proj_stale = storage.create_project({"title": "僵死节点任务", "words": 500})
    j_alive = storage.create_job(proj_alive["id"], "local", ["write"], {}, status="running")
    j_stale = storage.create_job(proj_stale["id"], "local", ["write"], {}, status="running")

    now = time.time()
    storage.update_job(j_alive["id"], worker_id="node-a:1", heartbeat_at=now)
    storage.update_job(j_stale["id"], worker_id="node-b:2", heartbeat_at=now - 600)

    recovered = storage.recover_stale_jobs(stale_seconds=120, force_all=False, worker_id="node-c:3")
    assert recovered == 1
    assert storage.get_job(j_alive["id"])["status"] == "running"
    assert storage.get_job(j_stale["id"])["status"] == "error"


# ------------------------------------------------------------------ BUG-008: inline PII scrubbing
def test_bug008_inline_pii_scrub_keeps_isbn():
    raw = "补充说明：我的姓名：陈小明，指导教师：王教授，参考书目 ISBN 9787111123456。"
    cleaned = docs_io.scrub_pii(raw)
    assert "陈小明" not in cleaned
    assert "王教授" not in cleaned
    assert "[已脱敏]" in cleaned
    assert "9787111123456" in cleaned


# ------------------------------------------------------------------ BUG-010: isolated missing_out list
def test_bug010_concurrent_exports_do_not_cross_contaminate_missing_figures(tmp_path: Path):
    proj_a = {"id": "pa", "title": "论文甲", "doc_type": "毕业初稿", "degree": "本科", "user_id": "local", "meta": {}}
    proj_b = {"id": "pb", "title": "论文乙", "doc_type": "毕业初稿", "degree": "本科", "user_id": "local", "meta": {}}
    sec_a = [{"level": 1, "heading": "一、绪论", "content": "![图A](figure://missing_a.png)"}]
    sec_b = [{"level": 1, "heading": "一、绪论", "content": "![图B](figure://missing_b.png)"}]
    miss_a: list[str] = []
    miss_b: list[str] = []

    def run_a():
        exporter.build_markdown(proj_a, sec_a, [], out_path=tmp_path / "a.md", missing_out=miss_a)

    def run_b():
        exporter.build_markdown(proj_b, sec_b, [], out_path=tmp_path / "b.md", missing_out=miss_b)

    t1, t2 = threading.Thread(target=run_a), threading.Thread(target=run_b)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert miss_a == ["图A"]
    assert miss_b == ["图B"]


# ------------------------------------------------------------------ BUG-013: SQL aggregate sum_job_credits
def test_bug013_sum_job_credits_beyond_200_rows():
    user = storage.create_user("ledger_v263@example.com", "LedgerUser", "pw_hash", initial_credits=10000)
    uid = user["id"]
    target_job = "job_target_263"
    # Insert 220 small deductions for target job + 10 noise rows for another job
    for i in range(220):
        storage.adjust_user_credits(uid, -10, f"call-{i}", job_id=target_job)
    for i in range(10):
        storage.adjust_user_credits(uid, -5, f"other-{i}", job_id="job_other")

    assert storage.sum_job_credits(uid, target_job) == 2200
    assert storage.sum_job_credits(uid, "job_other") == 50


# ------------------------------------------------------------------ BUG-016: garbage line filtering
def test_bug016_garbage_lines_filtered_with_count():
    raw = "### 无效垃圾行 12345\n---\n基于强化学习的动态调度算法研究\n***\n"
    fmt, items, ignored = scholar.parse_references_import_report(raw)
    assert fmt == "GB/T 7714 / 列表"
    assert ignored >= 3
    assert len(items) == 1
    assert items[0]["title"] == "基于强化学习的动态调度算法研究"
