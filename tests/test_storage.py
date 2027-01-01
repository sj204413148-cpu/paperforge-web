"""Tests for SQLite storage layer, uploads regression, path security, and PII scrubbing."""
from __future__ import annotations

import pytest

from paperforge import config, docs_io, storage


def test_project_crud_and_cascade_delete():
    proj = storage.create_project({
        "title": "跨学科知识图谱演化研究",
        "doc_type": "毕业初稿",
        "degree": "硕士",
        "words": 20000,
        "material": "初步思路",
        "doc_fields": {"major": "情报学", "advisor": "李教授"},
    })
    pid = proj["id"]
    assert storage.get_project(pid)["title"] == "跨学科知识图谱演化研究"
    assert storage.get_project(pid)["meta"]["doc_fields"]["major"] == "情报学"
    assert any(p["id"] == pid for p in storage.list_projects())

    updated = storage.update_project(pid, {"words": 22000, "status": "planned"})
    assert updated["words"] == 22000
    assert updated["status"] == "planned"

    # Populate all related tables
    storage.add_reference(pid, {"title": "Ref A", "year": "2024"})
    storage.replace_sections(pid, [{"level": 1, "heading": "一、绪论", "target_words": 500}])
    storage.add_upload(pid, "notes.txt", "abc_notes.txt", 128, 60)
    storage.log_activity(pid, "plan", "tester", "note", "created")
    storage.record_usage(pid, "plan", "mock-model", 100, 50, 150, 12)

    assert storage.delete_project(pid) is True
    assert storage.get_project(pid) is None
    assert storage.list_references(pid) == []
    assert storage.list_sections(pid) == []
    assert storage.list_uploads(pid) == []
    assert storage.list_activities(pid) == []
    assert storage.summarize_usage(pid)["calls"] == 0


def test_add_upload_regression():
    proj = storage.create_project({"title": "上传回归测试"})
    pid = proj["id"]
    rec = storage.add_upload(pid, "proposal.docx", "id123_proposal.docx", 4096, 1200)
    assert isinstance(rec["id"], str) and len(rec["id"]) == 16
    assert rec["filename"] == "proposal.docx"
    assert rec["chars"] == 1200
    uploads = storage.list_uploads(pid)
    assert len(uploads) == 1
    assert uploads[0]["id"] == rec["id"]


@pytest.mark.parametrize("bad_name", ["../x", "a/b", "a\\b", ".", "..", "a\x00b", ""])
def test_safe_child_path_rejects_traversal(tmp_path, bad_name):
    base = tmp_path / "sandbox"
    base.mkdir()
    with pytest.raises(ValueError):
        config.safe_child_path(base, bad_name)


def test_safe_child_path_allows_valid_single_segment(tmp_path):
    base = tmp_path / "sandbox"
    base.mkdir()
    resolved = config.safe_child_path(base, "paper_01.docx")
    assert resolved.parent == base.resolve()
    assert resolved.name == "paper_01.docx"


def test_scrub_pii_masks_sensitive_fields():
    raw = (
        "姓名：张三\n"
        "导师：王五\n"
        "联系电话：13812345678\n"
        "我的手机号是 13900112233，身份证 11010119990101123X，"
        "学号 2023001234，邮箱 alice.zhang@university.edu.cn。\n"
        "本文研究气候政策对绿色全要素生产率的影响。"
    )
    cleaned = docs_io.scrub_pii(raw)
    for leaked in (
        "张三",
        "王五",
        "13812345678",
        "13900112233",
        "11010119990101123X",
        "2023001234",
        "alice.zhang@university.edu.cn",
    ):
        assert leaked not in cleaned
    assert "[电话]" in cleaned
    assert "[证件号]" in cleaned
    assert "[学号]" in cleaned
    assert "[邮箱]" in cleaned
    assert "气候政策对绿色全要素生产率的影响" in cleaned
