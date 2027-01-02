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

log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_REF_IMPORT_BYTES = 2 * 1024 * 1024
MAX_FIGURE_BYTES = 10 * 1024 * 1024
MAX_TEMPLATE_DOCX_BYTES = 10 * 1024 * 1024
MAX_MATERIAL_CHARS = 20000
_MATERIAL_HEAD_KEEP = 6000
_UPLOAD_CHUNK_BYTES = 256 * 1024
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SENSITIVE_ERR_RE = re.compile(r"(https?://|sk-[A-Za-z0-9_\-]{6,}|Traceback|psycopg|sqlalchemy|SELECT\s+|INSERT\s+)", re.I)


def ok(data: Any = None) -> dict[str, Any]:
    return {"ok": True, "data": data}


def _norm_email(raw: str) -> str:
    email = (raw or "").strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(400, "邮箱格式不正确")
    return email


def _ensure_not_running(pid: str) -> None:
    job = runner.get_job(pid)
    if job and job.get("status") in ("queued", "running"):
        raise HTTPException(409, "内置智能体任务正在运行，请等待完成或取消后再提交")


async def _read_upload_limited(file: UploadFile, max_bytes: int, err_msg: str) -> bytes:
    """Stream upload in chunks and abort immediately once max_bytes is exceeded."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, err_msg)
        chunks.append(chunk)
    return b"".join(chunks)


def _merge_material_preserving_head(existing: str, addition: str, max_chars: int = MAX_MATERIAL_CHARS) -> tuple[str, bool]:
    merged = (f"{existing.strip()}\n\n{addition.strip()}" if existing.strip() else addition.strip()).strip()
    if len(merged) <= max_chars:
        return merged, False
    marker = "\n\n…（中间过长材料已自动省略，所有原始上传文件仍完整保存）…\n\n"
    head_keep = min(_MATERIAL_HEAD_KEEP, max_chars // 3)
    tail_keep = max(500, max_chars - head_keep - len(marker))
    return f"{merged[:head_keep].rstrip()}{marker}{merged[-tail_keep:].lstrip()}", True


def _sanitize_web_error(exc: Exception) -> str:
    if not is_web_mode():
        return str(exc)
    msg = str(exc or "").strip()
    if isinstance(exc, llm.LLMError):
        log.warning("Sanitized upstream LLMError for web client: %s", msg)
        if "超时" in msg or "Timeout" in msg:
            return "模型接口响应超时，请稍后重试"
        m = re.search(r"HTTP\s*(\d{3})", msg)
        if m:
            return f"模型接口返回错误（HTTP {m.group(1)}），请检查模型配置或稍后重试"
        if "未配置" in msg:
            return msg
        if "不允许" in msg or "受限内网" in msg:
            return "自定义模型地址未通过安全校验"
        return "模型接口调用失败，请检查配置或稍后重试"
    if _SENSITIVE_ERR_RE.search(msg) or len(msg) > 180:
        log.warning("Sanitized RuntimeError for web client: %s", msg)
        return "操作暂时无法完成，请稍后重试"
    return msg or "操作暂时无法完成，请稍后重试"


def _insert_parsed_refs(pid: str, parsed: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int, int]:
    """Insert parsed refs with DOI-first dedup that also merges DOI-less -> DOI duplicates."""
    existing_rows = storage.list_references(pid)
    by_doi: dict[str, dict[str, Any]] = {}
    by_sig: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}

    def _title_key(r: dict[str, Any]) -> str:
        return re.sub(r"\W", "", (r.get("title") or "").lower())[:80]

    def _ref_sig(r: dict[str, Any]) -> str:
        t = _title_key(r)
        a = re.sub(r"\W", "", (str(r.get("authors") or "").split(",")[0]).lower())[:20]
        y = str(r.get("year") or "")[:4]
        return f"{t}|{a}|{y}"

    for r in existing_rows:
        d = str(r.get("doi") or "").strip().lower()
        if d:
            by_doi[d] = r
        by_sig[_ref_sig(r)] = r
        tk = _title_key(r)
        if tk and tk not in by_title:
            by_title[tk] = r

    enrich_fields = ("authors", "source", "year", "volume", "issue", "pages", "url", "abstract", "doi")
    added: list[dict[str, Any]] = []
    with_abs = 0
    updated = 0
    for ref in parsed:
        t_key = _title_key(ref)
        if not t_key:
            continue
        d_key = str(ref.get("doi") or "").strip().lower()
        sig = _ref_sig(ref)
        hit = by_doi.get(d_key) if (d_key and d_key in by_doi) else None
        if hit is None:
            cand = by_sig.get(sig) or by_title.get(t_key)
            if cand is not None:
                cand_doi = str(cand.get("doi") or "").strip().lower()
                # Merge when existing record lacks DOI, incoming lacks DOI, or DOIs match;
                # keep separate only when BOTH have distinct non-empty DOIs.
                if not d_key or not cand_doi or cand_doi == d_key:
                    hit = cand
        if hit is not None:
            patch = {
                k: ref[k]
                for k in enrich_fields
                if not str(hit.get(k) or "").strip() and str(ref.get(k) or "").strip()
            }
            if patch:
                storage.update_reference(hit["id"], patch)
                hit.update(patch)
                if d_key:
                    by_doi[d_key] = hit
                updated += 1
            continue
        if "selected" not in ref:
            ref = {**ref, "selected": not scholar.is_ref_unverified(ref)}
        saved = storage.add_reference(pid, ref)
        added.append(saved)
        if d_key:
            by_doi[d_key] = saved
        by_sig[sig] = saved
        by_title.setdefault(t_key, saved)
        if str(saved.get("abstract") or "").strip():
            with_abs += 1
    return added, with_abs, updated
