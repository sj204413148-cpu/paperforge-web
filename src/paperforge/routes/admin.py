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
from .deps import ok

router = APIRouter()

# ================================================================== Admin Console
@router.get("/api/v1/admin/stats")
def admin_stats(_: auth.AuthUser = Depends(auth.require_admin)):
    return ok({
        **storage.list_user_stats(),
        "settings": billing.get_admin_settings_view(),
    })


@router.get("/api/v1/admin/settings")
def admin_get_settings(_: auth.AuthUser = Depends(auth.require_admin)):
    return ok(billing.get_admin_settings_view())


@router.put("/api/v1/admin/settings")
def admin_update_settings(
    body: AdminSettingsUpdatePayload,
    admin: auth.AuthUser = Depends(auth.require_admin),
):
    updates = body.model_dump(exclude_none=True)
    if updates:
        storage.upsert_system_settings(updates, updated_by=admin.email)
    return ok(billing.get_admin_settings_view())


@router.get("/api/v1/admin/users")
def admin_list_users(
    q: str = Query("", max_length=100),
    limit: int = Query(100, ge=1, le=500),
    _: auth.AuthUser = Depends(auth.require_admin),
):
    return ok(storage.list_users(query=q, limit=limit))


@router.post("/api/v1/admin/users/{uid}/credits")
def admin_adjust_credits(
    uid: str,
    body: AdminCreditAdjustPayload,
    admin: auth.AuthUser = Depends(auth.require_admin),
):
    if not storage.get_user_by_id(uid):
        raise HTTPException(404, "用户不存在")
    new_bal = storage.adjust_user_credits(
        uid,
        body.delta,
        f"{body.reason} (by {admin.email})",
    )
    return ok({"user_id": uid, "delta": body.delta, "credit_balance": new_bal})


@router.patch("/api/v1/admin/users/{uid}/status")
def admin_set_user_status(
    uid: str,
    body: AdminUserStatusPayload,
    admin: auth.AuthUser = Depends(auth.require_admin),
):
    if uid == admin.id and not body.is_active:
        raise HTTPException(400, "不能禁用当前登录的管理员自己")
    updated = storage.set_user_active(uid, body.is_active)
    if not updated:
        raise HTTPException(404, "用户不存在")
    return ok({"user_id": uid, "is_active": updated["is_active"]})


@router.post("/api/v1/admin/cleanup")
def admin_cleanup(
    days: int = Query(30, ge=1, le=365),
    export_days: int = Query(7, ge=1, le=180),
    _: auth.AuthUser = Depends(auth.require_admin),
):
    db_res = storage.cleanup_expired_records(retention_days=days)
    exp_removed = blob_store.cleanup_old_exports(max_age_days=export_days)
    return ok({**db_res, "old_exports": exp_removed})


@router.post("/api/v1/admin/redeem-codes")
def admin_create_redeem_codes(
    body: RedeemCodeCreatePayload,
    admin: auth.AuthUser = Depends(auth.require_admin),
):
    codes = storage.create_redemption_codes(
        body.credits,
        count=body.count,
        created_by=admin.email,
        note=body.note,
        expires_days=body.expires_days,
    )
    return ok({"count": len(codes), "items": codes})


@router.get("/api/v1/admin/redeem-codes")
def admin_list_redeem_codes(
    limit: int = Query(100, ge=1, le=500),
    _: auth.AuthUser = Depends(auth.require_admin),
):
    return ok(storage.list_redemption_codes(limit=limit))


