"""Tests for pluggable templates and Word (.docx) / Markdown export."""
from __future__ import annotations

import pytest
from docx import Document

from paperforge import exporter, templates


def test_template_crud_and_safety():
    # Built-in protection
    with pytest.raises(ValueError):
        templates.save_template({"name": "通用", "size": 14})
    with pytest.raises(ValueError):
        templates.delete_template("通用")

    # Traversal / invalid names
    for bad in ("../evil", "a/b", "a\\b", ""):
        with pytest.raises(ValueError):
            templates.save_template({"name": bad})

    saved = templates.save_template({
        "name": "测试大学模板",
        "description": "定制测试模板",
        "body_font": "仿宋",
        "size": 10.5,
        "line": 1.4,
    })
    assert saved["builtin"] is False
    assert templates.get_template("测试大学模板")["body_font"] == "仿宋"
    assert any(t["name"] == "测试大学模板" for t in templates.list_templates())
    assert templates.delete_template("测试大学模板") is True
    assert "测试大学模板" not in {t["name"] for t in templates.list_templates()}


def test_build_docx_and_markdown(tmp_path):
    project = {
        "id": "proj_exp_1",
        "title": "多智能体学术写作系统的设计与评估",
        "doc_type": "毕业初稿",
        "degree": "硕士",
        "school_template": "通用",
        "meta": {
            "doc_fields": {"major": "软件工程", "advisor": "陈教授"},
            "abstract": {
                "abstract_zh": "本文设计并实现了一种多智能体协作写作系统。",
                "keywords_zh": "多智能体；学术写作；一致性校验",
                "abstract_en": "This paper designs and evaluates a multi-agent academic writing system.",
                "keywords_en": "multi-agent; academic writing; consistency checking",
            },
        },
    }
    sections = [
        {
            "level": 1,
            "heading": "一、绪论",
            "content": "学术写作辅助系统需要保证引用真实与术语统一[1,2]。\n\n以下为方法对比表。",
        },
        {
            "level": 2,
            "heading": "1.1 方法对比",
            "content": (
                "| 方案 | 文献真实性 | 术语一致性 |\n"
                "| --- | --- | --- |\n"
                "| 单模型直写 | 低 | 中 |\n"
                "| 多智能体协作 | 高 | 高 |"
            ),
        },
    ]
    refs = [
        {"title": "学术写作辅助研究", "authors": "张三", "source": "软件学报", "year": "2024", "kind": "学术期刊", "lang": "zh"},
        {"title": "Multi-Agent Systems", "authors": "John Smith", "source": "AIJ", "year": "2023", "kind": "学术期刊", "lang": "en"},
    ]

    docx_path = exporter.build_docx(project, sections, refs, out_path=tmp_path / "out.docx")
    doc = Document(str(docx_path))
    texts = [p.text for p in doc.paragraphs]
    joined = "\n".join(texts)

    for marker in ("多智能体学术写作系统的设计与评估", "摘  要", "Abstract", "目  录", "参考文献"):
        assert marker in joined

    styles_by_text = {p.text: p.style.name for p in doc.paragraphs if p.text}
    assert styles_by_text.get("一、绪论") == "Heading 1"
    assert styles_by_text.get("1.1 方法对比") == "Heading 2"
    assert any(r.font.superscript is True and "[1,2]" in r.text for p in doc.paragraphs for r in p.runs)
    assert len(doc.tables) == 1
    assert len(doc.tables[0].rows) == 3  # header + 2 data rows

    md_path = exporter.build_markdown(project, sections, refs, out_path=tmp_path / "out.md")
    md = md_path.read_text("utf-8")
    assert md.startswith("---\ntitle: \"多智能体学术写作系统的设计与评估\"")
    assert "## 一、绪论" in md
    assert "### 1.1 方法对比" in md
    assert "[1] 张三. 学术写作辅助研究[J]. 软件学报, 2024." in md
    assert "[2] John Smith. Multi-Agent Systems[J]. AIJ, 2023." in md


def test_gznu_builtin_templates_available_in_local_and_web(monkeypatch):
    expected = {
        "贵州师范大学本科（理工农类）",
        "贵州师范大学本科（人文社科/艺体类）",
        "贵州师范大学开题报告（表格标准版）",
        "贵州师范大学文献综述 / 设计方案报告",
    }
    local_names = {t["name"] for t in templates.list_templates()}
    assert expected.issubset(local_names)
    assert "贵州师范大学本科" not in local_names
    alias_tpl = templates.get_template("贵州师范大学本科")
    assert alias_tpl["heading_style"] == "numeric"
    assert alias_tpl["cover_style"] == "gznu_thesis"

    monkeypatch.setenv("DEPLOY_MODE", "web")
    web_names = {t["name"] for t in templates.list_templates(user_id="u_test")}
    assert expected.issubset(web_names)
    assert "贵州师范大学本科" not in web_names


def test_gznu_thesis_docx_and_compliance_checks(tmp_path):
    from paperforge import consistency

    project = {
        "id": "gznu_thesis_1",
        "title": "基于多智能体协作的学术写作辅助系统设计",
        "doc_type": "毕业初稿",
        "degree": "本科",
        "words": 10000,
        "school_template": "贵州师范大学本科（理工农类）",
        "meta": {
            "doc_fields": {
                "college": "示例学院",
                "major": "计算机科学与技术",
                "grade": "2023级",
                "student_name": "测试学生",
                "student_id": "202300000001",
                "thesis_code": "B201080901",
                "subtitle": "以文献核验为例",
                "advisor": "示例导师（副教授）",
                "completion_date": "2027 年 5 月 15 日",
            },
            "abstract": {
                "abstract_zh": "摘要内容。" * 80,  # > 300 chars triggers GZNU warning
                "keywords_zh": "多智能体；文献核验；学术写作",
                "abstract_en": "This study designs an academic writing assistant.",
                "keywords_en": "multi-agent; citation verification",
            },
        },
    }
    sections = [{"id": "s1", "level": 1, "heading": "1. 绪论", "target_words": 500, "content": "正文示例内容[1]。" * 20}]
    refs = [{"title": "示例文献", "authors": "王五", "source": "示例期刊", "year": "2025", "kind": "学术期刊", "lang": "zh"}]

    out = exporter.build_docx(project, sections, refs, out_path=tmp_path / "gznu_thesis.docx")
    doc = Document(str(out))
    joined = "\n".join(p.text for p in doc.paragraphs)
    assert "校内论文代码：B201080901" in joined
    assert "学　　号：202300000001" in joined
    assert "贵州师范大学" in joined
    assert "——以文献核验为例" in joined
    assert "诚信声明" in joined
    assert "本人郑重声明" in joined
    assert any(s.header.paragraphs and "贵州师范大学本科毕业论文" in s.header.paragraphs[0].text for s in doc.sections)

    rep = consistency.check_consistency(project, sections, refs)
    school_issues = [i["detail"] for i in rep["issues"] if i["type"] == "校级规范"]
    assert any("不少于 10 篇" in d for d in school_issues)
    assert any("300 字以内" in d for d in school_issues)


def test_gznu_proposal_table_and_design_report_docx(tmp_path):
    prop_project = {
        "id": "gznu_prop_1",
        "title": "基于Web的智能学习规划系统设计与实现",
        "doc_type": "开题报告",
        "degree": "本科",
        "school_template": "贵州师范大学开题报告（表格标准版）",
        "meta": {
            "doc_fields": {
                "college": "示例学院",
                "major": "数字媒体技术",
                "grade": "2023级",
                "student_name": "测试学生",
                "student_id": "202300000002",
                "advisor": "示例导师",
                "advisor_title": "副教授 / 硕士",
            },
        },
    }
    sections = [
        {"level": 1, "heading": "一、选题的理论与实际意义", "content": "说明理论与实际意义[1]。"},
        {"level": 1, "heading": "二、总体安排与进度计划", "content": "准备、实施、收尾三阶段。"},
    ]
    refs = [{"title": "学习规划研究", "authors": "李四", "source": "教育技术", "year": "2024", "kind": "学术期刊", "lang": "zh"}]

    p_out = exporter.build_docx(prop_project, sections, refs, out_path=tmp_path / "proposal.docx")
    p_doc = Document(str(p_out))
    joined = "\n".join(p.text for p in p_doc.paragraphs)
    assert "贵州师范大学本科毕业论文(设计)开题报告" in joined
    assert "附件1：" in joined
    assert len(p_doc.tables) == 1
    assert len(p_doc.tables[0].rows) == 4
    tbl_text = "\n".join(c.text for row in p_doc.tables[0].rows for c in row.cells)
    assert "课题名称" in tbl_text
    assert "基于Web的智能学习规划系统设计与实现" in tbl_text
    assert "指导教师意见：" in tbl_text
    assert "主要参考文献" in tbl_text

    ds_project = {
        "id": "gznu_ds_1",
        "title": "交互式科研可视化网站设计方案",
        "doc_type": "设计方案报告",
        "degree": "本科",
        "school_template": "贵州师范大学文献综述 / 设计方案报告",
        "meta": {"doc_fields": {"thesis_code": "08090600", "student_id": "202300000003"}},
    }
    ds_out = exporter.build_docx(ds_project, sections, refs, out_path=tmp_path / "design.docx")
    ds_doc = Document(str(ds_out))
    ds_text = "\n".join(p.text for p in ds_doc.paragraphs)
    assert "学科代码：08090600" in ds_text
    assert "本科毕业论文（设计）方案报告" in ds_text
    assert "目  录" not in ds_text
