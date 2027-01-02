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
from .deps import _norm_email, _sanitize_web_error, ok

router = APIRouter()

# ================================================================== Auth (Web SaaS)
@router.post("/api/v1/auth/send-code")
async def send_verification_code(
    body: SendCodePayload,
    request: Request,
    _: None = Depends(ratelimit.rate_limit("send_code_ip", 10, 3600, by="ip")),
):
    if not is_web_mode():
        raise HTTPException(400, "本地单机模式无需邮箱验证")

    email = _norm_email(body.email)
    purpose = body.purpose or "register"
    ratelimit.check_rate_limit(f"send_code_cd:{purpose}:{email}", 1, 60)
    ratelimit.check_rate_limit(f"send_code_hr:{purpose}:{email}", 5, 3600)

    ttl = get_email_code_ttl_seconds()
    if purpose == "reset_password":
        user_row = storage.get_user_by_email(email)
        if not user_row or not user_row.get("is_active"):
            # Do not reveal whether the email exists
            return ok({"sent": True, "expires_in": ttl})
        code = f"{secrets.randbelow(1000000):06d}"
        code_hash = crypto.sha256_hex(f"{email}:reset_password:{code}")
        storage.create_email_verification(email, "reset_password", code_hash, ttl)
        try:
            await mailer.send_verification_email(
                email, code, ttl_minutes=max(1, ttl // 60), purpose="reset_password"
            )
        except mailer.MailerError as exc:
            raise HTTPException(503, str(exc)) from exc
        return ok({"sent": True, "expires_in": ttl})

    if not billing.effective_allow_signup():
        raise HTTPException(403, "平台当前已暂停新用户注册")
    if storage.get_user_by_email(email):
        raise HTTPException(409, "该邮箱已注册，请直接登录")

    code = f"{secrets.randbelow(1000000):06d}"
    code_hash = crypto.sha256_hex(f"{email}:register:{code}")
    storage.create_email_verification(email, "register", code_hash, ttl)
    try:
        await mailer.send_verification_email(
            email, code, ttl_minutes=max(1, ttl // 60)
        )
    except mailer.MailerError as exc:
        raise HTTPException(503, str(exc)) from exc
    return ok({"sent": True, "expires_in": ttl})


@router.post("/api/v1/auth/reset-password")
def reset_password(
    body: ResetPasswordPayload,
    response: Response,
    _: None = Depends(ratelimit.rate_limit("reset_pw_ip", 10, 900, by="ip")),
):
    if not is_web_mode():
        raise HTTPException(400, "本地单机模式无需重置密码")
    email = _norm_email(body.email)
    code = (body.email_code or "").strip()
    if not re.fullmatch(r"\d{6}", code):
        raise HTTPException(400, "请输入 6 位邮箱验证码")
    expected_hash = crypto.sha256_hex(f"{email}:reset_password:{code}")
    valid, err_msg = storage.verify_and_consume_email_code(email, "reset_password", expected_hash)
    if not valid:
        raise HTTPException(400, err_msg)
    user_row = storage.get_user_by_email(email)
    if not user_row or not user_row.get("is_active"):
        raise HTTPException(400, "账户不可用")
    storage.update_user_password(str(user_row["id"]), crypto.hash_password(body.new_password))
    auth.clear_session_cookies(response)
    return ok({"reset": True})


@router.post("/api/v1/auth/register")
def register(
    body: RegisterPayload,
    response: Response,
    _: None = Depends(ratelimit.rate_limit("register_ip", 5, 3600, by="ip")),
):
    if not is_web_mode():
        raise HTTPException(400, "本地单机模式无需注册")
    if not billing.effective_allow_signup():
        raise HTTPException(403, "平台当前已暂停新用户注册")

    email = _norm_email(body.email)
    if storage.get_user_by_email(email):
        raise HTTPException(409, "该邮箱已注册，请直接登录")

    if billing.effective_require_email_verification():
        code = (body.email_code or "").strip()
        if not re.fullmatch(r"\d{6}", code):
            raise HTTPException(400, "请输入 6 位邮箱验证码")
        expected_hash = crypto.sha256_hex(f"{email}:register:{code}")
        valid, err_msg = storage.verify_and_consume_email_code(email, "register", expected_hash)
        if not valid:
            raise HTTPException(400, err_msg)

    username = (body.username or "").strip() or email.split("@")[0]
    pw_hash = crypto.hash_password(body.password)
    init_credits = billing.effective_initial_user_credits()
    user_row = storage.create_user(
        email,
        username,
        pw_hash,
        role="user",
        initial_credits=init_credits,
        grant_reason="新用户注册赠送额度",
    )
    session = auth.issue_session(response, auth._user_from_row(user_row))
    return ok(session)


@router.post("/api/v1/auth/login")
def login(
    body: LoginPayload,
    response: Response,
    _: None = Depends(ratelimit.rate_limit("login_ip", 15, 900, by="ip")),
):
    if not is_web_mode():
        raise HTTPException(400, "本地单机模式无需登录")
    email = _norm_email(body.email)
    ratelimit.check_rate_limit(f"login_email:{email}", 10, 900)
    user_row = storage.get_user_by_email(email)
    if not user_row or not crypto.verify_password(body.password, str(user_row.get("password_hash") or "")):
        raise HTTPException(401, "邮箱或密码不正确")
    if not user_row.get("is_active"):
        raise HTTPException(403, "账户已被禁用，请联系管理员")
    session = auth.issue_session(response, auth._user_from_row(user_row))
    return ok(session)


@router.post("/api/v1/auth/refresh")
def refresh(request: Request, response: Response):
    if not is_web_mode():
        return ok({"user": auth.LOCAL_USER.to_public()})
    return ok(auth.rotate_refresh_session(request, response))


@router.post("/api/v1/auth/logout")
def logout(request: Request, response: Response):
    raw_rt = request.cookies.get(auth.REFRESH_COOKIE) or ""
    if raw_rt:
        storage.revoke_refresh_token(crypto.sha256_hex(raw_rt))
    auth.clear_session_cookies(response)
    return ok({"logged_out": True})


# ================================================================== Personal Center (/me)
@router.get("/api/v1/me")
def get_me(user: auth.AuthUser = Depends(auth.get_current_user)):
    fresh = storage.get_user_by_id(user.id) if is_web_mode() else None
    balance = int(fresh["credit_balance"]) if fresh else user.credit_balance
    return ok({
        "user": {**user.to_public(), "credit_balance": balance},
        "usage": storage.summarize_user_usage(user.id),
        "llm": billing.masked_user_llm_config(user.id) if is_web_mode() else masked_config(),
        "min_start_credits": billing.effective_min_start_credits() if is_web_mode() else 0,
    })


@router.get("/api/v1/me/llm-config")
def get_my_llm_config(user: auth.AuthUser = Depends(auth.get_current_user)):
    if not is_web_mode():
        return ok(masked_config())
    return ok(billing.masked_user_llm_config(user.id))


@router.post("/api/v1/me/change-password")
def change_my_password(
    body: ChangePasswordPayload,
    response: Response,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if not is_web_mode():
        raise HTTPException(400, "本地单机模式无需修改密码")
    row = storage.get_user_by_id(user.id)
    if not row or not crypto.verify_password(body.old_password, str(row.get("password_hash") or "")):
        raise HTTPException(400, "原密码不正确")
    storage.update_user_password(user.id, crypto.hash_password(body.new_password))
    auth.issue_session(response, user)
    return ok({"changed": True})


@router.post("/api/v1/me/llm-test")
async def test_my_llm(
    body: LLMTestPayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    charge_platform = False
    if is_web_mode():
        ratelimit.check_rate_limit(f"llm_test:{user.id}", 10, 60)
        if body.use_byok:
            existing = storage.get_user_llm_config(user.id) or {}
            raw_url = (body.base_url or str(existing.get("base_url") or "")).strip()
            safe_url = crypto.validate_external_base_url(raw_url, allow_private=False)
            raw_key = body.api_key.strip()
            if not raw_key and existing.get("api_key_encrypted"):
                raw_key = crypto.decrypt_secret(str(existing["api_key_encrypted"]))
            if not raw_key:
                raise HTTPException(400, "请先填写 API Key")
            cfg = {
                "llm_base_url": safe_url,
                "llm_api_key": raw_key,
                "llm_model": (body.llm_model or str(existing.get("llm_model") or "deepseek-chat")).strip(),
                "llm_timeout": 20,
                "llm_max_concurrency": 1,
                "stage_models": {},
                "enforce_public_ip": True,
            }
        else:
            cfg = get_platform_llm_config()
            if not llm_ready(cfg):
                raise HTTPException(400, "平台暂未配置默认模型接口，请开启 BYOK 填写自有密钥测试")
            if user.role != "admin":
                billing.check_sufficient_credits(user.id, min_credits=1)
                charge_platform = True
    else:
        from ..config import load_config

        saved = load_config()
        base_url = (body.base_url or str(saved.get("llm_base_url") or "")).strip()
        api_key = (body.api_key or str(saved.get("llm_api_key") or "")).strip()
        if not base_url or not api_key:
            raise HTTPException(400, "请先填写 API Base URL 与 API Key")
        cfg = {
            "llm_base_url": base_url,
            "llm_api_key": api_key,
            "llm_model": (body.llm_model or str(saved.get("llm_model") or "deepseek-chat")).strip(),
            "llm_timeout": 20,
            "llm_max_concurrency": 1,
            "stage_models": {},
        }

    try:
        client = llm.AsyncLLMClient(cfg)
        result = await client.test_connection(model=cfg["llm_model"])
    except llm.LLMError as exc:
        raise HTTPException(502, _sanitize_web_error(exc)) from exc

    if charge_platform:
        p_tok = max(int(result.get("prompt_tokens") or 0), 1)
        c_tok = int(result.get("completion_tokens") or 0)
        t_tok = max(int(result.get("total_tokens") or 0), p_tok + c_tok)
        billing.charge_usage(
            user.id,
            "",
            "",
            "llm_test",
            llm.LLMResult(
                content=str(result.get("reply") or ""),
                model=str(result.get("model") or cfg["llm_model"]),
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                latency_ms=int(result.get("latency_ms") or 0),
            ),
            "platform",
        )
    return ok(result)


@router.put("/api/v1/me/llm-config")
def put_my_llm_config(
    body: UserLLMConfigPayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if not is_web_mode():
        save_config({
            "llm_base_url": body.base_url,
            "llm_api_key": body.api_key,
            "clear_api_key": body.clear_api_key,
            "llm_model": body.llm_model,
            "stage_models": body.stage_models,
        })
        return ok(masked_config())

    existing = storage.get_user_llm_config(user.id) or {}
    enc_key = str(existing.get("api_key_encrypted") or "")
    if body.clear_api_key:
        enc_key = ""
    elif body.api_key.strip():
        enc_key = crypto.encrypt_secret(body.api_key.strip())

    base_url = body.base_url.strip()
    if base_url:
        base_url = crypto.validate_external_base_url(base_url, allow_private=False)
    if body.use_byok:
        if not base_url:
            raise HTTPException(400, "开启 BYOK 时必须填写 HTTPS Base URL")
        if not enc_key:
            raise HTTPException(400, "开启 BYOK 时必须填写您的 API Key")

    stage_models = {s: str((body.stage_models or {}).get(s) or "").strip() for s in STAGES}
    storage.upsert_user_llm_config(
        user.id,
        use_byok=body.use_byok,
        base_url=base_url,
        api_key_encrypted=enc_key,
        llm_model=body.llm_model.strip() or "deepseek-chat",
        stage_models=stage_models,
    )
    return ok(billing.masked_user_llm_config(user.id))


@router.get("/api/v1/me/credits/ledger")
def my_credit_ledger(
    limit: int = Query(100, ge=1, le=500),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if not is_web_mode():
        return ok([])
    return ok(storage.list_credit_ledger(user.id, limit=limit))


@router.get("/api/v1/me/tokens")
def list_my_tokens(user: auth.AuthUser = Depends(auth.get_current_user)):
    if not is_web_mode():
        return ok([])
    return ok(storage.list_api_tokens(user.id))


@router.post("/api/v1/me/tokens")
def create_my_token(
    body: ApiTokenCreatePayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if not is_web_mode():
        raise HTTPException(400, "本地单机模式无需 PAT 令牌")
    raw_token = crypto.generate_token(auth.PAT_PREFIX, nbytes=24)
    prefix = raw_token[:14] + "…"
    expires_at = (time.time() + body.expires_days * 86400) if body.expires_days else None
    rec = storage.create_api_token(user.id, body.name, prefix, crypto.sha256_hex(raw_token), expires_at=expires_at)
    return ok({**rec, "token": raw_token})


@router.delete("/api/v1/me/tokens/{tid}")
def delete_my_token(tid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    if not is_web_mode():
        return ok({"revoked": False})
    return ok({"revoked": storage.revoke_api_token(user.id, tid)})



@router.post("/api/v1/me/redeem")
def redeem_my_code(
    body: RedeemCodeUsePayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if not is_web_mode():
        raise HTTPException(400, "本地单机模式无需兑换码充值")
    ratelimit.check_rate_limit(f"redeem:{user.id}", 10, 600)
    res = storage.redeem_code_atomic(user.id, body.code)
    return ok(res)


