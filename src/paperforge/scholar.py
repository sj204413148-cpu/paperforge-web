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

from . import __version__
from .config import load_config


def _mailto(cfg: dict[str, Any], source: str = "openalex") -> str:
    if source == "crossref":
        return str(cfg.get("crossref_mailto") or "").strip()
    if source == "openalex":
        return str(cfg.get("openalex_mailto") or "").strip()
    return ""


def _headers(cfg: dict[str, Any], source: str = "openalex") -> dict[str, str]:
    mail = _mailto(cfg, source)
    ua = f"PaperForge/{__version__} (academic writing assistant; mailto:{mail})" if mail else f"PaperForge/{__version__} (academic writing assistant)"
    return {"User-Agent": ua}


class ScholarSourceError(RuntimeError):
    def __init__(self, source: str, status: str, detail: str = ""):
        super().__init__(detail or status)
        self.source = source
        self.status = status
        self.detail = detail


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
    """Return True when a reference lacks minimum core bibliographic fields for verification."""
    has_author = bool(str(ref.get("authors") or "").strip())
    has_year = bool(str(ref.get("year") or "").strip())
    has_src_or_url = bool(
        str(ref.get("source") or "").strip()
        or str(ref.get("container") or "").strip()
        or str(ref.get("url") or "").strip()
        or str(ref.get("doi") or "").strip()
    )
    if not has_author:
        return True
    if not has_year and not has_src_or_url:
        return True
    return False


_CJK_NAME_RE = re.compile(r"^[\u4e00-\u9fff·]+$")


def _format_crossref_author(author: dict[str, Any]) -> str:
    """Format Crossref author dicts keeping Chinese family+given order intact (SCH-07)."""
    if not isinstance(author, dict):
        return ""
    org_name = _clean(author.get("name"))
    if org_name:
        return org_name
    given = _clean(author.get("given"))
    family = _clean(author.get("family"))
    if family and given and _CJK_NAME_RE.match(family) and _CJK_NAME_RE.match(given):
        return f"{family}{given}"
    return " ".join(x for x in (given, family) if x).strip()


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
    raise_on_error: bool = False,
) -> list[dict[str, Any]]:
    cfg = load_config()
    params: dict[str, Any] = {
        "search": query,
        "per-page": min(max(limit, 1), 50),
        "select": (
            "id,doi,title,publication_year,authorships,primary_location,"
            "biblio,abstract_inverted_index,type,language,cited_by_count"
        ),
    }
    oa_mail = _mailto(cfg, "openalex")
    if oa_mail:
        params["mailto"] = oa_mail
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
    oa_headers = _headers(cfg, "openalex")
    hc = client or httpx.AsyncClient(timeout=25.0, headers=oa_headers, follow_redirects=True)
    try:
        resp = await hc.get("https://api.openalex.org/works", params=params, headers=oa_headers)
        if resp.status_code == 429:
            if raise_on_error:
                raise ScholarSourceError("openalex", "rate_limited", "HTTP 429")
            return []
        if resp.status_code != 200:
            if raise_on_error:
                raise ScholarSourceError("openalex", "error", f"HTTP {resp.status_code}")
            return []
        data = resp.json()
    except ScholarSourceError:
        raise
    except httpx.TimeoutException as exc:
        if raise_on_error:
            raise ScholarSourceError("openalex", "timeout", "请求超时") from exc
        return []
    except Exception as exc:
        if raise_on_error:
            raise ScholarSourceError("openalex", "error", str(exc)[:100]) from exc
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
    raise_on_error: bool = False,
) -> list[dict[str, Any]]:
    cfg = load_config()
    params: dict[str, Any] = {
        "query.bibliographic": query,
        "rows": min(max(limit, 1), 50),
        "select": "DOI,title,author,container-title,issued,volume,issue,page,abstract,type,is-referenced-by-count",
    }
    cr_mail = _mailto(cfg, "crossref")
    if cr_mail:
        params["mailto"] = cr_mail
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
    cr_headers = _headers(cfg, "crossref")
    hc = client or httpx.AsyncClient(timeout=25.0, headers=cr_headers, follow_redirects=True)
    try:
        resp = await hc.get("https://api.crossref.org/works", params=params, headers=cr_headers)
        if resp.status_code == 429:
            if raise_on_error:
                raise ScholarSourceError("crossref", "rate_limited", "HTTP 429")
            return []
        if resp.status_code != 200:
            if raise_on_error:
                raise ScholarSourceError("crossref", "error", f"HTTP {resp.status_code}")
            return []
        items = (resp.json().get("message") or {}).get("items") or []
    except ScholarSourceError:
        raise
    except httpx.TimeoutException as exc:
        if raise_on_error:
            raise ScholarSourceError("crossref", "timeout", "请求超时") from exc
        return []
    except Exception as exc:
        if raise_on_error:
            raise ScholarSourceError("crossref", "error", str(exc)[:100]) from exc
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
            nm = _format_crossref_author(a)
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
    raise_on_error: bool = False,
) -> list[dict[str, Any]]:
    cfg = load_config()
    api_key = str(cfg.get("semantic_api_key") or "").strip()
    headers = _headers(cfg, "semantic")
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
        if resp.status_code == 429:
            if raise_on_error:
                raise ScholarSourceError("semantic", "rate_limited", "HTTP 429")
            return []
        if resp.status_code != 200:
            if raise_on_error:
                raise ScholarSourceError("semantic", "error", f"HTTP {resp.status_code}")
            return []
        items = resp.json().get("data") or []
    except ScholarSourceError:
        raise
    except httpx.TimeoutException as exc:
        if raise_on_error:
            raise ScholarSourceError("semantic", "timeout", "请求超时") from exc
        return []
    except Exception as exc:
        if raise_on_error:
            raise ScholarSourceError("semantic", "error", str(exc)[:100]) from exc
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
    seen_title: dict[str, list[dict[str, Any]]] = {}
    out: list[dict[str, Any]] = []
    enrich_keys = ("authors", "source", "year", "volume", "issue", "pages", "doi", "url", "abstract")

    def _first_author(r: dict[str, Any]) -> str:
        return re.sub(r"\W", "", str(r.get("authors") or "").split(",")[0].lower())[:20]

    for r in refs:
        d = _norm_doi(str(r.get("doi") or "")).lower()
        t = _norm_title_key(str(r.get("title") or ""))
        if not t:
            continue

        existing: dict[str, Any] | None = seen_doi.get(d) if (d and d in seen_doi) else None
        if existing is None:
            for cand in seen_title.get(t, []):
                cand_d = _norm_doi(str(cand.get("doi") or "")).lower()
                # Never merge two records carrying distinct non-empty DOIs (SCH-05)
                if d and cand_d and d != cand_d:
                    continue
                y1, y2 = str(cand.get("year") or "")[:4], str(r.get("year") or "")[:4]
                if y1 and y2 and y1 != y2:
                    continue
                a1, a2 = _first_author(cand), _first_author(r)
                if a1 and a2 and a1 != a2 and not (d and cand_d == d):
                    continue
                existing = cand
                break

        if existing is not None:
            for k in enrich_keys:
                if not existing.get(k) and r.get(k):
                    existing[k] = r[k]
            if not existing.get("cites") and r.get("cites"):
                existing["cites"] = r["cites"]
            if d and d not in seen_doi:
                seen_doi[d] = existing
            continue
        if d:
            seen_doi[d] = r
        seen_title.setdefault(t, []).append(r)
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


from .scholar_import import _norm_doi  # noqa: E402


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
                year_from=year_from, year_to=year_to, kind=kind, client=client, raise_on_error=True,
            ))
        if srcs.get("crossref", True):
            source_names.append("crossref")
            tasks.append(search_crossref(
                query, limit=per_source,
                year_from=year_from, year_to=year_to, kind=kind, client=client, raise_on_error=True,
            ))
        if srcs.get("semantic", False):
            source_names.append("semantic")
            tasks.append(search_semantic(
                query, limit=per_source,
                year_from=year_from, year_to=year_to, client=client, raise_on_error=True,
            ))
        if not tasks:
            return {"items": [], "sources": {}}
        batches = await asyncio.gather(*tasks, return_exceptions=True)

    merged: list[dict[str, Any]] = []
    for name, batch in zip(source_names, batches):
        if isinstance(batch, ScholarSourceError):
            source_status[name] = {"status": batch.status, "count": 0, "error": batch.detail[:120]}
        elif isinstance(batch, Exception):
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


_ORIG_SEARCH_ALL = search_all


# Re-export multi-format importers for backward compatibility
from .scholar_import import (  # noqa: E402,F401
    _date_or_year,
    _is_cnki_table_header,
    _kind_from_cnki_type,
    _kind_of,
    _make_ref,
    _norm_authors,
    _norm_issue,
    _parse_bibtex,
    _parse_cnki_custom,
    _parse_endnote,
    _parse_lines,
    _parse_noteexpress,
    _parse_refworks,
    _parse_ris,
    _split_gbt_authors_title,
    _upgrade_cnki_origin,
    _year_of,
    audit_reference_gbt7714,
    decode_reference_bytes,
    parse_pasted_references,
    parse_references_import,
    parse_references_import_report,
)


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
