"""Upload parsing (.docx / .txt / .md / .pdf) and PII scrubbing for prompts."""
from __future__ import annotations

import re
from pathlib import Path


def clean_whitespace(text: str) -> str:
    t = re.sub(r"[ \t\u3000]+", " ", text or "")
    t = re.sub(r"\r\n?", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def scrub_pii(text: str) -> str:
    """Mask personal identifiers before sending user materials to external LLMs."""
    t = str(text or "")
    # Chinese mobile numbers
    t = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[电话]", t)
    # 18-char Chinese ID numbers
    t = re.sub(r"(?<!\d)\d{17}[\dXx](?!\d)", "[证件号]", t)
    # Labeled student/employee IDs (avoid masking 13-digit ISBNs or millisecond timestamps)
    t = re.sub(
        r"((?:学\s*号|工\s*号|考\s*号|准考证号|学生编号)\s*[:：]?\s*)\d{6,16}",
        r"\1[学号]",
        t,
    )
    # Email addresses
    t = re.sub(r"[\w.\-+]+@[\w.\-]+\.\w{2,}", "[邮箱]", t)
    # Explicit labeled header fields
    t = re.sub(
        r"(?m)^(姓\s*名|学\s*号|联系电话|手\s*机|电子邮箱|E-?mail|指导教师|导\s*师)\s*[:：].{0,50}$",
        "",
        t,
        flags=re.I,
    )
    return clean_whitespace(t)


def read_docx(path: Path) -> str:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(str(path))
    parts: list[str] = []
    # Walk body elements in original document order so tables stay in their true chapter position
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            txt = Paragraph(child, doc).text.strip()
            if txt:
                parts.append(txt)
        elif child.tag == qn("w:tbl"):
            table = Table(child, doc)
            for row in table.rows:
                cells = [re.sub(r"\s+", " ", c.text).strip() for c in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
    return clean_whitespace("\n".join(parts))


def read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    reader = PdfReader(str(path))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    return clean_whitespace("\n\n".join(p for p in pages if p))


def read_document(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return read_docx(path)
    if suffix == ".pdf":
        return read_pdf(path)
    if suffix in (".txt", ".md"):
        for enc in ("utf-8", "utf-8-sig", "gb18030", "gbk", "utf-16"):
            try:
                return clean_whitespace(path.read_text(encoding=enc))
            except Exception:
                continue
    raise ValueError(f"不支持的文件格式：{suffix}（仅支持 .docx / .pdf / .txt / .md）")


def extract_keypoints(text: str, limit: int = 30) -> list[str]:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    out: list[str] = []
    heading_re = re.compile(
        r"^(?:#{1,4}\s+|[一二三四五六七八九十]+[、\.]|（[一二三四五六七八九十]+）|"
        r"\d+(?:\.\d+)*[\s、\.]|第[一二三四五六七八九十\d]+[章节])"
    )
    key_terms = ("研究目标", "研究内容", "研究方法", "研究意义", "创新点", "技术路线", "预期成果", "核心问题")
    for line in lines:
        if len(line) < 5:
            continue
        if heading_re.match(line):
            out.append(line[:100])
        elif any(k in line for k in key_terms):
            out.append(line[:140])
        if len(out) >= limit:
            break
    return out


def summarize_material(text: str, budget: int = 3000) -> str:
    cleaned = clean_whitespace(text)
    if not cleaned:
        return ""
    if len(cleaned) <= budget:
        return cleaned
    kp = extract_keypoints(cleaned)
    head_len = int(budget * 0.55)
    tail_len = int(budget * 0.2)
    parts: list[str] = []
    if kp:
        parts.append("【结构要点】\n" + "\n".join(kp))
    parts.append("【正文前段】\n" + cleaned[:head_len])
    parts.append("【正文后段】\n" + cleaned[-tail_len:])
    return "\n\n".join(parts)[:budget]
