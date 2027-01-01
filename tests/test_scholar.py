"""Tests for literature parsing, GB/T 7714 formatting, and async search aggregation."""
from __future__ import annotations

import pytest

from paperforge import scholar


def test_parse_pasted_references_mixed_and_dedup():
    text = """
张三, 李四. 检索增强生成技术在学术综述中的应用[J]. 情报学报, 2025, 44(2): 101-112. DOI: 10.1234/j.issn.2025.02.001
1\t生成式人工智能与科研范式转型\t王五;赵六\t中国科技论坛\t2024\t期刊
2. 气候变化适应政策评估研究 钱七 某大学 2023 硕士
张三, 李四. 检索增强生成技术在学术综述中的应用[J]. 情报学报, 2025, 44(2): 101-112.
"""
    items = scholar.parse_pasted_references(text, origin="paste")
    assert len(items) == 3

    gbt = items[0]
    assert gbt["title"] == "检索增强生成技术在学术综述中的应用"
    assert gbt["authors"] == "张三, 李四"
    assert gbt["source"] == "情报学报"
    assert gbt["year"] == "2025"
    assert gbt["volume"] == "44"
    assert gbt["issue"] == "2"
    assert gbt["pages"] == "101-112"
    assert gbt["doi"] == "10.1234/j.issn.2025.02.001"
    assert gbt["kind"] == "学术期刊"

    tab_row = items[1]
    assert tab_row["title"] == "生成式人工智能与科研范式转型"
    assert tab_row["year"] == "2024"
    assert "王五" in tab_row["authors"]

    plain = items[2]
    assert plain["year"] == "2023"
    assert plain["kind"] == "学位论文"


def test_format_gbt7714_types_truncation_and_doi():
    zh_ref = {
        "title": "数字经济与区域创新效率",
        "authors": "甲一, 乙二, 丙三, 丁四",
        "source": "经济研究",
        "year": "2024",
        "volume": "59",
        "issue": "3",
        "pages": "45-60",
        "doi": "10.1000/test.2024",
        "kind": "学术期刊",
        "lang": "zh",
    }
    line = scholar.format_gbt7714(zh_ref, 1)
    assert line.startswith("[1] 甲一, 乙二, 丙三, 等.")
    assert "数字经济与区域创新效率[J]." in line
    assert "经济研究, 2024, 59(3): 45-60." in line
    assert "DOI: 10.1000/test.2024." in line

    en_ref = {
        "title": "Retrieval-Augmented Generation for Knowledge Tasks",
        "authors": "A. One, B. Two, C. Three, D. Four",
        "source": "NeurIPS",
        "year": "2020",
        "kind": "会议论文",
        "lang": "en",
    }
    assert "[C]." in scholar.format_gbt7714(en_ref, 2)
    assert "et al." in scholar.format_gbt7714(en_ref, 2)
    assert "[D]." in scholar.format_gbt7714({"title": "博士论文题目", "kind": "学位论文"})
    assert "[M]." in scholar.format_gbt7714({"title": "专著书名", "kind": "专著"})


@pytest.mark.asyncio
async def test_search_all_dedup_filter_and_rank(monkeypatch):
    async def fake_oa(query, **kwargs):
        return [
            {
                "title": "Graph Retrieval Augmented Generation Survey",
                "authors": "Alice",
                "source": "ACM CSUR",
                "year": "2025",
                "doi": "10.1145/grag.2025",
                "abstract": "Comprehensive survey of GraphRAG.",
                "lang": "en",
                "kind": "学术期刊",
                "cites": 120,
                "origin": "openalex",
            },
            {
                "title": "Old Paper",
                "authors": "Bob",
                "source": "Journal",
                "year": "2018",
                "doi": "10.1000/old",
                "abstract": "",
                "lang": "en",
                "kind": "学术期刊",
                "cites": 5,
                "origin": "openalex",
            },
        ]

    async def fake_cr(query, **kwargs):
        return [
            # Duplicate DOI of OpenAlex item
            {
                "title": "Graph Retrieval Augmented Generation Survey",
                "authors": "Alice",
                "source": "ACM CSUR",
                "year": "2025",
                "doi": "10.1145/grag.2025",
                "abstract": "",
                "lang": "en",
                "kind": "学术期刊",
                "cites": 0,
                "origin": "crossref",
            },
            {
                "title": "Unrelated Thesis",
                "authors": "Carol",
                "source": "Univ",
                "year": "2024",
                "doi": "10.1000/thesis",
                "abstract": "",
                "lang": "en",
                "kind": "学位论文",
                "cites": 0,
                "origin": "crossref",
            },
            {
                "title": "Neural Retrieval Methods",
                "authors": "Dave",
                "source": "ACL",
                "year": "2024",
                "doi": "10.1000/neural",
                "abstract": "Graph retrieval techniques",
                "lang": "en",
                "kind": "学术期刊",
                "cites": 40,
                "origin": "crossref",
            },
        ]

    monkeypatch.setattr(scholar, "search_openalex", fake_oa)
    monkeypatch.setattr(scholar, "search_crossref", fake_cr)

    res = await scholar.search_all("Graph Retrieval Survey", year_from=2020, kind="journal", limit=10)
    titles = [r["title"] for r in res]
    assert "Old Paper" not in titles
    assert "Unrelated Thesis" not in titles
    assert titles.count("Graph Retrieval Augmented Generation Survey") == 1
    assert titles[0] == "Graph Retrieval Augmented Generation Survey"
    assert "Neural Retrieval Methods" in titles


def test_format_gbt7714_no_volume_ebol_and_anthology():
    # No-volume journal issue: year(issue), no extra comma
    no_vol = {
        "title": "国内外高校学生就业信息管理系统的应用情况研究",
        "authors": "王硕鹏",
        "source": "中国大学生就业",
        "year": "2021",
        "issue": "12",
        "pages": "45-48",
        "kind": "学术期刊",
        "lang": "zh",
    }
    assert scholar.format_gbt7714(no_vol, 3) == (
        "[3] 王硕鹏. 国内外高校学生就业信息管理系统的应用情况研究[J]. 中国大学生就业, 2021(12): 45-48."
    )

    # [EB/OL] electronic notice: (pubdate)[accessed]. URL without trailing dot
    ebol = {
        "title": "关于推广使用国家24365大学生就业服务平台的通知: 教学厅函〔2022〕8号",
        "authors": "教育部办公厅",
        "url": "https://www.moe.gov.cn/srcsite/A15/s3265/202204/t20220406_614117.html",
        "year": "2022-03-28",
        "accessed": "2026-11-11",
        "kind": "电子文献",
        "lang": "zh",
    }
    ebol_line = scholar.format_gbt7714(ebol, 1)
    assert ebol_line == (
        "[1] 教育部办公厅. 关于推广使用国家24365大学生就业服务平台的通知: 教学厅函〔2022〕8号[EB/OL]. "
        "(2022-03-28)[2026-11-11]. https://www.moe.gov.cn/srcsite/A15/s3265/202204/t20220406_614117.html"
    )

    # Book chapter [M]// and conference proceedings [C]//
    book_ch = {
        "title": "Content-based recommendation systems",
        "authors": "PAZZANI M J, BILLSUS D",
        "container": "BRUSILOVSKY P, KOBSA A, NEJDL W. The adaptive web. Berlin, Heidelberg: Springer",
        "year": "2007",
        "pages": "325-341",
        "doi": "10.1007/978-3-540-72079-9_10",
        "kind": "专著析出",
        "lang": "en",
    }
    assert scholar.format_gbt7714(book_ch, 10) == (
        "[10] PAZZANI M J, BILLSUS D. Content-based recommendation systems[M]//"
        "BRUSILOVSKY P, KOBSA A, NEJDL W. The adaptive web. Berlin, Heidelberg: Springer, "
        "2007: 325-341. DOI: 10.1007/978-3-540-72079-9_10."
    )

    conf_ch = {
        "title": "ConFit v2: improving resume-job matching",
        "authors": "YU X, XU R, XUE C, et al",
        "source": "//Findings of the Association for Computational Linguistics: ACL 2025. Vienna: Association for Computational Linguistics",
        "year": "2025",
        "pages": "12775-12790",
        "doi": "10.18653/v1/2025.findings-acl.661",
        "kind": "会议析出",
        "lang": "en",
    }
    conf_line = scholar.format_gbt7714(conf_ch, 18)
    assert "[C]//Findings of the Association for Computational Linguistics: ACL 2025." in conf_line
    assert "2025: 12775-12790." in conf_line


def test_parse_cnki_refworks_noteexpress_endnote_ris_bibtex_custom():
    # 1. CNKI RefWorks (with multi-line abstract and leading-zero issue)
    rw_text = """
RT Journal Article
A1 张三; 李四;
T1 基于知识图谱的高校课程推荐模型研究
JF 计算机工程与应用
YR 2024
VO 60
IS 06
OP 120-128
DO 10.3778/j.issn.1002-8331.2024.06
AB 本文提出一种融合异构图注意力的课程推荐框架，
能够有效缓解冷启动稀疏问题。
"""
    fmt, items = scholar.parse_references_import(rw_text, origin="paste")
    assert fmt == "CNKI RefWorks"
    assert len(items) == 1
    it = items[0]
    assert it["origin"] == "cnki"
    assert it["title"] == "基于知识图谱的高校课程推荐模型研究"
    assert it["authors"] == "张三, 李四"
    assert it["source"] == "计算机工程与应用"
    assert it["year"] == "2024"
    assert it["volume"] == "60"
    assert it["issue"] == "6"
    assert it["pages"] == "120-128"
    assert it["doi"] == "10.3778/j.issn.1002-8331.2024.06"
    assert "冷启动稀疏问题" in it["abstract"]
    assert it["kind"] == "学术期刊"

    # 2. NoteExpress
    ne_text = """
{Reference Type}: Thesis
{Title}: 面向本科毕业设计的学术写作辅助系统设计
{Author}: 王五; 赵六
{Publisher}: 贵州师范大学
{Place Published}: 贵阳
{Year}: 2025
{Abstract}: 本论文设计并实现了一套支持规范引用的辅助系统。
"""
    fmt, items = scholar.parse_references_import(ne_text, origin="paste")
    assert fmt == "NoteExpress"
    assert len(items) == 1
    assert items[0]["kind"] == "学位论文"
    assert items[0]["source"] == "贵阳: 贵州师范大学"
    assert "支持规范引用" in items[0]["abstract"]

    # 3. EndNote Tagged
    enw_text = """
%0 Journal Article
%A 陈七
%A 周八
%T 多智能体协作综述研究
%J 情报理论与实践
%D 2025
%V 48
%N 02
%P 33-41
%R 10.16353/j.cnki.1000-7490.2025.02.005
%X 系统梳理了多智能体协作在文献分析中的应用。
"""
    fmt, items = scholar.parse_references_import(enw_text, origin="paste")
    assert fmt == "EndNote"
    assert len(items) == 1
    assert items[0]["authors"] == "陈七, 周八"
    assert items[0]["issue"] == "2"
    assert items[0]["pages"] == "33-41"
    assert "文献分析" in items[0]["abstract"]

    # 4. Standard RIS
    ris_text = """
TY  - CONF
AU  - Li, Ming
AU  - Wang, Hua
TI  - Structured Citation Verification for Academic Agents
T2  - Proceedings of ACL
PY  - 2024
SP  - 100
EP  - 112
AB  - We study deterministic citation verification for agentic workflows.
DO  - 10.18653/v1/2024.acl-long.10
ER  -
"""
    fmt, items = scholar.parse_references_import(ris_text, origin="paste")
    assert fmt == "RIS"
    assert len(items) == 1
    assert items[0]["kind"] == "会议论文"
    assert items[0]["pages"] == "100-112"
    assert "citation verification" in items[0]["abstract"]

    # 5. BibTeX
    bib_text = """
@article{zhang2025llm,
  title = {{LLM}-Assisted Literature Review Quality Assurance},
  author = {Zhang, Wei and Liu, Yang},
  journal = {Journal of Informetrics},
  year = {2025},
  volume = {19},
  number = {01},
  pages = {101--120},
  doi = {10.1016/j.joi.2025.101},
  abstract = {A comprehensive empirical evaluation of reference faithfulness.}
}
"""
    fmt, items = scholar.parse_references_import(bib_text, origin="paste")
    assert fmt == "BibTeX"
    assert len(items) == 1
    assert items[0]["title"] == "LLM-Assisted Literature Review Quality Assurance"
    assert items[0]["authors"] == "Zhang Wei, Liu Yang"
    assert items[0]["issue"] == "1"
    assert items[0]["pages"] == "101-120"
    assert "reference faithfulness" in items[0]["abstract"]

    # 6. CNKI Custom / 查新导出
    custom_text = """
SrcDatabase-来源库: 硕士
Title-题名: 生成式人工智能辅助文献综述的实证评估
Author-作者: 刘九;孙十
Source-文献来源: 某师范大学
Summary-摘要: 通过对照实验验证了结构化提示词对引用准确率的提升效果。
Year-年: 2024
PageCount-页码: 1-65
"""
    fmt, items = scholar.parse_references_import(custom_text, origin="paste")
    assert fmt == "CNKI 自定义导出"
    assert len(items) == 1
    assert items[0]["kind"] == "学位论文"
    assert items[0]["year"] == "2024"
    assert "引用准确率" in items[0]["abstract"]


def test_parse_cnki_gbt7714_edge_cases_and_format_types():
    raw = """
[1] 郑一. 无卷号期刊样例分析[J]. 中国大学教学, 2024(06): 12-19.
[2] 吴二. 网络首发前沿研究[J/OL]. 软件学报, 2025: 1-14. https://kns.cnki.net/kcms2/article/abstract?v=demo
[3] 林三. 教育技术智能体应用研究[D]. 贵阳: 贵州师范大学, 2024.
[4] 全国信息与文献标准化技术委员会. 信息与文献 参考文献著录规则: GB/T 7714—2015[S]. 北京: 中国标准出版社, 2015.
[5] 某研究组. 人工智能发展报告[R]. 北京: 某研究院, 2024.
[6] 记者甲. 科研数字基础设施建设提速[N]. 科技日报, 2025-03-01(02).
[7] 发明人乙. 一种引用核验方法: CN123456789A[P]. 2024-08-10.
"""
    fmt, items = scholar.parse_references_import(raw)
    assert fmt == "GB/T 7714 / 列表"
    assert len(items) == 7

    # No-volume journal issue normalized
    assert items[0]["volume"] == ""
    assert items[0]["issue"] == "6"
    assert items[0]["pages"] == "12-19"
    assert "[J]. 中国大学教学, 2024(6): 12-19." in scholar.format_gbt7714(items[0], 1)

    # [J/OL]
    assert items[1]["kind"] == "网络首发"
    assert items[1]["url"].startswith("https://kns.cnki.net/")
    jol_line = scholar.format_gbt7714(items[1], 2)
    assert "[J/OL]." in jol_line
    assert "https://kns.cnki.net/" in jol_line

    # Dissertation keeps "Place: University"
    assert items[2]["kind"] == "学位论文"
    assert items[2]["source"] == "贵阳: 贵州师范大学"
    assert "[D]. 贵阳: 贵州师范大学, 2024." in scholar.format_gbt7714(items[2], 3)

    # [S] [R] [N] [P]
    assert "[S]." in scholar.format_gbt7714(items[3], 4)
    assert "[R]." in scholar.format_gbt7714(items[4], 5)
    assert "[N]." in scholar.format_gbt7714(items[5], 6)
    assert "[P]." in scholar.format_gbt7714(items[6], 7)


def test_decode_reference_bytes_gbk_and_utf8():
    sample = "RT Journal Article\nT1 知网导出编码兼容测试\nA1 张三\n"
    assert scholar.decode_reference_bytes(sample.encode("gb18030")) == sample
    assert scholar.decode_reference_bytes(b"\xef\xbb\xbf" + sample.encode("utf-8")) == sample


def test_tongfang_cnki_real_world_full_matrix():
    # 1. Tongfang CNKI RefWorks with SR header, thesis AD unit, conference T2, newspaper FD
    rw = """
SR 1
RT Journal Article
A1 李明;王华;
T1 知识图谱增强的大语言模型学术检索研究
JF 情报学报
YR 2025
VO 44
IS 03
OP 215-228
AB 本文提出基于知识图谱约束的学术检索增强框架。

SR 2
RT Dissertation/Thesis
A1 赵静;
T1 面向本科毕业论文的参考文献自动核验研究
AD 贵州师范大学;
YR 2024
PP 贵阳
AB 研究并实现了基于GB/T 7714的参考文献核验原型。

SR 3
RT Conference Proceedings
A1 陈磊;
T1 Academic Citation Alignment in Multi-Agent Writing
T2 Proceedings of the 2024 ACL Workshop
YR 2024
SP 55
EP 64

SR 4
RT Newspaper Article
A1 记者王;
T1 教育数字化转型加速推进科研范式变革
JF 光明日报
FD 2024-05-12
YR 2024
IS 006
"""
    fmt, items = scholar.parse_references_import(rw)
    assert fmt == "CNKI RefWorks"
    assert len(items) == 4
    assert items[0]["issue"] == "3"
    assert items[1]["kind"] == "学位论文"
    assert items[1]["source"] == "贵阳: 贵州师范大学"
    assert items[2]["kind"] == "会议论文"
    assert items[2]["source"] == "Proceedings of the 2024 ACL Workshop"
    assert items[2]["pages"] == "55-64"
    assert items[3]["kind"] == "报纸"
    assert items[3]["year"] == "2024-05-12"
    assert items[3]["issue"] == "6"

    # 2. NoteExpress with {University}, {Conference Name}, {Date}
    ne = """
{Reference Type}: Thesis
{Title}: 多智能体协同写作中的术语一致性控制
{Author}: 周明;
{University}: 北京师范大学
{Place Published}: 北京
{Year}: 2024

{Reference Type}: Newspaper Article
{Title}: 高校科研工具智能化升级观察
{Author}: 孙悦;
{Newspaper}: 中国教育报
{Date}: 2025/02/18
{Issue}: 003
"""
    fmt, items = scholar.parse_references_import(ne)
    assert fmt == "NoteExpress"
    assert len(items) == 2
    assert items[0]["source"] == "北京: 北京师范大学"
    assert items[1]["year"] == "2025-02-18"
    assert items[1]["source"] == "中国教育报"
    assert items[1]["issue"] == "3"

    # 3. EndNote with %+, %8, %9 tags
    enw = """
%0 Thesis
%9 硕士
%A 吴强
%T 融合检索增强的科研综述生成系统设计
%+ 贵州师范大学
%C 贵阳
%D 2024

%0 Newspaper Article
%A 郑雪
%T 学术规范教育与人工智能素养培养
%J 人民日报
%8 2024-11-05
%N 012
"""
    fmt, items = scholar.parse_references_import(enw)
    assert fmt == "EndNote"
    assert len(items) == 2
    assert items[0]["kind"] == "学位论文"
    assert items[0]["source"] == "贵阳: 贵州师范大学"
    assert items[1]["kind"] == "报纸"
    assert items[1]["year"] == "2024-11-05"
    assert items[1]["issue"] == "12"

    # 4. RIS with Western "Last, First" authors (must NOT split into 4 authors / et al) & DA date
    ris = """
TY  - JOUR
AU  - Li, Ming
AU  - Wang, Hua
TI  - Deterministic Citation Auditing for Research Assistants
JO  - Journal of Academic Systems
PY  - 2025
VL  - 12
IS  - 02
SP  - 30
EP  - 45
ER  -

TY  - NEWS
AU  - 张伟
TI  - 学术数据库开放共享新进展
JO  - 科技日报
DA  - 2024/09/03/
IS  - 005
ER  -
"""
    fmt, items = scholar.parse_references_import(ris)
    assert fmt == "RIS"
    assert len(items) == 2
    assert items[0]["authors"] == "Li Ming, Wang Hua"
    assert "et al" not in scholar.format_gbt7714(items[0], 1)
    assert items[1]["year"] == "2024-09-03"
    assert items[1]["issue"] == "5"

    # 5. BibTeX with 2 Western authors "Last, First and Last, First"
    bib = """
@article{smith2024,
  title = {Citation Grounding in Long-Form Synthesis},
  author = {Smith, John and Doe, Jane},
  journal = {ACL Findings},
  year = {2024},
  pages = {10--22}
}
"""
    fmt, items = scholar.parse_references_import(bib)
    assert fmt == "BibTeX"
    assert items[0]["authors"] == "Smith John, Doe Jane"
    assert "et al" not in scholar.format_gbt7714(items[0], 1)

    # 6. CNKI Custom export: PageCount-页数 must NOT overwrite Page-页码; Organ-单位 fallback
    custom = """
SrcDatabase-来源库: 期刊
Title-题名: 生成式人工智能引文幻觉治理研究
Author-作者: 马宁;朱琳
Source-文献来源: 中国图书馆学报
Year-年: 2025
Volume-卷: 51
Period-期: 01
Page-页码: 12-20
PageCount-页数: 9
Summary-摘要: 分析了学术写作中的引用幻觉成因并提出治理框架。

SrcDatabase-来源库: 硕士
Title-题名: 面向本科生的论文写作辅助平台研究
Author-作者: 黄涛
Organ-单位: 贵州师范大学
Year-年: 2024
PageCount-页数: 68
"""
    fmt, items = scholar.parse_references_import(custom)
    assert fmt == "CNKI 自定义导出"
    assert len(items) == 2
    assert items[0]["pages"] == "12-20"
    assert items[0]["issue"] == "1"
    assert items[1]["kind"] == "学位论文"
    assert items[1]["source"] == "贵州师范大学"
    assert items[1]["pages"] == ""

    # 7. Real-world CNKI GB/T 7714 tricky variants + KNS8S table header skipping
    tricky = """
序号\t题名\t作者\t来源\t发表时间\t数据库
[1]A. Smith, B. Jones. Grounded Synthesis with Verified Citations[J].Journal of Information Science,2024,50(02):12-18,35.
[2]VASWANI A,SHAZEER N,PARMAR N,et al.Attention Is All You Need[C]//Proceedings of NeurIPS,2017:5998-6008.
[3]钱伟. 学术大模型可控引用研究[J/OL].科研管理,1-12[2025-03-15].https://doi.org/10.19571/j.cnki.1000-2995.2025.001.
[4]高翔. 大规模语料去重与引用对齐[J].计算机学报,2024,47(04):912-920+955.
[5]记者李. 数字学术评价改革持续深化[N].光明日报,2024-05-12(006).
[6]张三,李四,王五,等. 基于多智能体的综述质量评估研究[J].现代图书情报技术,2025(01):45-56.
"""
    fmt, items = scholar.parse_references_import(tricky)
    assert fmt == "GB/T 7714 / 列表"
    assert len(items) == 6
    assert items[0]["authors"] == "A. Smith, B. Jones"
    assert items[0]["pages"] == "12-18,35"
    assert "et al" not in scholar.format_gbt7714(items[0], 1)

    assert items[1]["kind"] == "会议论文"
    assert items[1]["source"] == "//Proceedings of NeurIPS"
    c_line = scholar.format_gbt7714(items[1], 2)
    assert "[C]//Proceedings of NeurIPS, 2017: 5998-6008." in c_line
    assert "et al." in c_line

    assert items[2]["kind"] == "网络首发"
    assert items[2]["pages"] == "1-12"
    assert items[2]["year"] == "2025"
    assert items[2]["doi"] == "10.19571/j.cnki.1000-2995.2025.001"

    assert items[3]["pages"] == "912-920+955"
    assert items[3]["issue"] == "4"

    assert items[4]["kind"] == "报纸"
    assert items[4]["year"] == "2024-05-12"
    assert items[4]["issue"] == "6"

    zh_et_line = scholar.format_gbt7714(items[5], 6)
    assert zh_et_line.startswith("[6] 张三, 李四, 王五, 等. 基于多智能体的综述质量评估研究[J]. 现代图书情报技术, 2025(1): 45-56.")
