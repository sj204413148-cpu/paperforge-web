"""Real academic literature search (OpenAlex / Crossref / Semantic Scholar),
CNKI/GB/T 7714 paste parsing, and GB/T 7714-2015 citation formatting.

Domain-neutral: zero hardcoded discipline bias.
"""
from __future__ import annotations

import asyncio
import html
import re
from typing import Any

import httpx

from .config import load_config


def _mailto(cfg: dict[str, Any], source: str = "openalex") -> str:
    if source == "crossref":
        return str(cfg.get("crossref_mailto") or "").strip() or "paperforge@example.com"
    if source == "openalex":
        return str(cfg.get("openalex_mailto") or "").strip() or "paperforge@example.com"
    return "paperforge@example.com"


def _headers(cfg: dict[str, Any], source: str = "openalex") -> dict[str, str]:
    return {"User-Agent": f"PaperForge/2.5 (academic writing assistant; mailto:{_mailto(cfg, source)})"}


def _clean(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", "", html.unescape(s))
    return re.sub(r"\s+", " ", s).strip()


def _invert_abstract(inv: dict[str, list[int]] | None) -> str:
    if not inv:
        return ""
    pos: dict[int, str] = {}
    for word, idxs in inv.items():
        for idx in idxs:
            pos[idx] = word
    return _clean(" ".join(pos[i] for i in sorted(pos)))[:1200]


_CONF_VENUE_RE = re.compile(
    r"\b(?:CVPR|ICCV|ECCV|NeurIPS|NIPS|ICML|ICLR|ACL|EMNLP|NAACL|AAAI|IJCAI|KDD|WWW|SIGIR|SIGMOD|VLDB|ICDE|SOSP|OSDI|NSDI|CHI|UIST|MM|ICASSP|INTERSPEECH|MICCAI)\b"
    r"|(?:Proceedings|Conference|Symposium|Workshop|International\s+Conf\.|ACM\s+SIG)",
    re.I,
)


def _kind_from_type(t: str | None, venue: str = "") -> str:
    val = (t or "").lower()
    if "dissertation" in val or "thesis" in val:
        return "学位论文"
    if "proceedings" in val or "conference" in val or "inproceedings" in val:
        return "会议论文"
    if "preprint" in val or "posted-content" in val or "arxiv" in val:
        return "预印本"
    if "dataset" in val:
        return "数据集"
    if "report" in val:
        return "报告"
    if "book" in val or "monograph" in val:
        return "专著"
    if "standard" in val:
        return "标准"
    if "patent" in val:
        return "专利"
    if "newspaper" in val:
        return "报纸"
    if venue and _CONF_VENUE_RE.search(venue):
        return "会议论文"
    if "article" in val or "journal" in val:
        return "学术期刊"
    if not val:
        return "其他"
    return "其他"


def _detect_lang(raw_lang: str | None, title: str = "", container: str = "") -> str:
    code = (raw_lang or "").strip().lower().split("-", 1)[0]
    if code in ("zh", "cn", "chi", "zho"):
        return "zh"
    if code in ("en", "eng"):
        return "en"
    if code in ("ja", "jp", "jpn"):
        return "ja"
    if code in ("ko", "kor", "fr", "de", "ru", "es", "pt", "it"):
        return code
    sample = f"{title} {container}"
    if re.search(r"[\u3040-\u30ff]", sample):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", sample):
        return "ko"
    if re.search(r"[\u4e00-\u9fa5]", sample):
        return "zh"
    if re.search(r"[A-Za-z]", sample):
        return "en"
    return "unknown"


def is_ref_unverified(ref: dict[str, Any]) -> bool:
    """Return True when a reference lacks core bibliographic fields needed for verification."""
    has_author = bool(str(ref.get("authors") or "").strip())
    has_year = bool(str(ref.get("year") or "").strip())
    has_src_or_url = bool(
        str(ref.get("source") or "").strip()
        or str(ref.get("container") or "").strip()
        or str(ref.get("url") or "").strip()
    )
    if has_author and (has_year or has_src_or_url):
        return False
    return not has_author and (not has_year or not has_src_or_url)


def _norm_title_key(title: str) -> str:
    return re.sub(r"[\s\W\u3000-\u303f]+", "", (title or "")).lower()[:80]


# ------------------------------------------------------------------ Providers
async def search_openalex(
    query: str,
    *,
    limit: int = 20,
    lang: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    kind: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    cfg = load_config()
    params: dict[str, Any] = {
        "search": query,
        "per-page": min(max(limit, 1), 50),
        "mailto": _mailto(cfg),
        "select": (
            "id,doi,title,publication_year,authorships,primary_location,"
            "biblio,abstract_inverted_index,type,language,cited_by_count"
        ),
    }
    filters: list[str] = []
    if lang in ("zh", "en"):
        filters.append(f"language:{lang}")
    if year_from:
        filters.append(f"from_publication_date:{year_from}-01-01")
    if year_to:
        filters.append(f"to_publication_date:{year_to}-12-31")
    if kind == "thesis":
        filters.append("type:dissertation")
    elif kind == "journal":
        filters.append("type:article")
    if filters:
        params["filter"] = ",".join(filters)

    close_client = client is None
    hc = client or httpx.AsyncClient(timeout=25.0, headers=_headers(cfg), follow_redirects=True)
    try:
        resp = await hc.get("https://api.openalex.org/works", params=params)
        if resp.status_code != 200:
            return []
        data = resp.json()
    except Exception:
        return []
    finally:
        if close_client:
            await hc.aclose()

    out: list[dict[str, Any]] = []
    for w in data.get("results") or []:
        title = _clean(w.get("title"))
        if not title:
            continue
        auths = [
            (a.get("author") or {}).get("display_name", "").strip()
            for a in (w.get("authorships") or [])[:6]
        ]
        src = (((w.get("primary_location") or {}).get("source")) or {}).get("display_name") or ""
        bib = w.get("biblio") or {}
        first_p = str(bib.get("first_page") or "").strip()
        last_p = str(bib.get("last_page") or "").strip()
        pages = f"{first_p}-{last_p}" if (first_p and last_p and first_p != last_p) else first_p
        doi = (w.get("doi") or "").replace("https://doi.org/", "").strip()
        lang_code = _detect_lang(w.get("language"), title, src)
        cites_raw = w.get("cited_by_count")
        out.append({
            "title": title,
            "authors": ", ".join(a for a in auths if a),
            "source": _clean(src),
            "year": str(w.get("publication_year") or ""),
            "volume": str(bib.get("volume") or "").strip(),
            "issue": str(bib.get("issue") or "").strip(),
            "pages": pages,
            "doi": doi,
            "url": w.get("doi") or w.get("id") or "",
            "abstract": _invert_abstract(w.get("abstract_inverted_index")),
            "lang": lang_code,
            "kind": _kind_from_type(w.get("type"), src),
            "cites": int(cites_raw) if cites_raw is not None else None,
            "origin": "openalex",
        })
    return out


async def search_crossref(
    query: str,
    *,
    limit: int = 20,
    year_from: int | None = None,
    year_to: int | None = None,
    kind: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    cfg = load_config()
    params: dict[str, Any] = {
        "query.bibliographic": query,
        "rows": min(max(limit, 1), 50),
        "select": "DOI,title,author,container-title,issued,volume,issue,page,abstract,type,is-referenced-by-count",
        "mailto": _mailto(cfg, "crossref"),
    }
    cf: list[str] = []
    if year_from:
        cf.append(f"from-pub-date:{year_from}-01-01")
    if year_to:
        cf.append(f"until-pub-date:{year_to}-12-31")
    if kind == "thesis":
        cf.append("type:dissertation")
    elif kind == "journal":
        cf.append("type:journal-article")
    if cf:
        params["filter"] = ",".join(cf)

    close_client = client is None
    hc = client or httpx.AsyncClient(timeout=25.0, headers=_headers(cfg), follow_redirects=True)
    try:
        resp = await hc.get("https://api.crossref.org/works", params=params)
        if resp.status_code != 200:
            return []
        items = (resp.json().get("message") or {}).get("items") or []
    except Exception:
        return []
    finally:
        if close_client:
            await hc.aclose()

    out: list[dict[str, Any]] = []
    for it in items:
        title = _clean((it.get("title") or [""])[0])
        if not title:
            continue
        auths = []
        for a in (it.get("author") or [])[:6]:
            nm = " ".join(x for x in (a.get("given", ""), a.get("family", "")) if x).strip()
            if nm:
                auths.append(nm)
        yr = ""
        try:
            yr = str(it["issued"]["date-parts"][0][0])
        except Exception:
            pass
        container = _clean((it.get("container-title") or [""])[0])
        doi = str(it.get("DOI") or "").strip()
        raw_lang = it.get("language")
        lang_code = _detect_lang(raw_lang if isinstance(raw_lang, str) else "", title, container)
        out.append({
            "title": title,
            "authors": ", ".join(auths),
            "source": container,
            "year": yr,
            "volume": str(it.get("volume") or "").strip(),
            "issue": str(it.get("issue") or "").strip(),
            "pages": str(it.get("page") or "").strip(),
            "doi": doi,
            "url": f"https://doi.org/{doi}" if doi else "",
            "abstract": _clean(it.get("abstract"))[:1200],
            "lang": lang_code,
            "kind": _kind_from_type(it.get("type"), container),
            "cites": int(it["is-referenced-by-count"]) if it.get("is-referenced-by-count") is not None else None,
            "origin": "crossref",
        })
    return out


async def search_semantic(
    query: str,
    *,
    limit: int = 20,
    year_from: int | None = None,
    year_to: int | None = None,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    cfg = load_config()
    api_key = str(cfg.get("semantic_api_key") or "").strip()
    headers = _headers(cfg)
    if api_key:
        headers["x-api-key"] = api_key
    params: dict[str, Any] = {
        "query": query,
        "limit": min(max(limit, 1), 50),
        "fields": "title,authors,year,venue,externalIds,abstract,citationCount",
    }
    if year_from or year_to:
        params["year"] = f"{year_from or 1900}-{year_to or 2100}"

    close_client = client is None
    hc = client or httpx.AsyncClient(timeout=25.0, headers=headers, follow_redirects=True)
    try:
        resp = await hc.get(
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params=params,
            headers=headers,
        )
        if resp.status_code != 200:
            return []
        items = resp.json().get("data") or []
    except Exception:
        return []
    finally:
        if close_client:
            await hc.aclose()

    out: list[dict[str, Any]] = []
    for it in items:
        title = _clean(it.get("title"))
        if not title:
            continue
        doi = str((it.get("externalIds") or {}).get("DOI") or "").strip()
        venue = _clean(it.get("venue"))
        lang_code = _detect_lang("", title, venue)
        cites_raw = it.get("citationCount")
        out.append({
            "title": title,
            "authors": ", ".join(a.get("name", "") for a in (it.get("authors") or [])[:6] if a.get("name")),
            "source": venue,
            "year": str(it.get("year") or ""),
            "volume": "",
            "issue": "",
            "pages": "",
            "doi": doi,
            "url": f"https://doi.org/{doi}" if doi else "",
            "abstract": _clean(it.get("abstract"))[:1200],
            "lang": lang_code,
            "kind": _kind_from_type("", venue),
            "cites": int(cites_raw) if cites_raw is not None else None,
            "origin": "semantic",
        })
    return out


# ------------------------------------------------------------------ Aggregation & Ranking
def dedup_references(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen_doi: dict[str, dict[str, Any]] = {}
    seen_title: dict[str, dict[str, Any]] = {}
    out: list[dict[str, Any]] = []
    enrich_keys = ("authors", "source", "year", "volume", "issue", "pages", "doi", "url", "abstract")
    for r in refs:
        d = str(r.get("doi") or "").strip().lower()
        t = _norm_title_key(str(r.get("title") or ""))
        if not t:
            continue
        existing = seen_doi.get(d) if d and d in seen_doi else seen_title.get(t)
        if existing is not None:
            for k in enrich_keys:
                if not existing.get(k) and r.get(k):
                    existing[k] = r[k]
            if not existing.get("cites") and r.get("cites"):
                existing["cites"] = r["cites"]
            continue
        if d:
            seen_doi[d] = r
        seen_title[t] = r
        out.append(r)
    return out


def _query_tokens(query: str) -> list[str]:
    en = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", query or "")]
    zh_chunks = re.findall(r"[\u4e00-\u9fa5]{2,}", query or "")
    zh: list[str] = []
    for chunk in zh_chunks:
        zh.append(chunk)
        if len(chunk) > 2:
            for i in range(len(chunk) - 1):
                zh.append(chunk[i : i + 2])
    # Preserve order while deduplicating
    return list(dict.fromkeys(en + zh))


def rank_by_relevance(items: list[dict[str, Any]], query: str, limit: int = 30) -> list[dict[str, Any]]:
    tokens = _query_tokens(query)
    q_norm = _norm_title_key(query)
    q_doi = _norm_doi(query).lower()

    def _score(r: dict[str, Any]) -> float:
        title = (r.get("title") or "").lower()
        t_norm = _norm_title_key(title)
        r_doi = str(r.get("doi") or "").strip().lower()
        abstract = (r.get("abstract") or "").lower()
        s = 0.0
        # Strongly boost exact DOI or exact title match so surveys never outrank the original paper
        if q_doi and r_doi == q_doi:
            s += 100.0
        if q_norm and t_norm == q_norm:
            s += 50.0
        elif q_norm and len(q_norm) >= 12 and t_norm.startswith(q_norm):
            s += 12.0
        for tok in tokens:
            if tok in title:
                s += 3.0 if len(tok) >= 3 else 1.5
            elif tok in abstract:
                s += 0.6
        if r.get("doi"):
            s += 1.5
        if r.get("abstract"):
            s += 0.5
        if r.get("volume") or r.get("pages"):
            s += 0.4
        cites_val = r.get("cites")
        if cites_val is not None:
            s += min(int(cites_val or 0), 500) / 200.0
        return -s

    return sorted(items, key=_score)[:limit]


async def search_all_with_meta(
    query: str,
    *,
    limit: int = 25,
    lang: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    kind: str | None = None,
) -> dict[str, Any]:
    cfg = load_config()
    srcs = cfg.get("sources_enabled") or {}
    lang_filter = lang if lang in ("zh", "en") else None
    per_source = min(max(limit, 15), 40)
    source_names: list[str] = []
    source_status: dict[str, dict[str, Any]] = {}

    async with httpx.AsyncClient(timeout=25.0, headers=_headers(cfg), follow_redirects=True) as client:
        tasks = []
        if srcs.get("openalex", True):
            source_names.append("openalex")
            tasks.append(search_openalex(
                query, limit=per_source, lang=lang_filter,
                year_from=year_from, year_to=year_to, kind=kind, client=client,
            ))
        if srcs.get("crossref", True):
            source_names.append("crossref")
            tasks.append(search_crossref(
                query, limit=per_source,
                year_from=year_from, year_to=year_to, kind=kind, client=client,
            ))
        if srcs.get("semantic", False):
            source_names.append("semantic")
            tasks.append(search_semantic(
                query, limit=per_source,
                year_from=year_from, year_to=year_to, client=client,
            ))
        if not tasks:
            return {"items": [], "sources": {}}
        batches = await asyncio.gather(*tasks, return_exceptions=True)

    merged: list[dict[str, Any]] = []
    for name, batch in zip(source_names, batches):
        if isinstance(batch, Exception):
            source_status[name] = {"status": "error", "count": 0, "error": str(batch)[:120]}
        elif isinstance(batch, list):
            source_status[name] = {"status": "ok" if batch else "empty", "count": len(batch), "error": ""}
            merged.extend(batch)

    merged = dedup_references(merged)

    filtered: list[dict[str, Any]] = []
    for r in merged:
        if lang_filter and r.get("lang") != lang_filter:
            continue
        if kind == "thesis" and r.get("kind") != "学位论文":
            continue
        if kind == "journal" and r.get("kind") != "学术期刊":
            continue
        if year_from or year_to:
            try:
                y = int(str(r.get("year") or "0")[:4])
            except ValueError:
                y = 0
            if not y:
                continue
            if year_from and y < year_from:
                continue
            if year_to and y > year_to:
                continue
        filtered.append(r)

    return {
        "items": rank_by_relevance(filtered, query, limit=limit),
        "sources": source_status,
    }


async def search_all(
    query: str,
    *,
    limit: int = 25,
    lang: str | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    res = await search_all_with_meta(
        query, limit=limit, lang=lang, year_from=year_from, year_to=year_to, kind=kind,
    )
    return res["items"]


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


def _parse_lines(text: str, origin: str = "paste") -> list[dict[str, Any]]:
    """Parse GB/T 7714 entries, CNKI/Wanfang table rows, or plain title lines."""
    items: list[dict[str, Any]] = []
    for raw in [l.strip() for l in (text or "").splitlines() if l.strip()]:
        # Strip leading index like "[1] ", "1. ", "1\t", "1、"
        line = re.sub(r"^\s*(?:\[\d{1,3}\]|\d{1,3}(?:[\.、\)]|\s*\t))\s*", "", raw, count=1).strip()
        if len(line) < 5:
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
    return items


def parse_references_import(text: str, origin: str = "paste") -> tuple[str, list[dict[str, Any]]]:
    """Auto-detect CNKI/Wanfang/VIP export format or GB/T 7714 list and parse into normalized refs."""
    raw = (text or "").strip()
    if not raw:
        return ("空内容", [])

    if re.search(r"(?m)^RT\s+\S", raw) and re.search(r"(?m)^T1\s+", raw):
        return ("CNKI RefWorks", dedup_references(_parse_refworks(raw, origin)))
    if re.search(r"(?m)^\{Reference Type\}\s*[:：]", raw) and re.search(r"(?m)^\{Title\}\s*[:：]", raw):
        return ("NoteExpress", dedup_references(_parse_noteexpress(raw, origin)))
    if re.search(r"(?m)^%0\s+\S", raw) and re.search(r"(?m)^%T\s+", raw):
        return ("EndNote", dedup_references(_parse_endnote(raw, origin)))
    if re.search(r"(?m)^TY\s*-\s*\S", raw) and re.search(r"(?m)^(?:TI|T1)\s*-\s*", raw):
        return ("RIS", dedup_references(_parse_ris(raw, origin)))
    if re.search(r"(?m)^@[a-zA-Z]+\s*\{", raw):
        return ("BibTeX", dedup_references(_parse_bibtex(raw, origin)))
    if re.search(r"(?m)^(?:SrcDatabase-来源库|Title-题名)\s*[:：]", raw):
        return ("CNKI 自定义导出", dedup_references(_parse_cnki_custom(raw, origin)))

    return ("GB/T 7714 / 列表", dedup_references(_parse_lines(raw, origin)))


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


# ------------------------------------------------------------------ GB/T 7714-2015 Formatter
def _format_authors(authors: str, is_zh: bool) -> str:
    raw = [a.strip() for a in re.split(r"[,，;；]", authors or "") if a.strip()]
    if not raw:
        return ""
    has_etc = any(re.fullmatch(r"(?:et\s+al\.?|等)", a, re.I) for a in raw)
    names = [a for a in raw if not re.fullmatch(r"(?:et\s+al\.?|等)", a, re.I)]
    if not names:
        return ""
    suffix = ", 等" if is_zh else ", et al"
    if len(names) <= 3 and not has_etc:
        return ", ".join(names)
    return ", ".join(names[:3]) + suffix


def format_gbt7714(ref: dict[str, Any], index: int | None = None) -> str:
    """Format a reference record according to GB/T 7714-2015."""
    title = str(ref.get("title") or "").strip().rstrip(".")
    is_zh = (ref.get("lang") == "zh") or bool(re.search(r"[\u4e00-\u9fa5]", title))
    authors = _format_authors(str(ref.get("authors") or ""), is_zh)
    kind = str(ref.get("kind") or "学术期刊")
    tag = {
        "学术期刊": "J", "网络首发": "J/OL", "学位论文": "D", "会议论文": "C", "专著": "M",
        "专著析出": "M", "会议析出": "C",
        "标准": "S", "报告": "R", "报纸": "N", "专利": "P",
        "标准/法规": "Z", "法规": "Z", "电子文献": "EB/OL", "政策": "EB/OL",
    }.get(kind, "J")
    source = str(ref.get("source") or "").strip().rstrip(".")
    container = str(ref.get("container") or "").strip().rstrip(".")
    if not container and source.startswith("//"):
        container = source[2:].strip().rstrip(".")
        source = ""

    url = str(ref.get("url") or "").strip()
    if tag == "EB/OL" and not url and re.match(r"^https?://", source, re.I):
        url = source
        source = ""

    year = str(ref.get("year") or "").strip()
    accessed = str(ref.get("accessed") or "").strip()
    vol = str(ref.get("volume") or "").strip()
    iss = str(ref.get("issue") or "").strip()
    pages = str(ref.get("pages") or "").strip()
    doi = str(ref.get("doi") or "").strip()

    prefix = f"[{index}] " if index is not None else ""
    parts: list[str] = []
    if authors:
        parts.append(f"{authors}.")

    if container:
        parts.append(f"{title}[{tag}]//{container}")
        pub = ""
        if year:
            pub += year
        if vol or iss:
            if vol and iss:
                pub += (f", {vol}({iss})" if pub else f"{vol}({iss})")
            elif vol:
                pub += (f", {vol}" if pub else vol)
            else:
                pub += f"({iss})"
        if pages:
            pub += (f": {pages}" if pub else pages)
        if pub:
            parts[-1] += f", {pub}."
        else:
            parts[-1] += "."
    elif tag == "EB/OL" and url:
        parts.append(f"{title}[EB/OL].")
        if source:
            parts.append(f"{source},")
        date_part = ""
        if year:
            date_part += f"({year})"
        if accessed:
            date_part += f"[{accessed}]"
        if date_part:
            parts.append(f"{date_part}.")
        parts.append(url)
    else:
        parts.append(f"{title}[{tag}].")
        pub = ""
        if source:
            pub += source
        if year:
            pub += (f", {year}" if pub else year)
        if vol or iss:
            if vol and iss:
                pub += (f", {vol}({iss})" if pub else f"{vol}({iss})")
            elif vol:
                pub += (f", {vol}" if pub else vol)
            else:
                pub += f"({iss})"
        if pages:
            pub += (f": {pages}" if pub else pages)
        if pub:
            parts.append(f"{pub}.")

    if doi:
        parts.append(f"DOI: {doi}.")
    elif tag == "J/OL" and url:
        parts.append(f"[{accessed}]. {url}" if accessed else url)

    return prefix + " ".join(parts)


def format_ref_context(refs: list[dict[str, Any]], limit: int = 40) -> str:
    if not refs:
        return "（暂无已选文献）"
    lines = []
    for i, r in enumerate(refs[:limit], 1):
        base = format_gbt7714(r, i)
        abs_hint = str(r.get("abstract") or "").strip()
        if abs_hint:
            base += f"  摘要要点：{abs_hint[:140]}"
        lines.append(base)
    return "\n".join(lines)
