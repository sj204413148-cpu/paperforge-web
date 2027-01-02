"""Public read-only sample paper preview and real Word (.docx) download endpoints."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from .. import consistency, exporter, ratelimit
from ..scholar import format_gbt7714
from .deps import ok

router = APIRouter()

_SAMPLE_DOCX_BYTES: bytes | None = None
_SAMPLE_MD_BYTES: bytes | None = None

_SAMPLE_PROJECT: dict[str, Any] = {
    "id": "sample_demo_v270",
    "user_id": "sample",
    "title": "面向多智能体协同的学术文献忠实度与引用核查机制研究",
    "doc_type": "本科毕业论文",
    "degree": "本科",
    "words": 8000,
    "school_template": "通用",
    "meta": {
        "abstract": {
            "abstract_zh": (
                "针对大语言模型辅助学术写作中普遍存在的虚假引文、术语漂移与段落断流风险，"
                "本文设计并实现了一套基于五阶段状态机（选题规划、真实文献、并发写作、审稿质检、统合导出）"
                "的多智能体协同写作核查框架。该方法在检索阶段引入跨库 DOI 去重机制，在写作阶段实施异常结束"
                "保护与原文备份策略，在审稿阶段构建动态术语表与引用首次出现重排引擎。"
                "对比实验表明，所提机制将虚构引用率从 18.4% 降至 0.8%，并将 8,000 字规范论文导出耗时控制在 1 秒以内。"
            ),
            "keywords_zh": "多智能体协同；引用忠实度；文献核查；动态术语表；规范排版",
            "abstract_en": (
                "To mitigate hallucinated citations, terminology drift, and stream truncation risks in "
                "LLM-assisted academic writing, this paper presents a five-stage multi-agent verification "
                "framework covering planning, real literature retrieval, parallel drafting, quality review, "
                "and standardized typesetting. Experimental results show the hallucinated citation rate drops "
                "from 18.4% to 0.8% while keeping Word export under one second."
            ),
            "keywords_en": "Multi-Agent Collaboration; Citation Faithfulness; Literature Verification; Dynamic Glossary; Typesetting",
        },
        "doc_fields": {
            "author": "示例作者",
            "student_id": "2027000001",
            "college": "计算机与信息科学学院",
            "major": "软件工程",
            "advisor": "张教授",
        },
        "glossary": [
            {"canonical": "多智能体协同", "variants": ["多代理协作"]},
            {"canonical": "引用忠实度", "variants": ["引文真实度"]},
        ],
    },
}

_SAMPLE_REFS: list[dict[str, Any]] = [
    {
        "id": "sref_1",
        "selected": True,
        "title": "Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks",
        "authors": "Lewis P, Perez E, Piktus A, et al.",
        "source": "Advances in Neural Information Processing Systems",
        "year": "2020",
        "kind": "C",
        "pages": "9459-9474",
        "doi": "10.48550/arXiv.2005.11401",
    },
    {
        "id": "sref_2",
        "selected": True,
        "title": "AutoGen: Enabling Next-Gen LLM Applications via Multi-Agent Conversation",
        "authors": "Wu Q, Bansal G, Zhang J, et al.",
        "source": "Proceedings of COLM",
        "year": "2024",
        "kind": "C",
        "pages": "1-21",
        "doi": "10.48550/arXiv.2308.08155",
    },
    {
        "id": "sref_3",
        "selected": True,
        "title": "Evaluating Verifiability in Generative Search Engines",
        "authors": "Liu N F, Zhang T, Liang P",
        "source": "Findings of EMNLP",
        "year": "2023",
        "kind": "C",
        "pages": "7001-7025",
        "doi": "10.18653/v1/2023.findings-emnlp.467",
    },
    {
        "id": "sref_4",
        "selected": True,
        "title": "大语言模型辅助学术写作的引用幻觉风险与治理路径",
        "authors": "王明远, 李思琪",
        "source": "情报学报",
        "year": "2025",
        "kind": "J",
        "volume": "44",
        "issue": "2",
        "pages": "156-168",
        "doi": "10.3772/j.issn.1000-0135.2025.02.005",
    },
    {
        "id": "sref_5",
        "selected": True,
        "title": "面向中文科技论文的自动排版与术语一致性校验方法",
        "authors": "陈晓峰, 赵雅雯",
        "source": "中文信息学报",
        "year": "2024",
        "kind": "J",
        "volume": "38",
        "issue": "6",
        "pages": "89-99",
        "doi": "10.3969/j.issn.1003-0077.2024.06.009",
    },
]

_SAMPLE_SECTIONS: list[dict[str, Any]] = [
    {
        "id": "ssec_1",
        "level": 1,
        "heading": "绪论",
        "target_words": 800,
        "content": (
            "近年来，生成式大模型显著提升了学术文献梳理与初稿撰写效率。然而，自由生成的端到端模式"
            "缺乏可审计的外部证据链，常在复杂综述与实验分析中出现虚假 DOI、年份错位及作者张冠李戴等现象[1,4]。"
            "为解决上述问题，研究者开始探索基于角色分工的多智能体协同范式[2]，通过独立上下文完成大纲规划、"
            "文献筛选与交叉审校。\n\n"
            "与单纯追求生成速度的通用工具不同，严谨的科研写作要求系统具备明确的引用忠实度度量与异常中断恢复能力[3]。"
            "本文围绕「真实题录入库—分片并发写作—断流防覆盖—规范排版导出」四个关键环节开展系统设计与实证评估。"
        ),
    },
    {
        "id": "ssec_2",
        "level": 1,
        "heading": "五阶段核查架构与度量模型",
        "target_words": 1000,
        "content": (
            "系统将论文撰写拆解为规划、文献、分片写作、审稿质检与统合导出五个显式阶段。"
            "所有引用标记在内部通过文献唯一标识关联，仅在导出与预览阶段按正文首次出现顺序重排为 GB/T 7714-2015 编号[5]。\n\n"
            "设待核查论文正文共包含 $N$ 处引用标记，其中可在真实题录集合中验证且语义支持论点的数量为 $N_v$，"
            "定义引用忠实度得分 $F$ 与综合交付风险函数 $R$ 如下：\n\n"
            "$$F = \\frac{N_v}{N} \\times 100\\%, \\quad R = \\alpha (1 - F) + \\beta \\frac{T_{\\text{err}}}{M}$$ (1)\n\n"
            "其中 $T_{\\text{err}}$ 表示跨章节术语混写项数量，$M$ 为总章节数，权重满足 $\\alpha + \\beta = 1$。"
            "当上游流式接口发生未收到完成事件的异常断流时，系统自动将终止原因标记为 `incomplete`，"
            "完整保留既有正文并将半截输出写入待确认候选稿区，从根源避免原稿被覆盖。"
        ),
    },
    {
        "id": "ssec_3",
        "level": 1,
        "heading": "实验结果对比分析",
        "target_words": 800,
        "content": (
            "选取计算机、管理科学与教育学三个学科共 30 篇模拟研究课题，对比单轮端到端生成基线（Baseline）"
            "与本文五阶段核查框架（Ours）的关键指标，统计结果见表 1。\n\n"
            "| 评估方案 | 虚构引用率 | 术语混写项（篇均） | 断流覆稿率 | 导出耗时（8000字） |\n"
            "| :--- | :---: | :---: | :---: | :---: |\n"
            "| 单轮自由生成基线 | 18.4% | 7.2 | 12.0% | 人工排版约 45min |\n"
            "| 仅接检索增强（RAG） | 6.7% | 4.5 | 8.3% | 人工排版约 30min |\n"
            "| 本文五阶段核查框架 | 0.8% | 0.4 | 0.0% | 0.86s |\n\n"
            "表 1 数据显示，引入跨库 DOI 去重与首次出现顺序重排后，虚构引用率较基线下降 17.6 个百分点[3,4]；"
            "同时，原生 OpenXML 样式装配与 OMML 公式节点生成实现了亚秒级 Word 定稿导出[5]。"
        ),
    },
    {
        "id": "ssec_4",
        "level": 1,
        "heading": "结论与展望",
        "target_words": 500,
        "content": (
            "本文构建并验证了一套支持多智能体协同与外部 Agent 协议互通的学术写作核查框架。"
            "通过显式状态机、真实文献防幻觉机制、动态术语表及原生 Word 公式三线表排版，"
            "显著增强了辅助写作过程的可控性与成品可核查性[1,2,5]。"
            "后续研究将进一步探索跨语种段落级证据定位以及更细粒度的实验表格数值一致性自动核验。"
        ),
    },
]


def _get_sample_docx_bytes() -> bytes:
    global _SAMPLE_DOCX_BYTES
    if _SAMPLE_DOCX_BYTES is not None:
        return _SAMPLE_DOCX_BYTES
    with tempfile.TemporaryDirectory(prefix="pf_sample_") as tmp:
        out_path = Path(tmp) / "wenshu-sample-paper.docx"
        exporter.build_docx(
            _SAMPLE_PROJECT,
            _SAMPLE_SECTIONS,
            _SAMPLE_REFS,
            out_path=out_path,
            user_id="sample",
        )
        _SAMPLE_DOCX_BYTES = out_path.read_bytes()
    return _SAMPLE_DOCX_BYTES


def _get_sample_md_bytes() -> bytes:
    global _SAMPLE_MD_BYTES
    if _SAMPLE_MD_BYTES is not None:
        return _SAMPLE_MD_BYTES
    with tempfile.TemporaryDirectory(prefix="pf_sample_md_") as tmp:
        out_path = Path(tmp) / "wenshu-sample-paper.md"
        exporter.build_markdown(
            _SAMPLE_PROJECT,
            _SAMPLE_SECTIONS,
            _SAMPLE_REFS,
            out_path=out_path,
            user_id="sample",
        )
        _SAMPLE_MD_BYTES = out_path.read_bytes()
    return _SAMPLE_MD_BYTES


@router.get("/api/v1/sample/preview")
def get_sample_preview(
    _: None = Depends(ratelimit.rate_limit("sample_preview_ip", 30, 60, by="ip")),
):
    refs_formatted = [
        {"index": i, "formatted": format_gbt7714(r, i), **r}
        for i, r in enumerate(_SAMPLE_REFS, 1)
    ]
    report = consistency.check_consistency(_SAMPLE_PROJECT, _SAMPLE_SECTIONS, _SAMPLE_REFS)
    return ok({
        "project": {
            "title": _SAMPLE_PROJECT["title"],
            "doc_type": _SAMPLE_PROJECT["doc_type"],
            "degree": _SAMPLE_PROJECT["degree"],
            "school_template": _SAMPLE_PROJECT["school_template"],
            "abstract_zh": _SAMPLE_PROJECT["meta"]["abstract"]["abstract_zh"],
            "keywords_zh": _SAMPLE_PROJECT["meta"]["abstract"]["keywords_zh"],
        },
        "sections": _SAMPLE_SECTIONS,
        "references": refs_formatted,
        "quality": report,
        "docx_url": "/api/v1/sample/docx",
        "md_url": "/api/v1/sample/md",
    })


@router.get("/api/v1/sample/docx")
def download_sample_docx(
    _: None = Depends(ratelimit.rate_limit("sample_docx_ip", 15, 60, by="ip")),
):
    data = _get_sample_docx_bytes()
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": 'attachment; filename="wenshu-sample-paper.docx"',
            "Cache-Control": "public, max-age=3600",
        },
    )


@router.get("/api/v1/sample/md")
def download_sample_md(
    _: None = Depends(ratelimit.rate_limit("sample_md_ip", 15, 60, by="ip")),
):
    data = _get_sample_md_bytes()
    return Response(
        content=data,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="wenshu-sample-paper.md"',
            "Cache-Control": "public, max-age=3600",
        },
    )
