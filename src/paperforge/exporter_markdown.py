"""Markdown and Markdown+Figures ZIP export helpers."""
from __future__ import annotations

import base64
import datetime as _dt
import mimetypes
import re
import zipfile
from pathlib import Path
from typing import Any

from . import exporter_docx_xml as _xml
from .blob import blob_store
from .scholar import format_gbt7714
from .templates import get_template

_resolve_figure_path = _xml._resolve_figure_path
GZNU_DECLARATION_TEXT = _xml.GZNU_DECLARATION_TEXT

# ------------------------------------------------------------------ Markdown export
def _yaml_str(v: str) -> str:
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _rewrite_md_figures(
    text: str,
    owner: str,
    pid: str,
    *,
    figure_mode: str = "base64",
    collected_files: dict[str, Path] | None = None,
    missing_sink: list[str] | None = None,
) -> str:
    """Resolve figure://<stored> references for portable Markdown or Markdown+Zip exports."""
    if not text or "figure://" not in text:
        return text

    target_missing = _xml.LAST_MISSING_FIGURES if missing_sink is None else missing_sink

    def _repl(m: re.Match[str]) -> str:
        cap = m.group(1)
        target = m.group(2).strip()
        if not target.startswith("figure://"):
            return m.group(0)
        img_path = _resolve_figure_path(target, owner, pid)
        if img_path is None:
            target_missing.append(cap or target)
            return f"【图片缺失：{cap or target}】"
        if figure_mode == "zip":
            rel_name = img_path.name
            if collected_files is not None:
                collected_files[rel_name] = img_path
            return f"![{cap}](./figures/{rel_name})"
        if figure_mode == "raw":
            return m.group(0)
        # Default: self-contained data URI so local Markdown editors render without broken links
        mime = mimetypes.guess_type(img_path.name)[0] or "image/png"
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        return f"![{cap}](data:{mime};base64,{b64})"

    return re.sub(r"!\[(.*?)\]\((figure://[^)\s]+)\)", _repl, text)


def _render_markdown_text(
    project: dict[str, Any],
    sections: list[dict[str, Any]],
    refs: list[dict[str, Any]],
    owner: str,
    *,
    figure_mode: str = "base64",
    collected_files: dict[str, Path] | None = None,
    missing_sink: list[str] | None = None,
) -> str:
    meta = project.get("meta") or {}
    abstract = meta.get("abstract") or {}
    pid = str(project["id"])
    lines = [
        "---",
        f"title: {_yaml_str(project.get('title', ''))}",
        f"doc_type: {_yaml_str(project.get('doc_type', ''))}",
        f"degree: {_yaml_str(project.get('degree', ''))}",
        f"keywords: {_yaml_str(abstract.get('keywords_zh', ''))}",
        f"generated: {_dt.date.today().isoformat()}",
        "---",
        "",
        f"# {project.get('title', '')}",
        "",
    ]
    if abstract.get("abstract_zh"):
        lines += ["## 摘要", "", abstract["abstract_zh"].strip(), "",
                  f"**关键词：** {abstract.get('keywords_zh', '')}", ""]
    if abstract.get("abstract_en"):
        lines += ["## Abstract", "", abstract["abstract_en"].strip(), "",
                  f"**Keywords:** {abstract.get('keywords_en', '')}", ""]
    for s in sections:
        level = max(1, min(4, int(s.get("level") or 1)))
        lines += [f"{'#' * (level + 1)} {s['heading']}", ""]
        content = (s.get("content") or "").strip()
        if content:
            content = _rewrite_md_figures(
                content, owner, pid, figure_mode=figure_mode,
                collected_files=collected_files, missing_sink=missing_sink,
            )
            lines += [content, ""]
    if refs:
        lines += ["## 参考文献", ""]
        lines += [format_gbt7714(r, i) for i, r in enumerate(refs, 1)]
        lines.append("")
    declaration_text = str(meta.get("declaration") or "").strip()
    if not declaration_text:
        tpl_now = get_template(project.get("school_template"), user_id=owner)
        if tpl_now.get("auto_declaration") and project.get("doc_type") == "毕业初稿":
            declaration_text = GZNU_DECLARATION_TEXT
    if declaration_text:
        lines += ["## 诚信声明", "", declaration_text, ""]
    if meta.get("acknowledgements"):
        lines += ["## 致谢", "", str(meta["acknowledgements"]).strip(), ""]
    return "\n".join(lines)


def build_markdown(project: dict[str, Any], sections: list[dict[str, Any]],
                   refs: list[dict[str, Any]], out_path: Path | None = None,
                   user_id: str | None = None, figure_mode: str = "base64",
                   missing_out: list[str] | None = None) -> Path:
    owner = str(user_id or project.get("user_id") or "local")
    missing_sink: list[str] = missing_out if missing_out is not None else []
    md_text = _render_markdown_text(
        project, sections, refs, owner, figure_mode=figure_mode, missing_sink=missing_sink,
    )
    out = out_path or blob_store.target_path("exports", owner, str(project["id"]), f"{project['id']}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md_text, encoding="utf-8")
    if missing_out is None:
        _xml.LAST_MISSING_FIGURES[:] = list(missing_sink)
    return out


def build_markdown_zip(project: dict[str, Any], sections: list[dict[str, Any]],
                       refs: list[dict[str, Any]], out_path: Path | None = None,
                       user_id: str | None = None,
                       missing_out: list[str] | None = None) -> Path:
    """Export a portable .zip containing the Markdown file (./figures/ links) and all referenced images."""
    owner = str(user_id or project.get("user_id") or "local")
    missing_sink: list[str] = missing_out if missing_out is not None else []
    collected: dict[str, Path] = {}
    md_text = _render_markdown_text(
        project, sections, refs, owner, figure_mode="zip",
        collected_files=collected, missing_sink=missing_sink,
    )
    out = out_path or blob_store.target_path("exports", owner, str(project["id"]), f"{project['id']}.zip")
    out.parent.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(project.get("title") or "paper")).strip(". ")[:60] or "paper"
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{safe_stem}.md", md_text.encode("utf-8"))
        for name, img_path in collected.items():
            zf.write(img_path, arcname=f"figures/{name}")
    if missing_out is None:
        _xml.LAST_MISSING_FIGURES[:] = list(missing_sink)
    return out
