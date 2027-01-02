from __future__ import annotations

import re
from io import BytesIO
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from .. import (
    auth,
    billing,
    llm,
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
    STAGES,
    is_web_mode,
    llm_ready,
)
from ..docs_io import read_document, summarize_material
from ..models import (
    EstimatePayload,
    ProjectCreate,
    ProjectPatch,
    ReferenceCreate,
    ReferencePatchPayload,
    SectionContinuePayload,
    SectionPatch,
    SectionPolishPayload,
)
from .deps import (
    MAX_FIGURE_BYTES, MAX_MATERIAL_CHARS, MAX_REF_IMPORT_BYTES, MAX_TEMPLATE_DOCX_BYTES,
    MAX_UPLOAD_BYTES, _insert_parsed_refs, _merge_material_preserving_head,
    _read_upload_limited, _sanitize_web_error, ok,
)

router = APIRouter()

# ================================================================== Templates
@router.post("/api/v1/templates/extract-docx")
async def extract_template_docx(
    file: UploadFile = File(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if is_web_mode():
        ratelimit.check_rate_limit(f"tpl_extract:{user.id}", 20, 3600)
    name = file.filename or "template.docx"
    if not re.search(r"\.docx$", name, re.I):
        raise HTTPException(400, "仅支持上传 .docx 样例文档")
    data = await _read_upload_limited(file, MAX_TEMPLATE_DOCX_BYTES, "样例文档过大（上限 10MB）")
    stem = re.sub(r"\.docx$", "", name, flags=re.I)[:30]
    try:
        tpl = templates.extract_template_from_docx(data, name=f"{stem}提取模板")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"解析 .docx 模板失败：{exc}") from exc
    return ok(tpl)
@router.get("/api/v1/templates")
def list_templates(user: auth.AuthUser = Depends(auth.get_current_user)):
    return ok(templates.list_templates(user_id=user.id))


@router.post("/api/v1/templates")
def save_template(
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    return ok(templates.save_template(payload, user_id=user.id))


@router.delete("/api/v1/templates/{name}")
def delete_template(name: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    return ok({"deleted": templates.delete_template(name, user_id=user.id)})


# ================================================================== Projects
@router.get("/api/v1/projects")
def list_projects(
    q: str = Query("", max_length=120),
    doc_type: str = Query("", max_length=60),
    status: str = Query("", max_length=40),
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    paginated: bool = False,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    uid = user.id if is_web_mode() else None
    items = storage.list_projects(limit=limit, user_id=uid, offset=offset, query=q, doc_type=doc_type, status=status)
    if paginated:
        total = storage.count_projects(user_id=uid, query=q, doc_type=doc_type, status=status)
        return ok({"items": items, "total": total, "offset": offset, "limit": limit})
    return ok(items)


@router.post("/api/v1/projects")
def create_project(
    body: ProjectCreate,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = storage.create_project(body.model_dump(), user_id=user.id)
    storage.log_activity(proj["id"], "project", user.username, "create", proj["title"])
    return ok(proj)


@router.get("/api/v1/projects/{pid}")
def get_project(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    proj = auth.require_project_access(pid, user)
    secs = storage.list_sections(pid)
    meta = dict(proj.get("meta") or {})
    meta_changed = False
    if isinstance(meta.get("truncated_drafts"), dict):
        meta["truncated_drafts"] = orchestrator.normalize_truncated_drafts(meta.get("truncated_drafts"), secs)
        meta_changed = True
    elif isinstance(meta.get("truncated_drafts"), list):
        norm_t = orchestrator.normalize_truncated_drafts(meta.get("truncated_drafts"), secs)
        if norm_t != meta.get("truncated_drafts"):
            meta["truncated_drafts"] = norm_t
            meta_changed = True
    if isinstance(meta.get("pending_drafts"), list):
        norm_p = orchestrator.normalize_pending_drafts(meta.get("pending_drafts"))
        if norm_p != meta.get("pending_drafts"):
            meta["pending_drafts"] = norm_p
            meta_changed = True
    if meta_changed:
        storage.update_project_meta(pid, {
            k: meta[k] for k in ("truncated_drafts", "pending_drafts") if k in meta
        })
        proj = {**proj, "meta": meta}
    return ok({
        "project": proj,
        "sections": secs,
        "references": storage.list_references(pid),
        "uploads": storage.list_uploads(pid),
        "manifest": orchestrator.pipeline_manifest(pid, is_admin=(user.role == "admin")),
        "job": runner.sanitize_job_for_client(runner.get_job(pid)),
    })


@router.patch("/api/v1/projects/{pid}")
def patch_project(
    pid: str,
    body: ProjectPatch,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = auth.require_project_access(pid, user)
    patch = body.model_dump(exclude_none=True)
    doc_fields = patch.pop("doc_fields", None)
    abstract = patch.pop("abstract", None)
    meta = dict(proj.get("meta") or {})
    meta_dirty = False
    if doc_fields is not None:
        meta["doc_fields"] = doc_fields
        meta_dirty = True
    if abstract is not None:
        meta["abstract"] = abstract
        meta_dirty = True

    substantive_changed = any(
        k in patch and patch[k] != proj.get(k)
        for k in ("title", "doc_type", "degree", "words", "material")
    )
    if substantive_changed:
        meta["review_stale"] = True
        meta["edit_stale"] = True
        meta_dirty = True
        if proj.get("status") == "ready":
            secs = storage.list_sections(pid)
            has_body = any((s.get("content") or "").strip() for s in secs)
            patch["status"] = "written" if has_body else ("planned" if secs else "draft")
    if meta_dirty:
        patch["meta"] = meta
    return ok(storage.update_project(pid, patch))


@router.delete("/api/v1/projects/{pid}")
async def delete_project(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    proj = auth.require_project_access(pid, user)
    await runner.cancel_job(pid)
    owner = str(proj.get("user_id") or user.id)
    deleted = storage.delete_project(pid, user_id=user.id if is_web_mode() else None)
    if deleted:
        blob_store.delete_project_files(owner, pid)
    return ok({"deleted": deleted})


@router.post("/api/v1/projects/{pid}/uploads")
async def upload_material(
    pid: str,
    file: UploadFile = File(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if is_web_mode():
        ratelimit.check_rate_limit(f"upload:{user.id}", 20, 3600)
    proj = auth.require_project_access(pid, user)
    name = file.filename or "upload.txt"
    ext_m = re.search(r"\.(docx|pdf|txt|md)$", name, re.I)
    if not ext_m:
        raise HTTPException(400, "仅支持 .docx / .pdf / .txt / .md")
    data = await _read_upload_limited(file, MAX_UPLOAD_BYTES, "文件过大（上限 20MB）")
    # Use ID-only safe filename so very long ASCII/CJK names never lose extension or hit OS byte limits
    ext = ext_m.group(1).lower()
    stored = f"{storage.new_id()}.{ext}"
    owner = str(proj.get("user_id") or user.id)
    path = blob_store.save_bytes("uploads", owner, pid, stored, data)
    try:
        text = read_document(path)
    except Exception:  # noqa: BLE001
        path.unlink(missing_ok=True)
        friendly = {
            "docx": "无法解析该 Word 文档：文件可能已损坏、受密码保护或并非标准 .docx 格式（请用 Word/WPS 重新另存为 .docx 或 .txt 后重试）",
            "pdf": "无法解析该 PDF 文件：文件可能已损坏或受密码保护（请导出为可复制文本的 PDF 后重试）",
        }.get(ext, f"无法读取该 .{ext} 文件：请检查文件完整性与 UTF-8 / GBK 编码后重试")
        raise HTTPException(400, friendly)
    raw_chars = len(text)
    rec = storage.add_upload(pid, name[:200], stored, len(data), raw_chars)
    block = summarize_material(text, 3000)
    merged_chars = len(block)
    summarized = raw_chars > merged_chars and merged_chars > 0
    merged_ok = False
    truncated = False
    warning = ""
    if block:
        merged, truncated = _merge_material_preserving_head(
            str(proj.get("material") or ""),
            f"【来自上传文件：{name[:120]}】\n{block}",
            MAX_MATERIAL_CHARS,
        )
        storage.update_project(pid, {"material": merged})
        merged_ok = True
        if truncated:
            warning = f"原文件共 {raw_chars} 字（原件已保留），合并后超出素材框上限，已保留开头背景与最新内容，中间部分省略"
        elif summarized:
            warning = f"原文件解析共 {raw_chars} 字（原件已完整保留），已自动提炼首尾与结构要点 {merged_chars} 字并入研究素材"
    else:
        warning = "未提取到文字（可能是扫描件或纯图片 PDF），请改用可复制文本版或先做 OCR"
    return ok({
        **rec,
        "excerpt": text[:300],
        "raw_chars": raw_chars,
        "merged_chars": merged_chars,
        "summarized": summarized,
        "merged": merged_ok,
        "truncated": truncated,
        "warning": warning,
    })


@router.get("/api/v1/projects/{pid}/activities")
def list_activities(
    pid: str,
    limit: int = 300,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    return ok(storage.list_activities(pid, limit))


@router.post("/api/v1/projects/{pid}/activities")
def log_activity(
    pid: str,
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    return ok(storage.log_activity(
        pid, str(payload.get("stage", "")), str(payload.get("actor", "external-agent")),
        str(payload.get("action", "")), str(payload.get("detail", "")), payload.get("payload") or {},
    ))


# ================================================================== Literature
@router.post("/api/v1/search")
async def search(
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if is_web_mode():
        ratelimit.check_rate_limit(f"search:{user.id}", 30, 60)
    q = str(payload.get("query") or "").strip()
    if not q:
        raise HTTPException(400, "请输入检索词")

    def _year(key: str) -> int | None:
        try:
            y = int(payload.get(key) or 0)
        except (TypeError, ValueError):
            return None
        return y if 1900 <= y <= 2100 else None

    kind = payload.get("kind") if payload.get("kind") in ("journal", "thesis") else None
    result = await scholar.search_all_with_meta(
        q, limit=max(5, min(int(payload.get("limit") or 20), 60)),
        lang=payload.get("lang"), year_from=_year("year_from"), year_to=_year("year_to"), kind=kind,
    )
    return ok({
        "query": q,
        "count": len(result["items"]),
        "items": result["items"],
        "sources": result["sources"],
    })


@router.get("/api/v1/projects/{pid}/references")
def list_refs(
    pid: str,
    selected_only: bool = False,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    return ok(storage.list_references(pid, selected_only))


@router.post("/api/v1/projects/{pid}/references")
def add_refs(
    pid: str,
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    items = payload.get("items") if isinstance(payload.get("items"), list) else [payload]
    # Validate the entire batch BEFORE writing anything (prevents partial writes on 400/422)
    validated: list[dict[str, Any]] = []
    for idx, raw in enumerate(items, 1):
        try:
            ref = ReferenceCreate.model_validate(raw).model_dump()
        except Exception as exc:
            raise HTTPException(400, f"第 {idx} 条文献格式不合法，整批未入库：{exc}") from exc
        if "doi" in ref and ref["doi"]:
            ref["doi"] = scholar._norm_doi(ref["doi"])
        if "issue" in ref and ref["issue"]:
            ref["issue"] = scholar._norm_issue(ref["issue"])
        validated.append(ref)
    added, with_abs, updated = _insert_parsed_refs(pid, validated)
    if added or updated:
        storage.update_project_meta(pid, {"review_stale": True})
    return ok({"added": len(added), "updated": updated, "with_abstract": with_abs, "items": added})


@router.post("/api/v1/projects/{pid}/references/paste")
def paste_refs(
    pid: str,
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    fmt, parsed, ignored_lines = scholar.parse_references_import_report(
        str(payload.get("text") or ""),
        origin=str(payload.get("origin") or "paste"),
    )
    if not parsed:
        hint = f"（已忽略 {ignored_lines} 条无效格式行）" if ignored_lines else ""
        raise HTTPException(
            400,
            f"未能解析出有效文献条目{hint}，请确认粘贴的是知网导出（RefWorks / NoteExpress / EndNote / RIS / BibTeX）或 GB/T 7714 规范题录",
        )
    added, with_abs, updated = _insert_parsed_refs(pid, parsed)
    storage.log_activity(pid, "literature", user.username, "paste_refs", f"{fmt} (+{len(added)}, 补全{updated})")
    return ok({
        "format": fmt,
        "parsed": len(parsed),
        "added": len(added),
        "updated": updated,
        "with_abstract": with_abs,
        "ignored_lines": ignored_lines,
        "items": added,
    })


@router.post("/api/v1/projects/{pid}/references/import-file")
async def import_refs_file(
    pid: str,
    file: UploadFile = File(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if is_web_mode():
        ratelimit.check_rate_limit(f"import_ref:{user.id}", 30, 3600)
    auth.require_project_access(pid, user)
    name = file.filename or "cnki_export.txt"
    if not re.search(r"\.(txt|ris|enw|bib|net|ciw)$", name, re.I):
        raise HTTPException(400, "仅支持知网/文献管理器导出的 .txt / .ris / .enw / .bib / .net / .ciw 文件")
    data = await _read_upload_limited(file, MAX_REF_IMPORT_BYTES, "题录文件过大（上限 2MB）")
    text = scholar.decode_reference_bytes(data)
    fmt, parsed, ignored_lines = scholar.parse_references_import_report(text, origin="cnki")
    if not parsed:
        hint = f"（已忽略 {ignored_lines} 条无效格式行）" if ignored_lines else ""
        raise HTTPException(
            400,
            f"未能从「{name}」解析出有效文献条目{hint}，请确认是知网 RefWorks / NoteExpress / EndNote / RIS / BibTeX / GB/T 7714 导出文件",
        )
    added, with_abs, updated = _insert_parsed_refs(pid, parsed)
    storage.log_activity(pid, "literature", user.username, "import_file", f"{name} ({fmt}, +{len(added)}, 补全{updated})")
    return ok({
        "filename": name,
        "format": fmt,
        "parsed": len(parsed),
        "added": len(added),
        "updated": updated,
        "with_abstract": with_abs,
        "ignored_lines": ignored_lines,
        "items": added,
    })


@router.get("/api/v1/projects/{pid}/references/gbt7714")
def export_refs_gbt7714(
    pid: str,
    selected_only: bool = True,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    refs = storage.list_references(pid, selected_only=selected_only)
    items = []
    lines = []
    for idx, r in enumerate(refs, 1):
        cit = scholar.format_gbt7714(r, idx)
        warns = scholar.audit_reference_gbt7714(r)
        lines.append(cit)
        items.append({
            "id": r["id"],
            "index": idx,
            "citation": cit,
            "warnings": warns,
        })
    return ok({
        "count": len(lines),
        "text": "\n".join(lines),
        "items": items,
    })


@router.put("/api/v1/projects/{pid}/references/order")
def reorder_refs(
    pid: str,
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    old_sel = [r["id"] for r in storage.list_references(pid, selected_only=True)]
    ids = [str(x) for x in payload.get("ids") or []]
    res = storage.reorder_references(pid, ids)
    new_sel = [r["id"] for r in res if r.get("selected")]
    orchestrator.sync_citations_after_ref_change(pid, old_sel, new_sel)
    return ok(res)


@router.patch("/api/v1/references/{rid}")
def patch_ref(
    rid: str,
    body: ReferencePatchPayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_reference_access(rid, user)
    pid = storage.get_reference_project_id(rid)
    old_sel = [r["id"] for r in storage.list_references(pid, selected_only=True)] if pid else []
    patch = body.model_dump(exclude_none=True)
    if "doi" in patch:
        patch["doi"] = scholar._norm_doi(patch["doi"])
    if "issue" in patch:
        patch["issue"] = scholar._norm_issue(patch["issue"])
    if "title" in patch and "lang" not in patch:
        patch["lang"] = "zh" if re.search(r"[\u4e00-\u9fa5]", patch["title"]) else "en"
    updated = storage.update_reference(rid, patch)
    if not updated:
        raise HTTPException(404, "文献不存在")
    if pid and "selected" in patch:
        new_sel = [r["id"] for r in storage.list_references(pid, selected_only=True)]
        orchestrator.sync_citations_after_ref_change(pid, old_sel, new_sel)
    elif pid:
        storage.update_project_meta(pid, {"review_stale": True})
    return ok(updated)


@router.delete("/api/v1/references/{rid}")
def delete_ref(rid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_reference_access(rid, user)
    pid = storage.get_reference_project_id(rid)
    old_sel = [r["id"] for r in storage.list_references(pid, selected_only=True)] if pid else []
    deleted = storage.delete_reference(rid)
    if deleted and pid:
        new_sel = [r["id"] for r in storage.list_references(pid, selected_only=True)]
        orchestrator.sync_citations_after_ref_change(pid, old_sel, new_sel)
    return ok({"deleted": deleted})


# ================================================================== Outline & sections
@router.post("/api/v1/projects/{pid}/outline/default")
def default_outline(
    pid: str,
    payload: dict[str, Any] = Body(default={}),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    confirm = bool((payload or {}).get("confirm", False))
    try:
        return ok(orchestrator.apply_default_outline(pid, confirm=confirm))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/api/v1/projects/{pid}/outline/restore")
def restore_outline(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(orchestrator.restore_outline_backup(pid))


@router.post("/api/v1/projects/{pid}/outline/orphans/restore")
def restore_orphans(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(orchestrator.restore_orphaned_sections(pid))


@router.delete("/api/v1/projects/{pid}/outline/orphans")
def clear_orphans(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    storage.update_project_meta(pid, {"orphaned_sections": []})
    return ok({"cleared": True})


@router.put("/api/v1/projects/{pid}/outline")
def save_outline(
    pid: str,
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = auth.require_project_access(pid, user)
    nodes = payload.get("outline") or []
    confirm_delete = bool(payload.get("confirm_delete", False))
    if not isinstance(nodes, list) or not nodes:
        raise HTTPException(400, "大纲不能为空")
    existing_list = storage.list_sections(pid)
    current = {s["id"]: s for s in existing_list}
    used_ids: set[str] = set()
    clean = []
    for n in nodes:
        heading = str(n.get("heading") or "").strip()
        if not heading:
            continue
        req_id = str(n.get("id") or "").strip()
        prev = None
        if req_id and req_id in current and req_id not in used_ids:
            prev = current[req_id]
        elif not req_id:
            nh = orchestrator.norm_heading(heading)
            prev = next(
                (s for s in existing_list if s["id"] not in used_ids and orchestrator.norm_heading(s["heading"]) == nh),
                None,
            )
        if prev is not None:
            used_ids.add(prev["id"])
        clean.append({
            "id": prev["id"] if prev is not None else storage.new_id(),
            "level": max(1, min(4, int(n.get("level") or 1))),
            "heading": heading[:120],
            "target_words": max(100, min(10000, int(n.get("target_words") or n.get("words") or 600))),
            "intent": str(n.get("intent") or ((prev or {}).get("intent") or "")),
            "content": (prev or {}).get("content", ""),
        })
    if not clean:
        raise HTTPException(400, "大纲不能为空")

    dropped_written = [
        s for s in existing_list
        if s["id"] not in used_ids and (s.get("content") or "").strip()
    ]
    if dropped_written and not confirm_delete:
        names = "、".join(s["heading"] for s in dropped_written[:6])
        raise HTTPException(
            409,
            f"本次保存将移除 {len(dropped_written)} 个已含正文的章节：{names}。请确认后继续（系统会自动备份）。",
        )
    if dropped_written:
        orchestrator._backup_outline(pid, existing_list, reason="before_outline_delete")
        meta = dict(proj.get("meta") or {})
        orphans = list(meta.get("orphaned_sections") or [])
        orphan_ids = {str(o.get("id") or "") for o in orphans}
        for s in dropped_written:
            if s["id"] not in orphan_ids:
                orphans.append(orchestrator._snapshot_sections_payload([s])[0])
        storage.update_project_meta(pid, {"orphaned_sections": orphans[-30:], "review_stale": True, "edit_stale": True})
    else:
        storage.update_project_meta(pid, {"review_stale": True, "edit_stale": True})
    if proj.get("status") == "ready":
        storage.update_project(pid, {"status": "written"})
    return ok(storage.replace_sections(pid, clean))


@router.patch("/api/v1/sections/{sid}")
def patch_section(
    sid: str,
    body: SectionPatch,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    _sec, proj = auth.require_section_access(sid, user)
    patch = body.model_dump(exclude_none=True)
    if "content" in patch and "status" not in patch:
        patch["status"] = "done" if patch["content"].strip() else "pending"
    updated = storage.update_section(sid, patch, snapshot_reason="manual")
    if "content" in patch:
        pid = str(proj["id"])
        storage.update_project_meta(pid, {"review_stale": True, "edit_stale": True})
        if proj.get("status") == "ready":
            storage.update_project(pid, {"status": "written"})
    return ok(updated)


@router.get("/api/v1/sections/{sid}/revisions")
def list_section_revisions(
    sid: str,
    limit: int = Query(8, ge=1, le=20),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_section_access(sid, user)
    return ok(storage.list_section_revisions(sid, limit=limit))


@router.post("/api/v1/sections/{sid}/revisions/{rev_id}/restore")
def restore_section_revision(
    sid: str,
    rev_id: str,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    _sec, proj = auth.require_section_access(sid, user)
    pid = str(proj["id"])
    meta = dict(proj.get("meta") or {})
    snap_ref_ids = (meta.get("revision_ref_map") or {}).get(rev_id)
    restored = storage.restore_section_revision(sid, rev_id)
    if not restored:
        raise HTTPException(404, "历史版本不存在")
    # Re-map citations inside the restored snapshot against the current selected reference list
    if isinstance(snap_ref_ids, list):
        cur_ref_ids = [r["id"] for r in storage.list_references(pid, selected_only=True)]
        if snap_ref_ids != cur_ref_ids:
            c0 = str(restored.get("content") or "")
            c1 = orchestrator.remap_text_between_ref_lists(c0, snap_ref_ids, cur_ref_ids)
            if c1 != c0:
                restored = storage.update_section(sid, {"content": c1}, snapshot_reason=None) or restored
    storage.update_project_meta(pid, {"review_stale": True, "edit_stale": True})
    if proj.get("status") == "ready":
        storage.update_project(pid, {"status": "written"})
    return ok(restored)


@router.post("/api/v1/sections/{sid}/polish")
async def polish_section_excerpt(
    sid: str,
    body: SectionPolishPayload,
    request: Request,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    sec, proj = auth.require_section_access(sid, user)
    cfg, billing_mode = billing.resolve_effective_llm_config(user.id)
    auth.guard_llm_invocation(request, user, billing_mode=billing_mode)
    if is_web_mode():
        ratelimit.check_rate_limit(f"polish:{user.id}", 40, 3600)
        ratelimit.check_rate_limit(f"polish_ip:{ratelimit.client_ip(request)}", 80, 3600)
        if billing_mode == "platform" and user.role != "admin":
            ratelimit.check_rate_limit(f"platform_burst:{user.id}", 15, 60)
    if not llm_ready(cfg, stage="edit"):
        raise HTTPException(400, "尚未配置可用模型接口（edit 阶段），请先在右上角「模型设置」中配置或开启 BYOK")
    if billing_mode == "platform":
        billing.check_sufficient_credits(user.id, min_credits=1)
    refs = storage.list_references(str(proj["id"]), selected_only=True)
    brief = prompts.build_polish_prompt(
        proj,
        sec,
        body.selected_text,
        action=body.action,
        instruction=body.instruction,
        context_before=body.context_before,
        context_after=body.context_after,
        refs=refs,
    )
    try:
        client = llm.AsyncLLMClient(cfg)
        res = await client.chat(
            [{"role": "system", "content": brief["system"]}, {"role": "user", "content": brief["prompt"]}],
            stage="edit",
            temperature=0.45,
            max_tokens=min(4000, max(600, len(body.selected_text) * 3)),
        )
    except llm.LLMError as exc:
        raise HTTPException(502, _sanitize_web_error(exc)) from exc

    bal_after = billing.charge_usage(user.id, str(proj["id"]), "", "polish", res, billing_mode)
    credits_used = (
        billing.calculate_credits(res.model, res.prompt_tokens, res.completion_tokens)
        if billing_mode == "platform"
        else 0
    )
    finish_reason = str(res.finish_reason or "")
    return ok({
        "original": body.selected_text,
        "revised": res.content.strip(),
        "finish_reason": finish_reason,
        "truncated": finish_reason.lower() == "length",
        "model": billing.public_model_name(res.model, billing_mode=billing_mode, is_admin=(user.role == "admin")),
        "prompt_tokens": res.prompt_tokens,
        "completion_tokens": res.completion_tokens,
        "total_tokens": res.total_tokens,
        "credits_used": credits_used,
        "balance_after": bal_after,
    })


@router.post("/api/v1/sections/{sid}/continue")
async def continue_section_draft(
    sid: str,
    body: SectionContinuePayload,
    request: Request,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    sec, proj = auth.require_section_access(sid, user)
    cfg, billing_mode = billing.resolve_effective_llm_config(user.id)
    auth.guard_llm_invocation(request, user, billing_mode=billing_mode)
    if is_web_mode():
        ratelimit.check_rate_limit(f"continue:{user.id}", 20, 3600)
        ratelimit.check_rate_limit(f"continue_ip:{ratelimit.client_ip(request)}", 40, 3600)
        if billing_mode == "platform" and user.role != "admin":
            ratelimit.check_rate_limit(f"platform_burst:{user.id}", 10, 60)
    if not llm_ready(cfg, stage="write"):
        raise HTTPException(400, "尚未配置可用模型接口（write 阶段），请先在右上角「模型设置」中配置或开启 BYOK")
    if billing_mode == "platform":
        billing.check_sufficient_credits(user.id, min_credits=1)

    pid = str(proj["id"])
    all_secs = storage.list_sections(pid)
    meta = dict(proj.get("meta") or {})
    trunc_list = orchestrator.normalize_truncated_drafts(meta.get("truncated_drafts"), all_secs)
    matched_draft = next((d for d in trunc_list if body.draft_id and str(d.get("id")) == str(body.draft_id)), None)

    draft = (body.draft_text or (matched_draft.get("content") if matched_draft else "") or sec.get("content") or "").strip()
    if not draft:
        raise HTTPException(400, "没有可续写的草稿内容")

    # Resolve target section list preserving project outline order
    wanted_ids: list[str] = []
    if body.section_ids:
        wanted_ids = [str(x) for x in body.section_ids if str(x).strip()]
    elif matched_draft and matched_draft.get("section_ids"):
        wanted_ids = [str(x) for x in matched_draft["section_ids"] if str(x).strip()]
    if sid not in wanted_ids:
        wanted_ids.insert(0, sid)
    wanted_set = set(wanted_ids)
    target_sections = [s for s in all_secs if s["id"] in wanted_set]
    if not target_sections:
        target_sections = [sec]

    refs = storage.list_references(pid, selected_only=True)
    brief = prompts.build_continue_prompt(proj, sec, draft, refs=refs, sections=target_sections)
    word_budget = sum(int(s.get("target_words") or 800) for s in target_sections)
    max_tok = min(8000 if len(target_sections) > 1 else 6000, max(1200, word_budget * 2))
    try:
        client = llm.AsyncLLMClient(cfg)
        res = await client.chat(
            [{"role": "system", "content": brief["system"]}, {"role": "user", "content": brief["prompt"]}],
            stage="write",
            temperature=0.6,
            max_tokens=max_tok,
        )
    except llm.LLMError as exc:
        raise HTTPException(502, _sanitize_web_error(exc)) from exc

    bal_after = billing.charge_usage(user.id, pid, "", "continue", res, billing_mode)
    credits_used = (
        billing.calculate_credits(res.model, res.prompt_tokens, res.completion_tokens)
        if billing_mode == "platform"
        else 0
    )

    finish_reason = str(res.finish_reason or "").strip()
    raw_tail = str(res.content or "").strip()
    raw_tail = re.sub(r"^```(?:markdown|md)?\s*\n?", "", raw_tail, flags=re.I)
    raw_tail = re.sub(r"\n?```\s*$", "", raw_tail).strip()
    is_multi_hint = len(target_sections) > 1 or bool(orchestrator.split_markdown_sections(draft))
    tail = raw_tail if is_multi_hint else orchestrator.clean_body(raw_tail)
    merged = (draft.rstrip() + ("\n\n" if tail and not draft.endswith("\n") else "") + tail).strip()

    is_abnormal = llm.is_abnormal_finish_reason(finish_reason)
    empty_tail = not tail.strip()

    def _update_draft_entry(new_content: str, *, new_sec_ids: list[str] | None = None, new_reason: str = "") -> None:
        if not body.draft_id:
            return
        updated_list = []
        for d in trunc_list:
            if str(d.get("id")) == str(body.draft_id):
                nd = {**d, "content": new_content}
                if new_sec_ids is not None:
                    nd["section_ids"] = new_sec_ids
                    if new_sec_ids:
                        nd["section_id"] = new_sec_ids[0]
                    nd["headings"] = [s["heading"] for s in all_secs if s["id"] in set(new_sec_ids)]
                if new_reason:
                    nd["finish_reason"] = new_reason
                updated_list.append(nd)
            else:
                updated_list.append(d)
        storage.update_project_meta(pid, {"truncated_drafts": updated_list})

    def _remove_draft_entry() -> None:
        if not body.draft_id:
            return
        kept = [d for d in trunc_list if str(d.get("id")) != str(body.draft_id)]
        storage.update_project_meta(pid, {"truncated_drafts": kept})

    # P1-2: Never overwrite original manuscript or delete candidate draft if continuation fails/truncates again
    if is_abnormal or empty_tail:
        eff_fr = finish_reason or "empty"
        if body.draft_id and len(merged) >= len(draft):
            _update_draft_entry(merged, new_reason=eff_fr)
        return ok({
            "continued_text": tail,
            "merged_text": merged,
            "finish_reason": eff_fr,
            "truncated": True,
            "applied": False,
            "partial": False,
            "draft_kept": bool(body.draft_id),
            "updated_sections": [],
            "missing_headings": [],
            "credits_used": credits_used,
            "balance_after": bal_after,
        })

    # P1-3: Route multi-section continuations strictly by heading into each target section
    parsed_parts = orchestrator.split_markdown_sections(merged)
    is_multi = len(target_sections) > 1 or len(parsed_parts) > 1
    if is_multi:
        allowed_ids = [s["id"] for s in target_sections]
        if body.apply:
            rep = orchestrator.merge_results(pid, [merged], allowed_section_ids=allowed_ids)
            filled_ids = set(rep.get("filled_ids") or [])
            missing_secs = [s for s in target_sections if s["id"] not in filled_ids]
            if missing_secs:
                _update_draft_entry(merged, new_sec_ids=[s["id"] for s in missing_secs], new_reason="partial")
                return ok({
                    "continued_text": tail,
                    "merged_text": merged,
                    "finish_reason": finish_reason or "stop",
                    "truncated": False,
                    "applied": False,
                    "partial": True,
                    "draft_kept": bool(body.draft_id),
                    "updated_sections": rep.get("detail") or [],
                    "missing_headings": [s["heading"] for s in missing_secs],
                    "credits_used": credits_used,
                    "balance_after": bal_after,
                })
            _remove_draft_entry()
            return ok({
                "continued_text": tail,
                "merged_text": merged,
                "finish_reason": finish_reason or "stop",
                "truncated": False,
                "applied": True,
                "partial": False,
                "draft_kept": False,
                "updated_sections": rep.get("detail") or [],
                "missing_headings": [],
                "credits_used": credits_used,
                "balance_after": bal_after,
            })

        # Preview-only mode (apply=False): map split parts without modifying DB
        mapped_preview = []
        for h, b in parsed_parts:
            hit, _amb = orchestrator.match_section_ex(h, target_sections)
            if hit:
                mapped_preview.append({"id": hit["id"], "heading": hit["heading"], "content": orchestrator.clean_body(b)})
        return ok({
            "continued_text": tail,
            "merged_text": merged,
            "finish_reason": finish_reason or "stop",
            "truncated": False,
            "applied": False,
            "partial": len(mapped_preview) < len(target_sections),
            "draft_kept": bool(body.draft_id),
            "sections_preview": mapped_preview,
            "updated_sections": [],
            "missing_headings": [],
            "credits_used": credits_used,
            "balance_after": bal_after,
        })

    # Single-section mode
    final_single_text = merged
    if len(parsed_parts) == 1:
        h0, b0 = parsed_parts[0]
        hit0, _amb0 = orchestrator.match_section_ex(h0, all_secs)
        if hit0 and hit0["id"] != sid:
            if body.draft_id:
                _update_draft_entry(merged, new_reason="out_of_scope")
            return ok({
                "continued_text": tail,
                "merged_text": merged,
                "finish_reason": finish_reason or "stop",
                "truncated": False,
                "applied": False,
                "partial": True,
                "draft_kept": bool(body.draft_id),
                "updated_sections": [],
                "missing_headings": [sec["heading"]],
                "credits_used": credits_used,
                "balance_after": bal_after,
            })
        final_single_text = orchestrator.clean_body(b0)

    updated_secs = []
    if body.apply:
        storage.update_section(sid, {"content": final_single_text, "status": "done"}, snapshot_reason="ai_write")
        _remove_draft_entry()
        updated_secs = [{"id": sid, "heading": sec["heading"]}]
    return ok({
        "continued_text": tail,
        "merged_text": final_single_text,
        "finish_reason": finish_reason or "stop",
        "truncated": False,
        "applied": bool(body.apply),
        "partial": False,
        "draft_kept": bool(body.draft_id and not body.apply),
        "updated_sections": updated_secs,
        "missing_headings": [],
        "credits_used": credits_used,
        "balance_after": bal_after,
    })


@router.delete("/api/v1/projects/{pid}/drafts")
def clear_project_drafts(
    pid: str,
    kind: str = Query("all"),
    draft_id: str | None = Query(None),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = auth.require_project_access(pid, user)
    meta = dict(proj.get("meta") or {})
    secs = storage.list_sections(pid)
    updates: dict[str, Any] = {}
    if draft_id:
        if kind in ("all", "truncated"):
            cur_t = orchestrator.normalize_truncated_drafts(meta.get("truncated_drafts"), secs)
            updates["truncated_drafts"] = [x for x in cur_t if str(x.get("id")) != draft_id]
        if kind in ("all", "pending"):
            cur_p = orchestrator.normalize_pending_drafts(meta.get("pending_drafts"))
            updates["pending_drafts"] = [x for x in cur_p if str(x.get("id")) != draft_id]
    else:
        if kind in ("all", "truncated"):
            updates["truncated_drafts"] = []
        if kind in ("all", "pending"):
            updates["pending_drafts"] = []
    if updates:
        storage.update_project_meta(pid, updates)
    return ok({"cleared": list(updates.keys()), "draft_id": draft_id, "remaining": {k: len(v) for k, v in updates.items()}})


@router.post("/api/v1/projects/{pid}/estimate")
def estimate_project_run(
    pid: str,
    body: EstimatePayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = auth.require_project_access(pid, user)
    secs = storage.list_sections(pid)
    stages = body.stages or list(STAGES)
    return ok(billing.estimate_run_cost(proj, secs, stages, user_id=user.id, only_empty=body.only_empty, is_admin=(user.role == "admin")))


# ================================================================== Project Figures
@router.get("/api/v1/projects/{pid}/figures")
def list_project_figures(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    proj = auth.require_project_access(pid, user)
    owner = str(proj.get("user_id") or user.id)
    files = blob_store.list_project_files("figures", owner, pid)
    for f in files:
        f["url"] = f"/api/v1/projects/{pid}/figures/{quote(f['stored'])}"
        f["markdown"] = f"![图片说明](figure://{f['stored']})"
    return ok(files)


@router.post("/api/v1/projects/{pid}/figures")
async def upload_project_figure(
    pid: str,
    file: UploadFile = File(...),
    caption: str = Query("", max_length=80),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if is_web_mode():
        ratelimit.check_rate_limit(f"figure:{user.id}", 40, 3600)
    proj = auth.require_project_access(pid, user)
    name = file.filename or "figure.png"
    m = re.search(r"\.(png|jpg|jpeg|webp)$", name, re.I)
    if not m:
        raise HTTPException(400, "仅支持上传 .png / .jpg / .jpeg / .webp 图片")
    data = await _read_upload_limited(file, MAX_FIGURE_BYTES, "图片文件过大（上限 10MB）")
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(BytesIO(data)) as check_im:
            real_fmt = (check_im.format or "").upper()
            check_im.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(400, "文件内容不是有效的图片，请重新导出后上传") from exc

    if real_fmt not in ("PNG", "JPEG", "WEBP"):
        raise HTTPException(400, "仅支持真实的 PNG / JPEG / WebP 图片内容")

    if real_fmt == "WEBP":
        # Transcode WebP to PNG so python-docx and all Word/WPS viewers embed cleanly
        with Image.open(BytesIO(data)) as src_im:
            mode = "RGBA" if src_im.mode in ("RGBA", "LA", "P") else "RGB"
            buf = BytesIO()
            src_im.convert(mode).save(buf, format="PNG")
            data = buf.getvalue()
        ext = "png"
    elif real_fmt == "JPEG":
        ext = "jpg"
    else:
        ext = "png"
    stored = f"{storage.new_id()}.{ext}"
    owner = str(proj.get("user_id") or user.id)
    blob_store.save_bytes("figures", owner, pid, stored, data)
    cap = (caption or re.sub(r"\.[^.]+$", "", name)).strip() or "实验结果图"
    return ok({
        "stored": stored,
        "size": len(data),
        "url": f"/api/v1/projects/{pid}/figures/{quote(stored)}",
        "markdown": f"![{cap}](figure://{stored})",
    })


@router.get("/api/v1/projects/{pid}/figures/{stored}")
def get_project_figure(
    pid: str,
    stored: str,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = auth.require_project_access(pid, user)
    owner = str(proj.get("user_id") or user.id)
    try:
        path = blob_store.target_path("figures", owner, pid, stored, create=False)
    except ValueError as exc:
        raise HTTPException(400, "非法文件名") from exc
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "图片不存在")
    ext = path.suffix.lower().lstrip(".")
    media_map = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}
    return FileResponse(path, media_type=media_map.get(ext, "application/octet-stream"))


