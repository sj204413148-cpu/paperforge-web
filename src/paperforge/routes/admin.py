from __future__ import annotations


from fastapi import APIRouter, Depends, HTTPException, Query

from .. import (
    auth,
    billing,
    llm,
    storage,
)
from ..blob import blob_store
from ..config import STAGES, _url_origin, normalize_api_format, resolve_stage_llm_config
from ..models import (
    AdminCreditAdjustPayload,
    AdminPlatformLLMTestPayload,
    AdminPlatformLLMUpdatePayload,
    AdminSettingsUpdatePayload,
    AdminUserStatusPayload,
    RedeemCodeCreatePayload,
)
from .deps import _sanitize_web_error, ok

router = APIRouter()

# ================================================================== Admin Console
@router.get("/api/v1/admin/stats")
def admin_stats(_: auth.AuthUser = Depends(auth.require_admin)):
    return ok({
        **storage.list_user_stats(),
        "settings": billing.get_admin_settings_view(),
        "platform_engine": billing.get_admin_platform_engine_view(),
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


@router.get("/api/v1/admin/platform-llm")
def admin_get_platform_llm(_: auth.AuthUser = Depends(auth.require_admin)):
    return ok(billing.get_admin_platform_llm_config_view())


@router.put("/api/v1/admin/platform-llm")
def admin_update_platform_llm(
    body: AdminPlatformLLMUpdatePayload,
    admin: auth.AuthUser = Depends(auth.require_admin),
):
    payload = body.model_dump(exclude_none=True)
    if "stage_configs" in payload and body.stage_configs:
        payload["stage_configs"] = {
            s: item.model_dump()
            for s, item in body.stage_configs.items()
            if s in STAGES
        }
    try:
        res = billing.save_admin_platform_llm_config(payload, updated_by=admin.email)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return ok(res)


@router.post("/api/v1/admin/platform-llm/test")
async def admin_test_platform_llm(
    body: AdminPlatformLLMTestPayload,
    _: auth.AuthUser = Depends(auth.require_admin),
):
    test_stage = (body.stage or "").strip().lower()
    if test_stage and test_stage not in STAGES:
        raise HTTPException(400, f"无效的阶段名称：{test_stage}")

    saved = billing.get_effective_platform_llm_config()
    saved_primary_url = str(saved.get("llm_base_url") or "").strip()
    saved_primary_key = str(saved.get("llm_api_key") or "").strip()
    saved_primary_model = str(saved.get("llm_model") or "deepseek-chat").strip()
    saved_primary_fmt = normalize_api_format(saved.get("llm_api_format"))

    if body.use_form_config:
        if test_stage:
            st_saved = (saved.get("stage_configs") or {}).get(test_stage) or {}
            saved_st_url = str(st_saved.get("base_url") or "").strip()
            saved_st_key = str(st_saved.get("api_key") or "").strip()
            eff_primary_url = (body.primary_base_url.strip() or saved_primary_url).strip()
            eff_primary_model = (body.primary_model.strip() or saved_primary_model).strip()
            eff_primary_fmt = normalize_api_format(body.primary_api_format.strip() or saved_primary_fmt)
            eff_primary_key = body.primary_api_key.strip()
            if not eff_primary_key and not body.primary_clear_api_key and saved_primary_key:
                if not saved_primary_url or _url_origin(eff_primary_url) == _url_origin(saved_primary_url):
                    eff_primary_key = saved_primary_key

            st_url_raw = body.base_url.strip()
            base_url = st_url_raw or eff_primary_url
            eff_model = (body.llm_model.strip() or eff_primary_model).strip()
            eff_fmt = normalize_api_format(body.api_format.strip()) if body.api_format.strip() else eff_primary_fmt

            api_key = body.api_key.strip()
            if not api_key and not body.clear_api_key and st_url_raw and saved_st_key:
                if saved_st_url and _url_origin(st_url_raw) == _url_origin(saved_st_url):
                    api_key = saved_st_key
            if not api_key and eff_primary_key:
                if not st_url_raw or _url_origin(st_url_raw) == _url_origin(eff_primary_url):
                    api_key = eff_primary_key
            if not base_url or not api_key:
                raise HTTPException(400, f"阶段 {test_stage} 缺少 API Base URL 或独立 API Key（独立地址不复用主密钥）")
        else:
            base_url = (body.base_url.strip() or saved_primary_url).strip()
            api_key = body.api_key.strip()
            if not api_key and not body.clear_api_key and saved_primary_key:
                if not saved_primary_url or _url_origin(base_url) == _url_origin(saved_primary_url):
                    api_key = saved_primary_key
            if not base_url or not api_key:
                raise HTTPException(400, "请先填写平台主接口 Base URL 与 API Key")
            eff_model = (body.llm_model.strip() or saved_primary_model).strip()
            eff_fmt = normalize_api_format(body.api_format.strip() or saved_primary_fmt)
    elif test_stage:
        st_saved = (saved.get("stage_configs") or {}).get(test_stage) or {}
        st_url_raw = body.base_url.strip() or str(st_saved.get("base_url") or "").strip()
        base_url = st_url_raw or saved_primary_url
        api_key = body.api_key.strip() or str(st_saved.get("api_key") or "").strip()
        if not api_key and saved_primary_key:
            if not st_url_raw or _url_origin(st_url_raw) == _url_origin(saved_primary_url):
                api_key = saved_primary_key
        if not base_url or not api_key:
            raise HTTPException(400, f"阶段 {test_stage} 缺少 API Base URL 或独立 API Key（独立地址不复用主密钥）")
        eff_model = (body.llm_model.strip() or str(st_saved.get("model") or "") or str((saved.get("stage_models") or {}).get(test_stage) or "") or saved_primary_model).strip()
        fmt_raw = (body.api_format.strip() or str(st_saved.get("api_format") or "")).strip()
        eff_fmt = normalize_api_format(fmt_raw) if fmt_raw else saved_primary_fmt
    else:
        base_url = (body.base_url.strip() or saved_primary_url).strip()
        api_key = (body.api_key.strip() or saved_primary_key).strip()
        if not base_url or not api_key:
            raise HTTPException(400, "请先填写平台主接口 Base URL 与 API Key")
        eff_model = (body.llm_model.strip() or saved_primary_model).strip()
        eff_fmt = normalize_api_format(body.api_format.strip() or saved_primary_fmt)

    cfg = {
        "llm_base_url": base_url,
        "llm_api_key": api_key,
        "llm_model": eff_model,
        "llm_api_format": eff_fmt,
        "llm_timeout": 20,
        "llm_max_concurrency": 1,
        "stage_models": {},
        "stage_configs": {},
    }
    resolved = resolve_stage_llm_config("__primary__", cfg)
    try:
        client = llm.AsyncLLMClient(cfg)
        result = await client.test_connection(model=resolved["model"])
    except llm.LLMError as exc:
        raise HTTPException(502, _sanitize_web_error(exc)) from exc
    return ok({**result, "stage": test_stage})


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


