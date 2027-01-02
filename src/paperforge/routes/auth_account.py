from __future__ import annotations

import re
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from .. import (
    auth,
    billing,
    crypto,
    llm,
    mailer,
    ratelimit,
    storage,
)
from ..config import (
    STAGES,
    _url_origin,
    get_email_code_ttl_seconds,
    is_web_mode,
    llm_ready,
    masked_config,
    normalize_api_format,
    resolve_stage_llm_config,
    save_config,
    validate_stage_configs_keys,
)
from ..models import (
    ApiTokenCreatePayload,
    ChangePasswordPayload,
    LLMTestPayload,
    LoginPayload,
    RedeemCodeUsePayload,
    RegisterPayload,
    ResetPasswordPayload,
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
        "llm": billing.masked_user_llm_config(user.id, is_admin=(user.role == "admin")) if is_web_mode() else masked_config(),
        "min_start_credits": billing.effective_min_start_credits() if is_web_mode() else 0,
    })


@router.get("/api/v1/me/llm-config")
def get_my_llm_config(user: auth.AuthUser = Depends(auth.get_current_user)):
    if not is_web_mode():
        return ok(masked_config())
    return ok(billing.masked_user_llm_config(user.id, is_admin=(user.role == "admin")))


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
    fresh = storage.get_user_by_id(user.id)
    if fresh:
        auth.issue_session(response, auth._user_from_row(fresh))
    else:
        auth.clear_session_cookies(response)
    return ok({"changed": True})


@router.post("/api/v1/me/llm-test")
async def test_my_llm(
    body: LLMTestPayload,
    request: Request,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    charge_platform = False
    test_stage = (body.stage or "").strip().lower()
    if test_stage and test_stage not in STAGES:
        raise HTTPException(400, f"无效的阶段名称：{test_stage}")
    eff_stage = test_stage or "__primary__"

    if is_web_mode():
        eff_test_mode = "byok" if body.use_byok else "platform"
        auth.guard_llm_invocation(request, user, billing_mode=eff_test_mode)
        ratelimit.check_rate_limit(f"llm_test:{user.id}", 10, 60)
        ratelimit.check_rate_limit(f"llm_test_ip:{ratelimit.client_ip(request)}", 20, 60)
        if not body.use_byok and user.role != "admin":
            raise HTTPException(403, "仅管理员可测试平台内置引擎；如需测试自定义接口，请开启 BYOK 并填写自有 API Key")
        if body.use_byok:
            existing = storage.get_user_llm_config(user.id) or {}
            saved_primary_url = str(existing.get("base_url") or "").strip()
            saved_primary_enc = str(existing.get("api_key_encrypted") or "").strip()
            saved_primary_model = str(existing.get("llm_model") or "deepseek-chat").strip()
            saved_primary_fmt = normalize_api_format(existing.get("api_format"))
            st_map = existing.get("stage_configs") or {}
            st_saved = st_map.get(test_stage) if (test_stage and isinstance(st_map, dict) and isinstance(st_map.get(test_stage), dict)) else {}

            if body.use_form_config:
                if test_stage:
                    saved_st_url = str(st_saved.get("base_url") or "").strip()
                    eff_primary_url = (body.primary_base_url.strip() or saved_primary_url).strip()
                    eff_primary_model = (body.primary_model.strip() or saved_primary_model).strip()
                    eff_primary_fmt = normalize_api_format(body.primary_api_format.strip() or saved_primary_fmt)
                    eff_primary_key = body.primary_api_key.strip()
                    if not eff_primary_key and not body.primary_clear_api_key and saved_primary_enc:
                        if not saved_primary_url or _url_origin(eff_primary_url) == _url_origin(saved_primary_url):
                            eff_primary_key = crypto.decrypt_secret(saved_primary_enc)

                    st_url_raw = body.base_url.strip()
                    eff_url_raw = st_url_raw or eff_primary_url
                    if not eff_url_raw:
                        raise HTTPException(400, f"阶段 {test_stage} 尚未配置接口地址，请先填写 Base URL")
                    safe_url = crypto.validate_external_base_url(eff_url_raw, allow_private=False)

                    raw_key = body.api_key.strip()
                    if not raw_key and not body.clear_api_key and st_url_raw and st_saved.get("api_key_encrypted"):
                        if saved_st_url and _url_origin(st_url_raw) == _url_origin(saved_st_url):
                            raw_key = crypto.decrypt_secret(str(st_saved["api_key_encrypted"]))
                    if not raw_key and eff_primary_key:
                        if not st_url_raw or _url_origin(st_url_raw) == _url_origin(eff_primary_url):
                            raw_key = eff_primary_key
                    if not raw_key:
                        raise HTTPException(400, f"阶段 {test_stage} 未填写 API Key（独立地址不复用主密钥）")
                    eff_model = (body.llm_model.strip() or eff_primary_model).strip()
                    eff_fmt = normalize_api_format(body.api_format.strip()) if body.api_format.strip() else eff_primary_fmt
                else:
                    raw_url = (body.base_url.strip() or saved_primary_url).strip()
                    safe_url = crypto.validate_external_base_url(raw_url, allow_private=False)
                    raw_key = body.api_key.strip()
                    if not raw_key and not body.clear_api_key and saved_primary_enc:
                        if not saved_primary_url or _url_origin(raw_url) == _url_origin(saved_primary_url):
                            raw_key = crypto.decrypt_secret(saved_primary_enc)
                    if not raw_key:
                        raise HTTPException(400, "请先填写 API Key")
                    eff_model = (body.llm_model.strip() or saved_primary_model).strip()
                    eff_fmt = normalize_api_format(body.api_format.strip() or saved_primary_fmt)
            elif test_stage:
                st_url_raw = body.base_url.strip() or str(st_saved.get("base_url") or "").strip()
                eff_url_raw = st_url_raw or saved_primary_url
                if not eff_url_raw:
                    raise HTTPException(400, f"阶段 {test_stage} 尚未配置接口地址，请先填写 Base URL")
                safe_url = crypto.validate_external_base_url(eff_url_raw, allow_private=False)
                raw_key = body.api_key.strip()
                if not raw_key and st_saved.get("api_key_encrypted"):
                    raw_key = crypto.decrypt_secret(str(st_saved["api_key_encrypted"]))
                if not raw_key and saved_primary_enc:
                    if not st_url_raw or _url_origin(st_url_raw) == _url_origin(saved_primary_url):
                        raw_key = crypto.decrypt_secret(saved_primary_enc)
                if not raw_key:
                    raise HTTPException(400, f"阶段 {test_stage} 未填写 API Key（独立地址不复用主密钥）")
                sm_saved = str((existing.get("stage_models") or {}).get(test_stage) or "").strip()
                eff_model = (body.llm_model or str(st_saved.get("model") or "") or sm_saved or saved_primary_model).strip()
                fmt_raw = (body.api_format or str(st_saved.get("api_format") or "")).strip()
                eff_fmt = normalize_api_format(fmt_raw) if fmt_raw else saved_primary_fmt
            else:
                raw_url = (body.base_url or saved_primary_url).strip()
                safe_url = crypto.validate_external_base_url(raw_url, allow_private=False)
                raw_key = body.api_key.strip()
                if not raw_key and saved_primary_enc:
                    raw_key = crypto.decrypt_secret(saved_primary_enc)
                if not raw_key:
                    raise HTTPException(400, "请先填写 API Key")
                eff_model = (body.llm_model or saved_primary_model).strip()
                eff_fmt = normalize_api_format(body.api_format or saved_primary_fmt)
            cfg = {
                "llm_base_url": safe_url,
                "llm_api_key": raw_key,
                "llm_model": eff_model,
                "llm_api_format": eff_fmt,
                "llm_timeout": 20,
                "llm_max_concurrency": 1,
                "stage_models": {},
                "stage_configs": {},
                "enforce_public_ip": True,
            }
            eff_stage = "__primary__"
        else:
            cfg = billing.get_effective_platform_llm_config()
            if not llm_ready(cfg, stage=test_stage if test_stage else None):
                raise HTTPException(400, "平台暂未配置默认模型接口，请开启 BYOK 填写自有密钥测试")
            if user.role != "admin":
                billing.check_sufficient_credits(user.id, min_credits=1)
                charge_platform = True
    else:
        from ..config import load_config

        saved = load_config()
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
                    raise HTTPException(400, "请先填写 API Base URL 与 API Key")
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
            eff_model = (body.llm_model or str(st_saved.get("model") or "") or str((saved.get("stage_models") or {}).get(test_stage) or "") or saved_primary_model).strip()
            fmt_raw = (body.api_format or str(st_saved.get("api_format") or "")).strip()
            eff_fmt = normalize_api_format(fmt_raw) if fmt_raw else saved_primary_fmt
        else:
            base_url = (body.base_url or saved_primary_url).strip()
            api_key = (body.api_key or saved_primary_key).strip()
            if not base_url or not api_key:
                raise HTTPException(400, "请先填写 API Base URL 与 API Key")
            eff_model = (body.llm_model or saved_primary_model).strip()
            eff_fmt = normalize_api_format(body.api_format or saved_primary_fmt)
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
        eff_stage = "__primary__"

    resolved_test = resolve_stage_llm_config(eff_stage, cfg)
    try:
        client = llm.AsyncLLMClient(cfg)
        if test_stage:
            result = await client.test_connection(model=resolved_test["model"], stage=eff_stage)
        else:
            result = await client.test_connection(model=resolved_test["model"])
    except llm.LLMError as exc:
        raise HTTPException(502, _sanitize_web_error(exc)) from exc

    credits_charged = 0
    balance_after = None
    if charge_platform:
        p_tok = max(int(result.get("prompt_tokens") or 0), 1)
        c_tok = int(result.get("completion_tokens") or 0)
        t_tok = max(int(result.get("total_tokens") or 0), p_tok + c_tok)
        credits_charged = billing.calculate_credits(str(result.get("model") or resolved_test["model"]), p_tok, c_tok)
        balance_after = billing.charge_usage(
            user.id,
            "",
            "",
            "llm_test",
            llm.LLMResult(
                content=str(result.get("reply") or ""),
                model=str(result.get("model") or resolved_test["model"]),
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                latency_ms=int(result.get("latency_ms") or 0),
            ),
            "platform",
        )
    elif is_web_mode():
        urow = storage.get_user_by_id(user.id)
        balance_after = int(urow["credit_balance"]) if urow else None
    return ok({
        **result,
        "stage": test_stage,
        "credits_charged": credits_charged,
        **({"credit_balance": balance_after} if balance_after is not None else {}),
    })


@router.put("/api/v1/me/llm-config")
def put_my_llm_config(
    body: UserLLMConfigPayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if not is_web_mode():
        sc_patch = {
            s: item.model_dump()
            for s, item in (body.stage_configs or {}).items()
            if s in STAGES
        }
        try:
            save_config({
                "llm_base_url": body.base_url,
                "llm_api_key": body.api_key,
                "clear_api_key": body.clear_api_key,
                "llm_model": body.llm_model,
                "llm_api_format": normalize_api_format(body.api_format),
                "stage_models": body.stage_models,
                "stage_configs": sc_patch,
            })
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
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

    existing_sc = existing.get("stage_configs") if isinstance(existing.get("stage_configs"), dict) else {}
    saved_sc: dict[str, dict[str, str]] = {}
    stage_models: dict[str, str] = {}
    for s in STAGES:
        prev = existing_sc.get(s) if isinstance(existing_sc.get(s), dict) else {}
        incoming = (body.stage_configs or {}).get(s)
        s_url = str(prev.get("base_url") or "").strip()
        s_enc = str(prev.get("api_key_encrypted") or "").strip()
        s_model = str((body.stage_models or {}).get(s) or prev.get("model") or "").strip()
        s_fmt_raw = str(prev.get("api_format") or "").strip()
        if incoming is not None:
            s_url = incoming.base_url.strip()
            if incoming.clear_api_key:
                s_enc = ""
            elif incoming.api_key.strip():
                s_enc = crypto.encrypt_secret(incoming.api_key.strip())
            if incoming.model is not None:
                s_model = incoming.model.strip() or str((body.stage_models or {}).get(s) or "").strip()
            s_fmt_raw = incoming.api_format.strip()
        if s_url:
            s_url = crypto.validate_external_base_url(s_url, allow_private=False)
        s_fmt = normalize_api_format(s_fmt_raw) if s_fmt_raw else ""
        saved_sc[s] = {
            "base_url": s_url,
            "api_key_encrypted": s_enc,
            "model": s_model,
            "api_format": s_fmt,
        }
        stage_models[s] = s_model

    try:
        validate_stage_configs_keys(base_url, saved_sc)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if body.use_byok:
        primary_ok = bool(base_url and enc_key)
        all_stages_ok = all(bool(saved_sc[s]["base_url"] and saved_sc[s]["api_key_encrypted"]) for s in STAGES)
        if not primary_ok and not all_stages_ok:
            if not base_url:
                raise HTTPException(400, "开启 BYOK 时请填写主 HTTPS Base URL（或为五个阶段全部配置独立接口与密钥）")
            if not enc_key:
                raise HTTPException(400, "开启 BYOK 时请填写主 API Key（或为五个阶段全部配置独立接口与密钥）")

    storage.upsert_user_llm_config(
        user.id,
        use_byok=body.use_byok,
        base_url=base_url,
        api_key_encrypted=enc_key,
        llm_model=body.llm_model.strip() or "deepseek-chat",
        api_format=normalize_api_format(body.api_format),
        stage_models=stage_models,
        stage_configs=saved_sc,
    )
    return ok(billing.masked_user_llm_config(user.id, is_admin=(user.role == "admin")))


@router.get("/api/v1/me/credits/ledger")
def my_credit_ledger(
    limit: int = Query(100, ge=1, le=500),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if not is_web_mode():
        return ok([])
    rows = storage.list_credit_ledger(user.id, limit=limit)
    if user.role != "admin":
        alias = billing.effective_platform_model_alias()
        rows = [
            {**r, "model": alias} if r.get("model") else r
            for r in rows
        ]
    return ok(rows)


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


