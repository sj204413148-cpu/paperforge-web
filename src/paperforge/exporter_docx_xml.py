"""Low-level OpenXML helpers, formulas, code blocks, citations and three-line tables."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from . import consistency as _consistency
from . import omml
from .blob import blob_store
from .config import is_web_mode

CITE_RE = re.compile(r"\[(\d+(?:\s*[,，\-–]\s*\d+)*)\]")
IMG_RE = re.compile(r"^!\[(.*?)\]\((.+?)\)\s*$")
EQ_RE = re.compile(r"^\$\$\s*(.+?)\s*\$\$\s*(?:\(([^)]+)\))?\s*$", re.S)
INLINE_MATH_RE = re.compile(r"(\$[^\$\n]{1,120}?\$)")

_LATEX_SYMBOLS = [
    (r"\\alpha(?![A-Za-z])", "α"), (r"\\beta(?![A-Za-z])", "β"), (r"\\gamma(?![A-Za-z])", "γ"), (r"\\delta(?![A-Za-z])", "δ"),
    (r"\\epsilon(?![A-Za-z])", "ε"), (r"\\varepsilon(?![A-Za-z])", "ε"), (r"\\zeta(?![A-Za-z])", "ζ"), (r"\\eta(?![A-Za-z])", "η"),
    (r"\\theta(?![A-Za-z])", "θ"), (r"\\lambda(?![A-Za-z])", "λ"), (r"\\mu(?![A-Za-z])", "μ"), (r"\\nu(?![A-Za-z])", "ν"),
    (r"\\xi(?![A-Za-z])", "ξ"), (r"\\pi(?![A-Za-z])", "π"), (r"\\rho(?![A-Za-z])", "ρ"), (r"\\sigma(?![A-Za-z])", "σ"),
    (r"\\tau(?![A-Za-z])", "τ"), (r"\\phi(?![A-Za-z])", "φ"), (r"\\varphi(?![A-Za-z])", "φ"), (r"\\omega(?![A-Za-z])", "ω"),
    (r"\\Gamma(?![A-Za-z])", "Γ"), (r"\\Delta(?![A-Za-z])", "Δ"), (r"\\Theta(?![A-Za-z])", "Θ"), (r"\\Lambda(?![A-Za-z])", "Λ"),
    (r"\\Sigma(?![A-Za-z])", "Σ"), (r"\\Phi(?![A-Za-z])", "Φ"), (r"\\Omega(?![A-Za-z])", "Ω"),
    (r"\\times(?![A-Za-z])", "×"), (r"\\cdot(?![A-Za-z])", "·"), (r"\\pm(?![A-Za-z])", "±"), (r"\\mp(?![A-Za-z])", "∓"),
    (r"\\leq?(?![A-Za-z])", "≤"), (r"\\geq?(?![A-Za-z])", "≥"), (r"\\neq(?![A-Za-z])", "≠"), (r"\\approx(?![A-Za-z])", "≈"),
    (r"\\equiv(?![A-Za-z])", "≡"), (r"\\sim(?![A-Za-z])", "∼"), (r"\\infty(?![A-Za-z])", "∞"), (r"\\partial(?![A-Za-z])", "∂"),
    (r"\\nabla(?![A-Za-z])", "∇"), (r"\\sum(?![A-Za-z])", "∑"), (r"\\prod(?![A-Za-z])", "∏"), (r"\\int(?![A-Za-z])", "∫"),
    (r"\\in(?![A-Za-z])", "∈"), (r"\\notin(?![A-Za-z])", "∉"), (r"\\subset(?![A-Za-z])", "⊂"), (r"\\subseteq(?![A-Za-z])", "⊆"),
    (r"\\cup(?![A-Za-z])", "∪"), (r"\\cap(?![A-Za-z])", "∩"), (r"\\forall(?![A-Za-z])", "∀"), (r"\\exists(?![A-Za-z])", "∃"),
    (r"\\rightarrow(?![A-Za-z])", "→"), (r"\\to(?![A-Za-z])", "→"), (r"\\Rightarrow(?![A-Za-z])", "⇒"),
    (r"\\leftarrow(?![A-Za-z])", "←"), (r"\\leftrightarrow(?![A-Za-z])", "↔"), (r"\\ldots(?![A-Za-z])", "…"), (r"\\cdots(?![A-Za-z])", "⋯"),
]


def _normalize_latex(expr: str) -> str:
    s = (expr or "").strip()
    # Simplify \frac{a}{b} and \sqrt{x}
    for _ in range(3):
        s_new = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", s)
        s_new = re.sub(r"\\sqrt\{([^{}]+)\}", r"√(\1)", s_new)
        s_new = re.sub(r"\\(?:text|mathrm|mathbf|operatorname)\{([^{}]+)\}", r"\1", s_new)
        if s_new == s:
            break
        s = s_new
    for pat, repl in _LATEX_SYMBOLS:
        s = re.sub(pat, repl, s)
    s = s.replace(r"\{", "{").replace(r"\}", "}").replace(r"\,", " ").replace(r"\;", " ")
    return re.sub(r"\s+", " ", s).strip()


def _latex_to_segments(expr: str) -> list[tuple[str, str]]:
    """Convert LaTeX expression into [(text, style)] where style is 'normal' | 'sup' | 'sub'."""
    norm = _normalize_latex(expr)
    segs: list[tuple[str, str]] = []
    i = 0
    n = len(norm)
    buf: list[str] = []

    def _flush() -> None:
        if buf:
            segs.append(("".join(buf), "normal"))
            buf.clear()

    while i < n:
        ch = norm[i]
        if ch in ("^", "_") and i + 1 < n:
            style = "sup" if ch == "^" else "sub"
            _flush()
            if norm[i + 1] == "{":
                depth = 1
                j = i + 2
                while j < n and depth > 0:
                    if norm[j] == "{":
                        depth += 1
                    elif norm[j] == "}":
                        depth -= 1
                    j += 1
                segs.append((norm[i + 2 : max(i + 2, j - 1)], style))
                i = j
            else:
                segs.append((norm[i + 1], style))
                i += 2
        else:
            buf.append(ch)
            i += 1
    _flush()
    return segs


def _append_math_runs(p, expr: str, tpl: dict[str, Any], size: float) -> None:
    math_font = tpl.get("math_font") or tpl["en_font"]
    for txt, mode in _latex_to_segments(expr):
        if not txt:
            continue
        r = p.add_run(txt)
        _set_run_font(r, tpl["body_font"], math_font, size, italic=(mode == "normal" and bool(re.fullmatch(r"[A-Za-z]+", txt))))
        if mode == "sup":
            r.font.superscript = True
        elif mode == "sub":
            r.font.subscript = True


def _add_code_block(doc, code: str, tpl: dict[str, Any]) -> None:
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
    pf.first_line_indent = Pt(0)
    pf.left_indent = Cm(0.4)
    pf.right_indent = Cm(0.4)
    pf.space_before = Pt(4)
    pf.space_after = Pt(4)
    ppr = p._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), "F4F4F5")
    ppr.append(shd)
    pbdr = OxmlElement("w:pBdr")
    for side in ("top", "bottom", "left", "right"):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:space"), "4")
        el.set(qn("w:color"), "D4D4D8")
        pbdr.append(el)
    ppr.append(pbdr)
    r = p.add_run(code.rstrip("\n"))
    _set_run_font(r, "Consolas", "Consolas", 9.0)


def _resolve_figure_path(target: str, owner: str, project_id: str) -> Path | None:
    raw = (target or "").strip()
    if raw.startswith("figure://"):
        fname = raw[len("figure://") :].strip()
        if not fname:
            return None
        try:
            path = blob_store.target_path("figures", owner, project_id, fname, create=False)
            return path if path.exists() and path.is_file() else None
        except ValueError:
            return None
    # Disallow arbitrary server filesystem reads in multi-tenant Web mode
    if is_web_mode():
        return None
    p = Path(raw)
    return p if p.exists() and p.is_file() else None

GZNU_DECLARATION_TEXT = (
    "本人郑重声明：所呈交的毕业论文，是本人在指导老师的指导下，独立进行研究工作所取得的成果，"
    "成果不存在知识产权争议，除文中已经注明引用的内容外，本论文不含任何其他个人或集体已经发表或撰写过的作品成果，"
    "对本文的研究做出重要贡献的个人和集体均已在文中以明确方式标明。本人完全意识到本声明的法律结果由本人承担。"
)


# ------------------------------------------------------------------ low-level helpers
def _set_lang_zh_cn(rpr) -> None:
    lang = rpr.find(qn("w:lang"))
    if lang is None:
        lang = OxmlElement("w:lang")
        rpr.append(lang)
    lang.set(qn("w:val"), "en-US")
    lang.set(qn("w:eastAsia"), "zh-CN")
    lang.set(qn("w:bidi"), "ar-SA")


def _suppress_proofing_marks(doc) -> None:
    """Hide Word/WPS spellcheck & grammar wavy underlines on mixed CN/EN academic documents."""
    settings = doc.settings.element
    for tag in ("w:hideSpellingErrors", "w:hideGrammaticalErrors"):
        if settings.find(qn(tag)) is None:
            settings.append(OxmlElement(tag))


def _set_run_font(run, cn_font: str, en_font: str, size: float | None = None,
                  bold: bool | None = None, italic: bool | None = None) -> None:
    run.font.name = en_font
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), cn_font)
    rfonts.set(qn("w:ascii"), en_font)
    rfonts.set(qn("w:hAnsi"), en_font)
    _set_lang_zh_cn(rpr)
    if size:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if italic is not None:
        run.font.italic = italic
    run.font.color.rgb = RGBColor(0, 0, 0)


def _style_fonts(style, cn_font: str, en_font: str, size: float, bold: bool = False) -> None:
    style.font.name = en_font
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.color.rgb = RGBColor(0, 0, 0)
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), cn_font)
    rfonts.set(qn("w:ascii"), en_font)
    rfonts.set(qn("w:hAnsi"), en_font)
    _set_lang_zh_cn(rpr)


LATIN_NUM_RE = re.compile(
    r"([A-Za-z0-9](?:[A-Za-z0-9\.\-\+@/%]*[A-Za-z0-9%])?(?:\s+[A-Za-z0-9](?:[A-Za-z0-9\.\-\+@/%]*[A-Za-z0-9%])?)*)"
)


def _add_mixed_cjk_en_runs(p, text: str, cn_font: str, cn_size: float,
                           en_font: str, en_size: float) -> None:
    """Split text into CJK vs ASCII/numeric runs so each uses its mandated template font & size."""
    pos = 0
    for m in LATIN_NUM_RE.finditer(text):
        if m.start() > pos:
            r_cn = p.add_run(text[pos:m.start()])
            _set_run_font(r_cn, cn_font, en_font, cn_size, False)
        r_en = p.add_run(m.group(0))
        _set_run_font(r_en, cn_font, en_font, en_size, False)
        pos = m.end()
    if pos < len(text):
        r_cn = p.add_run(text[pos:])
        _set_run_font(r_cn, cn_font, en_font, cn_size, False)


def _add_hidden_tc_field(paragraph, label: str, level: int = 1) -> None:
    """Insert a hidden TC field so Word TOC \\o \"1-3\" \\f C picks up unnumbered front-matter headings."""
    for kind, content in (
        ("fldChar", "begin"),
        ("instrText", f' TC "{label}" \\f C \\l "{level}" '),
        ("fldChar", "end"),
    ):
        r = paragraph.add_run()
        rpr = r._element.get_or_add_rPr()
        rpr.append(OxmlElement("w:vanish"))
        if kind == "fldChar":
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), content)
            r._r.append(el)
        else:
            it = OxmlElement("w:instrText")
            it.set(qn("xml:space"), "preserve")
            it.text = content
            r._r.append(it)


def _add_right_dot_tab(p, pos_twips: int = 9072) -> None:
    ppr = p._p.get_or_add_pPr()
    tabs = ppr.find(qn("w:tabs"))
    if tabs is None:
        tabs = OxmlElement("w:tabs")
        ppr.append(tabs)
    tab = OxmlElement("w:tab")
    tab.set(qn("w:val"), "right")
    tab.set(qn("w:leader"), "dot")
    tab.set(qn("w:pos"), str(pos_twips))
    tabs.append(tab)


def _add_empty_line_15(doc, tpl: dict[str, Any], size: float = 12) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = 1.5
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.first_line_indent = Pt(0)
    _set_run_font(p.add_run(""), tpl["body_font"], tpl["en_font"], size)


def _apply_body_spacing(pf, tpl: dict[str, Any]) -> None:
    if tpl.get("body_line_rule") == "exact":
        pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        pf.line_spacing = Pt(float(tpl.get("body_line_pt") or 20))
    else:
        pf.line_spacing = float(tpl["line"])
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)


def _body_format(p, tpl: dict[str, Any], indent: bool = True, justify: bool = True) -> None:
    pf = p.paragraph_format
    _apply_body_spacing(pf, tpl)
    if justify:
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    if indent:
        pf.first_line_indent = Pt(float(tpl["size"]) * float(tpl["indent"]))
    else:
        pf.first_line_indent = Pt(0)


def _set_section_margins(sec, top_cm: float, bottom_cm: float, left_cm: float, right_cm: float) -> None:
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.top_margin = Cm(top_cm)
    sec.bottom_margin = Cm(bottom_cm)
    sec.left_margin = Cm(left_cm)
    sec.right_margin = Cm(right_cm)


def _set_page_number_format(sec, fmt: str = "decimal", start: int = 1) -> None:
    sect_pr = sec._sectPr
    pg = sect_pr.find(qn("w:pgNumType"))
    if pg is None:
        pg = OxmlElement("w:pgNumType")
        sect_pr.append(pg)
    pg.set(qn("w:fmt"), fmt)
    pg.set(qn("w:start"), str(start))


def _set_paragraph_bottom_border(p, sz: str = "6", color: str = "000000") -> None:
    ppr = p._p.get_or_add_pPr()
    pbdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), sz)
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), color)
    pbdr.append(bottom)
    ppr.append(pbdr)


def _add_field(paragraph, instr: str, placeholder: str = "",
               cn_font: str = "宋体", en_font: str = "Times New Roman", size: float = 10.5) -> None:
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    run._r.append(begin)
    _set_run_font(run, cn_font, en_font, size)

    run2 = paragraph.add_run()
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = instr
    run2._r.append(it)
    _set_run_font(run2, cn_font, en_font, size)

    run3 = paragraph.add_run()
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    run3._r.append(sep)
    _set_run_font(run3, cn_font, en_font, size)

    if placeholder:
        rp = paragraph.add_run(placeholder)
        _set_run_font(rp, cn_font, en_font, size)

    run4 = paragraph.add_run()
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run4._r.append(end)
    _set_run_font(run4, cn_font, en_font, size)


def _enable_update_fields(doc) -> None:
    settings = doc.settings.element
    el = settings.find(qn("w:updateFields"))
    if el is None:
        el = OxmlElement("w:updateFields")
        settings.append(el)
    el.set(qn("w:val"), "true")


def _max_figure_width_cm(tpl: dict[str, Any], img_source: Any, *, in_table: bool = False) -> float:
    """Compute safe image width strictly within printable text area (A4 minus margins) & height cap (SCH-10)."""
    left = float(tpl.get("margin_left_cm") or 3.17)
    right = float(tpl.get("margin_right_cm") or 3.17)
    avail_w = max(6.0, 21.0 - left - right - (1.8 if in_table else 0.2))
    target_w = min(avail_w, 14.5)
    try:
        from PIL import Image

        if hasattr(img_source, "seek"):
            pos = img_source.tell()
            img_source.seek(0)
            with Image.open(img_source) as im:
                pw, ph = im.size
            img_source.seek(pos)
        else:
            with Image.open(img_source) as im:
                pw, ph = im.size
        if pw > 0 and ph > 0:
            max_h = 17.5
            if target_w * (ph / pw) > max_h:
                target_w = max(3.0, max_h * (pw / ph))
    except Exception:
        pass
    return round(target_w, 2)


def _add_text_with_citations(p, text: str, tpl: dict[str, Any],
                             cn_font: str | None = None, size: float | None = None) -> None:
    size = size or float(tpl["size"])
    cn_font = cn_font or tpl["body_font"]
    # Split inline code spans first so `arr[1]` or `a*b` inside backticks is never superscripted or italicized
    for part in re.split(r"(`[^`\n]+`)", text):
        if not part:
            continue
        if part.startswith("`") and part.endswith("`") and len(part) >= 2:
            run = p.add_run(part[1:-1])
            _set_run_font(run, cn_font, tpl["en_font"], size)
            continue
        ranges = _consistency._protected_ranges(part)
        pos = 0
        for m in CITE_RE.finditer(part):
            if _consistency._is_likely_non_citation(part, m, ranges):
                continue
            if m.start() > pos:
                _append_inline_styled(p, part[pos : m.start()], tpl, cn_font, size)
            run = p.add_run(m.group(0))
            _set_run_font(run, cn_font, tpl["en_font"], min(size, 10.5))
            run.font.superscript = True
            pos = m.end()
        if pos < len(part):
            _append_inline_styled(p, part[pos:], tpl, cn_font, size)


def _append_inline_styled(p, seg: str, tpl: dict[str, Any], cn_font: str, size: float) -> None:
    for bseg in re.split(r"(\*\*[^*]+\*\*|\*[^*\n]+\*|\$[^\$\n]{1,120}?\$)", seg):
        if not bseg:
            continue
        if bseg.startswith("**") and bseg.endswith("**") and len(bseg) > 4:
            run = p.add_run(bseg[2:-2])
            _set_run_font(run, cn_font, tpl["en_font"], size, bold=True)
        elif bseg.startswith("*") and bseg.endswith("*") and len(bseg) > 2:
            run = p.add_run(bseg[1:-1])
            _set_run_font(run, cn_font, tpl["en_font"], size, italic=True)
        elif bseg.startswith("$") and bseg.endswith("$") and len(bseg) > 2 and not re.fullmatch(r"\$\d+(?:\.\d+)?\$", bseg):
            if not omml.append_omml_to_paragraph(p, bseg[1:-1]):
                _append_math_runs(p, bseg[1:-1], tpl, size)
        else:
            run = p.add_run(bseg)
            _set_run_font(run, cn_font, tpl["en_font"], size)


def _remove_table_borders(table) -> None:
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "bottom", "left", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "nil")
        borders.append(el)
    tbl_pr.append(borders)


def _three_line_table(doc, header: list[str], rows: list[list[str]], tpl: dict[str, Any],
                      col_widths_cm: list[float] | None = None) -> None:
    ncol = len(header)
    table = doc.add_table(rows=1, cols=ncol)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    t_size = float(tpl.get("table_size") or 10.5)

    def _put(cell, text: str, bold: bool = False, align=WD_ALIGN_PARAGRAPH.CENTER) -> None:
        cell.text = ""
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        para = cell.paragraphs[0]
        para.alignment = align
        para.paragraph_format.space_before = Pt(2)
        para.paragraph_format.space_after = Pt(2)
        para.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
        run = para.add_run(re.sub(r"`([^`]+)`", r"\1", str(text)))
        _set_run_font(run, tpl["title_font"] if bold else tpl["body_font"], tpl["en_font"], t_size, bold)

    for j, h in enumerate(header):
        _put(table.rows[0].cells[j], h, bold=True)
    for row in rows:
        cells = table.add_row().cells
        for j in range(ncol):
            val = row[j] if j < len(row) else ""
            # Longer prose columns align left for readability
            align = WD_ALIGN_PARAGRAPH.LEFT if (j >= 1 and len(str(val)) > 16) else WD_ALIGN_PARAGRAPH.CENTER
            _put(cells[j], val, bold=False, align=align)

    if col_widths_cm and len(col_widths_cm) == ncol:
        for row in table.rows:
            for j, w in enumerate(col_widths_cm):
                row.cells[j].width = Cm(w)

    # Set tblPr borders
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "bottom"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "12")
        el.set(qn("w:color"), "000000")
        borders.append(el)
    for edge in ("left", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "nil")
        borders.append(el)
    tbl_pr.append(borders)
    # Header bottom horizontal line (thin 0.75pt)
    for cell in table.rows[0].cells:
        tc_pr = cell._tc.get_or_add_tcPr()
        tc_b = OxmlElement("w:tcBorders")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bottom.set(qn("w:sz"), "6")
        bottom.set(qn("w:color"), "000000")
        tc_b.append(bottom)
        tc_pr.append(tc_b)
    # Prevent row splitting across pages
    for row in table.rows:
        tr_pr = row._tr.get_or_add_trPr()
        tr_pr.append(OxmlElement("w:cantSplit"))


def _add_equation_block(doc, formula: str, eq_no: str, tpl: dict[str, Any]) -> None:
    tbl = doc.add_table(rows=1, cols=2)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    _remove_table_borders(tbl)
    c_left, c_right = tbl.rows[0].cells[0], tbl.rows[0].cells[1]
    c_left.width = Cm(13.5)
    c_right.width = Cm(2.3)
    c_left.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
    c_right.vertical_alignment = WD_ALIGN_VERTICAL.CENTER

    p_l = c_left.paragraphs[0]
    p_l.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_l.paragraph_format.space_before = Pt(4)
    p_l.paragraph_format.space_after = Pt(4)
    p_l.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
    if not omml.append_omml_to_paragraph(p_l, formula.strip()):
        _append_math_runs(p_l, formula.strip(), tpl, float(tpl["size"]))

    p_r = c_right.paragraphs[0]
    p_r.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_r.paragraph_format.space_before = Pt(4)
    p_r.paragraph_format.space_after = Pt(4)
    p_r.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
    if eq_no:
        _set_run_font(p_r.add_run(f"({eq_no})"), tpl["body_font"], tpl["en_font"], float(tpl["size"]))


LAST_MISSING_FIGURES: list[str] = []


def _split_md_table_row(line: str) -> list[str]:
    """Split a markdown table row respecting escaped pipes (\\|)."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith(r"\|"):
        s = s[:-1]
    cells: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            buf.append("|")
            i += 2
        elif s[i] == "|":
            cells.append("".join(buf).strip())
            buf.clear()
            i += 1
        else:
            buf.append(s[i])
            i += 1
    cells.append("".join(buf).strip())
    return cells


def _join_wrapped_lines(block: str) -> str:
    """Join wrapped lines while inserting a space between adjacent ASCII words/punctuation."""
    parts = [ln.strip() for ln in (block or "").splitlines() if ln.strip()]
    if not parts:
        return ""
    out = parts[0]
    for nxt in parts[1:]:
        if out and nxt and out[-1].isascii() and nxt[0].isascii() and out[-1].isalnum() and nxt[0].isalnum():
            out += " " + nxt
        elif out and nxt and out[-1] in ",.;:!?)" and nxt[0].isascii():
            out += " " + nxt
        else:
            out += nxt
    return out.strip()


def _parse_md_table(lines: list[str]) -> tuple[list[str], list[list[str]]] | None:
    rows = [_split_md_table_row(ln) for ln in lines if ln.strip()]
    if len(rows) < 2:
        return None
    header, body = rows[0], rows[1:]
    if body and all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in body[0] if c):
        body = body[1:]
    return header, body


def _footer_page_numbers(section, tpl: dict[str, Any], fmt: str = "decimal", start: int = 1) -> None:
    footer = section.footer
    footer.is_linked_to_previous = False
    p = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    _add_field(p, "PAGE", "1", cn_font=tpl["body_font"], en_font=tpl["en_font"], size=10.5)
    _set_page_number_format(section, fmt=fmt, start=start)


def _header_text(section, text: str, tpl: dict[str, Any]) -> None:
    header = section.header
    header.is_linked_to_previous = False
    p = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
    p.text = ""
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(2)
    _set_run_font(p.add_run(text), tpl["body_font"], tpl["en_font"], 10.5)
    _set_paragraph_bottom_border(p, sz="6", color="000000")


def _clear_header_footer(section) -> None:
    section.header.is_linked_to_previous = False
    section.footer.is_linked_to_previous = False
    for p in section.header.paragraphs:
        p.text = ""
    for p in section.footer.paragraphs:
        p.text = ""


def _centered_heading(doc, text: str, tpl: dict[str, Any], size: float,
                      space_after_pt: float = 12, font: str | None = None) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(space_after_pt)
    p.paragraph_format.first_line_indent = Pt(0)
    _set_run_font(p.add_run(text), font or tpl["title_font"], tpl["en_font"], size, True)


