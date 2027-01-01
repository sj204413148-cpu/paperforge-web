"""Pluggable Word layout templates (built-ins + per-tenant DB in web mode + local JSON files)."""
from __future__ import annotations

import json
import re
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
    "h1_font": "黑体",
    "h2_font": "楷体",
    "h3_font": "宋体",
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


def list_templates(user_id: str = "local") -> list[dict[str, Any]]:
    return [
        {"name": k, "description": v.get("description", ""), "builtin": bool(v.get("builtin"))}
        for k, v in load_templates(user_id=user_id).items()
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
