"""Dual-engine persistence layer (SQLite WAL for local mode, PostgreSQL for web mode).

Powered by SQLAlchemy 2.0 Core. All existing PaperForge v2 helper signatures stay
backwards compatible while adding multi-tenant user isolation, encrypted BYOK config,
atomic credit ledger updates, and persistent job/event storage.
"""
from __future__ import annotations

import hmac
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
    api_tokens,
    credit_ledger,
    email_verifications,
    job_events,
    jobs,
    metadata,
    projects,
    redemption_codes,
    references_,
    refresh_tokens,
    section_revisions,
    sections,
    system_settings,
    token_usage,
    uploads,
    user_llm_configs,
    user_templates,
    users,
)

_PROJECT_MUTABLE = {
    "doc_type", "title", "material", "language", "degree",
    "words", "school_template", "status", "meta",
}
_SECTION_MUTABLE = {
    "heading", "level", "target_words", "intent", "content", "status", "idx",
}
_JOB_MUTABLE = {
    "status", "error", "cancel_requested", "finished_at", "billing_mode",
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
    d["options"] = _loads(d.get("options"), {})
    d["cancel_requested"] = bool(d.get("cancel_requested"))
    d["job_id"] = d["id"]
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
    return [p for r in rows if (p := _decode_project(r)) is not None]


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


def add_section_revision(sid: str, reason: str = "manual", keep_latest: int = 8) -> dict[str, Any] | None:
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
        if latest and str(latest[0] or "") == content:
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
) -> dict[str, Any] | None:
    clean = {k: v for k, v in patch.items() if k in _SECTION_MUTABLE}
    if not clean:
        return get_section(sid)
    if snapshot_reason and "content" in clean:
        prev = get_section(sid)
        prev_content = str((prev or {}).get("content") or "")
        new_content = str(clean["content"] or "")
        if prev and len(prev_content.strip()) >= 20 and prev_content != new_content:
            add_section_revision(sid, reason=snapshot_reason)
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


def summarize_usage(pid: str) -> dict[str, Any]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(
                token_usage.c.stage,
                token_usage.c.model,
                func.sum(token_usage.c.prompt_tokens).label("prompt_tokens"),
                func.sum(token_usage.c.completion_tokens).label("completion_tokens"),
                func.sum(token_usage.c.total_tokens).label("total_tokens"),
                func.count().label("calls"),
            )
            .where(token_usage.c.project_id == pid)
            .group_by(token_usage.c.stage, token_usage.c.model)
        ).fetchall()
    by_stage = [dict(r._mapping) for r in rows]
    return {
        "prompt_tokens": sum(int(x["prompt_tokens"] or 0) for x in by_stage),
        "completion_tokens": sum(int(x["completion_tokens"] or 0) for x in by_stage),
        "total_tokens": sum(int(x["total_tokens"] or 0) for x in by_stage),
        "calls": sum(int(x["calls"] or 0) for x in by_stage),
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


# ------------------------------------------------------------------ Users
def create_user(
    email: str,
    username: str,
    password_hash: str,
    *,
    role: str = "user",
    initial_credits: int = 0,
    grant_reason: str = "新用户注册赠送额度",
) -> dict[str, Any]:
    uid = new_id()
    ts = now()
    norm_email = email.strip().lower()
    credits = max(0, int(initial_credits))
    with get_engine().begin() as conn:
        conn.execute(
            insert(users).values(
                id=uid,
                email=norm_email,
                username=username.strip()[:40] or norm_email.split("@")[0],
                password_hash=password_hash,
                role=role if role in ("user", "admin") else "user",
                is_active=1,
                credit_balance=credits,
                created_at=ts,
                updated_at=ts,
            )
        )
        if credits > 0:
            conn.execute(
                insert(credit_ledger).values(
                    id=new_id(),
                    user_id=uid,
                    project_id="",
                    job_id="",
                    delta=credits,
                    balance_after=credits,
                    reason=grant_reason,
                    model="",
                    prompt_tokens=0,
                    completion_tokens=0,
                    created_at=ts,
                )
            )
    rec = get_user_by_id(uid)
    assert rec is not None
    return rec


def _decode_user(row: Any | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row._mapping)
    d["is_active"] = bool(d["is_active"])
    d["credit_balance"] = int(d["credit_balance"] or 0)
    return d


def get_user_by_id(uid: str) -> dict[str, Any] | None:
    with get_engine().connect() as conn:
        r = conn.execute(select(users).where(users.c.id == uid)).fetchone()
    return _decode_user(r)


def get_user_by_email(email: str) -> dict[str, Any] | None:
    norm = (email or "").strip().lower()
    with get_engine().connect() as conn:
        r = conn.execute(select(users).where(users.c.email == norm)).fetchone()
    return _decode_user(r)


def list_user_stats() -> dict[str, Any]:
    day_ago = now() - 86400
    with get_engine().connect() as conn:
        total_users = int(conn.execute(select(func.count()).select_from(users)).scalar() or 0)
        total_projects = int(conn.execute(select(func.count()).select_from(projects)).scalar() or 0)
        active_jobs = int(
            conn.execute(
                select(func.count()).select_from(jobs).where(jobs.c.status.in_(("queued", "running")))
            ).scalar() or 0
        )
        platform_tokens = int(
            conn.execute(
                select(func.coalesce(func.sum(token_usage.c.total_tokens), 0)).where(
                    token_usage.c.billing_mode == "platform"
                )
            ).scalar() or 0
        )
        daily_active = int(
            conn.execute(
                select(func.count(func.distinct(projects.c.user_id))).where(projects.c.updated_at >= day_ago)
            ).scalar() or 0
        )
    return {
        "total_users": total_users,
        "daily_active_users": daily_active,
        "total_projects": total_projects,
        "active_jobs": active_jobs,
        "platform_total_tokens": platform_tokens,
    }


# ------------------------------------------------------------------ Refresh Tokens & PATs
def create_refresh_token(user_id: str, token_hash: str, expires_at: float) -> dict[str, Any]:
    tid = new_id()
    ts = now()
    with get_engine().begin() as conn:
        conn.execute(
            insert(refresh_tokens).values(
                id=tid, user_id=user_id, token_hash=token_hash,
                expires_at=expires_at, revoked_at=None, created_at=ts,
            )
        )
    return {"id": tid, "user_id": user_id, "expires_at": expires_at}


def get_refresh_token_by_hash(token_hash: str) -> dict[str, Any] | None:
    with get_engine().connect() as conn:
        r = conn.execute(select(refresh_tokens).where(refresh_tokens.c.token_hash == token_hash)).fetchone()
    return dict(r._mapping) if r else None


def consume_refresh_token(token_hash: str) -> dict[str, Any] | None:
    """Atomically revoke an active, unexpired refresh token once and return it.

    Prevents concurrent refresh requests from minting two valid session pairs.
    """
    ts = now()
    with get_engine().begin() as conn:
        cur = conn.execute(
            update(refresh_tokens)
            .where(
                and_(
                    refresh_tokens.c.token_hash == token_hash,
                    refresh_tokens.c.revoked_at.is_(None),
                    refresh_tokens.c.expires_at >= ts,
                )
            )
            .values(revoked_at=ts)
        )
        if cur.rowcount != 1:
            return None
        row = conn.execute(
            select(refresh_tokens).where(refresh_tokens.c.token_hash == token_hash)
        ).fetchone()
    return dict(row._mapping) if row else None


def revoke_refresh_token(token_hash: str) -> None:
    with get_engine().begin() as conn:
        conn.execute(
            update(refresh_tokens)
            .where(refresh_tokens.c.token_hash == token_hash)
            .values(revoked_at=now())
        )


def revoke_user_refresh_tokens(user_id: str) -> None:
    with get_engine().begin() as conn:
        conn.execute(
            update(refresh_tokens)
            .where(and_(refresh_tokens.c.user_id == user_id, refresh_tokens.c.revoked_at.is_(None)))
            .values(revoked_at=now())
        )


def create_api_token(
    user_id: str,
    name: str,
    token_prefix: str,
    token_hash: str,
    expires_at: float | None = None,
) -> dict[str, Any]:
    tid = new_id()
    ts = now()
    with get_engine().begin() as conn:
        conn.execute(
            insert(api_tokens).values(
                id=tid,
                user_id=user_id,
                name=name.strip()[:60] or "External Agent Token",
                token_prefix=token_prefix,
                token_hash=token_hash,
                last_used_at=None,
                expires_at=expires_at,
                revoked_at=None,
                created_at=ts,
            )
        )
    return {
        "id": tid,
        "name": name.strip()[:60] or "External Agent Token",
        "token_prefix": token_prefix,
        "expires_at": expires_at,
        "created_at": ts,
    }


def list_api_tokens(user_id: str) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(
                api_tokens.c.id,
                api_tokens.c.name,
                api_tokens.c.token_prefix,
                api_tokens.c.last_used_at,
                api_tokens.c.expires_at,
                api_tokens.c.revoked_at,
                api_tokens.c.created_at,
            )
            .where(api_tokens.c.user_id == user_id)
            .order_by(api_tokens.c.created_at.desc())
        ).fetchall()
    return [dict(r._mapping) for r in rows]


def get_api_token_by_hash(token_hash: str) -> dict[str, Any] | None:
    with get_engine().connect() as conn:
        r = conn.execute(select(api_tokens).where(api_tokens.c.token_hash == token_hash)).fetchone()
    return dict(r._mapping) if r else None


def touch_api_token(tid: str) -> None:
    with get_engine().begin() as conn:
        conn.execute(update(api_tokens).where(api_tokens.c.id == tid).values(last_used_at=now()))


def revoke_api_token(user_id: str, tid: str) -> bool:
    with get_engine().begin() as conn:
        cur = conn.execute(
            update(api_tokens)
            .where(and_(api_tokens.c.id == tid, api_tokens.c.user_id == user_id, api_tokens.c.revoked_at.is_(None)))
            .values(revoked_at=now())
        )
        return cur.rowcount > 0


# ------------------------------------------------------------------ User BYOK LLM Config
def get_user_llm_config(user_id: str) -> dict[str, Any] | None:
    with get_engine().connect() as conn:
        r = conn.execute(select(user_llm_configs).where(user_llm_configs.c.user_id == user_id)).fetchone()
    if not r:
        return None
    d = dict(r._mapping)
    d["use_byok"] = bool(d["use_byok"])
    d["stage_models"] = _loads(d.get("stage_models"), {})
    return d


def upsert_user_llm_config(
    user_id: str,
    *,
    use_byok: bool,
    base_url: str,
    api_key_encrypted: str,
    llm_model: str,
    stage_models: dict[str, str],
) -> dict[str, Any]:
    ts = now()
    payload = {
        "use_byok": int(bool(use_byok)),
        "base_url": base_url.strip(),
        "api_key_encrypted": api_key_encrypted,
        "llm_model": llm_model.strip(),
        "stage_models": json.dumps(stage_models or {}, ensure_ascii=False),
        "updated_at": ts,
    }
    with get_engine().begin() as conn:
        exists = conn.execute(
            select(user_llm_configs.c.user_id).where(user_llm_configs.c.user_id == user_id)
        ).fetchone()
        if exists:
            conn.execute(
                update(user_llm_configs).where(user_llm_configs.c.user_id == user_id).values(**payload)
            )
        else:
            conn.execute(insert(user_llm_configs).values(user_id=user_id, **payload))
    rec = get_user_llm_config(user_id)
    assert rec is not None
    return rec


# ------------------------------------------------------------------ Tenant Templates
def list_user_templates(user_id: str) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(user_templates)
            .where(user_templates.c.user_id == user_id)
            .order_by(user_templates.c.name.asc())
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d["payload"] = _loads(d.get("payload"), {})
        out.append(d)
    return out


def get_user_template(user_id: str, name: str) -> dict[str, Any] | None:
    with get_engine().connect() as conn:
        r = conn.execute(
            select(user_templates).where(
                and_(user_templates.c.user_id == user_id, user_templates.c.name == name)
            )
        ).fetchone()
    if not r:
        return None
    d = dict(r._mapping)
    d["payload"] = _loads(d.get("payload"), {})
    return d


def upsert_user_template(user_id: str, name: str, payload: dict[str, Any]) -> dict[str, Any]:
    ts = now()
    encoded = json.dumps(payload, ensure_ascii=False)
    with get_engine().begin() as conn:
        existing = conn.execute(
            select(user_templates.c.id).where(
                and_(user_templates.c.user_id == user_id, user_templates.c.name == name)
            )
        ).fetchone()
        if existing:
            conn.execute(
                update(user_templates)
                .where(user_templates.c.id == existing[0])
                .values(payload=encoded, updated_at=ts)
            )
        else:
            conn.execute(
                insert(user_templates).values(
                    id=new_id(), user_id=user_id, name=name, payload=encoded, updated_at=ts
                )
            )
    rec = get_user_template(user_id, name)
    assert rec is not None
    return rec


def delete_user_template(user_id: str, name: str) -> bool:
    with get_engine().begin() as conn:
        cur = conn.execute(
            delete(user_templates).where(
                and_(user_templates.c.user_id == user_id, user_templates.c.name == name)
            )
        )
        return cur.rowcount > 0


# ------------------------------------------------------------------ Atomic Credit Ledger
def adjust_user_credits(
    user_id: str,
    delta: int,
    reason: str,
    *,
    project_id: str = "",
    job_id: str = "",
    model: str = "",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> int:
    """Atomically apply credit delta (clamping deductions at 0) and append a ledger entry."""
    ts = now()
    delta_int = int(delta)
    with get_engine().begin() as conn:
        stmt = select(users.c.credit_balance).where(users.c.id == user_id)
        if get_engine().dialect.name == "postgresql":
            stmt = stmt.with_for_update()
        row = conn.execute(stmt).fetchone()
        if not row:
            raise ValueError("用户不存在")
        cur_bal = int(row[0] or 0)
        new_bal = max(0, cur_bal + delta_int)
        effective_delta = new_bal - cur_bal
        conn.execute(
            update(users)
            .where(users.c.id == user_id)
            .values(credit_balance=new_bal, updated_at=ts)
        )
        conn.execute(
            insert(credit_ledger).values(
                id=new_id(),
                user_id=user_id,
                project_id=project_id,
                job_id=job_id,
                delta=effective_delta,
                balance_after=new_bal,
                reason=reason[:200],
                model=model[:80],
                prompt_tokens=int(prompt_tokens),
                completion_tokens=int(completion_tokens),
                created_at=ts,
            )
        )
        return new_bal


def list_credit_ledger(user_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(credit_ledger)
            .where(credit_ledger.c.user_id == user_id)
            .order_by(credit_ledger.c.created_at.desc())
            .limit(max(1, min(limit, 500)))
        ).fetchall()
    return [dict(r._mapping) for r in rows]


# ------------------------------------------------------------------ Redemption Codes
_REDEEM_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _gen_redeem_code() -> str:
    import secrets

    def _chunk() -> str:
        return "".join(secrets.choice(_REDEEM_ALPHABET) for _ in range(4))

    return f"WS-{_chunk()}-{_chunk()}-{_chunk()}"


def create_redemption_codes(
    credits: int,
    count: int = 1,
    *,
    created_by: str = "",
    note: str = "",
    expires_days: int | None = None,
) -> list[dict[str, Any]]:
    val = int(credits)
    if val <= 0:
        raise ValueError("兑换额度必须大于 0")
    qty = max(1, min(int(count), 100))
    ts = now()
    exp = (ts + int(expires_days) * 86400) if expires_days else None
    created: list[dict[str, Any]] = []
    with get_engine().begin() as conn:
        for _ in range(qty):
            rid = new_id()
            code = _gen_redeem_code()
            for _retry in range(5):
                exists = conn.execute(
                    select(redemption_codes.c.id).where(redemption_codes.c.code == code)
                ).fetchone()
                if not exists:
                    break
                code = _gen_redeem_code()
            conn.execute(
                insert(redemption_codes).values(
                    id=rid,
                    code=code,
                    credits=val,
                    note=note.strip()[:120],
                    created_by=created_by,
                    used_by=None,
                    used_at=None,
                    expires_at=exp,
                    created_at=ts,
                )
            )
            created.append({
                "id": rid,
                "code": code,
                "credits": val,
                "note": note.strip()[:120],
                "created_by": created_by,
                "used_by": None,
                "used_at": None,
                "expires_at": exp,
                "created_at": ts,
            })
    return created


def list_redemption_codes(limit: int = 100) -> list[dict[str, Any]]:
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(redemption_codes)
            .order_by(redemption_codes.c.created_at.desc())
            .limit(max(1, min(int(limit), 500)))
        ).fetchall()
    return [dict(r._mapping) for r in rows]


def redeem_code_atomic(user_id: str, raw_code: str) -> dict[str, Any]:
    code = (raw_code or "").strip().upper()
    if not code or len(code) < 6:
        raise ValueError("请输入有效的兑换码")
    ts = now()
    with get_engine().begin() as conn:
        cur = conn.execute(
            update(redemption_codes)
            .where(
                and_(
                    redemption_codes.c.code == code,
                    redemption_codes.c.used_by.is_(None),
                    (redemption_codes.c.expires_at.is_(None)) | (redemption_codes.c.expires_at >= ts),
                )
            )
            .values(used_by=user_id, used_at=ts)
        )
        if cur.rowcount != 1:
            raise ValueError("兑换码无效、已被使用或已过期")
        rec = conn.execute(
            select(redemption_codes).where(redemption_codes.c.code == code)
        ).fetchone()
        assert rec is not None
        credits_added = int(rec._mapping["credits"])
        urow = conn.execute(
            select(users.c.credit_balance).where(users.c.id == user_id)
        ).fetchone()
        if not urow:
            raise ValueError("用户不存在")
        new_bal = int(urow[0] or 0) + credits_added
        conn.execute(
            update(users)
            .where(users.c.id == user_id)
            .values(credit_balance=new_bal, updated_at=ts)
        )
        reason = f"兑换码充值 ({code})"
        if rec._mapping.get("note"):
            reason += f" · {rec._mapping['note']}"
        conn.execute(
            insert(credit_ledger).values(
                id=new_id(),
                user_id=user_id,
                project_id="",
                job_id="",
                delta=credits_added,
                balance_after=new_bal,
                reason=reason[:200],
                model="",
                prompt_tokens=0,
                completion_tokens=0,
                created_at=ts,
            )
        )
        return {
            "code": code,
            "credits_added": credits_added,
            "credit_balance": new_bal,
        }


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


def recover_stale_jobs(stale_seconds: int = 600) -> int:
    """Mark only genuinely stale running jobs (no update/heartbeat within stale_seconds) as errored."""
    ts = now()
    cutoff = ts - max(60, int(stale_seconds))
    with get_engine().begin() as conn:
        cur = conn.execute(
            update(jobs)
            .where(and_(jobs.c.status == "running", jobs.c.updated_at < cutoff))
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


# ------------------------------------------------------------------ Admin User Management
def list_users(query: str = "", limit: int = 100) -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    stmt = (
        select(
            users.c.id,
            users.c.email,
            users.c.username,
            users.c.role,
            users.c.is_active,
            users.c.credit_balance,
            users.c.created_at,
            users.c.updated_at,
            func.count(projects.c.id).label("project_count"),
        )
        .select_from(users.outerjoin(projects, projects.c.user_id == users.c.id))
    )
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where((users.c.email.like(pattern)) | (users.c.username.like(pattern)))
    stmt = (
        stmt.group_by(users.c.id)
        .order_by(users.c.created_at.desc())
        .limit(max(1, min(limit, 500)))
    )
    with get_engine().connect() as conn:
        rows = conn.execute(stmt).fetchall()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d["is_active"] = bool(d["is_active"])
        d["credit_balance"] = int(d["credit_balance"] or 0)
        d["project_count"] = int(d["project_count"] or 0)
        out.append(d)
    return out


def promote_user_admin(user_id: str) -> dict[str, Any] | None:
    with get_engine().begin() as conn:
        conn.execute(
            update(users)
            .where(users.c.id == user_id)
            .values(role="admin", is_active=1, updated_at=now())
        )
    return get_user_by_id(user_id)


def update_user_password(user_id: str, password_hash: str) -> bool:
    with get_engine().begin() as conn:
        cur = conn.execute(
            update(users)
            .where(users.c.id == user_id)
            .values(password_hash=password_hash, updated_at=now())
        )
    if cur.rowcount > 0:
        revoke_user_refresh_tokens(user_id)
        return True
    return False


def set_user_active(user_id: str, is_active: bool) -> dict[str, Any] | None:
    ts = now()
    with get_engine().begin() as conn:
        cur = conn.execute(
            update(users)
            .where(users.c.id == user_id)
            .values(is_active=int(bool(is_active)), updated_at=ts)
        )
        if cur.rowcount == 0:
            return None
        if not is_active:
            conn.execute(
                update(refresh_tokens)
                .where(and_(refresh_tokens.c.user_id == user_id, refresh_tokens.c.revoked_at.is_(None)))
                .values(revoked_at=ts)
            )
            conn.execute(
                update(api_tokens)
                .where(and_(api_tokens.c.user_id == user_id, api_tokens.c.revoked_at.is_(None)))
                .values(revoked_at=ts)
            )
    return get_user_by_id(user_id)


def cleanup_expired_records(retention_days: int = 30) -> dict[str, int]:
    ts = now()
    cutoff = ts - max(1, int(retention_days)) * 86400
    with get_engine().begin() as conn:
        rt_del = conn.execute(
            delete(refresh_tokens).where(
                (refresh_tokens.c.expires_at < ts)
                | (and_(refresh_tokens.c.revoked_at.is_not(None), refresh_tokens.c.revoked_at < cutoff))
            )
        ).rowcount or 0
        ev_del = conn.execute(
            delete(email_verifications).where(
                (email_verifications.c.expires_at < cutoff)
                | (and_(email_verifications.c.used_at.is_not(None), email_verifications.c.used_at < cutoff))
            )
        ).rowcount or 0
        old_job_ids = [
            r[0]
            for r in conn.execute(
                select(jobs.c.id).where(
                    and_(
                        jobs.c.status.in_(("done", "error", "cancelled")),
                        jobs.c.updated_at < cutoff,
                    )
                )
            ).fetchall()
        ]
        je_del = 0
        if old_job_ids:
            je_del = conn.execute(
                delete(job_events).where(job_events.c.job_id.in_(old_job_ids))
            ).rowcount or 0
    return {
        "refresh_tokens": int(rt_del),
        "email_verifications": int(ev_del),
        "job_events": int(je_del),
    }


# ------------------------------------------------------------------ Email Verifications
def create_email_verification(
    email: str,
    purpose: str,
    code_hash: str,
    ttl_seconds: int,
) -> dict[str, Any]:
    norm_email = email.strip().lower()
    ts = now()
    vid = new_id()
    expires_at = ts + max(60, int(ttl_seconds))
    with get_engine().begin() as conn:
        # Invalidate any previous unused codes for the same email & purpose
        conn.execute(
            update(email_verifications)
            .where(
                and_(
                    email_verifications.c.email == norm_email,
                    email_verifications.c.purpose == purpose,
                    email_verifications.c.used_at.is_(None),
                )
            )
            .values(used_at=ts)
        )
        conn.execute(
            insert(email_verifications).values(
                id=vid,
                email=norm_email,
                purpose=purpose,
                code_hash=code_hash,
                attempts=0,
                expires_at=expires_at,
                used_at=None,
                created_at=ts,
            )
        )
    return {"id": vid, "email": norm_email, "purpose": purpose, "expires_at": expires_at}


def verify_and_consume_email_code(
    email: str,
    purpose: str,
    code_hash: str,
    *,
    max_attempts: int = 5,
) -> tuple[bool, str]:
    norm_email = email.strip().lower()
    ts = now()
    with get_engine().begin() as conn:
        row = conn.execute(
            select(email_verifications)
            .where(
                and_(
                    email_verifications.c.email == norm_email,
                    email_verifications.c.purpose == purpose,
                    email_verifications.c.used_at.is_(None),
                )
            )
            .order_by(email_verifications.c.created_at.desc())
            .limit(1)
        ).fetchone()
        if not row:
            return False, "请先获取邮箱验证码"
        rec = dict(row._mapping)
        if float(rec["expires_at"]) < ts:
            conn.execute(
                update(email_verifications)
                .where(email_verifications.c.id == rec["id"])
                .values(used_at=ts)
            )
            return False, "验证码已过期，请重新发送"
        attempts = int(rec["attempts"] or 0)
        if attempts >= max_attempts:
            conn.execute(
                update(email_verifications)
                .where(email_verifications.c.id == rec["id"])
                .values(used_at=ts)
            )
            return False, "验证码错误次数过多，已作废，请重新发送"
        if not hmac.compare_digest(str(rec["code_hash"]), code_hash):
            new_attempts = attempts + 1
            upd: dict[str, Any] = {"attempts": new_attempts}
            if new_attempts >= max_attempts:
                upd["used_at"] = ts
            conn.execute(
                update(email_verifications)
                .where(email_verifications.c.id == rec["id"])
                .values(**upd)
            )
            if new_attempts >= max_attempts:
                return False, "验证码错误次数过多，已作废，请重新发送"
            return False, f"验证码不正确（剩余 {max_attempts - new_attempts} 次机会）"
        conn.execute(
            update(email_verifications)
            .where(email_verifications.c.id == rec["id"])
            .values(used_at=ts)
        )
        return True, ""


# ------------------------------------------------------------------ Dynamic System Settings
def get_system_settings() -> dict[str, Any]:
    with get_engine().connect() as conn:
        rows = conn.execute(select(system_settings)).fetchall()
    out: dict[str, Any] = {}
    for r in rows:
        out[str(r._mapping["key"])] = _loads(r._mapping["value"], r._mapping["value"])
    return out


def get_system_setting(key: str, default: Any = None) -> Any:
    with get_engine().connect() as conn:
        r = conn.execute(
            select(system_settings.c.value).where(system_settings.c.key == key)
        ).fetchone()
    if not r:
        return default
    return _loads(r[0], r[0])


def upsert_system_settings(updates: dict[str, Any], updated_by: str = "") -> dict[str, Any]:
    ts = now()
    with get_engine().begin() as conn:
        for k, v in updates.items():
            encoded = json.dumps(v, ensure_ascii=False)
            exists = conn.execute(
                select(system_settings.c.key).where(system_settings.c.key == k)
            ).fetchone()
            if exists:
                conn.execute(
                    update(system_settings)
                    .where(system_settings.c.key == k)
                    .values(value=encoded, updated_by=updated_by, updated_at=ts)
                )
            else:
                conn.execute(
                    insert(system_settings).values(
                        key=k, value=encoded, updated_by=updated_by, updated_at=ts
                    )
                )
    return get_system_settings()
