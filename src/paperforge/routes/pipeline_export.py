from __future__ import annotations

import json
import logging
import re
import secrets
import time
from io import BytesIO
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.exc import IntegrityError

from .. import (
    __version__,
    auth,
    billing,
    consistency,
    crypto,
    docprofiles,
    exporter,
    llm,
    mailer,
    orchestrator,
    prompts,
    ratelimit,
    runner,
    scholar,
    storage,
    templates,
)
from ..blob import blob_store
from ..config import (
    DEGREE_PROFILES,
    DOC_TYPES,
    STAGES,
    get_admin_bootstrap,
    get_email_code_ttl_seconds,
    get_platform_llm_config,
    is_web_mode,
    llm_ready,
    masked_config,
    sanitize_filename,
    save_config,
    smtp_ready,
)
from ..docs_io import read_document, summarize_material
from ..event_bus import event_bus
from ..models import (
    AdminCreditAdjustPayload,
    AdminSettingsUpdatePayload,
    AdminUserStatusPayload,
    ApiTokenCreatePayload,
    ChangePasswordPayload,
    EditSubmitPayload,
    EstimatePayload,
    LLMTestPayload,
    LiteratureSubmitPayload,
    LoginPayload,
    MergePayload,
    ProjectCreate,
    ProjectPatch,
    RedeemCodeCreatePayload,
    RedeemCodeUsePayload,
    ReferenceCreate,
    ReferencePatchPayload,
    RegisterPayload,
    ResearchPlan,
    ResetPasswordPayload,
    ReviewReport,
    SectionContinuePayload,
    SectionPatch,
    SectionPolishPayload,
    SendCodePayload,
    UserLLMConfigPayload,
)
from .deps import _ensure_not_running, ok

import threading

router = APIRouter()
_EXPORT_LOCKS_GUARD = threading.Lock()
_EXPORT_LOCKS: dict[str, threading.Lock] = {}


def _get_export_lock(pid: str) -> threading.Lock:
    with _EXPORT_LOCKS_GUARD:
        lock = _EXPORT_LOCKS.get(pid)
        if lock is None:
            lock = threading.Lock()
            _EXPORT_LOCKS[pid] = lock
        return lock

# ================================================================== Pipeline protocol (Mode B)
@router.get("/api/v1/pipeline/stages")
def pipeline_stages():
    return ok([{"key": k, **prompts.role_info(k)} for k in STAGES])


@router.get("/api/v1/projects/{pid}/pipeline")
def pipeline_manifest(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(orchestrator.pipeline_manifest(pid))


@router.get("/api/v1/projects/{pid}/stages/{stage}/prompt")
def stage_prompt(
    pid: str,
    stage: str,
    group_size: int = Query(2, ge=1, le=6),
    only_empty: bool = False,
    mode: str = Query("agent"),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    if stage not in STAGES:
        raise HTTPException(404, "未知阶段")
    prompt_mode = "manual" if mode == "manual" else "agent"
    return ok(orchestrator.stage_prompt(pid, stage, group_size=group_size, only_empty=only_empty, mode=prompt_mode))


@router.get("/api/v1/projects/{pid}/tasks")
def get_write_tasks(
    pid: str,
    group_size: int = Query(2, ge=1, le=6),
    only_empty: bool = False,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    tasks = orchestrator.build_tasks(pid, group_size=group_size, only_empty=only_empty)
    return ok({"count": len(tasks), "tasks": tasks})


@router.post("/api/v1/projects/{pid}/merge")
def merge_write_results(
    pid: str,
    body: MergePayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    _ensure_not_running(pid)
    results = [body.results] if isinstance(body.results, str) else body.results
    res = orchestrator.merge_results(pid, [str(r) for r in results], body.auto_fix_terms)
    storage.log_activity(pid, "write", "external-agent", "merge", f"合并回填 {res['filled']} 个章节")
    return ok(res)


@router.post("/api/v1/projects/{pid}/stages/{stage}/submit")
async def stage_submit(
    pid: str,
    stage: str,
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    _ensure_not_running(pid)
    if stage == "plan":
        ResearchPlan.model_validate(orchestrator._sanitize_plan_dict(payload))
        res = orchestrator.apply_plan(pid, payload)
    elif stage == "literature":
        body = LiteratureSubmitPayload.model_validate(payload)
        res = await orchestrator.run_literature_search(
            pid, body.queries, limit=body.limit, respect_user_selection=body.respect_user_selection,
            keep_criteria=body.keep_criteria, drop_criteria=body.drop_criteria,
        )
    elif stage == "write":
        body = MergePayload.model_validate(payload)
        results = [body.results] if isinstance(body.results, str) else body.results
        res = orchestrator.merge_results(pid, [str(r) for r in results], body.auto_fix_terms)
    elif stage == "review":
        ReviewReport.model_validate({**payload, "issues": [
            {**i, "severity": i.get("severity") if i.get("severity") in ("error", "warning", "info") else "warning"}
            for i in payload.get("issues") or [] if isinstance(i, dict)
        ]})
        res = orchestrator.apply_review(pid, payload)
    elif stage == "edit":
        body = EditSubmitPayload.model_validate(payload)
        res = orchestrator.apply_edit(
            pid, body.sections,
            body.abstract.model_dump() if body.abstract else None,
            body.auto_fix_terms,
        )
    else:
        raise HTTPException(404, "未知阶段")
    storage.log_activity(pid, stage, "external-agent", "submit", f"提交 {stage} 阶段结果")
    return ok(res)


# ================================================================== Quality tools
@router.get("/api/v1/projects/{pid}/quality")
def quality(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(orchestrator.quality_check(pid))


@router.post("/api/v1/projects/{pid}/fix-terms")
def fix_terms(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(consistency.fix_terms(pid))


@router.post("/api/v1/projects/{pid}/renumber")
def renumber(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(orchestrator.finalize_text(pid, auto_fix_terms=False))


# ================================================================== Built-in agents (Mode A)
@router.post("/api/v1/projects/{pid}/run")
async def run_agents(
    pid: str,
    payload: dict[str, Any] = Body(default={}),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    stages = payload.get("stages") or list(STAGES)
    job = await runner.start_job(pid, [str(s) for s in stages], payload.get("options") or {}, user_id=user.id)
    return ok(job)


@router.get("/api/v1/projects/{pid}/run")
def run_status(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(runner.get_job(pid))


@router.post("/api/v1/projects/{pid}/run/cancel")
async def run_cancel(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok({"cancelled": await runner.cancel_job(pid)})


@router.get("/api/v1/projects/{pid}/run/events")
async def run_events(
    pid: str,
    after: int = -1,
    job_id: str | None = None,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    job = runner.get_job_by_id(job_id) if job_id else runner.get_job(pid)
    if not job or str(job.get("project_id")) != pid:
        raise HTTPException(404, "当前没有运行记录")
    target_job_id = str(job["id"])

    async def gen():
        async for ev in event_bus.stream(target_job_id, after_seq=after):
            name = ev.get("event", "message")
            yield f"event: {name}\ndata: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
        yield "event: end\ndata: {}\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ================================================================== Export
@router.post("/api/v1/projects/{pid}/export")
def export(
    pid: str,
    payload: dict[str, Any] = Body(default={}),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if is_web_mode():
        ratelimit.check_rate_limit(f"export:{user.id}", 30, 3600)
    proj = auth.require_project_access(pid, user)
    sections = storage.list_sections(pid)
    if not any((s.get("content") or "").strip() for s in sections):
        raise HTTPException(400, "正文尚未生成，无法导出")
    fmt = str(payload.get("format") or "docx").lower()
    refs = storage.list_references(pid, selected_only=True)
    owner = str(proj.get("user_id") or user.id)
    req_tpl = str(payload.get("template") or "").strip()
    available = templates.load_templates(user_id=owner)
    if req_tpl and req_tpl not in available:
        raise HTTPException(400, f"排版模板「{req_tpl}」不存在或已被删除，请重新选择")
    effective_tpl_name = req_tpl or str(proj.get("school_template") or "通用")
    # Only persist project template when user explicitly passes set_default=true
    if req_tpl and payload.get("set_default"):
        storage.update_project(pid, {"school_template": req_tpl})
        proj = storage.get_project(pid) or proj
    eff_proj = {**proj, "school_template": effective_tpl_name}

    with _get_export_lock(pid):
        latest_proj = storage.get_project(pid) or proj
        meta = dict(latest_proj.get("meta") or {})
        history = list(meta.get("export_history") or [])
        chk = consistency.check_consistency(eff_proj, sections, refs)
        next_ver = (max((int(h.get("version") or 0) for h in history), default=0)) + 1
        export_id = storage.new_id()
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
        ext = "zip" if fmt == "md_zip" else fmt
        archived_name = f"{pid}_v{next_ver}_{stamp}_{export_id[:6]}.{ext}"
        archived_path = blob_store.target_path("exports", owner, pid, archived_name)
        latest_path = blob_store.target_path("exports", owner, pid, f"{pid}.{ext}")

        if fmt == "md":
            exporter.build_markdown(eff_proj, sections, refs, out_path=archived_path, user_id=owner)
            latest_path.write_bytes(archived_path.read_bytes())
            missing_figs: list[str] = list(getattr(exporter, "LAST_MISSING_FIGURES", []))
        elif fmt == "md_zip":
            exporter.build_markdown_zip(eff_proj, sections, refs, out_path=archived_path, user_id=owner)
            latest_path.write_bytes(archived_path.read_bytes())
            missing_figs = list(getattr(exporter, "LAST_MISSING_FIGURES", []))
        elif fmt == "docx":
            exporter.build_docx(eff_proj, sections, refs, template_name=effective_tpl_name, out_path=archived_path, user_id=owner)
            latest_path.write_bytes(archived_path.read_bytes())
            missing_figs = list(getattr(exporter, "LAST_MISSING_FIGURES", []))
        else:
            raise HTTPException(400, "format 仅支持 docx / md / md_zip")

        dl_url = f"/api/v1/projects/{pid}/export/download?format={fmt}&version_id={export_id}"
        total_chars = sum(consistency.count_chars(s.get("content") or "") for s in sections)
        entry = {
            "id": export_id,
            "version": next_ver,
            "format": fmt,
            "template": effective_tpl_name,
            "stored": archived_name,
            "filename": f"{sanitize_filename(proj.get('title') or '论文', 'paper')}_v{next_ver}.{ext}",
            "size": archived_path.stat().st_size,
            "chars": total_chars,
            "references": len(refs),
            "is_draft": not bool(chk.get("can_export")),
            "created_at": time.time(),
            "download": dl_url,
        }
        history.insert(0, entry)
        kept_history = history[:20]
        pruned_history = history[20:]
        for old_item in pruned_history:
            old_stored = str(old_item.get("stored") or "").strip()
            if old_stored:
                try:
                    blob_store.target_path("exports", owner, pid, old_stored, create=False).unlink(missing_ok=True)
                except Exception:
                    pass
        storage.update_project_meta(pid, {"export_history": kept_history})

    return ok({
        "format": fmt,
        "export_id": export_id,
        "version": next_ver,
        "template_used": effective_tpl_name,
        "size": entry["size"],
        "download": dl_url,
        "chars": total_chars,
        "references": len(refs),
        "can_export": bool(chk.get("can_export")),
        "warnings": [i["detail"] for i in chk.get("issues", []) if i.get("severity") == "error"],
        "missing_figures": missing_figs,
        "delivery_checklist": chk.get("delivery_checklist") or {},
        "export_history": kept_history,
    })


@router.get("/api/v1/projects/{pid}/export/download")
def export_download(
    pid: str,
    format: str = "docx",
    version_id: str | None = None,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = auth.require_project_access(pid, user)
    fmt = format if format in ("md", "md_zip", "docx") else "docx"
    ext = "zip" if fmt == "md_zip" else fmt
    owner = str(proj.get("user_id") or user.id)
    filename = f"{sanitize_filename(proj.get('title') or '论文', 'paper')}.{ext}"
    stored_name = f"{pid}.{ext}"
    if version_id:
        history = list((proj.get("meta") or {}).get("export_history") or [])
        hit = next((h for h in history if str(h.get("id")) == version_id), None)
        if not hit:
            raise HTTPException(404, "指定的历史导出版本不存在或已被清理")
        stored_name = str(hit.get("stored") or stored_name)
        fmt = str(hit.get("format") or fmt)
        if fmt not in ("md", "md_zip", "docx"):
            fmt = "docx"
        filename = str(hit.get("filename") or filename)
    path = blob_store.resolve_existing("exports", owner, pid, stored_name)
    if not path:
        raise HTTPException(404, "请先导出")
    if fmt == "md":
        media = "text/markdown; charset=utf-8"
    elif fmt == "md_zip":
        media = "application/zip"
    else:
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(str(path), media_type=media, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
    })


