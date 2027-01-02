"""CNKI / Wanfang / VIP / RefWorks / NoteExpress / EndNote / RIS / BibTeX / GB/T 7714 parsers."""
from __future__ import annotations

import html
import re
from typing import Any


def _clean(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", "", html.unescape(s))
    return re.sub(r"\s+", " ", s).strip()


def _detect_lang(raw_lang: str | None, title: str = "", container: str = "") -> str:
    from .scholar import _detect_lang as _dl
    return _dl(raw_lang, title, container)


def is_ref_unverified(ref: dict[str, Any]) -> bool:
    from .scholar import is_ref_unverified as _iru
    return _iru(ref)


def dedup_references(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from .scholar import dedup_references as _dr
    return _dr(refs)


# ------------------------------------------------------------------ Paste / CNKI Multi-Format Parser
def decode_reference_bytes(data: bytes) -> str:
    """Decode exported reference files supporting UTF-8-BOM, UTF-8, and GB18030/GBK."""
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _year_of(s: str) -> str:
    m = re.search(r"(19|20)\d{2}", s or "")
    return m.group(0) if m else ""


def _date_or_year(val: str, keep_full_date: bool = False) -> str:
    s = str(val or "").strip()
    if keep_full_date:
        m = re.search(r"((?:19|20)\d{2})\s*[-/\.年]\s*(\d{1,2})\s*[-/\.月]\s*(\d{1,2})", s)
        if m:
            return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return _year_of(s) or s[:10]


def _norm_issue(val: str) -> str:
    v = str(val or "").strip()
    if re.fullmatch(r"0+[1-9]\d*", v):
        return str(int(v))
    return v


def _clean_single_author(a: str) -> str:
    s = re.sub(r"\s+", " ", str(a or "")).strip(" .。;；,，")
    if not s:
        return ""
    # Normalize Western "Surname, Given" inside a single structured author token
    if re.fullmatch(r"[A-Za-z][A-Za-z\-']+\s*,\s*[A-Za-z][A-Za-z\.\-\s']*", s):
        surname, given = [x.strip() for x in s.split(",", 1)]
        return f"{surname} {given}".strip()
    return s


def _norm_authors(raw: str | list[str]) -> str:
    parts: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            txt = str(item or "").strip()
            if not txt:
                continue
            for seg in re.split(r"[;；、]", txt):
                c = _clean_single_author(seg)
                if c:
                    parts.append(c)
    else:
        s = str(raw or "").strip()
        if re.search(r"\s+and\s+|[;；、]", s, re.I):
            for seg in re.split(r"\s+and\s+|[;；、]", s, flags=re.I):
                c = _clean_single_author(seg)
                if c:
                    parts.append(c)
        else:
            for seg in re.split(r"[,，]", s):
                c = _clean_single_author(seg)
                if c:
                    parts.append(c)
    return ", ".join(parts)[:200]


def _norm_doi(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    m = re.search(r"(?:doi\s*[:：]?\s*|https?://doi\.org/)?(10\.\d{4,9}/[^\s,;，；\]］]+)", s, re.I)
    return m.group(1).rstrip(".。;,，；") if m else ""


def _kind_of(s: str) -> str:
    if re.search(r"网络首发|\[J/OL\]", s, re.I):
        return "网络首发"
    if re.search(r"硕士|博士|学位论文|\[D(?:/OL)?\]", s, re.I):
        return "学位论文"
    if re.search(r"会议|\[C(?:/OL)?\]", s, re.I):
        return "会议论文"
    if re.search(r"专著|图书|\[M(?:/OL)?\]", s, re.I):
        return "专著"
    if re.search(r"\[S(?:/OL)?\]|国家标准|行业标准", s, re.I):
        return "标准"
    if re.search(r"\[R(?:/OL)?\]|科技报告|研究报告", s, re.I):
        return "报告"
    if re.search(r"\[N(?:/OL)?\]|报纸", s, re.I):
        return "报纸"
    if re.search(r"\[P(?:/OL)?\]|专利", s, re.I):
        return "专利"
    if re.search(r"\[EB/OL\]", s, re.I):
        return "电子文献"
    return "学术期刊"


def _kind_from_cnki_type(raw: str) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return "学术期刊"
    if any(k in s for k in ("j/ol", "网络首发")):
        return "网络首发"
    if any(k in s for k in ("dissertation", "thesis", "thes", "mastersthesis", "phdthesis", "硕士", "博士", "学位", "cmfd", "cdfd")):
        return "学位论文"
    if any(k in s for k in ("conference", "proceedings", "conf", "inproceedings", "会议", "cpcd")):
        return "会议论文"
    if any(k in s for k in ("standard", "std", "标准", "ccsd")):
        return "标准"
    if any(k in s for k in ("report", "rprt", "techreport", "报告")):
        return "报告"
    if any(k in s for k in ("newspaper", "news", "报纸", "ccnd")):
        return "报纸"
    if any(k in s for k in ("patent", "pat", "专利", "scpd")):
        return "专利"
    if any(k in s for k in ("electronic", "elec", "web", "eb/ol", "网络", "电子")):
        return "电子文献"
    if any(k in s for k in ("book", "monograph", "专著", "图书")):
        return "专著"
    return "学术期刊"


def _make_ref(
    *,
    title: str,
    authors: str = "",
    source: str = "",
    year: str = "",
    volume: str = "",
    issue: str = "",
    pages: str = "",
    doi: str = "",
    url: str = "",
    abstract: str = "",
    kind: str = "学术期刊",
    origin: str = "paste",
) -> dict[str, Any] | None:
    clean_title = re.sub(r"\s+", " ", str(title or "")).strip(" .。;；")
    clean_title = re.sub(r"\s*(网络首发|在线优先|免费|OA)\s*$", "", clean_title).strip(" .。")
    if len(clean_title) < 4:
        return None
    norm_doi = _norm_doi(doi)
    clean_url = str(url or "").strip()
    if not clean_url and norm_doi:
        clean_url = f"https://doi.org/{norm_doi}"
    clean_pages = re.sub(r"\s*--\s*", "-", str(pages or "")).strip()
    clean_source = re.sub(r"\s+", " ", str(source or "")).strip(" ,，.。")[:160]
    keep_full_date = kind in ("报纸", "专利", "电子文献", "政策")
    clean_year = _date_or_year(year, keep_full_date=keep_full_date)
    lang_code = _detect_lang("", clean_title, clean_source)
    eff_kind = kind or "学术期刊"
    # Detect unverified plain-title placeholders so they do not auto-join writing as [J]
    tmp_rec = {"authors": _norm_authors(authors), "year": clean_year, "source": clean_source, "url": clean_url}
    unverified = is_ref_unverified(tmp_rec)
    return {
        "title": clean_title[:300],
        "authors": tmp_rec["authors"],
        "source": clean_source,
        "year": clean_year,
        "volume": str(volume or "").strip()[:20],
        "issue": _norm_issue(issue)[:20],
        "pages": clean_pages[:40],
        "doi": norm_doi,
        "url": clean_url[:400],
        "abstract": _clean(abstract)[:1200],
        "lang": lang_code,
        "kind": eff_kind,
        "cites": None,
        "verified": not unverified,
        "selected": not unverified,
        "origin": origin,
    }


def _upgrade_cnki_origin(origin: str) -> str:
    return "cnki" if origin == "paste" else origin


def _parse_refworks(text: str, origin: str = "cnki") -> list[dict[str, Any]]:
    eff_origin = _upgrade_cnki_origin(origin)
    items: list[dict[str, Any]] = []
    rec: dict[str, Any] = {}
    last_tag = ""

    def _flush() -> None:
        if not rec.get("T1"):
            return
        kind = _kind_from_cnki_type(rec.get("RT", ""))
        if kind == "会议论文":
            source = rec.get("JF") or rec.get("T2") or rec.get("T3") or rec.get("JO") or rec.get("J2") or rec.get("PB") or ""
        else:
            source = rec.get("JF") or rec.get("JO") or rec.get("J2") or ""
        pb = rec.get("PB", "")
        pp = rec.get("PP", "")
        ad = rec.get("AD", "")
        if not source and pb:
            source = pb
        elif not source and kind == "学位论文" and ad:
            source = re.split(r"[;；]", ad, maxsplit=1)[0].strip()
        if kind in ("学位论文", "专著") and pp and source and ":" not in source and "：" not in source:
            source = f"{pp}: {source}"
        pages = rec.get("OP", "")
        if not pages and (rec.get("SP") or rec.get("EP")):
            sp, ep = rec.get("SP", ""), rec.get("EP", "")
            pages = f"{sp}-{ep}" if (sp and ep and sp != ep) else (sp or ep)
        year_val = (rec.get("FD") or rec.get("YR") or "") if kind == "报纸" else (rec.get("YR") or rec.get("FD") or "")
        item = _make_ref(
            title=rec.get("T1", ""),
            authors=rec.get("authors", []),
            source=source,
            year=year_val,
            volume=rec.get("VO", ""),
            issue=rec.get("IS", ""),
            pages=pages,
            doi=rec.get("DO", ""),
            url=rec.get("LK") or rec.get("UL") or "",
            abstract=rec.get("AB", ""),
            kind=kind,
            origin=eff_origin,
        )
        if item:
            items.append(item)

    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        m = re.match(r"^([A-Z][A-Z0-9])\s+(.*)$", line.strip())
        if m:
            tag, val = m.group(1), m.group(2).strip()
            if tag == "RT" and rec.get("T1"):
                _flush()
                rec = {}
            last_tag = tag
            if tag in ("A1", "AU"):
                rec.setdefault("authors", []).append(val)
            elif tag == "AB":
                rec["AB"] = (rec.get("AB", "") + " " + val).strip()
            elif tag == "T1":
                rec["T1"] = val
            elif tag in ("RT", "JF", "JO", "J2", "T2", "T3", "PB", "PP", "AD", "YR", "FD", "VO", "IS", "OP", "SP", "EP", "DO", "LK", "UL"):
                rec[tag] = val
        elif last_tag == "AB":
            rec["AB"] = (rec.get("AB", "") + " " + line.strip()).strip()
    _flush()
    return items


def _parse_noteexpress(text: str, origin: str = "cnki") -> list[dict[str, Any]]:
    eff_origin = _upgrade_cnki_origin(origin)
    items: list[dict[str, Any]] = []
    rec: dict[str, Any] = {}
    last_key = ""

    def _flush() -> None:
        if not rec.get("title"):
            return
        kind = _kind_from_cnki_type(rec.get("type", ""))
        source = (
            rec.get("journal")
            or rec.get("conference")
            or rec.get("newspaper")
            or rec.get("secondary_title")
            or ""
        )
        pub = rec.get("publisher") or rec.get("university") or rec.get("department") or ""
        place = rec.get("place") or ""
        if not source and pub:
            source = f"{place}: {pub}" if (place and kind in ("学位论文", "专著")) else pub
        elif kind in ("学位论文", "专著") and place and source and ":" not in source and "：" not in source:
            source = f"{place}: {source}"
        year_val = (rec.get("date") or rec.get("year") or "") if kind == "报纸" else (rec.get("year") or rec.get("date") or "")
        item = _make_ref(
            title=rec.get("title", ""),
            authors=rec.get("authors", []),
            source=source,
            year=year_val,
            volume=rec.get("volume", ""),
            issue=rec.get("issue", ""),
            pages=rec.get("pages", ""),
            doi=rec.get("doi", ""),
            url=rec.get("url", ""),
            abstract=rec.get("abstract", ""),
            kind=kind,
            origin=eff_origin,
        )
        if item:
            items.append(item)

    key_map = {
        "reference type": "type",
        "title": "title",
        "author": "author",
        "authors": "author",
        "journal": "journal",
        "secondary title": "secondary_title",
        "conference name": "conference",
        "newspaper": "newspaper",
        "publisher": "publisher",
        "university": "university",
        "academic department": "department",
        "place published": "place",
        "year": "year",
        "date": "date",
        "volume": "volume",
        "issue": "issue",
        "pages": "pages",
        "abstract": "abstract",
        "doi": "doi",
        "url": "url",
    }
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^\{([^}]+)\}\s*[:：]\s*(.*)$", line)
        if m:
            raw_k, val = m.group(1).strip().lower(), m.group(2).strip()
            k = key_map.get(raw_k, "")
            if k == "type" and rec.get("title"):
                _flush()
                rec = {}
            last_key = k
            if k == "author":
                rec.setdefault("authors", []).append(val)
            elif k == "abstract":
                rec["abstract"] = (rec.get("abstract", "") + " " + val).strip()
            elif k:
                rec[k] = val
        elif last_key == "abstract":
            rec["abstract"] = (rec.get("abstract", "") + " " + line).strip()
    _flush()
    return items


def _parse_endnote(text: str, origin: str = "cnki") -> list[dict[str, Any]]:
    eff_origin = _upgrade_cnki_origin(origin)
    items: list[dict[str, Any]] = []
    rec: dict[str, Any] = {}
    last_tag = ""

    def _flush() -> None:
        if not rec.get("T"):
            return
        type_hint = f"{rec.get('0', '')} {rec.get('9', '')}".strip()
        kind = _kind_from_cnki_type(type_hint)
        source = rec.get("J") or rec.get("B") or rec.get("I") or ""
        if not source and kind == "学位论文" and rec.get("+"):
            source = re.split(r"[;；]", rec["+"], maxsplit=1)[0].strip()
        place = rec.get("C", "")
        if kind in ("学位论文", "专著") and place and source and ":" not in source and "：" not in source:
            source = f"{place}: {source}"
        year_val = (rec.get("8") or rec.get("D") or "") if kind == "报纸" else (rec.get("D") or rec.get("8") or "")
        item = _make_ref(
            title=rec.get("T", ""),
            authors=rec.get("authors", []),
            source=source,
            year=year_val,
            volume=rec.get("V", ""),
            issue=rec.get("N", ""),
            pages=rec.get("P", ""),
            doi=rec.get("R", ""),
            url=rec.get("U", ""),
            abstract=rec.get("X", ""),
            kind=kind,
            origin=eff_origin,
        )
        if item:
            items.append(item)

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^%([0-9A-Za-z\+])\s+(.*)$", line)
        if m:
            tag, val = m.group(1), m.group(2).strip()
            if tag == "0" and rec.get("T"):
                _flush()
                rec = {}
            last_tag = tag
            if tag == "A":
                rec.setdefault("authors", []).append(val)
            elif tag == "X":
                rec["X"] = (rec.get("X", "") + " " + val).strip()
            elif tag in ("0", "T", "J", "B", "I", "C", "D", "8", "9", "+", "V", "N", "P", "R", "U"):
                rec[tag] = val
        elif last_tag == "X":
            rec["X"] = (rec.get("X", "") + " " + line).strip()
    _flush()
    return items


def _parse_ris(text: str, origin: str = "cnki") -> list[dict[str, Any]]:
    eff_origin = _upgrade_cnki_origin(origin)
    items: list[dict[str, Any]] = []
    rec: dict[str, Any] = {}
    last_tag = ""

    def _flush() -> None:
        title = rec.get("TI") or rec.get("T1") or ""
        if not title:
            return
        kind = _kind_from_cnki_type(rec.get("TY", ""))
        source = rec.get("JO") or rec.get("JF") or rec.get("T2") or rec.get("PB") or ""
        if not source and kind == "学位论文" and rec.get("AD"):
            source = re.split(r"[;；]", rec["AD"], maxsplit=1)[0].strip()
        cy = rec.get("CY", "")
        if kind in ("学位论文", "专著") and cy and source and ":" not in source and "：" not in source:
            source = f"{cy}: {source}"
        sp, ep = rec.get("SP", ""), rec.get("EP", "")
        pages = f"{sp}-{ep}" if (sp and ep and sp != ep) else (sp or ep)
        year_val = (rec.get("DA") or rec.get("PY") or rec.get("Y1") or "") if kind in ("报纸", "专利") else (rec.get("PY") or rec.get("Y1") or rec.get("DA") or "")
        item = _make_ref(
            title=title,
            authors=rec.get("authors", []),
            source=source,
            year=year_val,
            volume=rec.get("VL", ""),
            issue=rec.get("IS", ""),
            pages=pages,
            doi=rec.get("DO", ""),
            url=rec.get("UR") or rec.get("L1") or rec.get("LK") or "",
            abstract=rec.get("AB") or rec.get("N2") or "",
            kind=kind,
            origin=eff_origin,
        )
        if item:
            items.append(item)

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^([A-Z][A-Z0-9])\s*-\s*(.*)$", line)
        if m:
            tag, val = m.group(1), m.group(2).strip()
            if tag == "ER":
                _flush()
                rec = {}
                last_tag = ""
                continue
            if tag == "TY" and (rec.get("TI") or rec.get("T1")):
                _flush()
                rec = {}
            last_tag = tag
            if tag in ("AU", "A1"):
                rec.setdefault("authors", []).append(val)
            elif tag in ("AB", "N2"):
                key = "AB" if tag == "AB" else "N2"
                rec[key] = (rec.get(key, "") + " " + val).strip()
            elif tag in ("TY", "TI", "T1", "JO", "JF", "T2", "PB", "AD", "CY", "PY", "Y1", "DA", "VL", "IS", "SP", "EP", "DO", "UR", "L1", "LK"):
                rec[tag] = val
        elif last_tag in ("AB", "N2"):
            rec[last_tag] = (rec.get(last_tag, "") + " " + line).strip()
    _flush()
    return items


def _parse_bibtex(text: str, origin: str = "cnki") -> list[dict[str, Any]]:
    eff_origin = _upgrade_cnki_origin(origin)
    items: list[dict[str, Any]] = []
    pos = 0
    n = len(text or "")
    while pos < n:
        m = re.search(r"@([a-zA-Z]+)\s*\{", text[pos:])
        if not m:
            break
        entry_type = m.group(1).lower()
        body_start = pos + m.end()
        depth = 1
        i = body_start
        while i < n and depth > 0:
            ch = text[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            i += 1
        body = text[body_start : max(body_start, i - 1)]
        pos = i
        if entry_type in ("string", "preamble", "comment"):
            continue

        # Skip citation key up to first comma
        comma = body.find(",")
        if comma == -1:
            continue
        fields_str = body[comma + 1 :]
        fields: dict[str, str] = {}
        fi = 0
        fn = len(fields_str)
        while fi < fn:
            fm = re.search(r"([a-zA-Z][a-zA-Z0-9_\-]*)\s*=\s*", fields_str[fi:])
            if not fm:
                break
            fkey = fm.group(1).lower()
            vi = fi + fm.end()
            while vi < fn and fields_str[vi].isspace():
                vi += 1
            if vi >= fn:
                break
            if fields_str[vi] == "{":
                d = 1
                vs = vi + 1
                vi += 1
                while vi < fn and d > 0:
                    if fields_str[vi] == "{":
                        d += 1
                    elif fields_str[vi] == "}":
                        d -= 1
                    vi += 1
                val = fields_str[vs : max(vs, vi - 1)]
            elif fields_str[vi] == '"':
                vs = vi + 1
                vi += 1
                while vi < fn:
                    if fields_str[vi] == '"' and fields_str[vi - 1] != "\\":
                        break
                    vi += 1
                val = fields_str[vs:vi]
                vi += 1
            else:
                vm = re.match(r"[^,\n\r]+", fields_str[vi:])
                val = vm.group(0).strip() if vm else ""
                vi += len(val)
            fields[fkey] = re.sub(r"[{}]", "", val).strip()
            fi = vi

        title = fields.get("title", "")
        if not title:
            continue
        kind = _kind_from_cnki_type(entry_type)
        source = fields.get("journal") or fields.get("booktitle") or fields.get("school") or fields.get("publisher") or ""
        addr = fields.get("address", "")
        if kind in ("学位论文", "专著") and addr and source and ":" not in source and "：" not in source:
            source = f"{addr}: {source}"
        raw_authors = fields.get("author", "")
        author_list = [a.strip() for a in re.split(r"\s+and\s+", raw_authors, flags=re.I) if a.strip()]
        item = _make_ref(
            title=title,
            authors=author_list,
            source=source,
            year=fields.get("year", ""),
            volume=fields.get("volume", ""),
            issue=fields.get("number", "") or fields.get("issue", ""),
            pages=fields.get("pages", ""),
            doi=fields.get("doi", ""),
            url=fields.get("url", ""),
            abstract=fields.get("abstract", ""),
            kind=kind,
            origin=eff_origin,
        )
        if item:
            items.append(item)
    return items


def _parse_cnki_custom(text: str, origin: str = "cnki") -> list[dict[str, Any]]:
    eff_origin = _upgrade_cnki_origin(origin)
    items: list[dict[str, Any]] = []
    rec: dict[str, str] = {}
    last_key = ""

    def _flush() -> None:
        if not rec.get("title"):
            return
        kind = _kind_from_cnki_type(rec.get("db", ""))
        source = rec.get("source", "")
        if not source and kind == "学位论文" and rec.get("organ"):
            source = re.split(r"[;；]", rec["organ"], maxsplit=1)[0].strip()
        pages = rec.get("page", "")
        if not pages and rec.get("page_range") and ("-" in rec["page_range"] or "+" in rec["page_range"]):
            pages = rec["page_range"]
        year_val = (rec.get("pubtime") or rec.get("year") or "") if kind == "报纸" else (rec.get("year") or rec.get("pubtime") or "")
        item = _make_ref(
            title=rec.get("title", ""),
            authors=rec.get("author", ""),
            source=source,
            year=year_val,
            volume=rec.get("volume", ""),
            issue=rec.get("period", ""),
            pages=pages,
            doi=rec.get("doi", ""),
            url=rec.get("url", ""),
            abstract=rec.get("summary", ""),
            kind=kind,
            origin=eff_origin,
        )
        if item:
            items.append(item)

    prefix_map = {
        "srcdatabase-来源库": "db",
        "srcdatabase": "db",
        "title-题名": "title",
        "title": "title",
        "author-作者": "author",
        "author": "author",
        "organ-单位": "organ",
        "organ": "organ",
        "source-文献来源": "source",
        "source": "source",
        "summary-摘要": "summary",
        "summary": "summary",
        "pubtime-发表时间": "pubtime",
        "pubtime": "pubtime",
        "year-年": "year",
        "year": "year",
        "volume-卷": "volume",
        "volume": "volume",
        "period-期": "period",
        "period": "period",
        "pagecount-页码": "page",
        "pagecount-页数": "page_range",
        "page-页码": "page",
        "pages-页码": "page",
        "pagecount": "page_range",
        "page": "page",
        "doi-doi": "doi",
        "doi": "doi",
        "url-链接": "url",
        "url": "url",
    }
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^([A-Za-z][A-Za-z0-9]*(?:-[\u4e00-\u9fa5A-Za-z0-9]+)?)\s*[:：]\s*(.*)$", line)
        if m:
            raw_k, val = m.group(1).strip().lower(), m.group(2).strip()
            k = prefix_map.get(raw_k, "")
            if (k == "db" and rec) or (k == "title" and rec.get("title")):
                _flush()
                rec = {}
            last_key = k
            if k == "summary":
                rec["summary"] = (rec.get("summary", "") + " " + val).strip()
            elif k:
                rec[k] = val
        elif last_key == "summary":
            rec["summary"] = (rec.get("summary", "") + " " + line).strip()
    _flush()
    return items


def _split_gbt_authors_title(head: str) -> tuple[str, str]:
    """Split GB/T 7714 author segment and title, handling Western initials (e.g. A. Smith, J. K. Rowling)."""
    h = (head or "").strip()
    if not h:
        return ("", "")

    # 1. Explicit "et al." or "等." boundary always separates authors and title
    et_m = re.match(r"^(.*?(?:\bet\s+al\.?|\u7b49))\s*[\.．]\s*(.+)$", h, re.I)
    if et_m and len(et_m.group(2).strip()) >= 4:
        return (et_m.group(1).strip(), et_m.group(2).strip())

    # 2. Scan candidate periods, skipping Western single-letter initials followed by more author text
    for m in re.finditer(r"[\.．]", h):
        idx = m.start()
        before = h[:idx].strip()
        after = h[idx + 1 :].strip()
        if len(after) < 4:
            continue
        is_initial = bool(re.search(r"(?:^|[\s,，])[A-Za-z]$", before))
        if is_initial and re.search(r"[\.．]", after):
            continue
        return (before, after)

    return ("", h)


def _is_cnki_table_header(parts: list[str]) -> bool:
    if len(parts) < 3:
        return False
    joined = " ".join(parts)
    if _year_of(joined):
        return False
    return bool(re.search(r"(?:题名|篇名)", joined) and "作者" in joined and re.search(r"(?:来源|刊名|日期|发表时间|数据库)", joined))


_GARBAGE_PREFIX_RE = re.compile(r"^(?:[#=*~>]{1,}|[-_]{2,}|[|\\/]{2,})\s*")


def _is_garbage_ref_line(line: str) -> bool:
    """Return True for obvious non-bibliographic junk/comment/divider lines (e.g. '### 无效垃圾行 12345')."""
    s = (line or "").strip()
    if len(s) < 5:
        return True
    if _GARBAGE_PREFIX_RE.match(s):
        return True
    # Strip punctuation/digits/whitespace and check for meaningful Chinese or Latin words
    stripped = re.sub(r"[\d\s\W_]+", "", s)
    if len(stripped) < 2:
        return True
    has_zh_word = bool(re.search(r"[\u4e00-\u9fa5]{2,}", s))
    en_words = re.findall(r"[A-Za-z]{2,}", s)
    has_en_phrase = len(en_words) >= 2 or (len(en_words) == 1 and len(en_words[0]) >= 6)
    if not (has_zh_word or has_en_phrase):
        return True
    return False


def _parse_lines_with_ignored(text: str, origin: str = "paste") -> tuple[list[dict[str, Any]], int]:
    """Parse GB/T 7714 entries, CNKI/Wanfang table rows, or plain title lines; track ignored junk lines."""
    items: list[dict[str, Any]] = []
    ignored = 0
    for raw in [ln.strip() for ln in (text or "").splitlines() if ln.strip()]:
        if _GARBAGE_PREFIX_RE.match(raw):
            ignored += 1
            continue
        # Strip leading index like "[1] ", "1. ", "1\t", "1、"
        line = re.sub(r"^\s*(?:\[\d{1,3}\]|\d{1,3}(?:[\.、\)]|\s*\t))\s*", "", raw, count=1).strip()
        if len(line) < 5:
            ignored += 1
            continue
        if _is_garbage_ref_line(line):
            ignored += 1
            continue

        title = authors = source = year = volume = issue = pages = doi = url = ""
        kind = "学术期刊"

        # Extract DOI & URL if present anywhere on the line
        doi = _norm_doi(line)
        url_m = re.search(r"(https?://[^\s,;，；]+)", line, re.I)
        if url_m:
            url = url_m.group(1).rstrip("。.")

        # Format 1: GB/T 7714 bibliographic line: Authors. Title[J]. Source, Year, Vol(Issue): Pages.
        gbt_m = re.match(
            r"^(?P<head>.+?)\s*[\[［](?P<type>(?:[JDCMNSRP]|EB|DB|CP)(?:/OL)?|[GZ])[\]］]\s*[\.．]?\s*(?P<tail>.*)$",
            line,
            re.I,
        )
        if gbt_m:
            head = gbt_m.group("head").strip()
            tag = gbt_m.group("type").upper()
            tail = gbt_m.group("tail").strip()
            kind = {
                "J": "学术期刊", "J/OL": "网络首发",
                "D": "学位论文", "D/OL": "学位论文",
                "M": "专著", "M/OL": "专著",
                "C": "会议论文", "C/OL": "会议论文",
                "S": "标准", "S/OL": "标准",
                "R": "报告", "R/OL": "报告",
                "N": "报纸", "N/OL": "报纸",
                "P": "专利", "P/OL": "专利",
                "EB/OL": "电子文献",
                "Z": "标准/法规",
            }.get(tag, "学术期刊")

            authors, title = _split_gbt_authors_title(head)
            if kind in ("报纸", "专利"):
                year = _date_or_year(tail, keep_full_date=True) or _date_or_year(line, keep_full_date=True)
            else:
                year = _year_of(tail) or _year_of(line)

            if tail.startswith("//"):
                # Proceedings / monograph chapter: "//Container, 2016: 770-778. DOI: ..." or "//Container. 2016: 770-778."
                cont_m = re.match(r"^(//.+?)(?:[,，\.．]\s*(?:19|20)\d{2}\b|\s+DOI\s*[:：]|$)", tail, re.I)
                if cont_m:
                    source = cont_m.group(1).strip(" .。")
                # Strip trailing DOI fragment before scanning year/pages so DOI digits are never duplicated
                tail_no_doi = re.sub(r"\s*DOI\s*[:：]\s*\S+.*$", "", tail, flags=re.I)
                vip = re.search(
                    r"(?:(?:19|20)\d{2})\s*[,，\.．\s]*(?P<vol>\d+)?(?:\((?P<iss>[^)]+)\))?\s*(?:[:：]\s*(?P<pg>\d+(?:[\-–]\d+)?(?:[\+,]\d+(?:[\-–]\d+)?)*))?",
                    tail_no_doi,
                )
                if vip:
                    volume = (vip.group("vol") or "").strip()
                    issue = (vip.group("iss") or "").strip()
                    pages = (vip.group("pg") or "").strip()
            elif tag == "EB/OL":
                # Strip URL, accessed date [YYYY-MM-DD], and publication date (YYYY-MM-DD) before extracting source
                tail_clean = re.sub(r"https?://\S+", "", tail, flags=re.I)
                tail_clean = re.sub(r"\[\s*(?:19|20)\d{2}[-/\.]\d{1,2}[-/\.]\d{1,2}\s*\]", "", tail_clean)
                dt_m = re.search(r"\(\s*((?:19|20)\d{2}(?:[-/\.]\d{1,2}[-/\.]\d{1,2})?)\s*\)", tail_clean)
                if dt_m:
                    year = dt_m.group(1).strip()
                    tail_clean = tail_clean.replace(dt_m.group(0), "")
                cand_src = tail_clean.strip(" ,，.。:：")
                if cand_src and not re.fullmatch(r"(19|20)\d{2}", cand_src):
                    source = cand_src
            elif tag in ("D", "D/OL", "M", "M/OL"):
                # Keep "Place: Publisher" intact (e.g. "贵阳: 贵州师范大学, 2024.")
                pub_m = re.match(r"^([^,，\.。]{2,80}?)(?:[,，]\s*(?:19|20)\d{2}|[\.。]|$)", tail)
                if pub_m:
                    cand_src = pub_m.group(1).strip()
                    if not re.fullmatch(r"(19|20)\d{2}", cand_src):
                        source = cand_src
            else:
                src_m = re.match(r"^([^,，\.。:：]{2,60})", tail)
                if src_m:
                    cand_src = src_m.group(1).strip()
                    if not re.fullmatch(r"(19|20)\d{2}", cand_src):
                        source = cand_src

            # Newspaper edition like "光明日报,2024-05-12(006)."
            if kind == "报纸":
                ed_m = re.search(r"(?:19|20)\d{2}[-/\.]\d{1,2}[-/\.]\d{1,2}\s*\(([^)]+)\)", tail)
                if ed_m:
                    issue = ed_m.group(1).strip()
            elif not tail.startswith("//") and tag != "EB/OL":
                tail_no_doi = re.sub(r"\s*DOI\s*[:：]\s*\S+.*$", "", tail, flags=re.I)
                # Volume(Issue): Pages — supports no-volume "2024(06):12-19", jump pages "912-920+955" / "12-18,35"
                vip = re.search(
                    r"(?:(?:19|20)\d{2})\s*[,，\s]*(?P<vol>\d+)?(?:\((?P<iss>[^)]+)\))?\s*(?:[:：]\s*(?P<pg>\d+(?:[\-–]\d+)?(?:[\+,]\d+(?:[\-–]\d+)?)*))?",
                    tail_no_doi,
                )
                if vip:
                    volume = (vip.group("vol") or "").strip()
                    issue = (vip.group("iss") or "").strip()
                    pages = (vip.group("pg") or "").strip()

                # Online-first [J/OL] without publication year before page range: "科研管理,1-12[2025-03-15]."
                if not pages and tag == "J/OL":
                    jol_m = re.search(r"[,，]\s*(\d+(?:[\-–]\d+)?)\s*(?:\[|\.)", tail_no_doi)
                    if jol_m:
                        pages = jol_m.group(1).strip()
        else:
            # Format 2: Tab / multi-space / pipe separated table row (CNKI / Wanfang)
            parts = [p.strip() for p in re.split(r"\t+|\s{2,}|\s*\|\s*", line) if p.strip()]
            if _is_cnki_table_header(parts):
                continue
            if len(parts) >= 3:
                title = parts[0]
                yidx = next(
                    (i for i, p in enumerate(parts) if re.fullmatch(r"(19|20)\d{2}(?:-\d{2}){0,2}", p)),
                    -1,
                )
                if yidx > 0:
                    year = parts[yidx][:4]
                    authors = parts[1] if yidx > 1 else ""
                    source = parts[yidx - 1] if yidx - 1 > 1 else (parts[2] if len(parts) > 2 else "")
                    kind = _kind_of(" ".join(parts[yidx + 1 :]))
                else:
                    authors = parts[1]
                    source = parts[2]
                    year = _year_of(" ".join(parts))
                    kind = _kind_of(" ".join(parts[3:]))
            else:
                # Format 3: Plain line fallback
                title = line
                year = _year_of(line)
                kind = _kind_of(line)

        item = _make_ref(
            title=title,
            authors=authors,
            source=source,
            year=year,
            volume=volume,
            issue=issue,
            pages=pages,
            doi=doi,
            url=url,
            kind=kind,
            origin=origin,
        )
        if item:
            items.append(item)
    return items, ignored


def _parse_lines(text: str, origin: str = "paste") -> list[dict[str, Any]]:
    """Parse GB/T 7714 entries, CNKI/Wanfang table rows, or plain title lines."""
    return _parse_lines_with_ignored(text, origin=origin)[0]


def parse_references_import_report(text: str, origin: str = "paste") -> tuple[str, list[dict[str, Any]], int]:
    """Auto-detect format, parse normalized refs, and return count of ignored invalid lines."""
    raw = (text or "").strip()
    if not raw:
        return ("空内容", [], 0)

    if re.search(r"(?m)^RT\s+\S", raw) and re.search(r"(?m)^T1\s+", raw):
        return ("CNKI RefWorks", dedup_references(_parse_refworks(raw, origin)), 0)
    if re.search(r"(?m)^\{Reference Type\}\s*[:：]", raw) and re.search(r"(?m)^\{Title\}\s*[:：]", raw):
        return ("NoteExpress", dedup_references(_parse_noteexpress(raw, origin)), 0)
    if re.search(r"(?m)^%0\s+\S", raw) and re.search(r"(?m)^%T\s+", raw):
        return ("EndNote", dedup_references(_parse_endnote(raw, origin)), 0)
    if re.search(r"(?m)^TY\s*-\s*\S", raw) and re.search(r"(?m)^(?:TI|T1)\s*-\s*", raw):
        return ("RIS", dedup_references(_parse_ris(raw, origin)), 0)
    if re.search(r"(?m)^@[a-zA-Z]+\s*\{", raw):
        return ("BibTeX", dedup_references(_parse_bibtex(raw, origin)), 0)
    if re.search(r"(?m)^(?:SrcDatabase-来源库|Title-题名)\s*[:：]", raw):
        return ("CNKI 自定义导出", dedup_references(_parse_cnki_custom(raw, origin)), 0)

    parsed_lines, ignored = _parse_lines_with_ignored(raw, origin)
    return ("GB/T 7714 / 列表", dedup_references(parsed_lines), ignored)


def parse_references_import(text: str, origin: str = "paste") -> tuple[str, list[dict[str, Any]]]:
    """Auto-detect CNKI/Wanfang/VIP export format or GB/T 7714 list and parse into normalized refs."""
    fmt, items, _ignored = parse_references_import_report(text, origin=origin)
    return (fmt, items)


def parse_pasted_references(text: str, origin: str = "paste") -> list[dict[str, Any]]:
    """Parse pasted CNKI/Wanfang/VIP exports, GB/T 7714 entries, or plain title lines."""
    return parse_references_import(text, origin=origin)[1]


def audit_reference_gbt7714(ref: dict[str, Any]) -> list[str]:
    """Return GB/T 7714-2015 completeness hints for a single reference record."""
    warns: list[str] = []
    if not str(ref.get("authors") or "").strip():
        warns.append("缺作者")
    if not str(ref.get("year") or "").strip():
        warns.append("缺年份")
    kind = str(ref.get("kind") or "学术期刊")
    has_source = bool(str(ref.get("source") or "").strip() or str(ref.get("container") or "").strip())
    has_url = bool(str(ref.get("url") or "").strip())
    if kind in ("电子文献", "政策"):
        if not has_url:
            warns.append("缺网址URL")
    elif not has_source:
        warns.append("缺期刊/出版来源")
    if kind == "学术期刊" and not str(ref.get("pages") or "").strip():
        warns.append("缺页码")
    return warns


