"""Tests for dynamic glossary checks, word-boundary unification, dedup, and citation renumbering."""
from __future__ import annotations

from paperforge import consistency, orchestrator, storage


def test_dynamic_glossary_word_boundary_and_empty_glossary():
    # Empty glossary produces zero terminology issues
    proj_empty = {"words": 200, "meta": {"plan": {"glossary": []}}}
    secs_empty = [{
        "id": "s1", "heading": "一、绪论", "level": 1, "target_words": 150,
        "content": "本文讨论 Transformer-XL 与 Graph-RAG 的对比分析。" * 5,
    }]
    chk_empty = consistency.check_consistency(proj_empty, secs_empty, [])
    assert not any(i["type"] == "术语" for i in chk_empty["issues"])

    # Populated dynamic glossary checks & replaces safely
    proj = storage.create_project({"title": "长上下文检索增强研究", "words": 500})
    pid = proj["id"]
    orchestrator.apply_plan(pid, {
        "discipline": "计算机科学",
        "paradigm": "engineering",
        "glossary": [
            {"canonical": "GraphRAG", "variants": ["Graph-RAG"]},
            {"canonical": "Transformer-XL", "variants": ["Transformer"]},
            {"canonical": "检索增强生成", "variants": ["检索增强法"]},
        ],
        "chapters": [{"level": 1, "heading": "一、绪论", "words": 200}],
    })
    secs = storage.list_sections(pid)
    storage.update_section(secs[0]["id"], {
        "content": (
            "本文基于 Graph-RAG 架构改进了检索增强法的召回阶段，"
            "同时对比了 Transformer-XL 与早期 Transformer 在长序列建模上的差异。"
            "在另一组实验中，Transformer-XL 表现更稳定。"
        ),
    })

    chk = orchestrator.quality_check(pid)
    term_issues = [i for i in chk["issues"] if i["type"] == "术语"]
    assert len(term_issues) >= 2

    res = consistency.fix_terms(pid)
    assert res["modified_sections"] == 1
    assert res["replacements"] == 3

    updated = storage.list_sections(pid)[0]["content"]
    assert "GraphRAG" in updated and "Graph-RAG" not in updated
    assert "检索增强生成" in updated and "检索增强法" not in updated
    # Crucial word-boundary check: must NOT corrupt Transformer-XL into Transformer-XL-XL
    assert "Transformer-XL-XL" not in updated
    assert updated.count("Transformer-XL") == 3


def test_duplicate_paragraph_and_sentence_detection():
    repeated_para = (
        "在多智能体协作写作框架中，通过为每个写作分片分配独立的上下文窗口与文献子集，"
        "能够有效减少长篇学术论文生成过程中的跨章术语漂移与论点冗余现象。"
    )
    proj = {"words": 600, "meta": {}}
    secs = [
        {"id": "s1", "heading": "一、绪论", "level": 1, "target_words": 200, "content": repeated_para},
        {"id": "s2", "heading": "二、方法", "level": 1, "target_words": 200, "content": repeated_para},
    ]
    chk = consistency.check_consistency(proj, secs, [])
    dup_issues = [i for i in chk["issues"] if i["type"] == "重复"]
    assert any(i["severity"] == "error" for i in dup_issues)
    assert chk["duplicate_sentence_count"] >= 1


def test_citations_strip_and_renumber():
    assert consistency.extract_citations("见 [1, 3-5] 与 [2] 以及 [1]。") == [1, 3, 4, 5, 2, 1]
    assert consistency.strip_bad_citations("有效[1,99]，混合[2, 5-8]，越界范围[1-99]，全越界[88]", 3) == "有效[1]，混合[2]，越界范围，全越界"
    assert consistency.strip_bad_citations("乱序[3, 1]与合法范围[1-3]", 3) == "乱序[3, 1]与合法范围[1-3]"

    proj = storage.create_project({"title": "引用重排测试", "words": 500})
    pid = proj["id"]
    storage.add_reference(pid, {"title": "First Added Ref", "authors": "A", "year": "2023", "selected": True})
    storage.add_reference(pid, {"title": "Second Added Ref", "authors": "B", "year": "2024", "selected": True})
    storage.replace_sections(pid, [
        {"level": 1, "heading": "一、绪论", "target_words": 200, "content": "前人研究已指出这一规律[2]，值得进一步验证。"},
        {"level": 1, "heading": "二、综述", "target_words": 200, "content": "另一项经典工作给出了相反解释[1]，二者形成互补。"},
    ])

    chk_before = orchestrator.quality_check(pid)
    assert chk_before["non_sequential_citations"] is True

    renum = orchestrator.renumber_citations(pid)
    assert renum["changed"] is True
    assert renum["cited"] == 2

    secs_after = storage.list_sections(pid)
    refs_after = storage.list_references(pid, selected_only=True)
    assert "[1]" in secs_after[0]["content"]
    assert "[2]" in secs_after[1]["content"]
    assert refs_after[0]["title"] == "Second Added Ref"
    assert refs_after[1]["title"] == "First Added Ref"
    assert orchestrator.quality_check(pid)["non_sequential_citations"] is False
