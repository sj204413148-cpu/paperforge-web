"""Stage state machine: plan application, literature search, task sharding, merging,
review/edit application, citation renumbering, and pipeline manifest.

These functions are shared by the built-in runner (Mode A) and the external agent API (Mode B).
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from . import consistency, docprofiles, prompts, scholar, storage
from .models import AbstractBundle, ResearchPlan, ReviewReport

MIN_SECTION_CHARS = 80


def _require_project(pid: str) -> dict[str, Any]:
    proj = storage.get_project(pid)
    if not proj:
        raise ValueError("项目不存在")
    return proj


# ------------------------------------------------------------------ Heading helpers
_NUM_PREFIX = re.compile(
    r"^(?:第[一二三四五六七八九十百\d]+[章节部分]|[一二三四五六七八九十]+[、\.．]|"
    r"[（(][一二三四五六七八九十\d]+[)）]|\d+(?:\.\d+)*[\.、]?)\s*"
)


def norm_heading(h: str) -> str:
    h = re.sub(r"^[#\s]+", "", str(h or ""))
    return re.sub(r"[\s\u3000:：、，,。\.．\-—_（）()《》\"'“”*]", "", h).lower()


def strip_numbering(h: str) -> str:
    return _NUM_PREFIX.sub("", re.sub(r"^[#\s]+", "", str(h or "")).strip())


def split_markdown_sections(md: str) -> list[tuple[str, str]]:
    """Split agent output by markdown headings (## / ### / ####)."""
    text = re.sub(r"```(?:markdown|md)?\s*\n?", "", str(md or ""))
    out: list[tuple[str, str]] = []
    cur: str | None = None
    buf: list[str] = []
    for line in text.splitlines():
        m = re.match(r"^\s*#{1,4}\s+(.+?)\s*#*\s*$", line)
        if m:
            if cur is not None:
                out.append((cur, "\n".join(buf)))
            cur, buf = m.group(1).strip(), []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        out.append((cur, "\n".join(buf)))
    return out


def clean_body(text: str) -> str:
    t = str(text or "").replace("\r\n", "\n")
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"(?m)^\s*[-*•]\s+", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def match_section(heading: str, sections: list[dict[str, Any]]) -> dict[str, Any] | None:
    exact = {norm_heading(s["heading"]): s for s in sections}
    key = norm_heading(heading)
    if key in exact:
        return exact[key]
    key2 = norm_heading(strip_numbering(heading))
    if not key2:
        return None
    for s in sections:
        if norm_heading(strip_numbering(s["heading"])) == key2:
            return s
    # Loose containment fallback (only for reasonably long headings)
    if len(key2) >= 4:
        cands = [s for s in sections if key2 in norm_heading(s["heading"]) or
                 norm_heading(strip_numbering(s["heading"])) in key2]
        if len(cands) == 1:
            return cands[0]
    return None


# ------------------------------------------------------------------ Stage 1: Plan
def _sanitize_plan_dict(data: dict[str, Any]) -> dict[str, Any]:
    d = dict(data or {})
    chapters = []
    for ch in d.get("chapters") or []:
        if not isinstance(ch, dict):
            continue
        heading = re.sub(r"^#+\s*", "", str(ch.get("heading") or "")).strip()
        if not heading:
            continue
        try:
            level = int(re.search(r"\d+", str(ch.get("level", 1))).group(0))  # type: ignore[union-attr]
        except Exception:
            level = 1
        try:
            words = int(re.search(r"\d+", str(ch.get("words", 600))).group(0))  # type: ignore[union-attr]
        except Exception:
            words = 600
        chapters.append({
            "level": max(1, min(3, level)),
            "heading": heading[:120],
            "words": max(100, min(10000, words)),
            "intent": str(ch.get("intent") or "")[:300],
        })
    d["chapters"] = chapters
    d["glossary"] = [
        g for g in (d.get("glossary") or [])
        if isinstance(g, dict) and str(g.get("canonical") or "").strip()
    ]
    for key in ("innovations", "technical_route", "invariants"):
        val = d.get(key) or []
        if isinstance(val, str):
            val = [x.strip() for x in re.split(r"[\n；;]", val) if x.strip()]
        d[key] = [str(x).strip() for x in val if str(x).strip()]
    return d


def _rebalance_words(nodes: list[dict[str, Any]], target: int) -> None:
    cur = sum(n["words"] for n in nodes)
    if cur and abs(cur - target) / target > 0.1:
        k = target / cur
        for n in nodes:
            n["words"] = max(100, int(n["words"] * k))


def apply_plan(pid: str, data: dict[str, Any]) -> dict[str, Any]:
    proj = _require_project(pid)
    plan = ResearchPlan.model_validate(_sanitize_plan_dict(data))
    target = int(proj.get("words") or 10000)

    nodes = [c.model_dump() for c in plan.chapters]
    existing = storage.list_sections(pid)
    replaced = False
    if nodes:
        _rebalance_words(nodes, target)
        old = {norm_heading(s["heading"]): s for s in existing}
        merged = []
        for n in nodes:
            prev = old.get(norm_heading(n["heading"]))
            merged.append({
                "level": n["level"],
                "heading": n["heading"],
                "target_words": n["words"],
                "intent": n["intent"],
                "content": (prev or {}).get("content", ""),
            })
        storage.replace_sections(pid, merged)
        replaced = True
    elif not existing:
        skeleton = docprofiles.default_outline(proj.get("doc_type"), target)
        storage.replace_sections(pid, [
            {"level": n["level"], "heading": n["heading"], "target_words": n["words"], "intent": n["intent"]}
            for n in skeleton
        ])
        replaced = True

    plan_dict = plan.model_dump()
    plan_dict.pop("chapters", None)
    storage.update_project_meta(pid, {"plan": plan_dict, "plan_at": time.time()})
    storage.update_project(pid, {"status": "planned"})
    secs = storage.list_sections(pid)
    return {
        "outline_replaced": replaced,
        "sections": len(secs),
        "total_target_words": sum(int(s["target_words"]) for s in secs),
        "glossary": len(plan.glossary),
        "invariants": len(plan.invariants),
    }


def apply_default_outline(pid: str) -> list[dict[str, Any]]:
    proj = _require_project(pid)
    skeleton = docprofiles.default_outline(proj.get("doc_type"), int(proj.get("words") or 10000))
    return storage.replace_sections(pid, [
        {"level": n["level"], "heading": n["heading"], "target_words": n["words"], "intent": n["intent"]}
        for n in skeleton
    ])


# ------------------------------------------------------------------ Stage 2: Literature
async def run_literature_search(
    pid: str,
    queries: list[str],
    *,
    limit: int = 25,
    respect_user_selection: bool = True,
    keep_criteria: str = "",
    drop_criteria: str = "",
) -> dict[str, Any]:
    proj = _require_project(pid)
    queries = list(dict.fromkeys(str(q).strip() for q in queries if str(q).strip()))[:10]
    selected = storage.list_references(pid, selected_only=True)
    storage.update_project_meta(pid, {"literature": {
        "queries": queries, "keep_criteria": keep_criteria, "drop_criteria": drop_criteria,
        "searched_at": time.time(),
    }})

    if respect_user_selection and len(selected) >= 8:
        return {
            "added": 0,
            "selected_added": 0,
            "skipped": True,
            "reason": f"已有 {len(selected)} 篇用户选定文献，未自动补充（如需扩充请设置 respect_user_selection=false）。",
            "total": len(storage.list_references(pid)),
        }
    if not queries:
        raise ValueError("请提供至少一条检索式")

    sem = asyncio.Semaphore(3)

    async def _one(q: str) -> list[dict[str, Any]]:
        async with sem:
            try:
                return await scholar.search_all(q, limit=max(10, limit))
            except Exception:
                return []

    batches = await asyncio.gather(*(_one(q) for q in queries))
    pool = scholar.dedup_references([r for b in batches for r in b])

    existing_keys = {re.sub(r"\W", "", (r.get("title") or "").lower())[:80]
                     for r in storage.list_references(pid)}
    existing_dois = {str(r.get("doi") or "").lower() for r in storage.list_references(pid) if r.get("doi")}
    fresh = [
        r for r in pool
        if re.sub(r"\W", "", (r.get("title") or "").lower())[:80] not in existing_keys
        and not (r.get("doi") and str(r["doi"]).lower() in existing_dois)
    ]
    ranked = scholar.rank_by_relevance(fresh, f"{proj.get('title', '')} {' '.join(queries)}", limit=len(fresh))

    quota = max(0, limit - len(selected))
    added = selected_added = 0
    for r in ranked[: max(limit * 2, 40)]:
        pick = selected_added < quota
        storage.add_reference(pid, {**r, "selected": pick, "origin": r.get("origin") or "agent"})
        added += 1
        selected_added += int(pick)

    return {
        "added": added,
        "selected_added": selected_added,
        "skipped": False,
        "queries": queries,
        "total": len(storage.list_references(pid)),
        "note": "按相关性自动勾选前若干篇，其余已入库但未勾选，可在文献库中调整。",
    }


# ------------------------------------------------------------------ Stage 3: Write
def _recommend_refs(refs: list[dict[str, Any]], query: str, k: int = 8) -> list[int]:
    if not refs:
        return []
    index_of = {id(r): i for i, r in enumerate(refs, 1)}
    ranked = scholar.rank_by_relevance(list(refs), query, limit=k)
    return sorted(index_of[id(r)] for r in ranked)


def _group_sections(sections: list[dict[str, Any]], group_size: int) -> list[list[dict[str, Any]]]:
    # Bind each chapter lead (level-1 with children) to its first child.
    units: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(sections):
        cur = [sections[i]]
        if (int(sections[i]["level"]) == 1 and i + 1 < len(sections)
                and int(sections[i + 1]["level"]) > 1):
            cur.append(sections[i + 1])
            i += 2
        else:
            i += 1
        units.append(cur)
    groups: list[list[dict[str, Any]]] = []
    for gi in range(0, len(units), group_size):
        groups.append([s for u in units[gi: gi + group_size] for s in u])
    return groups


def build_tasks(
    pid: str,
    *,
    group_size: int = 2,
    only_empty: bool = False,
    section_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    proj = _require_project(pid)
    sections = storage.list_sections(pid)
    if not sections:
        raise ValueError("请先完成规划阶段（生成大纲）")
    refs = storage.list_references(pid, selected_only=True)

    targets = sections
    if section_ids:
        wanted = set(section_ids)
        targets = [s for s in sections if s["id"] in wanted]
    elif only_empty:
        targets = [s for s in sections if consistency.count_chars(s.get("content") or "") < MIN_SECTION_CHARS]
    if not targets:
        return []

    tasks = []
    for gi, group in enumerate(_group_sections(targets, max(1, min(group_size, 6))), 1):
        query = " ".join(f"{s['heading']} {s.get('intent', '')}" for s in group)
        recommended = _recommend_refs(refs[:40], f"{proj.get('title', '')} {query}", k=8)
        tasks.append({
            "task_id": f"T{gi}",
            "stage": "write",
            "role": prompts.role_info("write")["role"],
            "sections": [
                {"id": s["id"], "heading": s["heading"], "level": s["level"], "words": s["target_words"]}
                for s in group
            ],
            "word_budget": sum(int(s["target_words"]) for s in group),
            "recommended_refs": recommended,
            "system": prompts.system_prompt("write"),
            "prompt": prompts.build_write_task_prompt(proj, sections, group, refs, recommended),
            "output_format": "逐节以「### 标题」开头，标题与任务中的 heading 一字不差",
        })
    return tasks


def merge_results(pid: str, results: list[str], auto_fix_terms: bool = False) -> dict[str, Any]:
    _require_project(pid)
    sections = storage.list_sections(pid)
    filled: list[dict[str, Any]] = []
    unknown: list[str] = []
    for md in results:
        parts = split_markdown_sections(md)
        if not parts and len(sections) == 1 and str(md).strip():
            parts = [(sections[0]["heading"], str(md))]
        for heading, body in parts:
            target = match_section(heading, sections)
            body = clean_body(body)
            if not target:
                unknown.append(heading)
                continue
            if consistency.count_chars(body) < 30:
                continue
            storage.update_section(
                target["id"],
                {"content": body, "status": "done"},
                snapshot_reason="ai_write",
            )
            filled.append({"id": target["id"], "heading": target["heading"],
                           "words": consistency.count_chars(body)})

    fixed = consistency.fix_terms(pid) if auto_fix_terms else None
    latest = storage.list_sections(pid)
    missing = [s["heading"] for s in latest
               if consistency.count_chars(s.get("content") or "") < MIN_SECTION_CHARS]
    if not missing:
        storage.update_project(pid, {"status": "written"})
    storage.update_project_meta(pid, {"written_at": time.time()})
    return {
        "filled": len(filled),
        "detail": filled,
        "unknown_headings": unknown,
        "missing": missing,
        "total_chars": sum(consistency.count_chars(s.get("content") or "") for s in latest),
        "term_fix": fixed,
    }


# ------------------------------------------------------------------ Stage 4: Review
def quality_check(pid: str) -> dict[str, Any]:
    proj = _require_project(pid)
    return consistency.check_consistency(
        proj, storage.list_sections(pid), storage.list_references(pid, selected_only=True)
    )


def apply_review(pid: str, data: dict[str, Any], machine: dict[str, Any] | None = None) -> dict[str, Any]:
    _require_project(pid)
    issues = []
    for it in (data or {}).get("issues") or []:
        if isinstance(it, dict):
            sev = str(it.get("severity") or "warning").lower()
            it = {**it, "severity": sev if sev in ("error", "warning", "info") else "warning"}
            issues.append(it)
    verdict = str((data or {}).get("verdict") or "").lower()
    report = ReviewReport.model_validate({
        "verdict": verdict if verdict in ("pass", "revise") else ("revise" if issues else "pass"),
        "summary": str((data or {}).get("summary") or ""),
        "issues": issues,
    })
    machine = machine if machine is not None else quality_check(pid)
    payload = {**report.model_dump(), "machine_check": {
        k: machine.get(k) for k in ("total_chars", "completion", "cited_count", "reference_count",
                                     "bad_citations", "issues")
    }, "reviewed_at": time.time()}
    storage.update_project_meta(pid, {"review": payload})
    storage.update_project(pid, {"status": "reviewed"})
    return payload


def issues_by_section(pid: str, review: dict[str, Any], machine: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    sections = storage.list_sections(pid)
    grouped: dict[str, list[dict[str, Any]]] = {}
    all_issues = list(review.get("issues") or []) + [
        i for i in machine.get("issues", []) if i.get("type") in ("术语", "重复", "字数")
    ]
    for it in all_issues:
        if it.get("severity") == "info":
            continue
        heads = it.get("sections") or ([it["section"]] if it.get("section") else [])
        for h in heads:
            sec = match_section(h, sections)
            if sec:
                grouped.setdefault(sec["id"], []).append(it)
    return grouped


# ------------------------------------------------------------------ Stage 5: Edit
def renumber_citations(pid: str) -> dict[str, Any]:
    """Reorder selected references by first appearance in text and remap all markers (GB/T 7714)."""
    sections = storage.list_sections(pid)
    all_refs = storage.list_references(pid)
    selected = [r for r in all_refs if r["selected"]]
    n = len(selected)
    if n == 0:
        return {"changed": False, "cited": 0}
    order = consistency.first_appearance_order([s.get("content") or "" for s in sections], n)
    rest = [i for i in range(1, n + 1) if i not in order]
    new_seq = order + rest
    mapping = {old: new for new, old in enumerate(new_seq, 1)}
    changed = any(old != new for old, new in mapping.items())
    if changed:
        for s in sections:
            c0 = s.get("content") or ""
            c1 = consistency.remap_citations(c0, mapping)
            if c1 != c0:
                storage.update_section(s["id"], {"content": c1})
    ordered_ids = [selected[old - 1]["id"] for old in new_seq]
    ordered_ids += [r["id"] for r in all_refs if not r["selected"]]
    storage.reorder_references(pid, ordered_ids)
    return {"changed": changed, "cited": len(order), "uncited": len(rest)}


def finalize_text(pid: str, auto_fix_terms: bool = True) -> dict[str, Any]:
    term = consistency.fix_terms(pid) if auto_fix_terms else None
    ref_count = len(storage.list_references(pid, selected_only=True))
    stripped = 0
    for s in storage.list_sections(pid):
        c0 = s.get("content") or ""
        c1 = consistency.strip_bad_citations(c0, ref_count)
        if c1 != c0:
            storage.update_section(s["id"], {"content": c1})
            stripped += 1
    renum = renumber_citations(pid)
    return {"term_fix": term, "bad_citation_sections": stripped, "renumber": renum}


def apply_edit(pid: str, sections_map: dict[str, str], abstract: dict[str, Any] | None,
               auto_fix_terms: bool = True) -> dict[str, Any]:
    _require_project(pid)
    sections = storage.list_sections(pid)
    updated, unknown = [], []
    for heading, body in (sections_map or {}).items():
        sec = next((s for s in sections if s["id"] == heading), None) or match_section(heading, sections)
        text = clean_body(body)
        if not sec or consistency.count_chars(text) < 30:
            unknown.append(heading)
            continue
        storage.update_section(
            sec["id"],
            {"content": text, "status": "done"},
            snapshot_reason="ai_edit",
        )
        updated.append(sec["heading"])
    if abstract:
        storage.update_project_meta(pid, {"abstract": AbstractBundle.model_validate(abstract).model_dump()})
    fin = finalize_text(pid, auto_fix_terms)
    storage.update_project_meta(pid, {"edited_at": time.time()})
    storage.update_project(pid, {"status": "ready"})
    return {"updated": updated, "unknown": unknown, **fin}


# ------------------------------------------------------------------ Prompts for external agents
def stage_prompt(pid: str, stage: str, group_size: int = 2, only_empty: bool = False) -> dict[str, Any]:
    proj = _require_project(pid)
    sections = storage.list_sections(pid)
    refs = storage.list_references(pid, selected_only=True)
    base = f"/api/v1/projects/{pid}/stages/{stage}/submit"
    if stage == "plan":
        out = prompts.build_plan_prompt(proj, refs)
    elif stage == "literature":
        if not sections:
            raise ValueError("请先完成规划阶段（生成大纲）")
        out = prompts.build_literature_prompt(proj, sections, len(refs))
    elif stage == "write":
        tasks = build_tasks(pid, group_size=group_size, only_empty=only_empty)
        out = {"stage": "write", **prompts.role_info("write"), "tasks": tasks, "count": len(tasks),
               "usage": "把每个 task.prompt 交给一个独立上下文的 agent 并行写作，"
                        "再把所有输出以 {\"results\": [...]} 提交"}
    elif stage == "review":
        if not any((s.get("content") or "").strip() for s in sections):
            raise ValueError("正文尚未写作")
        out = prompts.build_review_prompt(proj, sections, quality_check(pid))
    elif stage == "edit":
        review = (proj.get("meta") or {}).get("review") or {}
        out = prompts.build_edit_stage_prompt(proj, sections, review, quality_check(pid), len(refs))
    else:
        raise ValueError(f"未知阶段：{stage}")
    out["submit_endpoint"] = base
    return out


# ------------------------------------------------------------------ Manifest
def pipeline_manifest(pid: str) -> dict[str, Any]:
    proj = _require_project(pid)
    meta = proj.get("meta") or {}
    sections = storage.list_sections(pid)
    refs = storage.list_references(pid, selected_only=True)
    written = sum(1 for s in sections if consistency.count_chars(s.get("content") or "") >= MIN_SECTION_CHARS)

    status = {
        "plan": "done" if meta.get("plan") and sections else "ready",
        "literature": "done" if len(refs) >= 5 else ("partial" if refs else "ready"),
        "write": ("done" if sections and written == len(sections)
                  else (f"{written}/{len(sections)}" if written else ("ready" if sections else "blocked"))),
        "review": "done" if meta.get("review") else ("ready" if written else "blocked"),
        "edit": "done" if meta.get("edited_at") else ("ready" if written else "blocked"),
    }
    stages = [{"key": k, **prompts.role_info(k), "status": status[k]} for k in prompts.ROLES]
    return {
        "project_id": pid,
        "title": proj.get("title"),
        "status": proj.get("status"),
        "stages": stages,
        "stats": {
            "sections": len(sections),
            "written": written,
            "refs": len(refs),
            "chars": sum(consistency.count_chars(s.get("content") or "") for s in sections),
            "target": int(proj.get("words") or 0),
        },
        "usage": storage.summarize_usage(pid),
    }
