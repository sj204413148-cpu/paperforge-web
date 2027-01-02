"""Domain-neutral consistency, citation, repetition, word-budget, and style diagnostics.

All terminology checks and automatic unifications are driven dynamically by each
project's own ResearchPlan.glossary — zero hardcoded discipline terms.
"""
from __future__ import annotations

import re
from typing import Any

from . import storage, templates


def count_chars(text: str) -> int:
    """Count non-whitespace characters (standard Chinese thesis character metric)."""
    return len(re.sub(r"\s+", "", text or ""))


def _is_ascii_term(term: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_\-\.]+", term))


def _term_pattern(term: str) -> re.Pattern[str]:
    if _is_ascii_term(term):
        # Word boundary prevents e.g. "GPT-4" matching inside "GPT-4o", "Transformer" inside "Transformer-XL",
        # or domain names like "careerloom.app" matching "careerloom".
        return re.compile(
            rf"(?<![A-Za-z0-9_])(?<![A-Za-z0-9_]-){re.escape(term)}(?![A-Za-z0-9_]|[-/][A-Za-z0-9_]|\.[A-Za-z])"
        )
    return re.compile(re.escape(term))


_BRACKET_RE = re.compile(r"\[(\d+(?:\s*[,，\-–]\s*\d+)*)\]")
_PROTECTED_SPAN_RE = re.compile(
    r"```.*?```|`[^`\n]+`|\$\$.*?\$\$|\$[^\$\n]{1,160}?\$",
    re.S,
)
_MATH_INTERVAL_CTX_RE = re.compile(
    r"(?:区间|归一化|范围|取值|属于|落入|映射|缩放|位于|处于|限定|定义域|值域|闭区间|统计|频数|分布|采样|随机|均匀|阈值|参数|权重|∈|\bin)(?:在|到|为|是|于|内)?\s*$"
)
_MATH_INTERVAL_POST_RE = re.compile(
    r"^\s*(?:的)?(?:频数|频率|分布|区间|范围|采样|随机|均匀|整数|实数|取值|内)"
)
_BROKEN_CITE_RE = re.compile(r"\[失效引用(?:#([A-Za-z0-9_\-]+))?\]")


def _protected_ranges(text: str) -> list[tuple[int, int]]:
    return [m.span() for m in _PROTECTED_SPAN_RE.finditer(text or "")]


def _is_in_ranges(pos: int, ranges: list[tuple[int, int]]) -> bool:
    for a, b in ranges:
        if a <= pos < b:
            return True
    return False


_CODE_IDENT_WORDS = frozenset({
    "arr", "vec", "mat", "buf", "idx", "lst", "tbl", "row", "col", "dp",
    "nums", "args", "argv", "ptr", "seq", "val", "ret", "tmp", "res", "obj",
    "src", "dst", "data", "items", "list", "dict", "map", "grid", "cache",
    "bufs", "keys", "vals", "mem", "regs", "node", "nodes", "edge", "edges",
})


def _mask_protected_spans(text: str) -> tuple[str, dict[str, str]]:
    """Temporarily replace code blocks, inline code, and LaTeX math with placeholders."""
    slots: dict[str, str] = {}

    def _hold(m: re.Match[str]) -> str:
        tok = f"\x00PS{len(slots)}\x00"
        slots[tok] = m.group(0)
        return tok

    masked = _PROTECTED_SPAN_RE.sub(_hold, text or "")
    return masked, slots


def _is_programming_ident_before_bracket(prefix: str) -> bool:
    """Return True for code subscripts (a[1], arr[2], A[1], obj.items[1]), False for prose/proper nouns (studies[1], ResNet[2])."""
    m = re.search(r"(\.?[A-Za-z_][A-Za-z0-9_]*)$", prefix)
    if not m:
        return False
    ident = m.group(1)
    if ident.startswith("."):
        return True
    raw = ident.lstrip(".")
    if len(raw) == 1:
        return True
    if "_" in raw:
        return True
    if re.search(r"^[a-z]+\d+$", raw):
        return True
    if raw.lower() in _CODE_IDENT_WORDS:
        return True
    return False


def _is_likely_non_citation(text: str, match: re.Match[str], ranges: list[tuple[int, int]]) -> bool:
    """Protect code blocks, inline code, LaTeX math, array subscripts like A[0]/arr[1], and intervals like [0, 1] / [1, 100]."""
    start = match.start()
    end = match.end()
    if _is_in_ranges(start, ranges):
        return True
    raw = match.group(1)
    parts = [p.strip() for p in re.split(r"[,，]", raw) if p.strip()]
    if not parts:
        return True
    # Any zero entry indicates array subscript [0] or mathematical interval [0, 1]
    if any(p.isdigit() and int(p) == 0 for p in parts):
        return True
    # Distinguish programming subscripts (arr[1], A[1], obj.x[2]) from academic proper nouns (ResNet[2], BERT[1,3])
    if start > 0 and text[start - 1].isascii() and (text[start - 1].isalnum() or text[start - 1] == "_"):
        if _is_programming_ident_before_bracket(text[max(0, start - 32) : start]):
            return True
    # Code assignment context directly around bracket
    left_near = text[max(0, start - 3) : start]
    right_near = text[end : end + 3]
    if re.search(r"(?:==|!=|<=|>=|\+=|-=|=\s*)$", left_near) or re.search(r"^\s*(?:==|!=|\+=|-=|=(?!=))", right_near):
        return True
    # Mathematical/statistical interval wording around a 2-number comma range like "统计[1, 100]的频数"
    if len(parts) == 2 and all(p.isdigit() for p in parts):
        ctx_pre = text[max(0, start - 16) : start].strip()
        ctx_post = text[end : end + 12]
        if _MATH_INTERVAL_CTX_RE.search(ctx_pre) or _MATH_INTERVAL_POST_RE.search(ctx_post):
            return True
    return False


def _expand_citation_group(raw: str) -> tuple[list[int], bool]:
    """Expand '1, 3-5' -> ([1, 3, 4, 5], ok). ok=False when a range cannot be safely expanded."""
    nums: list[int] = []
    for part in [p.strip() for p in re.split(r"[,，]", raw) if p.strip()]:
        rng = re.split(r"[\-–]", part)
        if len(rng) == 2 and rng[0].strip().isdigit() and rng[1].strip().isdigit():
            a, b = int(rng[0].strip()), int(rng[1].strip())
            if 1 <= a <= b <= 999 and (b - a) <= 200:
                nums.extend(range(a, b + 1))
            else:
                return ([], False)
        elif part.isdigit() and int(part) >= 1:
            nums.append(int(part))
        else:
            return ([], False)
    return (nums, True)


def extract_citations(text: str) -> list[int]:
    """Extract citation numbers from [1], [1,2], [1-3], [1, 3-5] in order of appearance.

    Ignores code spans, formulas, array subscripts (A[0]), and intervals ([0, 1], [1, 100]).
    """
    src = text or ""
    ranges = _protected_ranges(src)
    nums: list[int] = []
    for m in _BRACKET_RE.finditer(src):
        if _is_likely_non_citation(src, m, ranges):
            continue
        expanded, ok = _expand_citation_group(m.group(1))
        if ok:
            nums.extend(expanded)
    return nums


def extract_glossary(project: dict[str, Any]) -> list[dict[str, Any]]:
    meta = project.get("meta") or {}
    plan = meta.get("plan") or {}
    raw = plan.get("glossary") or []
    entries: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        canon = str(item.get("canonical") or "").strip()
        if not canon:
            continue
        variants = [
            str(v).strip()
            for v in (item.get("variants") or [])
            if str(v).strip() and str(v).strip() != canon
        ]
        if variants:
            entries.append({"canonical": canon, "variants": variants})
    return entries


def check_consistency(
    project: dict[str, Any],
    sections: list[dict[str, Any]],
    refs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run deterministic cross-section quality & consistency checks."""
    issues: list[dict[str, Any]] = []
    glossary = extract_glossary(project)

    # 1. Dynamic glossary terminology consistency (mask canonical terms first, matching fix_terms_in_text)
    canon_terms = sorted(
        {str(e.get("canonical") or "").strip() for e in glossary if str(e.get("canonical") or "").strip()},
        key=len,
        reverse=True,
    )

    def _mask_canons(raw_text: str) -> str:
        masked, _ = _mask_protected_spans(raw_text or "")
        for idx, c_term in enumerate(canon_terms):
            masked = _term_pattern(c_term).sub(f"\x00CT{idx}\x00", masked)
        return masked

    masked_secs = [(s["heading"], _mask_canons(s.get("content") or "")) for s in sections]
    for entry in glossary:
        canon = entry["canonical"]
        for variant in entry["variants"]:
            pat = _term_pattern(variant)
            hit_secs = [h for h, mtext in masked_secs if pat.search(mtext)]
            if hit_secs:
                issues.append({
                    "type": "术语",
                    "severity": "warning",
                    "section": hit_secs[0],
                    "sections": hit_secs[:6],
                    "detail": f"检测到非统一表述「{variant}」，规范术语为「{canon}」",
                    "fix": f"将「{variant}」统一替换为「{canon}」",
                })

    # 2. Cross-section duplicate paragraphs (prefilter by opening 30 chars, verify full-paragraph bigram Jaccard)
    def _bigrams(s: str) -> set[str]:
        return {s[i : i + 2] for i in range(len(s) - 1)} if len(s) >= 2 else ({s} if s else set())

    para_records: list[tuple[str, str, set[str]]] = []
    sent_locs: dict[str, list[str]] = {}
    for s in sections:
        content = s.get("content") or ""
        for para in re.split(r"\n\s*\n", content):
            norm_p = re.sub(r"[\s，。；、！？,.!?]", "", para)
            if len(norm_p) >= 28:
                bg = _bigrams(norm_p)
                prefix = norm_p[:30]
                dup_from: str | None = None
                for prev_h, prev_norm, prev_bg in para_records:
                    if prev_h == s["heading"]:
                        continue
                    if prev_norm[:30] != prefix and not (norm_p in prev_norm or prev_norm in norm_p):
                        continue
                    union = len(bg | prev_bg)
                    jac = (len(bg & prev_bg) / union) if union else 0.0
                    if jac >= 0.65 or (norm_p == prev_norm):
                        dup_from = prev_h
                        break
                if dup_from:
                    issues.append({
                        "type": "重复",
                        "severity": "error",
                        "section": s["heading"],
                        "sections": [dup_from, s["heading"]],
                        "detail": f"与「{dup_from}」存在高度重复段落",
                        "fix": "删去重复表述，改为承接引用或补充本节独有论证",
                    })
                else:
                    para_records.append((s["heading"], norm_p, bg))

        for sent in re.split(r"(?<=[。！？])", content):
            norm = re.sub(r"\s+", "", sent)
            if len(norm) >= 22:
                sent_locs.setdefault(norm, []).append(s["heading"])

    dup_sentences = {k: v for k, v in sent_locs.items() if len(v) > 1}
    if dup_sentences:
        sample = next(iter(dup_sentences.items()))
        issues.append({
            "type": "重复",
            "severity": "warning",
            "section": sample[1][0],
            "sections": list(dict.fromkeys(sample[1]))[:4],
            "detail": f"全文存在 {len(dup_sentences)} 处重复长句（示例：{sample[0][:28]}…）",
            "fix": "改写或精简重复句子，避免跨节复述同一观点",
        })

    # 3. Citation validity & coverage
    full_body = "\n".join(s.get("content") or "" for s in sections)
    ordered_cites = extract_citations(full_body)
    cited_set = set(ordered_cites)
    ref_count = len(refs)
    bad_cites = sorted(c for c in cited_set if c < 1 or c > ref_count)
    valid_cited = sorted(c for c in cited_set if 1 <= c <= ref_count)
    uncited = [i for i in range(1, ref_count + 1) if i not in cited_set]

    if _BROKEN_CITE_RE.search(full_body):
        issues.append({
            "type": "引用",
            "severity": "error",
            "section": "",
            "sections": [],
            "detail": "正文包含 [失效引用] 标记（对应参考文献已被删除或取消勾选，重新勾选原文献可自动恢复）",
            "fix": "请重新勾选对应文献或逐处核对并修正失效的引用表述",
        })
    if bad_cites:
        issues.append({
            "type": "引用",
            "severity": "error",
            "section": "",
            "sections": [],
            "detail": f"存在越界引用角标：{bad_cites}（当前已选文献共 {ref_count} 篇）",
            "fix": "删除越界角标，或核对后改为有效文献编号",
        })
    if ref_count > 0 and len(uncited) > max(2, int(ref_count * 0.35)):
        issues.append({
            "type": "引用",
            "severity": "warning",
            "section": "",
            "sections": [],
            "detail": f"有 {len(uncited)}/{ref_count} 篇已选文献尚未在正文中引用（如 {uncited[:8]}）",
            "fix": "在相关综述或论证章节合理补充引用，或取消勾选不需要的文献",
        })

    # Check first-appearance order monotonicity (GB/T 7714 sequential numbering check)
    first_seen: list[int] = []
    for c in ordered_cites:
        if 1 <= c <= ref_count and c not in first_seen:
            first_seen.append(c)
    non_sequential = first_seen != sorted(first_seen) and len(first_seen) >= 2

    # 4. Word budget & missing sections
    section_stats: list[dict[str, Any]] = []
    empty_secs: list[str] = []
    for s in sections:
        words = count_chars(s.get("content") or "")
        target = int(s.get("target_words") or 0)
        section_stats.append({
            "id": s["id"],
            "heading": s["heading"],
            "level": s["level"],
            "words": words,
            "target_words": target,
        })
        if words < 80:
            empty_secs.append(s["heading"])
        elif target >= 200 and abs(words - target) / target > 0.35:
            direction = "偏短" if words < target else "偏长"
            issues.append({
                "type": "字数",
                "severity": "warning",
                "section": s["heading"],
                "sections": [s["heading"]],
                "detail": f"实写 {words} 字，目标 {target} 字（{direction}超过 35%）",
                "fix": "按目标篇幅适度扩充核心论证或精简冗余表述",
            })

    if empty_secs:
        issues.append({
            "type": "完整性",
            "severity": "error",
            "section": empty_secs[0],
            "sections": empty_secs,
            "detail": f"有 {len(empty_secs)} 个章节尚未写作或内容过短（<80 字）",
            "fix": "补写缺失章节后再导出",
        })

    total_chars = sum(x["words"] for x in section_stats)
    target_total = int(project.get("words") or 10000)
    completion = round(total_chars / target_total * 100, 1) if target_total else 0.0

    # 4.5 Block pass/final export if unresolved truncated or abnormal-finish drafts remain
    meta_chk = project.get("meta") or {}
    raw_trunc = meta_chk.get("truncated_drafts")
    trunc_items: list[dict[str, Any]] = []
    if isinstance(raw_trunc, list):
        trunc_items = [x for x in raw_trunc if isinstance(x, dict)]
    elif isinstance(raw_trunc, dict):
        trunc_items = [x if isinstance(x, dict) else {"content": str(x)} for x in raw_trunc.values()]
    if trunc_items:
        affected: list[str] = []
        for it in trunc_items:
            hs = it.get("headings") or ([it["heading"]] if it.get("heading") else [])
            for h in hs:
                if h and str(h) not in affected:
                    affected.append(str(h))
        issues.append({
            "type": "生成完整性",
            "severity": "error",
            "section": affected[0] if affected else "",
            "sections": affected,
            "detail": f"存在 {len(trunc_items)} 份模型异常中断或截断的未处理残稿",
            "fix": "请在写作页续写补全，或核对原稿无误后手动清除残稿提示后再定稿导出",
        })

    # 4.6 Block pass/final export if unresolved conflict/pending drafts or unverified outline-restored citations remain
    raw_pending = meta_chk.get("pending_drafts")
    if isinstance(raw_pending, list) and raw_pending:
        p_secs = [str(it.get("heading") or "") for it in raw_pending if isinstance(it, dict) and it.get("heading")]
        issues.append({
            "type": "修改冲突",
            "severity": "error",
            "section": p_secs[0] if p_secs else "",
            "sections": p_secs,
            "detail": f"存在 {len(raw_pending)} 份待确认的候选稿或并发修改冲突",
            "fix": "请在写作页逐份对比，选择采纳或放弃后再定稿导出",
        })
    if meta_chk.get("outline_restore_ref_unverified"):
        issues.append({
            "type": "引用",
            "severity": "error",
            "section": "",
            "sections": [],
            "detail": "刚恢复的历史大纲缺少文献 ID 映射记录，原有引用编号可能已错位",
            "fix": "请人工逐条核对引用指向后，点击「清理越界并重排引用顺序」解除阻断",
        })

    # 4.7 Missing embedded figures (figure://), placeholder experimental data & figure/table numbering checks
    from . import exporter_docx_xml as _exp_xml

    missing_figs: list[tuple[str, str]] = []
    fig_nums: list[int] = []
    tab_nums: list[int] = []
    placeholder_hits: list[tuple[str, str]] = []
    owner_chk = str(project.get("user_id") or "local")
    pid_chk = str(project.get("id") or "")
    _placeholder_re = re.compile(r"(?:\[待补充[^\]]*\]|【待补充[^】]*】|\b(?:TODO|TBD|FIXME)\b|\bXX%)", re.I)
    _fig_cap_re = re.compile(r"(?m)^\s*(?:图|Figure|Fig\.)\s*(\d+)(?:\s|$|[：:\-—])", re.I)
    _tab_cap_re = re.compile(r"(?m)^\s*(?:表|Table)\s*(\d+)(?:\s|$|[：:\-—])", re.I)
    for s in sections:
        c_raw = str(s.get("content") or "")
        if not c_raw:
            continue
        c_clean, _ = _mask_protected_spans(c_raw)
        for m in re.finditer(r"!\[(.*?)\]\((figure://[^)\s]+)\)", c_raw):
            cap, target = m.group(1), m.group(2).strip()
            if pid_chk and _exp_xml._resolve_figure_path(target, owner_chk, pid_chk) is None:
                missing_figs.append((s["heading"], cap or target))
        pm = _placeholder_re.search(c_clean)
        if pm:
            placeholder_hits.append((s["heading"], pm.group(0)))
        for fm in _fig_cap_re.finditer(c_clean):
            fig_nums.append(int(fm.group(1)))
        for tm in _tab_cap_re.finditer(c_clean):
            tab_nums.append(int(tm.group(1)))

    if missing_figs:
        issues.append({
            "type": "插图",
            "severity": "error",
            "section": missing_figs[0][0],
            "sections": list(dict.fromkeys(h for h, _ in missing_figs)),
            "detail": f"检测到 {len(missing_figs)} 处缺失插图文件（如：{', '.join(c for _, c in missing_figs[:4])}）",
            "fix": "请重新上传缺失图片或删除对应图片引用",
        })
    if placeholder_hits:
        issues.append({
            "type": "实测数据",
            "severity": "warning",
            "section": placeholder_hits[0][0],
            "sections": list(dict.fromkeys(h for h, _ in placeholder_hits)),
            "detail": f"正文中存在待补充实测数据或占位标记（如：{', '.join(dict.fromkeys(t for _, t in placeholder_hits))}）",
            "fix": "交稿前请替换为真实实验数据或删除占位标记",
        })
    for label, nums in (("图", fig_nums), ("表", tab_nums)):
        if len(nums) >= 2:
            dups = sorted({n for n in nums if nums.count(n) > 1})
            expected = list(range(1, max(nums) + 1))
            gaps = [n for n in expected if n not in nums]
            if dups or gaps:
                parts = []
                if dups:
                    parts.append(f"重复编号 {dups}")
                if gaps:
                    parts.append(f"跳号缺失 {gaps}")
                issues.append({
                    "type": "图表编号",
                    "severity": "warning",
                    "section": "",
                    "sections": [],
                    "detail": f"{label}题编号异常：{'，'.join(parts)}",
                    "fix": f"请按全文出现顺序统一核对{label} 1、{label} 2…编号",
                })

    # 5. School-specific compliance hints (e.g., GZNU quality standard, non-blocking warnings/info)
    owner = str(project.get("user_id") or "local")
    tpl = templates.get_template(project.get("school_template"), user_id=owner)
    if tpl.get("school_name") == "贵州师范大学":
        min_refs = int(tpl.get("min_refs") or 10)
        if ref_count < min_refs:
            issues.append({
                "type": "校级规范",
                "severity": "warning",
                "section": "",
                "sections": [],
                "detail": f"贵州师范大学规范建议参考文献原则上不少于 {min_refs} 篇（当前已选 {ref_count} 篇）",
                "fix": f"建议补充至 {min_refs} 篇及以上正式学术文献，并适当纳入外文文献",
            })
        doc_type = str(project.get("doc_type") or "")
        meta = project.get("meta") or {}
        abs_zh = str((meta.get("abstract") or {}).get("abstract_zh") or "").strip()
        abs_limit = int(tpl.get("abstract_max_chars") or 300)
        if doc_type == "毕业初稿" and count_chars(abs_zh) > abs_limit:
            issues.append({
                "type": "校级规范",
                "severity": "warning",
                "section": "",
                "sections": [],
                "detail": f"贵州师范大学模板要求中文摘要控制在 {abs_limit} 字以内（当前 {count_chars(abs_zh)} 字）",
                "fix": f"请精简中文摘要至 {abs_limit} 字以内，保留目的、方法、结果与结论核心句",
            })
        if doc_type == "文献综述" and 0 < total_chars < 1500:
            issues.append({
                "type": "校级规范",
                "severity": "info",
                "section": "",
                "sections": [],
                "detail": f"贵州师范大学要求毕业论文类文献综述约 2000 字（当前 {total_chars} 字）",
                "fix": "可适当充实分类比较与批判性述评内容",
            })
        if doc_type == "设计方案报告" and 0 < total_chars < 1100:
            issues.append({
                "type": "校级规范",
                "severity": "info",
                "section": "",
                "sections": [],
                "detail": f"贵州师范大学要求毕业设计类设计方案报告约 1500 字（当前 {total_chars} 字）",
                "fix": "可适当补充开发工具、功能布局与数据库/架构实现思路",
            })

    error_count = sum(1 for x in issues if x["severity"] == "error")

    # 6. Structured pre-delivery checklist (blocking / recommended / manual checks)
    meta = project.get("meta") or {}
    abstract = meta.get("abstract") or {}
    fields = meta.get("doc_fields") if isinstance(meta.get("doc_fields"), dict) else {}
    doc_type = str(project.get("doc_type") or "毕业初稿")
    blocking_items: list[str] = []
    recommended_items: list[str] = []
    if total_chars == 0:
        blocking_items.append("正文为空，请至少完成一节内容后再导出")
    for x in issues:
        if x["severity"] == "error":
            sec_tag = f"（{x['section']}）" if x.get("section") else ""
            blocking_items.append(f"{x['detail']}{sec_tag}")
        elif x["severity"] == "warning":
            recommended_items.append(x["detail"])

    if doc_type == "毕业初稿":
        if not str(abstract.get("abstract_zh") or "").strip():
            recommended_items.append("尚未填写中文摘要（定稿前建议补齐）")
        if not str(abstract.get("abstract_en") or "").strip():
            recommended_items.append("尚未填写英文摘要（Abstract）")

    if tpl.get("school_name") == "贵州师范大学":
        doc_type_cur = str(project.get("doc_type") or "")
        if tpl.get("export_mode") == "gznu_proposal_table" and doc_type_cur != "开题报告":
            issues.append({
                "type": "校级规范",
                "severity": "warning",
                "section": "",
                "sections": [],
                "detail": f"文种「{doc_type_cur}」与所选模板「{tpl.get('name')}（开题报告表格版）」不匹配，建议切换对应论文模板",
                "fix": "请在导出前选择与文种一致的学校模板",
            })
        cover_labels = [
            ("student_name", "姓名"),
            ("student_id", "学号"),
            ("advisor", "指导教师"),
            ("college", "学院"),
        ]
        missing_cover = [lbl for k, lbl in cover_labels if not str(fields.get(k) or "").strip()]
        if missing_cover:
            recommended_items.append(f"封面关键信息待补齐：{'、'.join(missing_cover)}（可在导出前填写或在 Word 中补填）")

    from . import scholar

    unverified_cnt = sum(1 for r in refs if scholar.is_ref_unverified(r))
    if unverified_cnt:
        recommended_items.append(f"已选文献中有 {unverified_cnt} 条题录要素不全（待核验），请核对作者、年份与出版来源")

    delivery_checklist = {
        "blocking": blocking_items,
        "recommended": recommended_items,
        "manual_checks": [
            "在 Word / WPS 中打开文档后，右键目录选择「更新整个目录」刷新真实页码",
            "逐页核对跨页三线表、插图清晰度、图题/表题编号及公式显示效果",
            "逐条核对核心实验数据、统计指标与所引参考文献原文是否一致",
        ],
    }

    return {
        "ok": error_count == 0 and len(issues) == 0,
        "can_export": error_count == 0 and total_chars > 0,
        "total_chars": total_chars,
        "target_words": target_total,
        "completion": completion,
        "reference_count": ref_count,
        "cited_count": len(valid_cited),
        "bad_citations": bad_cites,
        "uncited_refs": uncited[:30],
        "non_sequential_citations": non_sequential,
        "duplicate_sentence_count": len(dup_sentences),
        "sections": section_stats,
        "style": style_diagnostics(full_body),
        "issues": issues,
        "delivery_checklist": delivery_checklist,
    }


def fix_terms_in_text(text: str, glossary: list[dict[str, Any]]) -> tuple[str, int]:
    """Replace glossary variants with canonical terms safely and idempotently.

    Canonical terms are protected with placeholders before replacing variants so running
    multiple times never produces doubled prefixes like '智能智能推荐系统'.
    """
    if not text or not glossary:
        return text, 0

    # Protect code blocks, inline code, and LaTeX math spans before glossary substitution (SCH-06)
    protected, span_slots = _mask_protected_spans(text)

    canon_terms = sorted(
        {str(e.get("canonical") or "").strip() for e in glossary if str(e.get("canonical") or "").strip()},
        key=len,
        reverse=True,
    )
    placeholders: dict[str, str] = {}
    for idx, canon in enumerate(canon_terms):
        pat = _term_pattern(canon)

        def _hold(m: re.Match[str], _idx: int = idx) -> str:
            tok = f"\x00CT{_idx}_{len(placeholders)}\x00"
            placeholders[tok] = m.group(0)
            return tok

        protected = pat.sub(_hold, protected)

    # Flatten & sort longest variant first to avoid partial shadowing
    pairs: list[tuple[str, str]] = []
    for entry in glossary:
        canon = entry["canonical"]
        for v in entry["variants"]:
            if v and v != canon:
                pairs.append((v, canon))
    pairs.sort(key=lambda kv: -len(kv[0]))

    total_repl = 0
    for variant, canon in pairs:
        pat = _term_pattern(variant)
        protected, n = pat.subn(canon, protected)
        total_repl += n

    for tok, orig in placeholders.items():
        protected = protected.replace(tok, orig)
    for tok, orig in span_slots.items():
        protected = protected.replace(tok, orig)
    return protected, total_repl


def fix_terms(project_id: str, *, exclude_section_ids: set[str] | None = None) -> dict[str, Any]:
    """Unify terminology across all sections using the project's dynamic glossary."""
    proj = storage.get_project(project_id)
    if not proj:
        raise ValueError("项目不存在")
    glossary = extract_glossary(proj)
    if not glossary:
        return {"modified_sections": 0, "replacements": 0, "glossary_size": 0}

    sections = storage.list_sections(project_id)
    modified = 0
    total_repl = 0
    for s in sections:
        if exclude_section_ids and s["id"] in exclude_section_ids:
            continue
        c0 = s.get("content") or ""
        c1, n = fix_terms_in_text(c0, glossary)
        if n > 0 and c1 != c0:
            storage.update_section(s["id"], {"content": c1}, snapshot_reason="auto_clean")
            modified += 1
            total_repl += n
    return {
        "modified_sections": modified,
        "replacements": total_repl,
        "glossary_size": len(glossary),
    }


def strip_bad_citations(text: str, ref_count: int) -> str:
    """Remove out-of-range citation numbers and invalid ranges while preserving appearance order.

    Crucially, an out-of-range interval such as [1-99] (when ref_count=3) is NEVER truncated
    into [1-3], because that would fabricate citations to unreferenced papers. Fully valid
    groups like [3, 1] are kept verbatim so first-appearance renumbering sees the true order.
    """
    if not text:
        return text
    ranges = _protected_ranges(text)

    def _repl(match: re.Match[str]) -> str:
        if _is_likely_non_citation(text, match, ranges):
            return match.group(0)
        raw = match.group(1)
        parts = [p.strip() for p in re.split(r"[,，]", raw) if p.strip()]
        if not parts:
            return match.group(0)
        kept_parts: list[str] = []
        removed_any = False
        for part in parts:
            rng = re.split(r"[\-–]", part)
            if len(rng) == 2 and rng[0].strip().isdigit() and rng[1].strip().isdigit():
                a, b = int(rng[0].strip()), int(rng[1].strip())
                if 1 <= a <= b <= ref_count and (b - a) <= 200:
                    kept_parts.append(f"{a}-{b}" if b > a else str(a))
                elif (b - a) > 200 or a < 1 or a > b:
                    removed_any = True
                else:
                    # Any endpoint exceeding ref_count invalidates the entire range segment
                    removed_any = True
            elif part.isdigit():
                n = int(part)
                if 1 <= n <= ref_count:
                    kept_parts.append(str(n))
                else:
                    removed_any = True
            else:
                # Unparseable segment: leave bracket untouched instead of guessing
                return match.group(0)
        if not removed_any:
            return match.group(0)
        if not kept_parts:
            return ""
        deduped = list(dict.fromkeys(kept_parts))
        return f"[{','.join(deduped)}]"

    return _BRACKET_RE.sub(_repl, text)


def compress_citation_numbers(nums: list[int]) -> str:
    """[1,2,3,5] -> '1-3,5' (GB/T 7714 sequential numbering style)."""
    uniq = sorted(set(n for n in nums if n > 0))
    if not uniq:
        return ""
    parts: list[str] = []
    start = prev = uniq[0]
    for n in uniq[1:]:
        if n == prev + 1:
            prev = n
            continue
        parts.append(f"{start}-{prev}" if prev - start >= 2 else ",".join(str(x) for x in range(start, prev + 1)))
        start = prev = n
    parts.append(f"{start}-{prev}" if prev - start >= 2 else ",".join(str(x) for x in range(start, prev + 1)))
    return ",".join(parts)


def remap_citations(
    text: str,
    mapping: dict[int, int],
    *,
    removed_marker: str = "",
    removed_markers: dict[int, str] | None = None,
    restore_tag_map: dict[str, int] | None = None,
) -> str:
    """Rewrite citation markers using an old->new number mapping while protecting non-citations.

    When removed_markers (per-index tagged markers like '[失效引用#ab12cd34]') or removed_marker
    is provided, removed references leave traceable markers so re-checking restores the index.
    """
    if not text:
        return text
    src = text
    ranges = _protected_ranges(src)

    def _repl(match: re.Match[str]) -> str:
        if _is_likely_non_citation(src, match, ranges):
            return match.group(0)
        expanded, ok = _expand_citation_group(match.group(1))
        if not ok:
            return match.group(0)
        new_nums = [mapping[n] for n in expanded if n in mapping]
        removed_tags = [
            (removed_markers or {}).get(n, removed_marker)
            for n in expanded
            if n not in mapping
        ]
        removed_tags = [t for t in removed_tags if t]
        packed = compress_citation_numbers(new_nums)
        tail = "".join(dict.fromkeys(removed_tags))
        if packed and tail:
            return f"[{packed}]{tail}"
        if packed:
            return f"[{packed}]"
        return tail

    # Remap existing numeric citations FIRST, then restore broken tagged markers so restored
    # numbers (already in new index space) are never remapped a second time.
    remapped = _BRACKET_RE.sub(_repl, src)
    if restore_tag_map:
        def _restore(m: re.Match[str]) -> str:
            tag = m.group(1) or ""
            if tag and tag in restore_tag_map:
                return f"[{restore_tag_map[tag]}]"
            return m.group(0)

        remapped = _BROKEN_CITE_RE.sub(_restore, remapped)
    return remapped


def first_appearance_order(texts: list[str], ref_count: int) -> list[int]:
    order: list[int] = []
    for t in texts:
        for n in extract_citations(t):
            if 1 <= n <= ref_count and n not in order:
                order.append(n)
    return order


# ------------------------------------------------------------------ Style / Cliché Diagnostics
_CLICHES: list[tuple[str, int, str]] = [
    (r"首先[，,].{0,40}其次[，,].{0,40}(?:最后|再次)", 8, "机械三段式"),
    (r"其一[，,].{0,80}其二[，,].{0,80}其三", 8, "其一/其二/其三排比"),
    (r"综上所述|总而言之|由此可见|不难看出", 5, "总结套语"),
    (r"随着.{0,18}的(?:不断)?(?:发展|进步|深入)", 7, "时代背景套话"),
    (r"在当今社会|在如今|新时代背景下", 6, "空泛开场"),
    (r"具有(?:重要|深远)的?(?:理论|现实|实践)?意义", 5, "意义空转"),
    (r"不可(?:忽视|或缺)|日益(?:成为|凸显|重要)", 4, "高频修饰套语"),
    (r"值得注意的是", 5, "提示套语"),
    (r"在一定程度上|在某种程度上|从某种意义上", 4, "模糊限定"),
]


def style_diagnostics(text: str) -> dict[str, Any]:
    """Heuristic academic writing style check (AI cliché & rhythm signals)."""
    clean = re.sub(r"\s+", "", text or "")
    if len(clean) < 80:
        return {"score": 0, "level": "样本过短", "hits": [], "suggestions": []}

    raw_score = 0
    hits: list[dict[str, Any]] = []
    for pat, weight, label in _CLICHES:
        found = re.findall(pat, text)
        if found:
            raw_score += weight * min(len(found), 3)
            hits.append({"pattern": label, "count": len(found)})

    sents = [s.strip() for s in re.split(r"[。！？]", text) if len(s.strip()) > 3]
    if len(sents) >= 5:
        lens = [len(s) for s in sents]
        mean = sum(lens) / len(lens)
        std = (sum((x - mean) ** 2 for x in lens) / len(lens)) ** 0.5
        cv = std / mean if mean else 1.0
        if cv < 0.30:
            raw_score += 12
            hits.append({"pattern": "句长过于均匀", "count": 0})
        long_ratio = sum(1 for x in lens if x > 65) / len(lens)
        if long_ratio > 0.5:
            raw_score += 8
            hits.append({"pattern": "超长句占比过高", "count": round(long_ratio * 100)})

    bigrams = [clean[i : i + 2] for i in range(len(clean) - 1)]
    if bigrams:
        ttr = len(set(bigrams)) / len(bigrams)
        if ttr < 0.34:
            raw_score += 8
            hits.append({"pattern": "高频词重复偏高", "count": round(ttr, 2)})

    score = max(0, min(100, int(raw_score * 1.5)))
    level = "低" if score < 30 else ("中" if score < 60 else "高")
    suggestions: list[str] = []
    names = {h["pattern"] for h in hits}
    if names & {"机械三段式", "其一/其二/其三排比"}:
        suggestions.append("打散「首先/其次/最后」排比结构，改用因果、对比或递进衔接。")
    if "句长过于均匀" in names or "超长句占比过高" in names:
        suggestions.append("长短句交替，适当拆分 65 字以上的复合长句。")
    if names & {"总结套语", "提示套语", "时代背景套话"}:
        suggestions.append("删去「随着…的发展」「值得注意的是」「综上所述」等模板过渡语。")
    return {"score": score, "level": level, "hits": hits, "suggestions": suggestions}
