"""Dual-engine persistence layer (SQLite WAL for local mode, PostgreSQL for web mode).

Powered by SQLAlchemy 2.0 Core. All existing PaperForge v2 helper signatures stay
backwards compatible while adding multi-tenant user isolation, encrypted BYOK config,
atomic credit ledger updates, and persistent job/event storage.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any

from sqlalchemy import (
    and_,
    create_engine,
    delete,
    event,
    func,
    insert,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from .config import get_database_url
from .db_schema import (
    activities,
    job_events,
    jobs,
    metadata,
    projects,
    references_,
    section_revisions,
    sections,
    token_usage,
    uploads,
)

_PROJECT_MUTABLE = {
    "doc_type", "title", "material", "language", "degree",
    "words", "school_template", "status", "meta",
}
_SECTION_MUTABLE = {
    "heading", "level", "target_words", "intent", "content", "status", "idx",
}
_JOB_MUTABLE = {
    "status", "error", "cancel_requested", "finished_at", "billing_mode", "worker_id", "heartbeat_at", "options",
}
_JOB_EVENT_LOCK = threading.Lock()

_ENGINE_LOCK = threading.Lock()
_ENGINES: dict[str, Engine] = {}


def new_id() -> str:
    return uuid.uuid4().hex[:16]


def now() -> float:
    return time.time()


def get_engine() -> Engine:
    url = get_database_url()
    with _ENGINE_LOCK:
        eng = _ENGINES.get(url)
        if eng is not None:
            return eng
        if url.startswith("sqlite"):
            eng = create_engine(
                url,
                future=True,
                connect_args={"check_same_thread": False, "timeout": 30},
            )

            @event.listens_for(eng, "connect")
            def _set_sqlite_pragmas(dbapi_conn, _conn_record):
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()
        else:
            eng = create_engine(
                url,
                future=True,
                pool_pre_ping=True,
                pool_size=10,
                max_overflow=20,
            )
        _ENGINES[url] = eng
        return eng


def reset_engine() -> None:
    """Dispose cached engines (primarily for pytest isolation when data dir changes)."""
    with _ENGINE_LOCK:
        for eng in _ENGINES.values():
            try:
                eng.dispose()
            except Exception:
                pass
        _ENGINES.clear()


def _auto_upgrade_legacy_sqlite(eng: Engine) -> None:
    """Safely backfill newly added columns on pre-existing local SQLite databases."""
    if eng.dialect.name != "sqlite":
        return
    insp = inspect(eng)
    existing_tables = set(insp.get_table_names())
    alter_stmts: list[str] = []
    if "projects" in existing_tables:
        cols = {c["name"] for c in insp.get_columns("projects")}
        if "user_id" not in cols:
            alter_stmts.append("ALTER TABLE projects ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local'")
    if "token_usage" in existing_tables:
        cols = {c["name"] for c in insp.get_columns("token_usage")}
        if "user_id" not in cols:
            alter_stmts.append("ALTER TABLE token_usage ADD COLUMN user_id TEXT NOT NULL DEFAULT 'local'")
        if "job_id" not in cols:
            alter_stmts.append("ALTER TABLE token_usage ADD COLUMN job_id TEXT NOT NULL DEFAULT ''")
        if "billing_mode" not in cols:
            alter_stmts.append("ALTER TABLE token_usage ADD COLUMN billing_mode TEXT NOT NULL DEFAULT 'local'")
    if "users" in existing_tables:
        cols = {c["name"] for c in insp.get_columns("users")}
        if "token_version" not in cols:
            alter_stmts.append("ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 1")
    if "jobs" in existing_tables:
        cols = {c["name"] for c in insp.get_columns("jobs")}
        if "worker_id" not in cols:
            alter_stmts.append("ALTER TABLE jobs ADD COLUMN worker_id TEXT NOT NULL DEFAULT ''")
        if "heartbeat_at" not in cols:
            alter_stmts.append("ALTER TABLE jobs ADD COLUMN heartbeat_at REAL")
    if "user_llm_configs" in existing_tables:
        cols = {c["name"] for c in insp.get_columns("user_llm_configs")}
        if "api_format" not in cols:
            alter_stmts.append("ALTER TABLE user_llm_configs ADD COLUMN api_format TEXT NOT NULL DEFAULT 'auto'")
        if "stage_configs" not in cols:
            alter_stmts.append("ALTER TABLE user_llm_configs ADD COLUMN stage_configs TEXT NOT NULL DEFAULT '{}'")
    if alter_stmts:
        with eng.begin() as conn:
            for stmt in alter_stmts:
                conn.execute(text(stmt))


def init_db() -> None:
    eng = get_engine()
    metadata.create_all(eng)
    _auto_upgrade_legacy_sqlite(eng)


def _loads(raw: Any, fallback: Any) -> Any:
    if raw is None:
        return fallback
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return fallback


def _decode_project(row: Any | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row._mapping if hasattr(row, "_mapping") else row)
    d["meta"] = _loads(d.get("meta"), {})
    return d


def _decode_job(row: Any | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row._mapping if hasattr(row, "_mapping") else row)
    d["stages"] = _loads(d.get("stages"), [])
    opts = _loads(d.get("options"), {})
    if not isinstance(opts, dict):
        opts = {}
    s = opts.get("_result_summary") if isinstance(opts.get("_result_summary"), dict) else {}
    d.update({
        "options": opts, "partial": bool(s.get("partial")),
        "summary_message": str(s.get("message") or ""), "credits_used": int(s.get("credits_used") or 0),
        "balance_after": s.get("balance_after"), "cancel_requested": bool(d.get("cancel_requested")), "job_id": d["id"],
    })
    return d


# ------------------------------------------------------------------ Projects
def create_project(data: dict[str, Any], user_id: str | None = None) -> dict[str, Any]:
    pid = new_id()
    ts = now()
    owner = str(user_id or data.get("user_id") or "local")
    meta = dict(data.get("meta") or {})
    if data.get("doc_fields"):
        meta["doc_fields"] = dict(data["doc_fields"])
    row = {
        "id": pid,
        "user_id": owner,
        "doc_type": str(data.get("doc_type") or "毕业初稿"),
        "title": str(data.get("title") or "").strip(),
        "material": str(data.get("material") or ""),
        "language": str(data.get("language") or "中文"),
        "degree": str(data.get("degree") or "本科"),
        "words": int(data.get("words") or 10000),
        "school_template": str(data.get("school_template") or "通用"),
        "status": "draft",
        "meta": json.dumps(meta, ensure_ascii=False),
        "created_at": ts,
        "updated_at": ts,
    }
    with get_engine().begin() as conn:
        conn.execute(insert(projects).values(**row))
    proj = get_project(pid)
    assert proj is not None
    return proj


def get_project(pid: str, user_id: str | None = None) -> dict[str, Any] | None:
    stmt = select(projects).where(projects.c.id == pid)
    if user_id is not None:
        stmt = stmt.where(projects.c.user_id == user_id)
    with get_engine().connect() as conn:
        r = conn.execute(stmt).fetchone()
    return _decode_project(r)


def _project_filters(user_id: str | None = None, query: str = "", doc_type: str = "", status: str = "") -> list[Any]:
    conds: list[Any] = []
    if user_id is not None:
        conds.append(projects.c.user_id == user_id)
    q = (query or "").strip()
    if q:
        conds.append(projects.c.title.ilike(f"%{q}%"))
    dt = (doc_type or "").strip()
    if dt:
        conds.append(projects.c.doc_type == dt)
    st = (status or "").strip()
    if st:
        conds.append(projects.c.status == st)
    return conds


def count_projects(
    user_id: str | None = None,
    query: str = "",
    doc_type: str = "",
    status: str = "",
) -> int:
    conds = _project_filters(user_id=user_id, query=query, doc_type=doc_type, status=status)
    stmt = select(func.count()).select_from(projects)
    if conds:
        stmt = stmt.where(and_(*conds))
    with get_engine().connect() as conn:
        return int(conn.execute(stmt).scalar() or 0)


def list_projects(
    limit: int = 100,
    user_id: str | None = None,
    *,
    offset: int = 0,
    query: str = "",
    doc_type: str = "",
    status: str = "",
    summary_only: bool = True,
) -> list[dict[str, Any]]:
    conds = _project_filters(user_id=user_id, query=query, doc_type=doc_type, status=status)
    stmt = select(projects)
    if conds:
        stmt = stmt.where(and_(*conds))
    stmt = (
        stmt.order_by(projects.c.updated_at.desc())
        .offset(max(0, int(offset)))
        .limit(max(1, min(int(limit), 500)))
    )
    with get_engine().connect() as conn:
        rows = conn.execute(stmt).fetchall()
    heavy_meta_keys = (
        "outline_backups",
        "outline_backup",
        "orphaned_sections",
        "pending_drafts",
        "truncated_drafts",
        "revision_ref_map",
        "merge_receipts",
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        p = _decode_project(r)
        if p is None:
            continue
        if summary_only:
            p["material_chars"] = len(str(p.get("material") or ""))
            p["material"] = ""
            meta = dict(p.get("meta") or {})
            for hk in heavy_meta_keys:
                meta.pop(hk, None)
            p["meta"] = meta
        out.append(p)
    return out


def update_project(pid: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    clean: dict[str, Any] = {}
    for k, v in patch.items():
        if k not in _PROJECT_MUTABLE:
            continue
        if k == "meta" and not isinstance(v, str):
            v = json.dumps(v, ensure_ascii=False)
        clean[k] = v
    if not clean:
        return get_project(pid)
    clean["updated_at"] = now()
    with get_engine().begin() as conn:
        conn.execute(update(projects).where(projects.c.id == pid).values(**clean))
    return get_project(pid)


def update_project_meta(pid: str, updates: dict[str, Any]) -> dict[str, Any] | None:
    proj = get_project(pid)
    if not proj:
        return None
    meta = dict(proj.get("meta") or {})
    meta.update(updates)
    return update_project(pid, {"meta": meta})


def delete_project(pid: str, user_id: str | None = None) -> bool:
    with get_engine().begin() as conn:
        cond = projects.c.id == pid if user_id is None else and_(projects.c.id == pid, projects.c.user_id == user_id)
        cur = conn.execute(delete(projects).where(cond))
        if cur.rowcount == 0:
            return False
        job_ids = [
            r[0] for r in conn.execute(select(jobs.c.id).where(jobs.c.project_id == pid)).fetchall()
        ]
        if job_ids:
            conn.execute(delete(job_events).where(job_events.c.job_id.in_(job_ids)))
        conn.execute(delete(jobs).where(jobs.c.project_id == pid))
        conn.execute(delete(references_).where(references_.c.project_id == pid))
        conn.execute(delete(section_revisions).where(section_revisions.c.project_id == pid))
        conn.execute(delete(sections).where(sections.c.project_id == pid))
        conn.execute(delete(uploads).where(uploads.c.project_id == pid))
        conn.execute(delete(activities).where(activities.c.project_id == pid))
        conn.execute(delete(token_usage).where(token_usage.c.project_id == pid))
        return True


# ------------------------------------------------------------------ References
def add_reference(pid: str, ref: dict[str, Any]) -> dict[str, Any]:
    rid = str(ref.get("id") or new_id())
    values = {
        "id": rid,
        "project_id": pid,
        "title": str(ref.get("title") or "").strip(),
        "authors": str(ref.get("authors") or "").strip(),
        "source": str(ref.get("source") or "").strip(),
        "year": str(ref.get("year") or "").strip(),
        "volume": str(ref.get("volume") or "").strip(),
        "issue": str(ref.get("issue") or "").strip(),
        "pages": str(ref.get("pages") or "").strip(),
        "doi": str(ref.get("doi") or "").strip(),
        "url": str(ref.get("url") or "").strip(),
        "abstract": str(ref.get("abstract") or "").strip(),
        "lang": str(ref.get("lang") or "zh"),
        "kind": str(ref.get("kind") or "学术期刊"),
        "cites": int(ref.get("cites") or 0),
        "selected": int(bool(ref.get("selected", True))),
        "origin": str(ref.get("origin") or "search"),
        "sort_key": ref.get("sort_key"),
        "created_at": now(),
    }
    with get_engine().begin() as conn:
        exists = conn.execute(select(references_.c.id).where(references_.c.id == rid)).fetchone()
        if exists:
            upd = {k: v for k, v in values.items() if k != "id"}
            conn.execute(update(references_).where(references_.c.id == rid).values(**upd))
        else:
            conn.execute(insert(references_).values(**values))
    rec = get_reference(rid)
    assert rec is not None
    return rec


def get_reference(rid: str) -> dict[str, Any] | None:
    with get_engine().connect() as conn:
        r = conn.execute(select(references_).where(references_.c.id == rid)).fetchone()
    if not r:
        return None
    d = dict(r._mapping)
    d["selected"] = bool(d["selected"])
    return d


def get_reference_project_id(rid: str) -> str | None:
    with get_engine().connect() as conn:
        r = conn.execute(select(references_.c.project_id).where(references_.c.id == rid)).fetchone()
    return str(r[0]) if r else None


def list_references(pid: str, selected_only: bool = False) -> list[dict[str, Any]]:
    cond = references_.c.project_id == pid
    if selected_only:
        cond = and_(cond, references_.c.selected == 1)
    stmt = (
        select(references_)
        .where(cond)
        .order_by(func.coalesce(references_.c.sort_key, 999999).asc(), references_.c.created_at.asc())
    )
    with get_engine().connect() as conn:
        rows = conn.execute(stmt).fetchall()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d["selected"] = bool(d["selected"])
        out.append(d)
    return out


def set_reference_selected(rid: str, selected: bool) -> dict[str, Any] | None:
    with get_engine().begin() as conn:
        conn.execute(update(references_).where(references_.c.id == rid).values(selected=int(bool(selected))))
    return get_reference(rid)


_REF_MUTABLE = {
    "title", "authors", "source", "year", "volume", "issue",
    "pages", "doi", "url", "abstract", "lang", "kind", "selected",
}


def update_reference(rid: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    clean: dict[str, Any] = {}
    for k, v in patch.items():
        if k not in _REF_MUTABLE or v is None:
            continue
        if k == "selected":
            clean[k] = int(bool(v))
        else:
            clean[k] = str(v).strip()
    if not clean:
        return get_reference(rid)
    with get_engine().begin() as conn:
        conn.execute(update(references_).where(references_.c.id == rid).values(**clean))
    return get_reference(rid)


def reorder_references(pid: str, ref_ids: list[str]) -> list[dict[str, Any]]:
    with get_engine().begin() as conn:
        for idx, rid in enumerate(ref_ids, 1):
            conn.execute(
                update(references_)
                .where(and_(references_.c.id == rid, references_.c.project_id == pid))
                .values(sort_key=idx)
            )
    return list_references(pid)


def delete_reference(rid: str) -> bool:
    with get_engine().begin() as conn:
        cur = conn.execute(delete(references_).where(references_.c.id == rid))
        return cur.rowcount > 0


# ------------------------------------------------------------------ Sections
def replace_sections(pid: str, nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ts = now()
    with get_engine().begin() as conn:
        conn.execute(delete(sections).where(sections.c.project_id == pid))
        for idx, node in enumerate(nodes):
            content = str(node.get("content") or "")
            conn.execute(
                insert(sections).values(
                    id=str(node.get("id") or new_id()),
                    project_id=pid,
                    idx=idx,
                    level=int(node.get("level") or 1),
                    heading=str(node.get("heading") or "").strip(),
                    target_words=int(node.get("target_words", node.get("words", 800)) or 800),
                    intent=str(node.get("intent") or ""),
                    content=content,
                    status=str(node.get("status") or ("done" if content.strip() else "pending")),
                    updated_at=ts,
                )
            )
    return list_sections(pid)


def list_sections(pid: str) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(sections).where(sections.c.project_id == pid).order_by(sections.c.idx.asc())
        ).fetchall()
    return [dict(r._mapping) for r in rows]


def get_section(sid: str) -> dict[str, Any] | None:
    with get_engine().connect() as conn:
        r = conn.execute(select(sections).where(sections.c.id == sid)).fetchone()
    return dict(r._mapping) if r else None


def get_section_project_id(sid: str) -> str | None:
    with get_engine().connect() as conn:
        r = conn.execute(select(sections.c.project_id).where(sections.c.id == sid)).fetchone()
    return str(r[0]) if r else None


def add_section_revision(
    sid: str,
    reason: str = "manual",
    keep_latest: int = 8,
    *,
    snapshot_ref_ids: list[str] | None = None,
) -> dict[str, Any] | None:
    sec = get_section(sid)
    if not sec:
        return None
    content = str(sec.get("content") or "")
    if not content.strip():
        return None
    with get_engine().begin() as conn:
        latest = conn.execute(
            select(section_revisions.c.content)
            .where(section_revisions.c.section_id == sid)
            .order_by(section_revisions.c.created_at.desc())
            .limit(1)
        ).fetchone()
        if latest and str(latest[0] or "") == content and snapshot_ref_ids is None:
            return None
        rev_id = new_id()
        ts = now()
        conn.execute(
            insert(section_revisions).values(
                id=rev_id,
                section_id=sid,
                project_id=str(sec["project_id"]),
                heading=str(sec.get("heading") or ""),
                content=content,
                reason=str(reason or "manual")[:40],
                created_at=ts,
            )
        )
        old_ids = [
            r[0]
            for r in conn.execute(
                select(section_revisions.c.id)
                .where(section_revisions.c.section_id == sid)
                .order_by(section_revisions.c.created_at.desc())
                .offset(max(1, keep_latest))
            ).fetchall()
        ]
        if old_ids:
            conn.execute(delete(section_revisions).where(section_revisions.c.id.in_(old_ids)))
    # Record the selected reference order at snapshot time so restoring later remaps citations accurately
    try:
        pid = str(sec["project_id"])
        sel_ids = list(snapshot_ref_ids) if snapshot_ref_ids is not None else [
            r["id"] for r in list_references(pid, selected_only=True)
        ]
        proj = get_project(pid)
        if proj is not None:
            rev_map = dict((proj.get("meta") or {}).get("revision_ref_map") or {})
            rev_map[rev_id] = sel_ids
            if len(rev_map) > 200:
                keep_keys = list(rev_map.keys())[-200:]
                rev_map = {k: rev_map[k] for k in keep_keys}
            update_project_meta(pid, {"revision_ref_map": rev_map})
    except Exception:
        pass
    return {
        "id": rev_id,
        "section_id": sid,
        "project_id": str(sec["project_id"]),
        "heading": str(sec.get("heading") or ""),
        "reason": str(reason or "manual")[:40],
        "created_at": ts,
    }


def list_section_revisions(sid: str, limit: int = 8) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(section_revisions)
            .where(section_revisions.c.section_id == sid)
            .order_by(section_revisions.c.created_at.desc())
            .limit(max(1, min(limit, 30)))
        ).fetchall()
    return [dict(r._mapping) for r in rows]


def restore_section_revision(sid: str, rev_id: str) -> dict[str, Any] | None:
    with get_engine().connect() as conn:
        row = conn.execute(
            select(section_revisions).where(
                and_(section_revisions.c.id == rev_id, section_revisions.c.section_id == sid)
            )
        ).fetchone()
    if not row:
        return None
    rev = dict(row._mapping)
    add_section_revision(sid, reason="before_restore")
    restored_content = str(rev.get("content") or "")
    return update_section(
        sid,
        {
            "content": restored_content,
            "status": "done" if restored_content.strip() else "pending",
        },
        snapshot_reason=None,
    )


def update_section(
    sid: str,
    patch: dict[str, Any],
    *,
    snapshot_reason: str | None = None,
    snapshot_ref_ids: list[str] | None = None,
) -> dict[str, Any] | None:
    clean = {k: v for k, v in patch.items() if k in _SECTION_MUTABLE}
    if not clean:
        return get_section(sid)
    if snapshot_reason and "content" in clean:
        prev = get_section(sid)
        prev_content = str((prev or {}).get("content") or "")
        new_content = str(clean["content"] or "")
        # Snapshot EVERY non-empty prior manuscript (including 1~19 char short notes)
        if prev and prev_content.strip() and prev_content != new_content:
            add_section_revision(sid, reason=snapshot_reason, snapshot_ref_ids=snapshot_ref_ids)
    clean["updated_at"] = now()
    with get_engine().begin() as conn:
        conn.execute(update(sections).where(sections.c.id == sid).values(**clean))
    return get_section(sid)


# ------------------------------------------------------------------ Uploads
def add_upload(pid: str, filename: str, stored: str, size: int, chars: int = 0) -> dict[str, Any]:
    uid = new_id()
    ts = now()
    with get_engine().begin() as conn:
        conn.execute(
            insert(uploads).values(
                id=uid,
                project_id=pid,
                filename=filename,
                stored=stored,
                size=int(size),
                chars=int(chars),
                created_at=ts,
            )
        )
    return {
        "id": uid,
        "project_id": pid,
        "filename": filename,
        "stored": stored,
        "size": int(size),
        "chars": int(chars),
        "created_at": ts,
    }


def list_uploads(pid: str) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(uploads).where(uploads.c.project_id == pid).order_by(uploads.c.created_at.asc())
        ).fetchall()
    return [dict(r._mapping) for r in rows]


# ------------------------------------------------------------------ Activities & Usage
def log_activity(
    pid: str,
    stage: str,
    actor: str,
    action: str,
    detail: str = "",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    aid = new_id()
    ts = now()
    with get_engine().begin() as conn:
        conn.execute(
            insert(activities).values(
                id=aid,
                project_id=pid,
                stage=stage,
                actor=actor,
                action=action,
                detail=detail,
                payload=json.dumps(payload or {}, ensure_ascii=False),
                created_at=ts,
            )
        )
    return {
        "id": aid,
        "project_id": pid,
        "stage": stage,
        "actor": actor,
        "action": action,
        "detail": detail,
        "payload": payload or {},
        "created_at": ts,
    }


def list_activities(pid: str, limit: int = 200) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(activities)
            .where(activities.c.project_id == pid)
            .order_by(activities.c.created_at.asc())
            .limit(limit)
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d["payload"] = _loads(d.get("payload"), {})
        out.append(d)
    return out


def record_usage(
    pid: str,
    stage: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    latency_ms: int,
    *,
    user_id: str = "local",
    job_id: str = "",
    billing_mode: str = "local",
) -> None:
    with get_engine().begin() as conn:
        conn.execute(
            insert(token_usage).values(
                id=new_id(),
                project_id=pid,
                user_id=user_id,
                job_id=job_id,
                billing_mode=billing_mode,
                stage=stage,
                model=model,
                prompt_tokens=int(prompt_tokens),
                completion_tokens=int(completion_tokens),
                total_tokens=int(total_tokens),
                latency_ms=int(latency_ms),
                created_at=now(),
            )
        )


def summarize_usage(pid: str, *, mask_platform_alias: str | None = None) -> dict[str, Any]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(
                token_usage.c.stage, token_usage.c.model, token_usage.c.billing_mode,
                func.sum(token_usage.c.prompt_tokens).label("prompt_tokens"),
                func.sum(token_usage.c.completion_tokens).label("completion_tokens"),
                func.sum(token_usage.c.total_tokens).label("total_tokens"),
                func.count().label("calls"),
            ).where(token_usage.c.project_id == pid)
            .group_by(token_usage.c.stage, token_usage.c.model, token_usage.c.billing_mode)
        ).fetchall()
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        d = dict(r._mapping)
        bm = str(d.pop("billing_mode", "") or "")
        m = mask_platform_alias if (mask_platform_alias and bm == "platform") else str(d.get("model") or "")
        d["model"] = m
        key = (str(d.get("stage") or ""), m)
        if key not in merged:
            merged[key] = {"stage": key[0], "model": m, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}
        for f in ("prompt_tokens", "completion_tokens", "total_tokens", "calls"):
            merged[key][f] += int(d.get(f) or 0)
    by_stage = list(merged.values())
    return {
        "prompt_tokens": sum(x["prompt_tokens"] for x in by_stage),
        "completion_tokens": sum(x["completion_tokens"] for x in by_stage),
        "total_tokens": sum(x["total_tokens"] for x in by_stage),
        "calls": sum(x["calls"] for x in by_stage),
        "breakdown": by_stage,
    }


def summarize_user_usage(user_id: str) -> dict[str, Any]:
    with get_engine().connect() as conn:
        r = conn.execute(
            select(
                func.coalesce(func.sum(token_usage.c.prompt_tokens), 0).label("prompt_tokens"),
                func.coalesce(func.sum(token_usage.c.completion_tokens), 0).label("completion_tokens"),
                func.coalesce(func.sum(token_usage.c.total_tokens), 0).label("total_tokens"),
                func.count().label("calls"),
            ).where(token_usage.c.user_id == user_id)
        ).fetchone()
    return dict(r._mapping) if r else {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}



# ------------------------------------------------------------------ Persistent Jobs & Events
def create_job(
    project_id: str,
    user_id: str,
    stages: list[str],
    options: dict[str, Any] | None = None,
    billing_mode: str = "local",
    status: str = "queued",
) -> dict[str, Any]:
    jid = new_id()
    ts = now()
    with get_engine().begin() as conn:
        conn.execute(
            insert(jobs).values(
                id=jid,
                project_id=project_id,
                user_id=user_id,
                stages=json.dumps(stages, ensure_ascii=False),
                options=json.dumps(options or {}, ensure_ascii=False),
                status=status,
                billing_mode=billing_mode,
                error="",
                cancel_requested=0,
                worker_id="",
                heartbeat_at=None,
                started_at=ts,
                finished_at=None,
                updated_at=ts,
            )
        )
    rec = get_job(jid)
    assert rec is not None
    return rec


def get_job(job_id: str) -> dict[str, Any] | None:
    with get_engine().connect() as conn:
        r = conn.execute(select(jobs).where(jobs.c.id == job_id)).fetchone()
    return _decode_job(r)


def get_latest_project_job(project_id: str) -> dict[str, Any] | None:
    with get_engine().connect() as conn:
        r = conn.execute(
            select(jobs)
            .where(jobs.c.project_id == project_id)
            .order_by(jobs.c.started_at.desc())
            .limit(1)
        ).fetchone()
    rec = _decode_job(r)
    if rec:
        rec["events"] = count_job_events(rec["id"])
    return rec


def count_active_user_jobs(user_id: str) -> int:
    with get_engine().connect() as conn:
        cnt = conn.execute(
            select(func.count()).select_from(jobs).where(
                and_(jobs.c.user_id == user_id, jobs.c.status.in_(("queued", "running")))
            )
        ).scalar()
    return int(cnt or 0)


def update_job(job_id: str, **patch: Any) -> dict[str, Any] | None:
    clean: dict[str, Any] = {}
    for k, v in patch.items():
        if k not in _JOB_MUTABLE:
            continue
        if k == "cancel_requested":
            v = int(bool(v))
        elif k == "options" and not isinstance(v, str):
            v = json.dumps(v or {}, ensure_ascii=False)
        clean[k] = v
    if not clean:
        return get_job(job_id)
    clean["updated_at"] = now()
    with get_engine().begin() as conn:
        conn.execute(update(jobs).where(jobs.c.id == job_id).values(**clean))
    return get_job(job_id)


def mark_job_cancel_requested(job_id: str) -> bool:
    with get_engine().begin() as conn:
        cur = conn.execute(
            update(jobs)
            .where(and_(jobs.c.id == job_id, jobs.c.status.in_(("queued", "running"))))
            .values(cancel_requested=1, updated_at=now())
        )
        return cur.rowcount > 0


def is_job_cancel_requested(job_id: str) -> bool:
    with get_engine().connect() as conn:
        row = conn.execute(
            select(jobs.c.cancel_requested, jobs.c.status).where(jobs.c.id == job_id)
        ).fetchone()
    if not row:
        return False
    return bool(row[0]) or str(row[1]) == "cancelled"


def create_job_atomic(
    project_id: str,
    user_id: str,
    stages: list[str],
    options: dict[str, Any] | None = None,
    *,
    billing_mode: str = "local",
    status: str = "queued",
    max_user_jobs: int | None = None,
) -> dict[str, Any]:
    """Atomically verify project & user concurrency quotas and insert a job under DB lock."""
    from .db_schema import users as users_tbl

    eng = get_engine()
    jid = new_id()
    ts = now()
    is_pg = eng.dialect.name == "postgresql"
    is_sqlite = eng.dialect.name == "sqlite"

    with eng.connect() as conn:
        if is_sqlite:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            conn.begin()
        try:
            if is_pg:
                conn.execute(select(projects.c.id).where(projects.c.id == project_id).with_for_update()).fetchone()
                if max_user_jobs is not None:
                    conn.execute(select(users_tbl.c.id).where(users_tbl.c.id == user_id).with_for_update()).fetchone()

            proj_active = conn.execute(
                select(func.count()).select_from(jobs).where(
                    and_(jobs.c.project_id == project_id, jobs.c.status.in_(("queued", "running")))
                )
            ).scalar()
            if int(proj_active or 0) > 0:
                raise RuntimeError("该项目已有正在运行的任务，请等待完成或先取消")

            if max_user_jobs is not None:
                user_active = conn.execute(
                    select(func.count()).select_from(jobs).where(
                        and_(jobs.c.user_id == user_id, jobs.c.status.in_(("queued", "running")))
                    )
                ).scalar()
                if int(user_active or 0) >= int(max_user_jobs):
                    raise RuntimeError(f"您同时最多可运行 {max_user_jobs} 个写作任务，请等待当前任务完成或取消后再试")

            conn.execute(
                insert(jobs).values(
                    id=jid,
                    project_id=project_id,
                    user_id=user_id,
                    stages=json.dumps(stages, ensure_ascii=False),
                    options=json.dumps(options or {}, ensure_ascii=False),
                    status=status,
                    billing_mode=billing_mode,
                    error="",
                    cancel_requested=0,
                    worker_id="",
                    heartbeat_at=None,
                    started_at=ts,
                    finished_at=None,
                    updated_at=ts,
                )
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    rec = get_job(jid)
    assert rec is not None
    return rec


def recover_stale_jobs(
    stale_seconds: int = 120,
    *,
    force_all: bool = False,
    worker_id: str | None = None,
) -> int:
    """Recover stale running jobs without killing healthy jobs owned by other workers.

    - force_all=True: only for single-process local startup recovery.
    - force_all=False: recover jobs whose lease heartbeat (or updated_at fallback) expired,
      or jobs explicitly belonging to the restarting worker_id.
    """
    ts = now()
    with get_engine().begin() as conn:
        if force_all:
            cond = jobs.c.status == "running"
        else:
            cutoff = ts - max(30, int(stale_seconds))
            last_alive = func.coalesce(jobs.c.heartbeat_at, jobs.c.updated_at)
            if worker_id:
                cond = and_(jobs.c.status == "running", (last_alive < cutoff) | (jobs.c.worker_id == worker_id))
            else:
                cond = and_(jobs.c.status == "running", last_alive < cutoff)
        cur = conn.execute(
            update(jobs)
            .where(cond)
            .values(
                status="error",
                error="服务重启或超时导致任务中断，已完成章节已保留，可继续从剩余阶段重跑。",
                finished_at=ts,
                updated_at=ts,
            )
        )
        return int(cur.rowcount or 0)


def append_job_event(job_id: str, event_name: str, data: dict[str, Any]) -> dict[str, Any]:
    last_exc: IntegrityError | None = None
    for attempt in range(6):
        ts = now()
        try:
            with _JOB_EVENT_LOCK:
                with get_engine().begin() as conn:
                    max_seq = conn.execute(
                        select(func.max(job_events.c.seq)).where(job_events.c.job_id == job_id)
                    ).scalar()
                    seq = 0 if max_seq is None else int(max_seq) + 1
                    ev_body = {"seq": seq, "event": event_name, "ts": ts, **data}
                    conn.execute(
                        insert(job_events).values(
                            id=new_id(),
                            job_id=job_id,
                            seq=seq,
                            event=event_name,
                            payload=json.dumps(ev_body, ensure_ascii=False, default=str),
                            created_at=ts,
                        )
                    )
                    # Refresh heartbeat for active running jobs so long tasks are not recovered as stale
                    conn.execute(
                        update(jobs)
                        .where(and_(jobs.c.id == job_id, jobs.c.status == "running"))
                        .values(updated_at=ts)
                    )
                    return ev_body
        except IntegrityError as exc:
            last_exc = exc
            time.sleep(0.01 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def list_job_events(job_id: str, after_seq: int = -1, limit: int = 500) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(job_events.c.payload)
            .where(and_(job_events.c.job_id == job_id, job_events.c.seq > after_seq))
            .order_by(job_events.c.seq.asc())
            .limit(limit)
        ).fetchall()
    return [_loads(r[0], {}) for r in rows]


def count_job_events(job_id: str) -> int:
    with get_engine().connect() as conn:
        cnt = conn.execute(
            select(func.count()).select_from(job_events).where(job_events.c.job_id == job_id)
        ).scalar()
    return int(cnt or 0)




# Re-export multi-tenant user, auth, billing, redemption code, and admin helpers
from .storage_users import (  # noqa: E402,F401,F403
    _decode_user, _gen_redeem_code, adjust_user_credits, cleanup_expired_records,
    consume_refresh_token, create_api_token, create_email_verification, create_redemption_codes,
    create_refresh_token, create_user, delete_user_template, get_api_token_by_hash,
    get_refresh_token_by_hash, get_system_setting, get_system_settings, get_user_by_email,
    get_user_by_id, get_user_llm_config, get_user_template, list_api_tokens, list_credit_ledger,
    list_redemption_codes, list_user_stats, list_user_templates, list_users, promote_user_admin,
    redeem_code_atomic, revoke_api_token, revoke_refresh_token, revoke_user_refresh_tokens,
    set_user_active, sum_job_credits, touch_api_token, update_user_password,
    upsert_system_settings, upsert_user_llm_config, upsert_user_template, verify_and_consume_email_code,
)
