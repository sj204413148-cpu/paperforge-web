"""Chinese-standard Word (.docx) and Markdown export.

Supports both default PaperForge templates and extended university templates such as
Guizhou Normal University (GZNU) undergraduate thesis format:
- Cover section (no header/footer)
- Front-matter section (upper Roman page numbers, optional abstract-before-TOC order)
- Body section (centered header text with bottom rule, Arabic page numbers from 1)
- Independent Heading 1/2/3 fonts & sizes, exact line spacing for body prose
- Inline markdown image embedding (forced SINGLE line spacing to prevent clipping!)
- Centered Heiti captions for figures (below) and tables (above), standard three-line tables
- Borderless 2-column equation tables with right-aligned equation numbers
- Inline CN/EN abstract & keywords formatting, GB/T 7714-2015 reference list
- Optional Integrity Declaration (诚信声明) and Acknowledgements (致谢) pages
"""
from __future__ import annotations

import datetime as _dt
from io import BytesIO
import re
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.image.exceptions import UnrecognizedImageError
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

from . import docprofiles
from .blob import blob_store
from .config import DOC_TYPES
from .scholar import format_gbt7714
from .templates import get_template


from . import exporter_docx_xml as _xml
from .exporter_docx_xml import (  # noqa: F401
    CITE_RE,
    EQ_RE,
    GZNU_DECLARATION_TEXT,
    IMG_RE,
    INLINE_MATH_RE,
    _LATEX_SYMBOLS,
    _add_code_block,
    _add_empty_line_15,
    _add_equation_block,
    _add_field,
    _add_hidden_tc_field,
    _add_mixed_cjk_en_runs,
    _add_right_dot_tab,
    _add_text_with_citations,
    _append_inline_styled,
    _append_math_runs,
    _apply_body_spacing,
    _body_format,
    _centered_heading,
    _clear_header_footer,
    _enable_update_fields,
    _footer_page_numbers,
    _header_text,
    _join_wrapped_lines,
    _latex_to_segments,
    _max_figure_width_cm,
    _normalize_latex,
    _parse_md_table,
    _remove_table_borders,
    _resolve_figure_path,
    _set_lang_zh_cn,
    _set_page_number_format,
    _set_paragraph_bottom_border,
    _set_run_font,
    _set_section_margins,
    _split_md_table_row,
    _style_fonts,
    _suppress_proofing_marks,
    _three_line_table,
)
from .exporter_markdown import (  # noqa: F401
    _render_markdown_text,
    _rewrite_md_figures,
    _yaml_str,
    build_markdown,
    build_markdown_zip,
)

LAST_MISSING_FIGURES = _xml.LAST_MISSING_FIGURES

def _add_cover(doc, project: dict[str, Any], meta: dict[str, Any], tpl: dict[str, Any]) -> None:
    fields = (meta.get("doc_fields") or {}) if isinstance(meta.get("doc_fields"), dict) else {}
    school_name = str(meta.get("school_name") or tpl.get("school_name") or "").strip()
    cover_style = str(tpl.get("cover_style") or "")
    is_gznu = bool(tpl.get("header_text")) or cover_style in ("gznu_thesis", "gznu_design_report")

    if is_gznu:
        is_design = cover_style == "gznu_design_report"
        top_code = doc.add_paragraph()
        top_code.alignment = WD_ALIGN_PARAGRAPH.RIGHT if is_design else WD_ALIGN_PARAGRAPH.LEFT
        top_code.paragraph_format.space_before = Pt(0)
        top_code.paragraph_format.space_after = Pt(2)
        code_label = "学科代码：" if is_design else "校内论文代码："
        code_val = str(meta.get("thesis_code") or fields.get("thesis_code") or "").strip()
        _set_run_font(top_code.add_run(f"{code_label}{code_val}"), tpl["title_font"], tpl["en_font"], 10.5)

        stu_id_val = str(fields.get("student_id") or "").strip()
        if stu_id_val or is_design:
            top_sid = doc.add_paragraph()
            top_sid.alignment = WD_ALIGN_PARAGRAPH.RIGHT if is_design else WD_ALIGN_PARAGRAPH.LEFT
            top_sid.paragraph_format.space_before = Pt(0)
            top_sid.paragraph_format.space_after = Pt(0)
            _set_run_font(top_sid.add_run(f"学\u3000\u3000号：{stu_id_val}"), tpl["title_font"], tpl["en_font"], 10.5)

        for _ in range(4):
            doc.add_paragraph()
        if school_name:
            ps = doc.add_paragraph()
            ps.alignment = WD_ALIGN_PARAGRAPH.CENTER
            ps.paragraph_format.space_before = Pt(0)
            ps.paragraph_format.space_after = Pt(12)
            _set_run_font(ps.add_run(school_name), tpl["title_font"], tpl["en_font"], 26, True)

        pl = doc.add_paragraph()
        pl.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pl.paragraph_format.space_before = Pt(0)
        pl.paragraph_format.space_after = Pt(28)
        if is_design and project.get("doc_type") == "文献综述":
            doc_label = "本科毕业论文（设计）文献综述"
        else:
            doc_label = str(meta.get("cover_label") or tpl.get("doc_label") or
                            DOC_TYPES.get(project.get("doc_type") or "", project.get("doc_type") or ""))
        _set_run_font(pl.add_run(doc_label), tpl["title_font"], tpl["en_font"], 22, True)

        # Title + optional subtitle (官方要求副标题位于主标题下方，前加“——”，楷体14pt)
        pt = doc.add_paragraph()
        pt.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pt.paragraph_format.space_before = Pt(10)
        subtitle = str(meta.get("subtitle") or fields.get("subtitle") or "").strip()
        pt.paragraph_format.space_after = Pt(8 if subtitle else 36)
        pt.paragraph_format.line_spacing = 1.4
        _set_run_font(pt.add_run(project.get("title", "")), tpl["title_font"], tpl["en_font"], 18, True)
        if subtitle:
            psub = doc.add_paragraph()
            psub.alignment = WD_ALIGN_PARAGRAPH.CENTER
            psub.paragraph_format.space_before = Pt(0)
            psub.paragraph_format.space_after = Pt(28)
            _set_run_font(psub.add_run(f"——{subtitle.lstrip('—- ')}"), "楷体", tpl["en_font"], 14, False)

        for _ in range(2):
            doc.add_paragraph()

        info_pairs = [
            ("学\u3000\u3000院：", fields.get("college", "")),
            ("专\u3000\u3000业：", fields.get("major", "")),
            ("年\u3000\u3000级：", fields.get("grade", "")),
            ("姓\u3000\u3000名：", fields.get("student_name", "")),
            ("指导教师：", fields.get("advisor", "")),
            ("完成时间：", meta.get("completion_date") or fields.get("completion_date") or "2027 年\u3000\u3000月\u3000\u3000日"),
        ]
        info_tbl = doc.add_table(rows=0, cols=2)
        info_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        _remove_table_borders(info_tbl)
        for lbl, val in info_pairs:
            if not val and lbl != "完成时间：":
                continue
            row = info_tbl.add_row()
            row.cells[0].width = Cm(3.2)
            row.cells[1].width = Cm(7.6)
            p0 = row.cells[0].paragraphs[0]
            p0.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p0.paragraph_format.space_before = Pt(6)
            p0.paragraph_format.space_after = Pt(6)
            _set_run_font(p0.add_run(lbl), tpl["title_font"], tpl["en_font"], 14)

            p1 = row.cells[1].paragraphs[0]
            p1.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p1.paragraph_format.space_before = Pt(6)
            p1.paragraph_format.space_after = Pt(6)
            _set_run_font(p1.add_run(str(val)), "楷体", tpl["en_font"], 14)
        return

    # Default compact cover (preserves original behavior)
    for _ in range(4):
        doc.add_paragraph()
    t = doc.add_paragraph()
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run_font(t.add_run(project.get("title", "")), tpl["title_font"], tpl["en_font"],
                  float(tpl["title_size"]), True)
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub.paragraph_format.space_before = Pt(18)
    label = DOC_TYPES.get(project.get("doc_type") or "", project.get("doc_type") or "")
    _set_run_font(sub.add_run(f"{project.get('degree', '')}{label}"), tpl["title_font"], tpl["en_font"], 16)

    prof_fields = {f["key"]: f["label"] for f in docprofiles.get_profile(project.get("doc_type"))["fields"]}
    for _ in range(3):
        doc.add_paragraph()
    for key in ("major", "course", "advisor", "teacher", "unit", "journal"):
        val = str(fields.get(key) or "").strip()
        if val and key in prof_fields:
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _set_run_font(p.add_run(f"{prof_fields[key]}：{val}"), tpl["body_font"], tpl["en_font"], 14)
    d = doc.add_paragraph()
    d.alignment = WD_ALIGN_PARAGRAPH.CENTER
    d.paragraph_format.space_before = Pt(24)
    today = _dt.date.today()
    _set_run_font(d.add_run(f"{today.year} 年 {today.month} 月"), tpl["body_font"], tpl["en_font"], 14)


def _add_abstracts(doc, project: dict[str, Any], abstract: dict[str, Any],
                   meta: dict[str, Any], tpl: dict[str, Any], add_page_break_after: bool = True) -> None:
    if not abstract.get("abstract_zh") and not abstract.get("abstract_en"):
        return

    fields = (meta.get("doc_fields") or {}) if isinstance(meta.get("doc_fields"), dict) else {}
    inline_abs = bool(tpl.get("inline_abstract_heading"))
    if inline_abs:
        # GZNU format (template pp.5-6):
        # Title (方正小标宋简体 小二 18pt 居中，上空一行) + Author (楷体 四号 14pt 居中)
        # Abstract body: 中文五号(10.5pt)楷体、英文/数字小四号(12pt)Times New Roman，1.5倍行距，段前段后0pt
        abs_t_font = str(tpl.get("abstract_title_font") or "方正小标宋简体")
        abs_t_size = float(tpl.get("abstract_title_size") or 18)
        abs_a_font = str(tpl.get("abstract_author_font") or "楷体")
        abs_a_size = float(tpl.get("abstract_author_size") or 14)
        abs_b_font = str(tpl.get("abstract_body_font") or "楷体")
        abs_b_size = float(tpl.get("abstract_body_size") or 10.5)

        if abstract.get("abstract_zh"):
            _add_empty_line_15(doc, tpl, abs_t_size)
            pt = doc.add_paragraph()
            pt.alignment = WD_ALIGN_PARAGRAPH.CENTER
            pt.paragraph_format.space_before = Pt(0)
            pt.paragraph_format.space_after = Pt(0)
            pt.paragraph_format.first_line_indent = Pt(0)
            pt.paragraph_format.line_spacing = 1.5
            _add_hidden_tc_field(pt, "摘要", level=1)
            _set_run_font(pt.add_run(project.get("title", "")), abs_t_font, tpl["en_font"], abs_t_size, False)

            author_name = str(fields.get("student_name") or "").strip()
            if author_name:
                pa = doc.add_paragraph()
                pa.alignment = WD_ALIGN_PARAGRAPH.CENTER
                pa.paragraph_format.space_before = Pt(0)
                pa.paragraph_format.space_after = Pt(0)
                pa.paragraph_format.first_line_indent = Pt(0)
                pa.paragraph_format.line_spacing = 1.5
                _set_run_font(pa.add_run(author_name), abs_a_font, tpl["en_font"], abs_a_size, False)

            _add_empty_line_15(doc, tpl, 12)

            p_zh = doc.add_paragraph()
            p_zh.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p_zh.paragraph_format.line_spacing = 1.5
            p_zh.paragraph_format.first_line_indent = Pt(0)
            p_zh.paragraph_format.space_before = Pt(0)
            p_zh.paragraph_format.space_after = Pt(0)
            _set_run_font(p_zh.add_run("摘  要："), tpl["body_font"], tpl["en_font"], 12, True)
            zh_text = re.sub(r"\s*\n\s*", "", abstract["abstract_zh"]).strip()
            _add_mixed_cjk_en_runs(p_zh, zh_text, abs_b_font, abs_b_size, tpl["en_font"], 12)

            pk = doc.add_paragraph()
            pk.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            pk.paragraph_format.line_spacing = 1.5
            pk.paragraph_format.first_line_indent = Pt(0)
            pk.paragraph_format.space_before = Pt(0)
            pk.paragraph_format.space_after = Pt(0)
            _set_run_font(pk.add_run("关键词："), tpl["body_font"], tpl["en_font"], 12, True)
            _add_mixed_cjk_en_runs(
                pk, str(abstract.get("keywords_zh") or "").strip(),
                abs_b_font, abs_b_size, tpl["en_font"], 12,
            )

        if abstract.get("abstract_en"):
            if abstract.get("abstract_zh"):
                doc.add_page_break()
            _add_empty_line_15(doc, tpl, 18)
            en_title = str(meta.get("title_en") or "").strip()
            if en_title:
                pet = doc.add_paragraph()
                pet.alignment = WD_ALIGN_PARAGRAPH.CENTER
                pet.paragraph_format.space_before = Pt(0)
                pet.paragraph_format.space_after = Pt(0)
                pet.paragraph_format.first_line_indent = Pt(0)
                pet.paragraph_format.line_spacing = 1.5
                _add_hidden_tc_field(pet, "Abstract", level=1)
                _set_run_font(pet.add_run(en_title), tpl["en_font"], tpl["en_font"], 18, False)
            en_author = str(meta.get("author_en") or "").strip()
            if en_author:
                pea = doc.add_paragraph()
                pea.alignment = WD_ALIGN_PARAGRAPH.CENTER
                pea.paragraph_format.space_before = Pt(0)
                pea.paragraph_format.space_after = Pt(0)
                pea.paragraph_format.first_line_indent = Pt(0)
                pea.paragraph_format.line_spacing = 1.5
                _set_run_font(pea.add_run(en_author), tpl["en_font"], tpl["en_font"], 14, False)

            _add_empty_line_15(doc, tpl, 12)

            p_en = doc.add_paragraph()
            p_en.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p_en.paragraph_format.line_spacing = 1.5
            p_en.paragraph_format.first_line_indent = Pt(0)
            p_en.paragraph_format.space_before = Pt(0)
            p_en.paragraph_format.space_after = Pt(0)
            if not en_title:
                _add_hidden_tc_field(p_en, "Abstract", level=1)
            _set_run_font(p_en.add_run("Abstract: "), tpl["en_font"], tpl["en_font"], 12, True)
            _set_run_font(p_en.add_run(re.sub(r"\s*\n\s*", " ", abstract["abstract_en"]).strip()),
                          tpl["en_font"], tpl["en_font"], 12, False)

            pke = doc.add_paragraph()
            pke.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            pke.paragraph_format.line_spacing = 1.5
            pke.paragraph_format.first_line_indent = Pt(0)
            pke.paragraph_format.space_before = Pt(0)
            pke.paragraph_format.space_after = Pt(0)
            _set_run_font(pke.add_run("Key words: "), tpl["en_font"], tpl["en_font"], 12, True)
            _set_run_font(pke.add_run(str(abstract.get("keywords_en") or "").strip()),
                          tpl["en_font"], tpl["en_font"], 12, False)
            if add_page_break_after:
                pke.add_run().add_break(WD_BREAK.PAGE)
        return

    # Default format (preserves original behavior & test_exporter.py assertions)
    if abstract.get("abstract_zh"):
        _centered_heading(doc, "摘  要", tpl, float(tpl["h1_size"]))
        for para in [x for x in re.split(r"\n\s*\n|\n", abstract["abstract_zh"]) if x.strip()]:
            p = doc.add_paragraph()
            _body_format(p, tpl)
            _set_run_font(p.add_run(para.strip()), tpl["body_font"], tpl["en_font"], float(tpl["size"]))
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(12)
        _set_run_font(p.add_run("关键词："), tpl["title_font"], tpl["en_font"], float(tpl["size"]), True)
        _set_run_font(p.add_run(abstract.get("keywords_zh", "")), tpl["body_font"], tpl["en_font"],
                      float(tpl["size"]))
        p.add_run().add_break(WD_BREAK.PAGE)

    if abstract.get("abstract_en"):
        _centered_heading(doc, "Abstract", tpl, float(tpl["h1_size"]))
        for para in [x for x in re.split(r"\n\s*\n|\n", abstract["abstract_en"]) if x.strip()]:
            p = doc.add_paragraph()
            _body_format(p, tpl)
            _set_run_font(p.add_run(para.strip()), tpl["en_font"], tpl["en_font"], float(tpl["size"]))
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(12)
        _set_run_font(p.add_run("Keywords: "), tpl["en_font"], tpl["en_font"], float(tpl["size"]), True)
        _set_run_font(p.add_run(abstract.get("keywords_en", "")), tpl["en_font"], tpl["en_font"],
                      float(tpl["size"]))
        if add_page_break_after:
            p.add_run().add_break(WD_BREAK.PAGE)


_CN_DIGITS = ("", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十")
_HEADING_PREFIX_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百\d]+[章节部分]\s*|"
    r"[一二三四五六七八九十百]+[、\.．]\s*|"
    r"[（(][一二三四五六七八九十百\d]+[)）]\s*|"
    r"\d+(?:\.\d+)*[\.、．]?\s+)"
)


def _cn_num(n: int) -> str:
    if n <= 0:
        return str(n)
    if n <= 10:
        return _CN_DIGITS[n]
    if n < 20:
        return "十" + _CN_DIGITS[n - 10]
    if n < 100:
        tens, ones = divmod(n, 10)
        return _CN_DIGITS[tens] + "十" + _CN_DIGITS[ones]
    return str(n)


def _strip_heading_prefix(raw: str) -> str:
    s = str(raw or "").strip()
    return _HEADING_PREFIX_RE.sub("", s).strip() or s


def _format_heading_for_template(
    raw_heading: str,
    level: int,
    counters: list[int],
    heading_style: str,
) -> str:
    """Format heading numbering according to template style idempotently."""
    style = (heading_style or "").strip().lower()
    if style not in ("numeric", "cn_arts"):
        return str(raw_heading or "").strip()
    lvl = max(1, min(4, int(level or 1)))
    counters[lvl - 1] += 1
    for i in range(lvl, 4):
        counters[i] = 0
    pure = _strip_heading_prefix(raw_heading)
    if style == "numeric":
        nums = [str(max(1, counters[i])) for i in range(lvl)]
        return f"{'.'.join(nums)} {pure}"
    # cn_arts: 一、 / （一） / 1. / （1）
    n = counters[lvl - 1]
    if lvl == 1:
        return f"{_cn_num(n)}、{pure}"
    if lvl == 2:
        return f"（{_cn_num(n)}）{pure}"
    if lvl == 3:
        return f"{n}. {pure}"
    return f"（{n}）{pure}"


def _configure_toc_styles(doc, tpl: dict[str, Any]) -> None:
    for lvl in (1, 2, 3, 4):
        name = f"TOC {lvl}"
        try:
            st = doc.styles[name]
        except KeyError:
            continue
        _style_fonts(st, tpl["body_font"], tpl["en_font"], 12, bold=False)
        st.paragraph_format.line_spacing = 1.5
        st.paragraph_format.space_before = Pt(0)
        st.paragraph_format.space_after = Pt(0)
        st.paragraph_format.left_indent = Pt((lvl - 1) * 12)


def _add_toc(doc, tpl: dict[str, Any], add_page_break: bool = False,
             sections: list[dict[str, Any]] | None = None,
             abstract: dict[str, Any] | None = None,
             refs: list[dict[str, Any]] | None = None,
             meta: dict[str, Any] | None = None,
             display_headings: list[tuple[int, str]] | None = None) -> None:
    is_gznu = bool(tpl.get("header_text"))
    _configure_toc_styles(doc, tpl)
    toc_title_size = 16 if is_gznu else float(tpl["h1_size"])
    th = doc.add_paragraph()
    th.alignment = WD_ALIGN_PARAGRAPH.CENTER
    th.paragraph_format.space_before = Pt(0)
    th.paragraph_format.space_after = Pt(0 if is_gznu else 12)
    th.paragraph_format.line_spacing = 1.5
    th.paragraph_format.first_line_indent = Pt(0)
    _set_run_font(th.add_run("目  录"), tpl["title_font"], tpl["en_font"], toc_title_size, True)

    has_lvl4 = any(max(1, min(4, int(s.get("level") or 1))) >= 4 for s in (sections or []))
    max_toc_lvl = 4 if has_lvl4 else 3
    preview_entries: list[tuple[int, str, str]] = []
    if is_gznu:
        if abstract and abstract.get("abstract_zh"):
            preview_entries.append((1, "摘要", ""))
        if abstract and abstract.get("abstract_en"):
            preview_entries.append((1, "Abstract", ""))
        if display_headings:
            for lvl, txt in display_headings:
                preview_entries.append((max(1, min(4, int(lvl or 1))), txt, ""))
        else:
            for s in sections or []:
                lvl = max(1, min(4, int(s.get("level") or 1)))
                preview_entries.append((lvl, str(s.get("heading") or "").strip(), ""))
        if refs:
            preview_entries.append((1, "参考文献", ""))
        if meta and meta.get("declaration"):
            preview_entries.append((1, "诚信声明", ""))
        if meta and meta.get("acknowledgements"):
            preview_entries.append((1, "致谢", ""))

    toc_instr = (
        f'TOC \\o "1-{max_toc_lvl}" \\f C \\h \\z \\u'
        if is_gznu
        else f'TOC \\o "1-{max_toc_lvl}" \\h \\z \\u'
    )

    if not preview_entries:
        toc_p = doc.add_paragraph()
        toc_p.paragraph_format.line_spacing = 1.5
        toc_p.paragraph_format.space_before = Pt(0)
        toc_p.paragraph_format.space_after = Pt(0)
        _add_field(toc_p, toc_instr, "（打开文档后请右键此处选择“更新域”，以自动刷新标题与页码）",
                   cn_font=tpl["body_font"], en_font=tpl["en_font"], size=12)
        if add_page_break:
            toc_p.add_run().add_break(WD_BREAK.PAGE)
        _enable_update_fields(doc)
        return

    last_p = None
    for idx, (lvl, title, pg_hint) in enumerate(preview_entries):
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.line_spacing = 1.5
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.left_indent = Pt((lvl - 1) * 12)
        pf.first_line_indent = Pt(0)
        _add_right_dot_tab(p)

        if idx == 0:
            rb = p.add_run()
            el_b = OxmlElement("w:fldChar")
            el_b.set(qn("w:fldCharType"), "begin")
            rb._r.append(el_b)
            _set_run_font(rb, tpl["body_font"], tpl["en_font"], 12)

            ri = p.add_run()
            it = OxmlElement("w:instrText")
            it.set(qn("xml:space"), "preserve")
            it.text = toc_instr
            ri._r.append(it)
            _set_run_font(ri, tpl["body_font"], tpl["en_font"], 12)

            rs = p.add_run()
            el_s = OxmlElement("w:fldChar")
            el_s.set(qn("w:fldCharType"), "separate")
            rs._r.append(el_s)
            _set_run_font(rs, tpl["body_font"], tpl["en_font"], 12)

        rt = p.add_run(title)
        _set_run_font(rt, tpl["body_font"], tpl["en_font"], 12)
        if pg_hint:
            rtab = p.add_run("\t" + pg_hint)
            _set_run_font(rtab, tpl["body_font"], tpl["en_font"], 12)

        if idx == len(preview_entries) - 1:
            re_ = p.add_run()
            el_e = OxmlElement("w:fldChar")
            el_e.set(qn("w:fldCharType"), "end")
            re_._r.append(el_e)
            _set_run_font(re_, tpl["body_font"], tpl["en_font"], 12)
        last_p = p

    if last_p is not None and add_page_break:
        last_p.add_run().add_break(WD_BREAK.PAGE)
    _enable_update_fields(doc)


def _add_appendix_page(doc, title: str, content: str, tpl: dict[str, Any],
                       signature_line: str = "", line_spacing_15: bool = False) -> None:
    is_gznu = bool(tpl.get("header_text"))
    doc.add_page_break()
    rh_size = float(tpl.get("ref_title_size") or 15)
    h = doc.add_heading(title, level=1)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    h.paragraph_format.space_before = Pt(0)
    h.paragraph_format.space_after = Pt(0 if is_gznu else 14)
    h.paragraph_format.first_line_indent = Pt(0)
    h.paragraph_format.line_spacing = 1.5 if line_spacing_15 else Pt(float(tpl.get("body_line_pt") or 20))
    for r in h.runs:
        _set_run_font(r, tpl["title_font"], tpl["en_font"], rh_size, True)
    for para in [x.strip() for x in re.split(r"\n\s*\n", content) if x.strip()]:
        p = doc.add_paragraph()
        if line_spacing_15:
            pf = p.paragraph_format
            pf.line_spacing = 1.5
            pf.space_before = Pt(0)
            pf.space_after = Pt(0)
            pf.first_line_indent = Pt(float(tpl["size"]) * float(tpl["indent"]))
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        else:
            _body_format(p, tpl, indent=True)
        _set_run_font(p.add_run(re.sub(r"\s*\n\s*", "", para)), tpl["body_font"], tpl["en_font"], float(tpl["size"]))
    if signature_line:
        doc.add_paragraph()
        doc.add_paragraph()
        ps = doc.add_paragraph()
        ps.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        ps.paragraph_format.space_before = Pt(0)
        ps.paragraph_format.space_after = Pt(0)
        ps.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        ps.paragraph_format.line_spacing = Pt(float(tpl.get("body_line_pt") or 20))
        _set_run_font(ps.add_run(signature_line), tpl["body_font"], tpl["en_font"], float(tpl["size"]))


def _set_table_all_borders(table, sz: str = "6", color: str = "000000") -> None:
    tbl_pr = table._tbl.tblPr
    old = tbl_pr.find(qn("w:tblBorders"))
    if old is not None:
        tbl_pr.remove(old)
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), sz)
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)
        borders.append(el)
    tbl_pr.append(borders)


def _build_gznu_proposal_docx(
    project: dict[str, Any],
    sections: list[dict[str, Any]],
    refs: list[dict[str, Any]],
    tpl: dict[str, Any],
    owner: str,
    out_path: Path | None = None,
    missing_out: list[str] | None = None,
) -> Path:
    """Export official GZNU Annex 1 standard 4x8 merged-cell proposal report (.docx)."""
    missing_sink: list[str] = missing_out if missing_out is not None else []
    meta = project.get("meta") or {}
    fields = (meta.get("doc_fields") or {}) if isinstance(meta.get("doc_fields"), dict) else {}
    doc = Document()
    _suppress_proofing_marks(doc)
    sec = doc.sections[0]
    _set_section_margins(
        sec,
        float(tpl.get("margin_top_cm") or 2.54),
        float(tpl.get("margin_bottom_cm") or 2.54),
        float(tpl.get("margin_left_cm") or 3.17),
        float(tpl.get("margin_right_cm") or 3.17),
    )

    p_annex = doc.add_paragraph()
    p_annex.paragraph_format.space_before = Pt(0)
    p_annex.paragraph_format.space_after = Pt(4)
    _set_run_font(p_annex.add_run("附件1："), "宋体", tpl["en_font"], 10.5, False)

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(0)
    p_title.paragraph_format.space_after = Pt(12)
    _set_run_font(p_title.add_run("贵州师范大学本科毕业论文(设计)开题报告"), "宋体", tpl["en_font"], 16, True)

    p_meta = doc.add_paragraph()
    p_meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_meta.paragraph_format.space_before = Pt(0)
    p_meta.paragraph_format.space_after = Pt(8)
    college = str(fields.get("college") or "　　　　　　").strip()
    major = str(fields.get("major") or "　　　　　　").strip()
    grade = str(fields.get("grade") or "　　").strip()
    _set_run_font(
        p_meta.add_run(f"学院：{college}\u3000\u3000专业：{major}\u3000\u3000级别：{grade}"),
        "宋体", tpl["en_font"], 10.5, False,
    )

    tbl = doc.add_table(rows=4, cols=8)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_all_borders(tbl, sz="6", color="000000")

    def _cell_text(cell, text: str, size: float = 10.5, bold: bool = False,
                   align=WD_ALIGN_PARAGRAPH.CENTER) -> None:
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = cell.paragraphs[0]
        p.alignment = align
        p.paragraph_format.space_before = Pt(3)
        p.paragraph_format.space_after = Pt(3)
        p.paragraph_format.line_spacing = 1.25
        _set_run_font(p.add_run(text), "宋体", tpl["en_font"], size, bold)

    # Row 0: 课题名称
    c_lbl = tbl.cell(0, 0).merge(tbl.cell(0, 1))
    c_val = tbl.cell(0, 2).merge(tbl.cell(0, 7))
    _cell_text(c_lbl, "课题名称", 10.5, True)
    _cell_text(c_val, str(project.get("title") or ""), 11, False, WD_ALIGN_PARAGRAPH.LEFT)

    # Row 1: 学生姓名 / 学号 / 指导教师姓名 / 职称·学位
    _cell_text(tbl.cell(1, 0), "学生姓名", 10.5, True)
    _cell_text(tbl.cell(1, 1), str(fields.get("student_name") or ""))
    _cell_text(tbl.cell(1, 2), "学号", 10.5, True)
    _cell_text(tbl.cell(1, 3), str(fields.get("student_id") or ""))
    _cell_text(tbl.cell(1, 4), "指导教师\n姓名", 10.5, True)
    _cell_text(tbl.cell(1, 5), str(fields.get("advisor") or ""))
    _cell_text(tbl.cell(1, 6), "职称/\n学位", 10.5, True)
    _cell_text(tbl.cell(1, 7), str(fields.get("advisor_title") or ""))

    # Row 2: 合并正文大栏（各章节 + 主要参考文献）
    body_cell = tbl.cell(2, 0).merge(tbl.cell(2, 7))
    first_p = True

    def _add_body_p(text: str, *, bold: bool = False, indent: float = 0, size: float = 10.5) -> None:
        nonlocal first_p
        p = body_cell.paragraphs[0] if first_p else body_cell.add_paragraph()
        first_p = False
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.paragraph_format.space_before = Pt(4 if bold else 1)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.line_spacing = 1.35
        p.paragraph_format.first_line_indent = Pt(indent)
        if bold:
            _set_run_font(p.add_run(text), "宋体", tpl["en_font"], size, True)
        else:
            _add_text_with_citations(p, text, {**tpl, "size": size})

    for s in sections:
        heading = str(s.get("heading") or "").strip()
        if heading:
            _add_body_p(heading, bold=True, size=10.5)
        content = str(s.get("content") or "").strip()
        for blk in re.split(r"\n\s*\n", content):
            stripped_blk = blk.strip()
            img_m = IMG_RE.match(stripped_blk)
            if img_m:
                cap, target = img_m.group(1).strip(), img_m.group(2).strip()
                img_path = _resolve_figure_path(target, owner, str(project["id"]))
                if img_path is None:
                    missing_sink.append(cap or target)
                    _add_body_p(f"【插图缺失：{cap or target}】", indent=21, size=10.5)
                else:
                    p = body_cell.paragraphs[0] if first_p else body_cell.add_paragraph()
                    first_p = False
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
                    try:
                        fig_w = _max_figure_width_cm(tpl, img_path, in_table=True)
                        p.add_run().add_picture(str(img_path), width=Cm(fig_w))
                    except Exception:
                        missing_sink.append(cap or target)
                        _set_run_font(p.add_run(f"【插图无法嵌入：{cap or target}】"), "宋体", tpl["en_font"], 10.5)
                    if cap:
                        _add_body_p(f"图：{cap}", size=9.5)
                continue
            cleaned = re.sub(r"\s*\n\s*", "", blk).strip()
            if cleaned:
                _add_body_p(cleaned, indent=21, size=10.5)

    if refs:
        _add_body_p("主要参考文献", bold=True, size=10.5)
        for i, ref in enumerate(refs, 1):
            p = body_cell.paragraphs[0] if first_p else body_cell.add_paragraph()
            first_p = False
            p.paragraph_format.line_spacing = 1.2
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(1)
            p.paragraph_format.left_indent = Pt(18)
            p.paragraph_format.first_line_indent = Pt(-18)
            _set_run_font(p.add_run(format_gbt7714(ref, i)), "宋体", tpl["en_font"], 9.5)
    elif first_p:
        _add_body_p("（请先生成或填写开题报告内容）")

    # Row 3: 指导教师意见与签名日期栏
    op_cell = tbl.cell(3, 0).merge(tbl.cell(3, 7))
    p_op = op_cell.paragraphs[0]
    p_op.paragraph_format.space_before = Pt(6)
    p_op.paragraph_format.space_after = Pt(28)
    _set_run_font(p_op.add_run("指导教师意见："), "宋体", tpl["en_font"], 10.5, True)
    p_sig = op_cell.add_paragraph()
    p_sig.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_sig.paragraph_format.space_before = Pt(12)
    p_sig.paragraph_format.space_after = Pt(6)
    _set_run_font(p_sig.add_run("签\u3000\u3000名：\u3000\u3000\u3000\u3000\u3000\u3000\n年\u3000\u3000月\u3000\u3000日"), "宋体", tpl["en_font"], 10.5)

    p_note = doc.add_paragraph()
    p_note.paragraph_format.space_before = Pt(6)
    _set_run_font(p_note.add_run("注：此表须打印，不够填写可续页。"), "宋体", tpl["en_font"], 9.5)

    out = out_path or blob_store.target_path("exports", owner, str(project["id"]), f"{project['id']}.docx")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    if missing_out is None:
        _xml.LAST_MISSING_FIGURES[:] = list(missing_sink)
    return out


# ------------------------------------------------------------------ Word export
def build_docx(project: dict[str, Any], sections: list[dict[str, Any]],
               refs: list[dict[str, Any]], template_name: str | None = None,
               out_path: Path | None = None, user_id: str | None = None,
               missing_out: list[str] | None = None) -> Path:
    owner = str(user_id or project.get("user_id") or "local")
    tpl = get_template(template_name or project.get("school_template"), user_id=owner)
    if tpl.get("export_mode") == "gznu_proposal_table":
        return _build_gznu_proposal_docx(
            project, sections, refs, tpl, owner, out_path=out_path, missing_out=missing_out,
        )

    meta = project.get("meta") or {}
    abstract = meta.get("abstract") or {}
    doc = Document()
    _suppress_proofing_marks(doc)

    cover_style = str(tpl.get("cover_style") or "")
    is_gznu = bool(tpl.get("header_text")) or cover_style in ("gznu_thesis", "gznu_design_report")
    include_toc = bool(meta.get("include_toc", tpl.get("include_toc_default", True)))
    include_abs = bool(tpl.get("include_abstract_default", True)) and bool(
        abstract.get("abstract_zh") or abstract.get("abstract_en")
    )

    # Cover section
    cover_sec = doc.sections[0]
    _set_section_margins(
        cover_sec,
        float(tpl.get("cover_margin_top_cm") or tpl["margin_top_cm"]),
        float(tpl.get("cover_margin_bottom_cm") or tpl["margin_bottom_cm"]),
        float(tpl.get("cover_margin_left_cm") or tpl["margin_left_cm"]),
        float(tpl.get("cover_margin_right_cm") or tpl["margin_right_cm"]),
    )
    if is_gznu:
        _clear_header_footer(cover_sec)

    heading_style = str(tpl.get("heading_style") or "").strip().lower()
    _counters_pre = [0, 0, 0, 0]
    display_headings: list[tuple[int, str]] = []
    for s in sections:
        lvl = max(1, min(4, int(s.get("level") or 1)))
        display_headings.append((
            lvl,
            _format_heading_for_template(str(s.get("heading") or ""), lvl, _counters_pre, heading_style),
        ))

    # Normal & Heading styles (1..4)
    _style_fonts(doc.styles["Normal"], tpl["body_font"], tpl["en_font"], float(tpl["size"]))
    heading_fonts = {
        1: str(tpl.get("h1_font") or tpl["title_font"]),
        2: str(tpl.get("h2_font") or tpl["title_font"]),
        3: str(tpl.get("h3_font") or tpl["title_font"]),
        4: str(tpl.get("h4_font") or tpl.get("h3_font") or tpl["body_font"]),
    }
    for lvl, key in ((1, "h1_size"), (2, "h2_size"), (3, "h3_size"), (4, "h4_size")):
        st = doc.styles[f"Heading {lvl}"]
        _style_fonts(st, heading_fonts[lvl], tpl["en_font"], float(tpl.get(key) or 12), bold=(lvl <= 3))
        st.paragraph_format.space_before = Pt(0 if is_gznu else (12 if lvl == 1 else (8 if lvl == 2 else 6)))
        st.paragraph_format.space_after = Pt(0 if is_gznu else (8 if lvl == 1 else 6))
        st.paragraph_format.first_line_indent = Pt(0)
        if tpl.get("body_line_rule") == "exact":
            st.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
            st.paragraph_format.line_spacing = Pt(float(tpl.get("body_line_pt") or 20))
        else:
            st.paragraph_format.line_spacing = float(tpl["line"])
        st.paragraph_format.keep_with_next = True

    # ---- 1. Cover
    _add_cover(doc, project, meta, tpl)

    # ---- 2. Front Matter (Abstracts & TOC)
    if include_abs or include_toc:
        front_sec = doc.add_section(WD_SECTION.NEW_PAGE)
        _set_section_margins(
            front_sec,
            float(tpl["margin_top_cm"]),
            float(tpl["margin_bottom_cm"]),
            float(tpl["margin_left_cm"]),
            float(tpl["margin_right_cm"]),
        )
        if tpl.get("roman_front_matter"):
            front_sec.header.is_linked_to_previous = False
            for p in front_sec.header.paragraphs:
                p.text = ""
            _footer_page_numbers(front_sec, tpl, fmt="upperRoman", start=1)
        else:
            _footer_page_numbers(front_sec, tpl, fmt="decimal", start=1)

        if tpl.get("front_order") == "toc_first":
            if include_toc:
                _add_toc(doc, tpl, add_page_break=include_abs,
                         sections=sections, abstract=abstract, refs=refs, meta=meta,
                         display_headings=display_headings)
            if include_abs:
                _add_abstracts(doc, project, abstract, meta, tpl, add_page_break_after=False)
        else:
            if include_abs:
                _add_abstracts(doc, project, abstract, meta, tpl, add_page_break_after=include_toc)
            if include_toc:
                _add_toc(doc, tpl, add_page_break=False,
                         sections=sections, abstract=abstract, refs=refs, meta=meta,
                         display_headings=display_headings)

    # ---- 3. Body Section
    if is_gznu:
        body_sec = doc.add_section(WD_SECTION.NEW_PAGE)
        _set_section_margins(
            body_sec,
            float(tpl["margin_top_cm"]),
            float(tpl["margin_bottom_cm"]),
            float(tpl["margin_left_cm"]),
            float(tpl["margin_right_cm"]),
        )
        if tpl.get("header_text"):
            _header_text(body_sec, str(tpl["header_text"]), tpl)
        else:
            _clear_header_footer(body_sec)
        _footer_page_numbers(body_sec, tpl, fmt="decimal", start=1)
    elif include_toc or include_abs:
        doc.add_page_break()

    cap_font = str(tpl.get("caption_font") or tpl["title_font"])
    cap_size = float(tpl.get("caption_size") or 10.5)

    chap_num = 0
    fig_idx = 0
    eq_idx = 0
    missing_sink: list[str] = missing_out if missing_out is not None else []

    for s, (level, disp_heading) in zip(sections, display_headings):
        content = (s.get("content") or "").strip()
        if level == 1:
            chap_num += 1
            fig_idx = 0
            eq_idx = 0
        hp = doc.add_heading(disp_heading, level=level)
        # Ensure heading font on run level for strict Word / WPS compatibility
        for r in hp.runs:
            _set_run_font(r, heading_fonts[level], tpl["en_font"], float(tpl.get(f"h{level}_size") or 12), level <= 3)
        if not content:
            continue

        # Preserve fenced code blocks intact before blank-line splitting
        code_slots: list[str] = []

        def _stash_code(m: re.Match[str]) -> str:
            code_slots.append(m.group(1))
            return f"\n\n@@CODE_BLOCK_{len(code_slots) - 1}@@\n\n"

        staged_content = re.sub(r"```[A-Za-z0-9_+\-]*\s*\n(.*?)```", _stash_code, content, flags=re.S)
        blocks = [b for b in re.split(r"\n\s*\n", staged_content) if b.strip()]
        for block in blocks:
            b_strip = block.strip()
            cb_m = re.fullmatch(r"@@CODE_BLOCK_(\d+)@@", b_strip)
            if cb_m:
                _add_code_block(doc, code_slots[int(cb_m.group(1))], tpl)
                continue
            lines = [ln for ln in b_strip.splitlines() if ln.strip()]

            # Image block: ![caption](figure://file.png or local path in local mode)
            img_m = IMG_RE.match(b_strip) if len(lines) == 1 else None
            if img_m:
                img_caption, img_target = img_m.group(1).strip(), img_m.group(2).strip()
                img_path = _resolve_figure_path(img_target, owner, str(project["id"]))
                if img_path is not None:
                    fig_idx += 1
                    ip = doc.add_paragraph()
                    ip.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    ip.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
                    ip.paragraph_format.first_line_indent = Pt(0)
                    ip.paragraph_format.space_before = Pt(0 if is_gznu else 6)
                    ip.paragraph_format.space_after = Pt(0 if is_gznu else 2)
                    ip.paragraph_format.keep_with_next = True
                    embedded_ok = False
                    try:
                        if img_path.suffix.lower() == ".webp":
                            raise UnrecognizedImageError("webp requires PNG transcode")
                        fig_w = _max_figure_width_cm(tpl, img_path)
                        ip.add_run().add_picture(str(img_path), width=Cm(fig_w))
                        embedded_ok = True
                    except (UnrecognizedImageError, OSError, ValueError):
                        try:
                            from PIL import Image

                            with Image.open(img_path) as im:
                                mode = "RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB"
                                converted = im.convert(mode)
                                buf = BytesIO()
                                converted.save(buf, format="PNG")
                                buf.seek(0)
                            fig_w = _max_figure_width_cm(tpl, buf)
                            ip.add_run().add_picture(buf, width=Cm(fig_w))
                            embedded_ok = True
                        except Exception:
                            embedded_ok = False
                    if not embedded_ok:
                        missing_sink.append(img_caption or img_target)
                        _set_run_font(
                            ip.add_run(f"【图片无法嵌入：{img_caption or img_target}】"),
                            cap_font,
                            tpl["en_font"],
                            cap_size,
                            False,
                        )
                        continue
                    if img_caption:
                        if not re.match(r"^图\s*\d", img_caption):
                            prefix = f"图 {chap_num}-{fig_idx} " if chap_num > 0 else f"图 {fig_idx} "
                            img_caption = prefix + img_caption
                        cp = doc.add_paragraph()
                        cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        cp.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
                        cp.paragraph_format.first_line_indent = Pt(0)
                        cp.paragraph_format.space_before = Pt(0 if is_gznu else 2)
                        cp.paragraph_format.space_after = Pt(0 if is_gznu else 6)
                        _set_run_font(cp.add_run(img_caption), cap_font, tpl["en_font"], cap_size, False)
                    continue
                else:
                    missing_sink.append(img_caption or img_target)
                    mp = doc.add_paragraph()
                    mp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    mp.paragraph_format.first_line_indent = Pt(0)
                    _set_run_font(mp.add_run(f"【图片缺失：{img_caption or img_target}】"), cap_font, tpl["en_font"], cap_size, False)
                    continue

            # Equation block: $$formula$$ (4-1) — supports multi-line & auto numbering
            eq_m = EQ_RE.match(b_strip)
            if eq_m:
                eq_idx += 1
                eq_no = (eq_m.group(2) or "").strip()
                if not eq_no:
                    eq_no = f"{chap_num}-{eq_idx}" if chap_num > 0 else str(eq_idx)
                _add_equation_block(doc, eq_m.group(1), eq_no, tpl)
                continue

            # Markdown table -> three-line Word table
            if len(lines) >= 2 and all(ln.strip().startswith("|") for ln in lines):
                parsed = _parse_md_table(lines)
                if parsed:
                    _three_line_table(doc, parsed[0], parsed[1], tpl)
                    continue

            # Caption / table note / body paragraph
            text = _join_wrapped_lines(b_strip)
            if re.match(r"^(表|图)\s*\d+[\-\.]?\d*\s+\S", text) and len(text) < 70:
                cp = doc.add_paragraph()
                cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                cp.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
                cp.paragraph_format.first_line_indent = Pt(0)
                cp.paragraph_format.space_before = Pt(0 if is_gznu else 6)
                cp.paragraph_format.space_after = Pt(0 if is_gznu else 2)
                cp.paragraph_format.keep_with_next = text.startswith("表")
                _set_run_font(cp.add_run(text), cap_font, tpl["en_font"], cap_size, False)
            elif re.match(r"^(注|资料来源|数据来源)[：:]", text) and len(text) < 220:
                np_ = doc.add_paragraph()
                np_.alignment = WD_ALIGN_PARAGRAPH.LEFT
                np_.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
                np_.paragraph_format.first_line_indent = Pt(0)
                np_.paragraph_format.space_before = Pt(0 if is_gznu else 2)
                np_.paragraph_format.space_after = Pt(0 if is_gznu else 4)
                _set_run_font(np_.add_run(text), tpl["body_font"], tpl["en_font"], 9.5, False)
            else:
                p = doc.add_paragraph()
                _body_format(p, tpl)
                _add_text_with_citations(p, text, tpl)

    # ---- 4. References
    if refs:
        if is_gznu:
            doc.add_page_break()
        rh_size = float(tpl.get("ref_title_size") or tpl["h1_size"])
        h = doc.add_heading("参考文献", level=1)
        h.alignment = (WD_ALIGN_PARAGRAPH.LEFT if tpl.get("ref_title_align") == "left"
                       else WD_ALIGN_PARAGRAPH.CENTER)
        h.paragraph_format.space_before = Pt(0)
        h.paragraph_format.space_after = Pt(0 if is_gznu else 6)
        for r in h.runs:
            _set_run_font(r, tpl["title_font"], tpl["en_font"], rh_size, True)
        ref_size = float(tpl.get("ref_size") or 10.5)
        for i, ref in enumerate(refs, 1):
            p = doc.add_paragraph()
            pf = p.paragraph_format
            pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
            pf.space_before = Pt(0)
            pf.space_after = Pt(0 if is_gznu else 2)
            pf.left_indent = Pt(21)
            pf.first_line_indent = Pt(-21)
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            _set_run_font(p.add_run(format_gbt7714(ref, i)), tpl["body_font"], tpl["en_font"], ref_size)

    # ---- 5. Optional Integrity Declaration & Acknowledgements
    declaration_text = str(meta.get("declaration") or "").strip()
    if not declaration_text and tpl.get("auto_declaration") and project.get("doc_type") == "毕业初稿":
        declaration_text = GZNU_DECLARATION_TEXT
    if declaration_text:
        _add_appendix_page(
            doc, "诚信声明", declaration_text, tpl,
            signature_line="毕业论文作者签名：\u3000\u3000\u3000\u3000\u3000\u3000",
            line_spacing_15=False,
        )
    if meta.get("acknowledgements"):
        _add_appendix_page(
            doc, "致  谢", str(meta["acknowledgements"]), tpl,
            line_spacing_15=is_gznu,
        )

    out = out_path or blob_store.target_path("exports", owner, str(project["id"]), f"{project['id']}.docx")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    if missing_out is None:
        _xml.LAST_MISSING_FIGURES[:] = list(missing_sink)
    return out


