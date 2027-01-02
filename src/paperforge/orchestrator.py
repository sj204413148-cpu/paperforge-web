"""Stage state machine: plan application, literature search, task sharding, merging,
review/edit application, citation renumbering, and pipeline manifest.

These functions are shared by the built-in runner (Mode A) and the external agent API (Mode B).
"""
from __future__ import annotations

import asyncio
import difflib
import re
import time
from typing import Any

from . import consistency, crypto, docprofiles, prompts, scholar, storage
from .config import is_web_mode
from .models import AbstractBundle, ResearchPlan, ReviewReport

MIN_SECTION_CHARS = 80


def min_refs_for_project(project: dict[str, Any]) -> int:
    from . import templates

    owner = str(project.get("user_id") or "local")
    tpl = templates.get_template(project.get("school_template"), user_id=owner)
    return max(1, int(tpl.get("min_refs") or 8))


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
    """Split agent output by markdown headings (## / ### / ####) while preserving code fences."""
    raw = str(md or "").replace("\r\n", "\n")
    # Only strip an outer markdown/md wrapper when the entire payload is wrapped in one fence.
    wrapped = re.fullmatch(r"\s*```(?:markdown|md)\s*\n(.*?)\n```\s*", raw, flags=re.S)
    text = wrapped.group(1) if wrapped else raw
    out: list[tuple[str, str]] = []
    cur: str | None = None
    buf: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if re.match(r"^\s*```", line):
            in_fence = not in_fence
            if cur is not None:
                buf.append(line)
            continue
        if not in_fence:
            m = re.match(r"^\s*#{1,4}\s+(.+?)\s*#*\s*$", line)
            if m:
                if cur is not None:
                    out.append((cur, "\n".join(buf)))
                cur, buf = m.group(1).strip(), []
                continue
        if cur is not None:
            buf.append(line)
    if cur is not None:
        out.append((cur, "\n".join(buf)))
    return out


def clean_body(text: str) -> str:
    t = str(text or "").replace("\r\n", "\n")
    code_slots: list[str] = []

    def _hold_code(m: re.Match[str]) -> str:
        tok = f"\x00CODEBLOCK_{len(code_slots)}\x00"
        code_slots.append(m.group(0))
        return tok

    t = re.sub(r"```.*?```", _hold_code, t, flags=re.S)
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"(?m)^\s*[-*•]\s+", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    for idx, block in enumerate(code_slots):
        t = t.replace(f"\x00CODEBLOCK_{idx}\x00", block)
    return t.strip()


def match_section(heading: str, sections: list[dict[str, Any]]) -> dict[str, Any] | None:
    hit, _amb = match_section_ex(heading, sections)
    return hit


def match_section_ex(
    heading: str,
    sections: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Match heading strictly without silently picking the last duplicate sibling.

    Returns (matched_section_or_None, ambiguous_candidates).
    """
    key = norm_heading(heading)
    exact_hits = [s for s in sections if norm_heading(s["heading"]) == key]
    if len(exact_hits) == 1:
        return (exact_hits[0], [])
    if len(exact_hits) > 1:
        return (None, exact_hits)

    key2 = norm_heading(strip_numbering(heading))
    if not key2:
        return (None, [])
    stripped_hits = [s for s in sections if norm_heading(strip_numbering(s["heading"])) == key2]
    if len(stripped_hits) == 1:
        return (stripped_hits[0], [])
    if len(stripped_hits) > 1:
        return (None, stripped_hits)

    if len(key2) >= 4:
        cands = [
            s for s in sections
            if key2 in norm_heading(s["heading"])
            or norm_heading(strip_numbering(s["heading"])) in key2
        ]
        if len(cands) == 1:
            return (cands[0], [])
        if len(cands) > 1:
            return (None, cands)
    return (None, [])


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
            "level": max(1, min(4, level)),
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


_EXCLUSIVE_TERM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("登录", "注册", "注销", "登出"),
    ("前端", "后端"),
    ("客户端", "服务端"),
    ("导入", "导出"),
    ("上传", "下载"),
    ("加密", "解密"),
    ("国内", "国外"),
    ("优势", "局限", "不足"),
    ("训练", "推理"),
)
_GENERIC_HEADING_SUFFIX_RE = re.compile(
    r"(?:功能模块设计|模块设计与实现|模块设计|系统设计|功能设计|设计与实现|模块实现|系统实现|设计|实现|分析|研究|综述)$"
)


def _heading_similarity(a: str, b: str) -> float:
    na = norm_heading(strip_numbering(a))
    nb = norm_heading(strip_numbering(b))
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    # Reject pairings that differ on mutually exclusive domain concepts (e.g. 登录 vs 注册)
    for grp in _EXCLUSIVE_TERM_GROUPS:
        hits_a = {w for w in grp if w in na}
        hits_b = {w for w in grp if w in nb}
        if hits_a and hits_b and hits_a.isdisjoint(hits_b):
            return 0.0
    # Strip generic suffixes to compare core topic terms rather than shared "...模块设计"
    ca = _GENERIC_HEADING_SUFFIX_RE.sub("", na).strip() or na
    cb = _GENERIC_HEADING_SUFFIX_RE.sub("", nb).strip() or nb
    if ca != cb and na not in nb and nb not in na:
        common = set(ca) & set(cb)
        if len(ca) >= 2 and len(cb) >= 2 and len(common) < 2:
            return 0.0
    if len(na) >= 2 and len(nb) >= 2 and (na in nb or nb in na):
        return max(0.75, min(len(na), len(nb)) / max(len(na), len(nb)))
    bga = {ca[i : i + 2] for i in range(len(ca) - 1)} if len(ca) >= 2 else {ca}
    bgb = {cb[i : i + 2] for i in range(len(cb) - 1)} if len(cb) >= 2 else {cb}
    union = len(bga | bgb)
    jaccard = (len(bga & bgb) / union) if union else 0.0
    seq_ratio = difflib.SequenceMatcher(None, ca, cb).ratio()
    return max(jaccard, seq_ratio)


def normalize_truncated_drafts(raw: Any, sections: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Convert legacy dict-keyed truncated_drafts ({'T1': ...}) into normalized list entries."""
    out: list[dict[str, Any]] = []
    sec_by_heading = {norm_heading(s.get("heading") or ""): s["id"] for s in (sections or [])}
    if isinstance(raw, dict):
        items = [{"task_id": k, **(v if isinstance(v, dict) else {"content": str(v)})} for k, v in raw.items()]
    elif isinstance(raw, list):
        items = [x for x in raw if isinstance(x, dict)]
    else:
        return []
    for it in items:
        headings = list(it.get("headings") or it.get("sections") or [])
        if isinstance(headings, str):
            headings = [headings]
        headings = [str(h) for h in headings if str(h).strip()]
        sec_ids = [str(x) for x in (it.get("section_ids") or []) if str(x).strip()]
        sid = str(it.get("section_id") or "").strip()
        if not sid and sec_ids:
            sid = sec_ids[0]
        if not sid and headings and sec_by_heading:
            for h in headings:
                hit = sec_by_heading.get(norm_heading(h))
                if hit:
                    sid = hit
                    break
        if sid and sid not in sec_ids:
            sec_ids.insert(0, sid)
        out.append({
            "id": str(it.get("id") or storage.new_id()),
            "job_id": str(it.get("job_id") or ""),
            "task_id": str(it.get("task_id") or ""),
            "stage": str(it.get("stage") or "write"),
            "section_id": sid,
            "section_ids": sec_ids,
            "headings": headings,
            "heading": str(it.get("heading") or (headings[0] if headings else "")),
            "content": str(it.get("content") or ""),
            "finish_reason": str(it.get("finish_reason") or "length"),
            "ts": float(it.get("ts") or time.time()),
        })
    return out


def normalize_pending_drafts(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for it in raw:
        if not isinstance(it, dict):
            continue
        out.append({
            **it,
            "id": str(it.get("id") or storage.new_id()),
            "ts": float(it.get("ts") or time.time()),
        })
    return out


def append_truncated_draft(
    pid: str,
    *,
    job_id: str = "",
    task_id: str = "",
    sections: list[dict[str, Any]] | None = None,
    content: str = "",
    stage: str = "write",
    finish_reason: str = "length",
) -> dict[str, Any]:
    proj = _require_project(pid)
    all_secs = storage.list_sections(pid)
    meta = dict(proj.get("meta") or {})
    existing = normalize_truncated_drafts(meta.get("truncated_drafts"), all_secs)
    sec_list = list(sections or [])
    entry = {
        "id": storage.new_id(),
        "job_id": str(job_id or ""),
        "task_id": str(task_id or ""),
        "stage": str(stage or "write"),
        "section_id": str(sec_list[0]["id"]) if sec_list and sec_list[0].get("id") else "",
        "section_ids": [str(s["id"]) for s in sec_list if s.get("id")],
        "headings": [str(s.get("heading") or "") for s in sec_list if s.get("heading")],
        "heading": str(sec_list[0].get("heading") or "") if sec_list else "",
        "content": str(content or ""),
        "finish_reason": str(finish_reason or "length"),
        "ts": time.time(),
    }
    existing.append(entry)
    storage.update_project_meta(pid, {"truncated_drafts": existing[-20:]})
    return entry


def _snapshot_sections_payload(existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": s["id"],
            "level": s["level"],
            "heading": s["heading"],
            "target_words": s["target_words"],
            "intent": s.get("intent") or "",
            "content": s.get("content") or "",
            "status": s.get("status") or "pending",
        }
        for s in existing
    ]


def _backup_outline(pid: str, existing: list[dict[str, Any]], reason: str) -> None:
    if not existing:
        return
    proj = _require_project(pid)
    meta = dict(proj.get("meta") or {})
    snap = _snapshot_sections_payload(existing)
    ref_ids = [r["id"] for r in storage.list_references(pid, selected_only=True)]
    for s in existing:
        if (s.get("content") or "").strip():
            storage.add_section_revision(s["id"], reason=reason)
    stack = list(meta.get("outline_backups") or [])
    legacy = meta.get("outline_backup")
    if not stack and isinstance(legacy, dict) and legacy.get("sections"):
        stack.append(legacy)
    new_entry = {
        "id": storage.new_id(),
        "reason": reason,
        "saved_at": time.time(),
        "sections": snap,
        "ref_ids": ref_ids,
    }
    # Deduplicate consecutive identical snapshots (both sections and selected ref IDs)
    if not stack or stack[-1].get("sections") != snap or stack[-1].get("ref_ids") != ref_ids:
        stack.append(new_entry)
    stack = stack[-8:]
    storage.update_project_meta(pid, {
        "outline_backups": stack,
        "outline_backup": stack[-1],
    })


def restore_outline_backup(pid: str) -> list[dict[str, Any]]:
    proj = _require_project(pid)
    meta = dict(proj.get("meta") or {})
    stack = list(meta.get("outline_backups") or [])
    if not stack:
        legacy = meta.get("outline_backup")
        if isinstance(legacy, dict) and legacy.get("sections"):
            stack = [legacy]
    if not stack:
        raise ValueError("没有可恢复的大纲备份")
    target_backup = stack.pop()
    current = storage.list_sections(pid)
    cur_ref_ids = [r["id"] for r in storage.list_references(pid, selected_only=True)]
    # Protect any prose written after the backup before replacing sections
    target_ids = {str(s.get("id") or "") for s in target_backup["sections"]}
    orphans = list(meta.get("orphaned_sections") or [])
    orphan_ids = {str(o.get("id") or "") for o in orphans}
    for s in current:
        if (s.get("content") or "").strip():
            storage.add_section_revision(s["id"], reason="before_outline_undo")
            if s["id"] not in target_ids and s["id"] not in orphan_ids:
                item = _snapshot_sections_payload([s])[0]
                item["ref_ids"] = cur_ref_ids
                orphans.append(item)
                orphan_ids.add(s["id"])

    # Remap citations against current selected reference IDs
    snap_ref_ids = target_backup.get("ref_ids")
    sections_to_restore = [dict(s) for s in target_backup["sections"]]
    unverified_refs = False
    if isinstance(snap_ref_ids, list):
        if snap_ref_ids != cur_ref_ids:
            for s in sections_to_restore:
                c0 = str(s.get("content") or "")
                if c0:
                    s["content"] = remap_text_between_ref_lists(c0, snap_ref_ids, cur_ref_ids)
    else:
        # Legacy snapshot without ref_ids: flag for manual verification if citations are present
        if any(consistency.extract_citations(str(s.get("content") or "")) for s in sections_to_restore):
            unverified_refs = True

    restored = storage.replace_sections(pid, sections_to_restore)
    updates: dict[str, Any] = {
        "outline_backups": stack,
        "outline_backup": stack[-1] if stack else None,
        "orphaned_sections": orphans[-30:],
        "review_stale": True,
        "outline_restore_ref_unverified": unverified_refs,
    }
    storage.update_project_meta(pid, updates)
    if proj.get("status") == "ready":
        has_empty = any(consistency.count_chars(s.get("content") or "") < MIN_SECTION_CHARS for s in restored)
        if has_empty:
            storage.update_project(pid, {"status": "draft"})
    return restored


def restore_orphaned_sections(pid: str) -> list[dict[str, Any]]:
    proj = _require_project(pid)
    meta = proj.get("meta") or {}
    orphans = list(meta.get("orphaned_sections") or [])
    if not orphans:
        return storage.list_sections(pid)
    current = storage.list_sections(pid)
    cur_ref_ids = [r["id"] for r in storage.list_references(pid, selected_only=True)]
    merged = [
        {
            "id": s["id"], "level": s["level"], "heading": s["heading"],
            "target_words": s["target_words"], "intent": s.get("intent") or "",
            "content": s.get("content") or "", "status": s.get("status") or "pending",
        }
        for s in current
    ]
    seen_ids = {s["id"] for s in merged}
    unverified_refs = bool(meta.get("outline_restore_ref_unverified"))
    for o in orphans:
        if o.get("id") not in seen_ids:
            c0 = str(o.get("content") or "")
            o_ref_ids = o.get("ref_ids")
            if isinstance(o_ref_ids, list):
                if o_ref_ids != cur_ref_ids and c0:
                    c0 = remap_text_between_ref_lists(c0, o_ref_ids, cur_ref_ids)
            elif c0 and consistency.extract_citations(c0):
                unverified_refs = True
            merged.append({
                "id": o.get("id"),
                "level": int(o.get("level") or 1),
                "heading": str(o.get("heading") or "恢复章节"),
                "target_words": int(o.get("target_words") or 600),
                "intent": str(o.get("intent") or ""),
                "content": c0,
                "status": "done" if c0.strip() else "pending",
            })
    res = storage.replace_sections(pid, merged)
    storage.update_project_meta(pid, {
        "orphaned_sections": [],
        "review_stale": True,
        "outline_restore_ref_unverified": unverified_refs,
    })
    return res


def apply_plan(pid: str, data: dict[str, Any]) -> dict[str, Any]:
    proj = _require_project(pid)
    plan = ResearchPlan.model_validate(_sanitize_plan_dict(data))
    target = int(proj.get("words") or 10000)

    nodes = [c.model_dump() for c in plan.chapters]
    existing = storage.list_sections(pid)
    replaced = False
    preserved_written = 0
    orphaned_sections: list[dict[str, Any]] = []

    if nodes:
        _rebalance_words(nodes, target)
        _backup_outline(pid, existing, reason="before_replan")
        used_old_ids: set[str] = set()
        matched_old: list[dict[str, Any] | None] = [None] * len(nodes)

        # Pass 1: exact normalized heading
        for i, n in enumerate(nodes):
            key = norm_heading(n["heading"])
            hit = next((s for s in existing if s["id"] not in used_old_ids and norm_heading(s["heading"]) == key), None)
            if hit:
                matched_old[i] = hit
                used_old_ids.add(hit["id"])

        # Pass 2: stripped numbering exact match
        for i, n in enumerate(nodes):
            if matched_old[i] is not None:
                continue
            key2 = norm_heading(strip_numbering(n["heading"]))
            if not key2:
                continue
            hit = next(
                (s for s in existing if s["id"] not in used_old_ids and norm_heading(strip_numbering(s["heading"])) == key2),
                None,
            )
            if hit:
                matched_old[i] = hit
                used_old_ids.add(hit["id"])

        # Pass 3: fuzzy heading match (preserves content when title is renamed e.g. "系统设计" -> "系统架构设计")
        for i, n in enumerate(nodes):
            if matched_old[i] is not None:
                continue
            best_s = None
            best_score = 0.0
            for s in existing:
                if s["id"] in used_old_ids or not (s.get("content") or "").strip():
                    continue
                sc = _heading_similarity(n["heading"], s["heading"])
                if sc > best_score:
                    best_score = sc
                    best_s = s
            if best_s is not None and best_score >= 0.50:
                matched_old[i] = best_s
                used_old_ids.add(best_s["id"])

        merged = []
        for i, n in enumerate(nodes):
            prev = matched_old[i]
            prev_content = (prev or {}).get("content", "")
            if prev_content.strip():
                preserved_written += 1
            merged.append({
                "id": prev["id"] if prev else None,
                "level": n["level"],
                "heading": n["heading"],
                "target_words": n["words"],
                "intent": n["intent"],
                "content": prev_content,
            })

        # Keep unmatched sections that already contain prose in meta.orphaned_sections (never silently drop!)
        for s in existing:
            if s["id"] not in used_old_ids and (s.get("content") or "").strip():
                orphaned_sections.append({
                    "id": s["id"],
                    "level": s["level"],
                    "heading": s["heading"],
                    "target_words": s["target_words"],
                    "intent": s.get("intent") or "",
                    "content": s.get("content") or "",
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
    meta_updates: dict[str, Any] = {"plan": plan_dict, "plan_at": time.time(), "review_stale": True}
    if orphaned_sections:
        meta_updates["orphaned_sections"] = orphaned_sections
    storage.update_project_meta(pid, meta_updates)
    storage.update_project(pid, {"status": "planned"})
    secs = storage.list_sections(pid)
    return {
        "outline_replaced": replaced,
        "sections": len(secs),
        "total_target_words": sum(int(s["target_words"]) for s in secs),
        "glossary": len(plan.glossary),
        "invariants": len(plan.invariants),
        "preserved_written": preserved_written,
        "orphaned_count": len(orphaned_sections),
        "orphaned_headings": [o["heading"] for o in orphaned_sections],
    }


def apply_default_outline(pid: str, *, confirm: bool = False) -> list[dict[str, Any]]:
    proj = _require_project(pid)
    existing = storage.list_sections(pid)
    written_cnt = sum(1 for s in existing if (s.get("content") or "").strip())
    if written_cnt > 0 and not confirm:
        raise ValueError(f"当前已有 {written_cnt} 个章节包含正文，直接生成默认大纲会覆盖现有结构。请确认后再执行（系统会自动备份以支持撤销）。")
    if existing:
        _backup_outline(pid, existing, reason="before_default_outline")
    skeleton = docprofiles.default_outline(proj.get("doc_type"), int(proj.get("words") or 10000))
    res = storage.replace_sections(pid, [
        {"level": n["level"], "heading": n["heading"], "target_words": n["words"], "intent": n["intent"]}
        for n in skeleton
    ])
    storage.update_project_meta(pid, {"review_stale": True})
    return res


def remap_text_between_ref_lists(
    text: str,
    old_selected_ids: list[str],
    new_selected_ids: list[str],
) -> str:
    """Remap numeric citations in text when moving between two ordered selected-reference ID lists."""
    if not text or old_selected_ids == new_selected_ids:
        return text
    new_pos = {rid: idx for idx, rid in enumerate(new_selected_ids, 1)}
    mapping: dict[int, int] = {}
    removed_markers: dict[int, str] = {}
    for old_idx, rid in enumerate(old_selected_ids, 1):
        if rid in new_pos:
            mapping[old_idx] = new_pos[rid]
        else:
            removed_markers[old_idx] = f"[失效引用#{rid[:8]}]"
    restore_tag_map = {rid[:8]: idx for idx, rid in enumerate(new_selected_ids, 1)}
    return consistency.remap_citations(
        text,
        mapping,
        removed_marker="[失效引用]",
        removed_markers=removed_markers,
        restore_tag_map=restore_tag_map,
    )


def sync_citations_after_ref_change(
    pid: str,
    old_selected_ids: list[str],
    new_selected_ids: list[str],
) -> dict[str, Any]:
    """Keep prose citations pinned to the same reference object when refs are toggled/deleted/reordered.

    Unchecked references leave a recoverable marker [失效引用#<id8>] so re-checking restores the
    exact citation index instead of losing the link.
    """
    if old_selected_ids == new_selected_ids:
        return {"modified_sections": 0, "changed": False}
    new_pos = {rid: idx for idx, rid in enumerate(new_selected_ids, 1)}
    mapping: dict[int, int] = {}
    removed_markers: dict[int, str] = {}
    for old_idx, rid in enumerate(old_selected_ids, 1):
        if rid in new_pos:
            mapping[old_idx] = new_pos[rid]
        else:
            removed_markers[old_idx] = f"[失效引用#{rid[:8]}]"
    restore_tag_map = {rid[:8]: idx for idx, rid in enumerate(new_selected_ids, 1)}

    modified = 0
    for s in storage.list_sections(pid):
        c0 = s.get("content") or ""
        if not c0:
            continue
        c1 = consistency.remap_citations(
            c0,
            mapping,
            removed_marker="[失效引用]",
            removed_markers=removed_markers,
            restore_tag_map=restore_tag_map,
        )
        if c1 != c0:
            storage.update_section(
                s["id"],
                {"content": c1},
                snapshot_reason="ref_sync",
                snapshot_ref_ids=old_selected_ids,
            )
            modified += 1
    meta_upd: dict[str, Any] = {"review_stale": True, "edit_stale": True}
    storage.update_project_meta(pid, meta_upd)
    proj_now = storage.get_project(pid)
    if proj_now and proj_now.get("status") == "ready":
        storage.update_project(pid, {"status": "written"})
    return {"modified_sections": modified, "changed": modified > 0}


# ------------------------------------------------------------------ Stage 2: Literature
def _parse_criteria_filters(keep_criteria: str, drop_criteria: str) -> dict[str, Any]:
    """Extract executable filters (year/lang/include & exclude kinds) from free-text criteria."""
    import datetime as _dt

    keep = (keep_criteria or "").strip()
    drop = (drop_criteria or "").strip()
    flt: dict[str, Any] = {
        "year_from": None,
        "lang": None,
        "include_kinds": [],
        "exclude_kinds": [],
    }
    now_year = _dt.date.today().year
    ym = re.search(r"((?:19|20)\d{2})\s*年?(?:以后|以来|之后|及以后|\+)", keep)
    if ym:
        flt["year_from"] = int(ym.group(1))
    else:
        rm = re.search(r"近\s*(\d{1,2})\s*年", keep)
        if rm:
            flt["year_from"] = now_year - int(rm.group(1))

    if re.search(r"(仅|只|限定).{0,4}中文|中文期刊", keep) and "英文" not in keep:
        flt["lang"] = "zh"
    elif re.search(r"(仅|只|限定).{0,4}(英文|外文)", keep) and "中文" not in keep:
        flt["lang"] = "en"

    if re.search(r"(仅|只|限定).{0,4}期刊|中文期刊|英文期刊", keep):
        flt["include_kinds"].append("学术期刊")

    for kw, kind_lbl in [
        ("会议", "会议论文"),
        ("预印本", "预印本"),
        ("学位论文", "学位论文"),
        ("硕士论文", "学位论文"),
        ("数据集", "数据集"),
        ("报纸", "报纸"),
        ("专利", "专利"),
        ("报告", "报告"),
    ]:
        if re.search(rf"(排除|剔除|不要|不含|拒绝).{{0,6}}{kw}", drop) or re.search(rf"(排除|剔除|不要|不含).{{0,6}}{kw}", keep):
            flt["exclude_kinds"].append(kind_lbl)
    flt["exclude_kinds"] = list(dict.fromkeys(flt["exclude_kinds"]))
    return flt


def _matches_criteria(ref: dict[str, Any], flt: dict[str, Any]) -> bool:
    if flt.get("year_from"):
        y_str = str(ref.get("year") or "")[:4]
        if not y_str.isdigit() or int(y_str) < int(flt["year_from"]):
            return False
    if flt.get("lang") and str(ref.get("lang") or "") != flt["lang"]:
        return False
    if flt.get("include_kinds") and str(ref.get("kind") or "") not in flt["include_kinds"]:
        return False
    if flt.get("exclude_kinds") and str(ref.get("kind") or "") in flt["exclude_kinds"]:
        return False
    return True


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
    # Match planning prompt capacity (8 zh + 5 en = 13 queries)
    queries = list(dict.fromkeys(str(q).strip() for q in queries if str(q).strip()))[:13]
    selected = storage.list_references(pid, selected_only=True)
    applied_filters = _parse_criteria_filters(keep_criteria, drop_criteria)
    storage.update_project_meta(pid, {"literature": {
        "queries": queries, "keep_criteria": keep_criteria, "drop_criteria": drop_criteria,
        "applied_filters": applied_filters,
        "searched_at": time.time(),
    }})

    min_refs = min_refs_for_project(proj)
    if respect_user_selection and len(selected) >= min_refs:
        return {
            "added": 0,
            "selected_added": 0,
            "skipped": True,
            "reason": f"已有 {len(selected)} 篇用户选定文献（达到当前模板建议数 {min_refs} 篇），未自动补充（如需扩充请设置 respect_user_selection=false）。",
            "total": len(storage.list_references(pid)),
            "applied_filters": applied_filters,
        }
    if not queries:
        raise ValueError("请提供至少一条检索式")

    sem = asyncio.Semaphore(3)
    custom_search_patched = scholar.search_all is not getattr(scholar, "_ORIG_SEARCH_ALL", None)
    failed_queries = 0
    source_errors: dict[str, str] = {}

    async def _one(q: str) -> list[dict[str, Any]]:
        nonlocal failed_queries
        async with sem:
            try:
                if custom_search_patched:
                    return await scholar.search_all(q, limit=max(10, limit))
                sres = await scholar.search_all_with_meta(q, limit=max(10, limit))
                srcs = sres.get("sources") or {}
                if srcs and all(v.get("status") not in ("ok", "empty") for v in srcs.values()):
                    failed_queries += 1
                    for sn, sv in srcs.items():
                        source_errors[sn] = str(sv.get("error") or sv.get("status") or "error")[:120]
                else:
                    for sn, sv in srcs.items():
                        if sv.get("status") not in ("ok", "empty") and sn not in source_errors:
                            source_errors[sn] = str(sv.get("error") or sv.get("status") or "error")[:120]
                return list(sres.get("items") or [])
            except Exception as exc:
                failed_queries += 1
                source_errors["search"] = str(exc)[:120] or exc.__class__.__name__
                return []

    batches = await asyncio.gather(*(_one(q) for q in queries))
    all_sources_failed = bool(queries) and (failed_queries == len(queries))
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
    added = selected_added = filtered_out = 0
    for r in ranked[: max(limit * 2, 40)]:
        eligible = _matches_criteria(r, applied_filters) and not scholar.is_ref_unverified(r)
        if not eligible:
            filtered_out += 1
        pick = eligible and (selected_added < quota)
        storage.add_reference(pid, {**r, "selected": pick, "origin": r.get("origin") or "agent"})
        added += 1
        selected_added += int(pick)

    storage.update_project_meta(pid, {"literature": {
        "queries": queries, "keep_criteria": keep_criteria, "drop_criteria": drop_criteria,
        "applied_filters": applied_filters,
        "searched_at": time.time(),
        "source_errors": source_errors,
        "all_sources_failed": all_sources_failed,
    }})

    return {
        "added": added,
        "selected_added": selected_added,
        "filtered_out": filtered_out,
        "applied_filters": applied_filters,
        "skipped": False,
        "all_sources_failed": all_sources_failed,
        "source_errors": source_errors,
        "queries": queries,
        "total": len(storage.list_references(pid)),
        "note": (
            "所有文献数据源均连接失败或受限，请稍后重试或手动导入题录。"
            if all_sources_failed
            else "已按相关性及可执行筛选条件自动勾选前若干篇，其余已入库未勾选，可在文献库中调整。"
        ),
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
        targets = [s for s in targets if s["id"] in wanted]
    if only_empty:
        # Intersect with section_ids; never overwrite non-empty short drafts (1, 79, or 80 chars preserved!)
        targets = [s for s in targets if consistency.count_chars(s.get("content") or "") == 0]
    if not targets:
        return []

    ref_snapshot_ids = [r["id"] for r in refs]
    tasks = []
    for gi, group in enumerate(_group_sections(targets, max(1, min(group_size, 6))), 1):
        query = " ".join(f"{s['heading']} {s.get('intent', '')}" for s in group)
        # Rank across ALL selected refs (including #41+), preserving real 1-based reference indices
        recommended = _recommend_refs(refs, f"{proj.get('title', '')} {query}", k=8)
        baselines = {s["id"]: crypto.sha256_hex(s.get("content") or "")[:16] for s in group}
        tasks.append({
            "task_id": f"T{gi}",
            "stage": "write",
            "role": prompts.role_info("write")["role"],
            "sections": [
                {"id": s["id"], "heading": s["heading"], "level": s["level"], "words": s["target_words"]}
                for s in group
            ],
            "ref_snapshot_ids": ref_snapshot_ids,
            "section_baselines": baselines,
            "word_budget": sum(int(s["target_words"]) for s in group),
            "recommended_refs": recommended,
            "system": prompts.system_prompt("write"),
            "prompt": prompts.build_write_task_prompt(proj, sections, group, refs, recommended),
            "output_format": "逐节以「### 标题」开头，标题与任务中的 heading 一字不差",
        })
    return tasks


def merge_results(
    pid: str,
    results: list[str],
    auto_fix_terms: bool = False,
    *,
    allowed_section_ids: set[str] | list[str] | None = None,
    baseline_hashes: dict[str, str] | None = None,
    only_empty: bool = False,
    source_ref_ids: list[str] | None = None,
    check_replay: bool = False,
) -> dict[str, Any]:
    proj = _require_project(pid)
    sections = storage.list_sections(pid)
    cur_ref_ids = [r["id"] for r in storage.list_references(pid, selected_only=True)]
    allowed_set = set(allowed_section_ids) if allowed_section_ids is not None else None
    filled_by_id: dict[str, dict[str, Any]] = {}
    unknown: list[str] = []
    rejected: list[str] = []
    ambiguous: list[str] = []
    conflicts: list[str] = []
    pending_drafts: list[dict[str, Any]] = []
    meta_now = dict(proj.get("meta") or {})
    merge_receipts: dict[str, str] = dict(meta_now.get("merge_receipts") or {})
    receipts_dirty = False
    actually_wrote = False

    for md in results:
        parts = split_markdown_sections(md)
        if not parts and allowed_set and len(allowed_set) == 1 and str(md).strip():
            only_sec = next((s for s in sections if s["id"] in allowed_set), None)
            if only_sec:
                parts = [(only_sec["heading"], str(md))]
        elif not parts and len(sections) == 1 and str(md).strip():
            parts = [(sections[0]["heading"], str(md))]
        for heading, body in parts:
            target, amb_cands = match_section_ex(heading, sections)
            body = clean_body(body)
            if amb_cands:
                # If allowed_set uniquely resolves duplicate headings (e.g. two "本章小结"), use it
                if allowed_set is not None:
                    scoped = [c for c in amb_cands if c["id"] in allowed_set]
                    if len(scoped) == 1:
                        target = scoped[0]
                if not target:
                    ambiguous.append(heading)
                    pending_drafts.append({"id": storage.new_id(), "heading": heading, "reason": "ambiguous", "content": body, "ts": time.time()})
                    continue
            if not target:
                unknown.append(heading)
                pending_drafts.append({"id": storage.new_id(), "heading": heading, "reason": "unknown", "content": body, "ts": time.time()})
                continue
            if allowed_set is not None and target["id"] not in allowed_set:
                # Never overwrite a section outside the requested write scope!
                rejected.append(heading)
                pending_drafts.append({"id": storage.new_id(), "heading": heading, "target_id": target["id"], "reason": "out_of_scope", "content": body, "ts": time.time()})
                continue
            if consistency.count_chars(body) < 30:
                continue

            # Remap citations if reference order changed while the task was in flight (PF-02)
            if source_ref_ids is not None and source_ref_ids != cur_ref_ids:
                body = remap_text_between_ref_lists(body, source_ref_ids, cur_ref_ids)

            fresh = storage.get_section(target["id"]) or target
            cur_content = str(fresh.get("content") or "")
            cur_hash = crypto.sha256_hex(cur_content)[:16]
            body_hash = crypto.sha256_hex(body)[:16]

            # Protect concurrent human edits or short drafts written while only_empty task was in flight (PF-01)
            if (only_empty and cur_content.strip()) or (
                baseline_hashes and target["id"] in baseline_hashes and cur_hash != baseline_hashes[target["id"]]
            ):
                conflicts.append(target["heading"])
                pending_drafts.append({
                    "id": storage.new_id(),
                    "heading": target["heading"],
                    "target_id": target["id"],
                    "reason": "conflict",
                    "content": body,
                    "ts": time.time(),
                })
                continue

            # Protect against replayed external Mode B payloads overwriting newer manual edits (PF-01)
            fp = crypto.sha256_hex(f"{target['id']}::{body}")[:16]
            if check_replay and fp in merge_receipts:
                if cur_hash == merge_receipts[fp]:
                    filled_by_id[target["id"]] = {
                        "id": target["id"],
                        "heading": target["heading"],
                        "words": consistency.count_chars(cur_content),
                        "replayed": True,
                    }
                    continue
                conflicts.append(target["heading"])
                pending_drafts.append({
                    "id": storage.new_id(),
                    "heading": target["heading"],
                    "target_id": target["id"],
                    "reason": "replayed_conflict",
                    "content": body,
                    "ts": time.time(),
                })
                continue

            storage.update_section(
                target["id"],
                {"content": body, "status": "done"},
                snapshot_reason="ai_write",
            )
            actually_wrote = True
            merge_receipts[fp] = body_hash
            receipts_dirty = True
            filled_by_id[target["id"]] = {
                "id": target["id"],
                "heading": target["heading"],
                "words": consistency.count_chars(body),
            }

    meta_updates: dict[str, Any] = {}
    if pending_drafts:
        existing_pending = normalize_pending_drafts(meta_now.get("pending_drafts"))
        existing_pending.extend(pending_drafts)
        meta_updates["pending_drafts"] = existing_pending[-20:]
    if receipts_dirty:
        if len(merge_receipts) > 120:
            keep = list(merge_receipts.keys())[-120:]
            merge_receipts = {k: merge_receipts[k] for k in keep}
        meta_updates["merge_receipts"] = merge_receipts
    if actually_wrote:
        meta_updates["written_at"] = time.time()
        meta_updates["review_stale"] = True
        meta_updates["edit_stale"] = True
    if meta_updates:
        storage.update_project_meta(pid, meta_updates)

    fixed = consistency.fix_terms(pid) if auto_fix_terms else None
    latest = storage.list_sections(pid)
    missing = [s["heading"] for s in latest
               if consistency.count_chars(s.get("content") or "") < MIN_SECTION_CHARS]
    if actually_wrote:
        if not missing:
            storage.update_project(pid, {"status": "written"})
        elif proj.get("status") == "ready":
            storage.update_project(pid, {"status": "written"})
    filled_list = list(filled_by_id.values())
    return {
        "filled": len(filled_list),
        "filled_ids": list(filled_by_id.keys()),
        "detail": filled_list,
        "unknown_headings": unknown,
        "rejected_headings": rejected,
        "ambiguous_headings": ambiguous,
        "conflict_headings": conflicts,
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
    sections = storage.list_sections(pid)
    if not any((s.get("content") or "").strip() for s in sections):
        raise ValueError("正文尚未写作，无法提交审稿结论")
    if not isinstance(data, dict):
        raise ValueError("审稿报告格式无效：必须为 JSON 对象")
    raw_verdict = str(data.get("verdict") or "").strip().lower()
    if raw_verdict not in ("pass", "revise"):
        raise ValueError("审稿报告无效：必须明确给出 verdict（pass 或 revise）")
    issues = []
    for it in data.get("issues") or []:
        if isinstance(it, dict):
            sev = str(it.get("severity") or "warning").lower()
            it = {**it, "severity": sev if sev in ("error", "warning", "info") else "warning"}
            issues.append(it)
    summary = str(data.get("summary") or "").strip()
    if not summary and not issues:
        raise ValueError("审稿报告无效：必须包含审稿总评（summary）或具体问题列表（issues）")
    report = ReviewReport.model_validate({
        "verdict": raw_verdict,
        "summary": summary,
        "issues": issues,
    })
    machine = machine if machine is not None else quality_check(pid)
    payload = {**report.model_dump(), "machine_check": {
        k: machine.get(k) for k in ("total_chars", "completion", "cited_count", "reference_count",
                                     "bad_citations", "issues")
    }, "reviewed_at": time.time()}
    storage.update_project_meta(pid, {"review": payload, "review_stale": False, "edit_stale": True})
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
                storage.update_section(s["id"], {"content": c1}, snapshot_reason="auto_clean")
    ordered_ids = [selected[old - 1]["id"] for old in new_seq]
    ordered_ids += [r["id"] for r in all_refs if not r["selected"]]
    storage.reorder_references(pid, ordered_ids)
    storage.update_project_meta(pid, {"outline_restore_ref_unverified": False})
    return {"changed": changed, "cited": len(order), "uncited": len(rest)}


def finalize_text(
    pid: str,
    auto_fix_terms: bool = True,
    *,
    exclude_section_ids: set[str] | None = None,
) -> dict[str, Any]:
    term = consistency.fix_terms(pid, exclude_section_ids=exclude_section_ids) if auto_fix_terms else None
    ref_count = len(storage.list_references(pid, selected_only=True))
    stripped = 0
    for s in storage.list_sections(pid):
        if exclude_section_ids and s["id"] in exclude_section_ids:
            continue
        c0 = s.get("content") or ""
        c1 = consistency.strip_bad_citations(c0, ref_count)
        if c1 != c0:
            storage.update_section(s["id"], {"content": c1}, snapshot_reason="auto_clean")
            stripped += 1
    renum = renumber_citations(pid)
    return {"term_fix": term, "bad_citation_sections": stripped, "renumber": renum}


def apply_edit(pid: str, sections_map: dict[str, str], abstract: dict[str, Any] | None,
               auto_fix_terms: bool = True) -> dict[str, Any]:
    proj = _require_project(pid)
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
    storage.update_project_meta(pid, {"edited_at": time.time(), "edit_stale": False})
    latest_proj = _require_project(pid)
    latest_meta = latest_proj.get("meta") or {}
    latest_secs = storage.list_sections(pid)
    all_secs_done = bool(latest_secs) and all(
        consistency.count_chars(s.get("content") or "") >= MIN_SECTION_CHARS for s in latest_secs
    )
    has_pending_revs = bool(latest_meta.get("pending_revisions"))
    has_abs = bool(str((latest_meta.get("abstract") or {}).get("abstract_zh") or "").strip())
    need_abs = str(proj.get("doc_type") or "") == "毕业初稿"
    if all_secs_done and not has_pending_revs and (has_abs or not need_abs):
        storage.update_project(pid, {"status": "ready"})
    return {"updated": updated, "unknown": unknown, **fin}


# ------------------------------------------------------------------ Prompts for external agents
def stage_prompt(
    pid: str,
    stage: str,
    group_size: int = 2,
    only_empty: bool = False,
    mode: str = "agent",
) -> dict[str, Any]:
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
        out = prompts.build_review_prompt(proj, sections, quality_check(pid), refs=refs)
    elif stage == "edit":
        review = (proj.get("meta") or {}).get("review") or {}
        out = prompts.build_edit_stage_prompt(proj, sections, review, quality_check(pid), len(refs), mode=mode)
    else:
        raise ValueError(f"未知阶段：{stage}")
    out["submit_endpoint"] = base
    return out


# ------------------------------------------------------------------ Manifest
def pipeline_manifest(pid: str, *, is_admin: bool = True) -> dict[str, Any]:
    proj = _require_project(pid)
    meta = proj.get("meta") or {}
    sections = storage.list_sections(pid)
    refs = storage.list_references(pid, selected_only=True)
    written = sum(1 for s in sections if consistency.count_chars(s.get("content") or "") >= MIN_SECTION_CHARS)
    min_refs = min_refs_for_project(proj)
    review_stale = bool(meta.get("review_stale"))
    edit_stale = bool(meta.get("edit_stale") or review_stale)

    status = {
        "plan": "done" if meta.get("plan") and sections else "ready",
        "literature": "done" if len(refs) >= min_refs else ("partial" if refs else "ready"),
        "write": ("done" if sections and written == len(sections)
                  else (f"{written}/{len(sections)}" if written else ("ready" if sections else "blocked"))),
        "review": ("stale" if (meta.get("review") and review_stale)
                   else ("done" if meta.get("review") else ("ready" if written else "blocked"))),
        "edit": ("stale" if (meta.get("edited_at") and edit_stale)
                 else ("done" if meta.get("edited_at") else ("ready" if written else "blocked"))),
    }
    stages = [{"key": k, **prompts.role_info(k), "status": status[k]} for k in prompts.ROLES]
    return {
        "project_id": pid,
        "title": proj.get("title"),
        "status": proj.get("status"),
        "min_refs": min_refs,
        "review_stale": review_stale,
        "edit_stale": edit_stale,
        "has_outline_backup": bool(meta.get("outline_backups") or (meta.get("outline_backup") or {}).get("sections")),
        "outline_backup_count": len(meta.get("outline_backups") or ([meta["outline_backup"]] if (meta.get("outline_backup") or {}).get("sections") else [])),
        "orphaned_count": len(meta.get("orphaned_sections") or []),
        "stages": stages,
        "stats": {
            "sections": len(sections),
            "written": written,
            "refs": len(refs),
            "chars": sum(consistency.count_chars(s.get("content") or "") for s in sections),
            "target": int(proj.get("words") or 0),
        },
        "usage": storage.summarize_usage(
            pid,
            mask_platform_alias=(
                __import__("paperforge.billing", fromlist=["effective_platform_model_alias"]).effective_platform_model_alias()
                if (is_web_mode() and not is_admin)
                else None
            ),
        ),
    }
