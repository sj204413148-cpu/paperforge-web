"""Pluggable Word layout templates (built-ins + per-tenant DB in web mode + local JSON files)."""
from __future__ import annotations

import io
import json
import re
from collections import Counter
from typing import Any

from . import storage
from .config import get_templates_dir, is_web_mode, safe_child_path

BASE_TEMPLATE: dict[str, Any] = {
    "title_font": "黑体",
    "body_font": "宋体",
    "en_font": "Times New Roman",
    "size": 12,
    "title_size": 22,
    "h1_size": 15,
    "h2_size": 13,
    "h3_size": 12,
    "h4_size": 12,
    "line": 1.5,
    "indent": 2,
    "margin_top_cm": 2.54,
    "margin_bottom_cm": 2.54,
    "margin_left_cm": 3.17,
    "margin_right_cm": 3.17,
}

_GZNU_COMMON: dict[str, Any] = {
    **BASE_TEMPLATE,
    "title_font": "黑体",
    "body_font": "宋体",
    "en_font": "Times New Roman",
    "size": 12,
    "title_size": 22,
    "h1_size": 14,
    "h2_size": 12,
    "h3_size": 12,
    "h4_size": 12,
    "h1_font": "黑体",
    "h2_font": "楷体",
    "h3_font": "宋体",
    "h4_font": "宋体",
    "line": 1.5,
    "body_line_rule": "exact",
    "body_line_pt": 20,
    "indent": 2,
    "cover_margin_top_cm": 2.54,
    "cover_margin_bottom_cm": 2.54,
    "cover_margin_left_cm": 3.18,
    "cover_margin_right_cm": 3.18,
    "margin_top_cm": 3.0,
    "margin_bottom_cm": 2.5,
    "margin_left_cm": 3.0,
    "margin_right_cm": 2.0,
    "header_text": "贵州师范大学本科毕业论文",
    "roman_front_matter": True,
    "inline_abstract_heading": True,
    "abstract_title_font": "方正小标宋简体",
    "abstract_title_size": 18,
    "abstract_author_font": "楷体",
    "abstract_author_size": 14,
    "abstract_body_font": "楷体",
    "abstract_body_size": 10.5,
    "abstract_max_chars": 300,
    "ref_title_size": 15,
    "ref_title_align": "left",
    "ref_size": 10.5,
    "caption_font": "黑体",
    "caption_size": 10.5,
    "table_size": 10.5,
    "min_refs": 10,
    "school_name": "贵州师范大学",
    "doc_label": "本科毕业论文",
    "cover_style": "gznu_thesis",
    "front_order": "toc_first",
    "auto_declaration": True,
    "include_toc_default": True,
    "include_abstract_default": True,
}

BUILTIN_TEMPLATES: dict[str, dict[str, Any]] = {
    "通用": {**BASE_TEMPLATE, "name": "通用", "description": "学位论文通用格式：黑体标题、宋体小四、1.5 倍行距"},
    "理工": {**BASE_TEMPLATE, "name": "理工", "description": "理工类：宋体小四、1.5 倍行距、较紧凑页边距",
             "margin_left_cm": 3.0, "margin_right_cm": 2.5},
    "社科": {**BASE_TEMPLATE, "name": "社科", "description": "人文社科类：宋体小四、1.5 倍行距、标准页边距"},
    "法学": {**BASE_TEMPLATE, "name": "法学", "description": "法学类：仿宋正文、黑体标题", "body_font": "仿宋"},
    "贵州师范大学本科（理工农类）": {
        **_GZNU_COMMON,
        "name": "贵州师范大学本科（理工农类）",
        "heading_style": "numeric",
        "thesis_code_prefix": "B",
        "description": "官方校发〔2019〕69号：封面+罗马前置页码+正文宋体小四固定值20磅+1/1.1/1.1.1标题+三线表+诚信声明",
    },
    "贵州师范大学本科（人文社科/艺体类）": {
        **_GZNU_COMMON,
        "name": "贵州师范大学本科（人文社科/艺体类）",
        "heading_style": "cn_arts",
        "thesis_code_prefix": "A/C",
        "description": "官方校发〔2019〕69号：人文社科/艺体类，一/（一）/1./（1）四级标题规范+摘要≤300字+诚信声明",
    },
    "贵州师范大学开题报告（表格标准版）": {
        **BASE_TEMPLATE,
        "name": "贵州师范大学开题报告（表格标准版）",
        "description": "官方附件1标准 4×8 合并表格开题报告：课题名称/学生导师栏/五小节与参考文献/指导教师意见签名栏",
        "size": 10.5,
        "line": 1.35,
        "margin_top_cm": 2.54,
        "margin_bottom_cm": 2.54,
        "margin_left_cm": 3.17,
        "margin_right_cm": 3.17,
        "school_name": "贵州师范大学",
        "doc_label": "本科毕业论文(设计)开题报告",
        "export_mode": "gznu_proposal_table",
        "min_refs": 10,
        "include_toc_default": False,
        "include_abstract_default": False,
    },
    "贵州师范大学文献综述 / 设计方案报告": {
        **BASE_TEMPLATE,
        "name": "贵州师范大学文献综述 / 设计方案报告",
        "description": "官方质量标准版：右上学科代码+学号封面、无多余目录/英文摘要、参考文献≥10篇（综述≈2000字/方案≈1500字）",
        "size": 12,
        "h1_size": 14,
        "h2_size": 12,
        "h3_size": 12,
        "h1_font": "黑体",
        "h2_font": "楷体",
        "h3_font": "宋体",
        "line": 1.5,
        "body_line_rule": "exact",
        "body_line_pt": 20,
        "margin_top_cm": 3.0,
        "margin_bottom_cm": 2.5,
        "margin_left_cm": 3.0,
        "margin_right_cm": 2.0,
        "school_name": "贵州师范大学",
        "doc_label": "本科毕业论文（设计）方案报告",
        "cover_style": "gznu_design_report",
        "header_text": "",
        "min_refs": 10,
        "include_toc_default": False,
        "include_abstract_default": False,
        "auto_declaration": False,
    },
    # Backwards-compatible alias for existing projects
    "贵州师范大学本科": {
        **_GZNU_COMMON,
        "name": "贵州师范大学本科",
        "heading_style": "numeric",
        "thesis_code_prefix": "B",
        "description": "兼容别名（等同于贵州师范大学本科（理工农类））：官方校发〔2019〕69号规范",
    },
}

HIDDEN_BUILTIN_ALIASES: set[str] = {"贵州师范大学本科"}
_SAFE_NAME = re.compile(r"^[\w\u4e00-\u9fff()（）\- ]{1,40}$")
_NUMERIC_KEYS = {k for k, v in BASE_TEMPLATE.items() if isinstance(v, (int, float))}
_FONT_KEYS = {"title_font", "body_font", "en_font"}


def _normalize(data: dict[str, Any], name: str) -> dict[str, Any]:
    tpl = {**BASE_TEMPLATE}
    # Preserve extended template keys (e.g., GZNU school-specific typography fields)
    for k, v in data.items():
        if k in ("builtin", "name", "description") or k in _NUMERIC_KEYS or k in _FONT_KEYS:
            continue
        if isinstance(v, (str, int, float, bool)):
            tpl[k] = v
    for k in _NUMERIC_KEYS:
        if k in data:
            try:
                tpl[k] = float(data[k])
            except (TypeError, ValueError):
                pass
    for k in _FONT_KEYS:
        if str(data.get(k) or "").strip():
            tpl[k] = str(data[k]).strip()[:40]
    tpl["name"] = name
    tpl["description"] = str(data.get("description") or "")[:200]
    return tpl


def _validate_name(name: str) -> str:
    name = str(name or "").strip()
    if not _SAFE_NAME.match(name):
        raise ValueError("模板名不合法（1-40 字符，仅限中英文、数字、空格、括号、连字符、下划线）")
    return name


def load_templates(user_id: str = "local") -> dict[str, dict[str, Any]]:
    out = {k: {**v, "builtin": True} for k, v in BUILTIN_TEMPLATES.items()}
    if is_web_mode():
        for row in storage.list_user_templates(user_id):
            name = str(row.get("name") or "").strip()
            data = row.get("payload") or {}
            if not name or name in BUILTIN_TEMPLATES or not _SAFE_NAME.match(name):
                continue
            out[name] = {**_normalize(data, name), "builtin": False}
        return out

    for path in sorted(get_templates_dir().glob("*.json")):
        try:
            data = json.loads(path.read_text("utf-8"))
            if not isinstance(data, dict):
                continue
            name = str(data.get("name") or path.stem).strip()
            if name in BUILTIN_TEMPLATES or not _SAFE_NAME.match(name):
                continue
            out[name] = {**_normalize(data, name), "builtin": False}
        except Exception:
            continue
    return out


def list_templates(user_id: str = "local", *, include_hidden: bool = False) -> list[dict[str, Any]]:
    return [
        {"name": k, "description": v.get("description", ""), "builtin": bool(v.get("builtin"))}
        for k, v in load_templates(user_id=user_id).items()
        if include_hidden or k not in HIDDEN_BUILTIN_ALIASES
    ]


def get_template(name: str | None, user_id: str = "local") -> dict[str, Any]:
    tpls = load_templates(user_id=user_id)
    key = (name or "通用").strip()
    return tpls.get(key) or tpls["通用"]


def save_template(payload: dict[str, Any], user_id: str = "local") -> dict[str, Any]:
    name = _validate_name(payload.get("name", ""))
    if name in BUILTIN_TEMPLATES:
        raise ValueError("不能覆盖内置模板，请更换名称")
    tpl = _normalize(payload, name)
    if is_web_mode():
        storage.upsert_user_template(user_id, name, tpl)
        return {**tpl, "builtin": False}
    path = safe_child_path(get_templates_dir(), f"{name}.json")
    path.write_text(json.dumps(tpl, ensure_ascii=False, indent=2), "utf-8")
    return {**tpl, "builtin": False}


def delete_template(name: str, user_id: str = "local") -> bool:
    name = _validate_name(name)
    if name in BUILTIN_TEMPLATES:
        raise ValueError("内置模板不能删除")
    if is_web_mode():
        return storage.delete_user_template(user_id, name)
    path = safe_child_path(get_templates_dir(), f"{name}.json")
    if path.exists():
        path.unlink()
        return True
    return False


def _read_style_eastasia_font(style) -> str:
    try:
        rpr = style.element.rPr
        if rpr is not None:
            rfonts = rpr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rFonts")
            if rfonts is not None:
                val = rfonts.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}eastAsia")
                if val:
                    return val.strip()
    except Exception:
        pass
    try:
        if style.font.name:
            return str(style.font.name).strip()
    except Exception:
        pass
    return ""


def _read_run_fonts(run) -> tuple[str, str, float | None]:
    cn = en = ""
    size = None
    try:
        rpr = run._r.rPr
        if rpr is not None:
            rfonts = rpr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rFonts")
            if rfonts is not None:
                cn = (rfonts.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}eastAsia") or "").strip()
                en = (rfonts.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}ascii") or "").strip()
    except Exception:
        pass
    try:
        if run.font.size is not None:
            size = round(float(run.font.size.pt), 1)
    except Exception:
        pass
    return cn, en, size


def extract_template_from_docx(data: bytes, name: str = "", description: str = "") -> dict[str, Any]:
    """Extract page margins, body/heading fonts, font sizes, line spacing, and indent from a sample .docx."""
    from docx import Document

    doc = Document(io.BytesIO(data))
    extracted: list[str] = []
    out: dict[str, Any] = {
        **BASE_TEMPLATE,
        "name": (name or "").strip()[:40] or "自定义提取模板",
        "description": (description or "从上传的样例 .docx 自动提取").strip()[:200],
    }

    # 1. Margins from first body-like section (prefer last section if multiple)
    sec = doc.sections[-1] if doc.sections else None
    if sec is not None:
        try:
            out["margin_top_cm"] = round(max(1.0, min(5.0, sec.top_margin.cm)), 2)
            out["margin_bottom_cm"] = round(max(1.0, min(5.0, sec.bottom_margin.cm)), 2)
            out["margin_left_cm"] = round(max(1.0, min(5.0, sec.left_margin.cm)), 2)
            out["margin_right_cm"] = round(max(1.0, min(5.0, sec.right_margin.cm)), 2)
            extracted.append("页边距")
        except Exception:
            pass
        try:
            hdr_text = " ".join(p.text.strip() for p in sec.header.paragraphs if p.text.strip())
            if hdr_text and len(hdr_text) <= 40:
                out["header_text"] = hdr_text
                extracted.append("页眉文本")
        except Exception:
            pass

    # 2. Sample body paragraphs & heading styles
    cn_counter: Counter[str] = Counter()
    en_counter: Counter[str] = Counter()
    size_counter: Counter[float] = Counter()
    line_samples: list[float] = []
    exact_line_samples: list[float] = []
    indent_samples: list[float] = []

    for p in doc.paragraphs[:180]:
        txt = (p.text or "").strip()
        if len(txt) < 12:
            continue
        st_name = (p.style.name or "").lower() if p.style else ""
        if "heading" in st_name or "toc" in st_name or "title" in st_name:
            continue
        for r in p.runs:
            if not (r.text or "").strip():
                continue
            cn, en, sz = _read_run_fonts(r)
            if cn:
                cn_counter[cn] += len(r.text)
            if en and not re.search(r"[\u4e00-\u9fa5]", r.text):
                en_counter[en] += len(r.text)
            if sz and 8 <= sz <= 18:
                size_counter[sz] += len(r.text)
        pf = p.paragraph_format
        if pf.line_spacing is not None:
            try:
                from docx.enum.text import WD_LINE_SPACING

                if pf.line_spacing_rule == WD_LINE_SPACING.EXACTLY and hasattr(pf.line_spacing, "pt"):
                    pt_val = round(float(pf.line_spacing.pt), 1)
                    if 8.0 <= pt_val <= 48.0:
                        exact_line_samples.append(pt_val)
                else:
                    ls = float(pf.line_spacing)
                    if 1.0 <= ls <= 3.0:
                        line_samples.append(round(ls, 2))
            except Exception:
                pass
        if pf.first_line_indent is not None:
            try:
                ind_pt = float(pf.first_line_indent.pt)
                if 0 <= ind_pt <= 48:
                    indent_samples.append(ind_pt)
            except Exception:
                pass

    normal_font = _read_style_eastasia_font(doc.styles["Normal"]) if "Normal" in doc.styles else ""
    if cn_counter:
        out["body_font"] = cn_counter.most_common(1)[0][0]
        extracted.append("正文中文字体")
    elif normal_font:
        out["body_font"] = normal_font
        extracted.append("正文中文字体")

    if en_counter:
        out["en_font"] = en_counter.most_common(1)[0][0]
        extracted.append("西文字体")

    if size_counter:
        out["size"] = float(size_counter.most_common(1)[0][0])
        extracted.append("正文字号")
    elif "Normal" in doc.styles and doc.styles["Normal"].font.size:
        out["size"] = round(float(doc.styles["Normal"].font.size.pt), 1)
        extracted.append("正文字号")

    if exact_line_samples:
        out["body_line_rule"] = "exact"
        out["body_line_pt"] = Counter(exact_line_samples).most_common(1)[0][0]
        extracted.append("固定行距")
    elif line_samples:
        out["line"] = round(max(1.0, min(2.5, Counter(line_samples).most_common(1)[0][0])), 2)
        extracted.append("行距")

    if indent_samples:
        base_sz = float(out["size"] or 12)
        mode_pt = Counter(indent_samples).most_common(1)[0][0]
        est_chars = 0.0 if mode_pt == 0 else (round(mode_pt / max(8.0, base_sz) * 2) / 2)
        out["indent"] = max(0.0, min(4.0, est_chars))
        extracted.append("首行缩进")

    h_fonts: Counter[str] = Counter()
    for lvl, key in ((1, "h1_size"), (2, "h2_size"), (3, "h3_size")):
        st_name = f"Heading {lvl}"
        if st_name in doc.styles:
            st = doc.styles[st_name]
            hf = _read_style_eastasia_font(st)
            if hf:
                h_fonts[hf] += 1
                out[f"h{lvl}_font"] = hf
            if st.font.size is not None:
                sz = round(float(st.font.size.pt), 1)
                if 9 <= sz <= 28:
                    out[key] = sz
                    extracted.append(f"{lvl}级标题字号")
    if h_fonts:
        out["title_font"] = h_fonts.most_common(1)[0][0]
        extracted.append("标题字体")

    out["extracted_fields"] = list(dict.fromkeys(extracted))
    return out
