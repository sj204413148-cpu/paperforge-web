"""FastAPI application: REST + SSE routes for both local single-user and public multi-user Web SaaS."""
from __future__ import annotations

import json
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager
from io import BytesIO
from typing import Any
from urllib.parse import quote

from fastapi import Body, Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError

from . import (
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
from .blob import blob_store
from .config import (
    DEGREE_PROFILES,
    DOC_TYPES,
    STAGES,
    WEB_DIR,
    get_admin_bootstrap,
    get_cors_origins,
    get_deploy_mode,
    get_email_code_ttl_seconds,
    get_platform_llm_config,
    is_web_mode,
    llm_ready,
    masked_config,
    sanitize_filename,
    save_config,
    smtp_ready,
    validate_startup_config,
)
from .docs_io import read_document, summarize_material
from .event_bus import event_bus
from .models import (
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


def ensure_bootstrap_admin() -> dict[str, Any] | None:
    """Idempotently initialize or promote the preset admin configured via env vars."""
    if not is_web_mode():
        return None
    email, password, username = get_admin_bootstrap()
    if not email or not password:
        return None
    if not _EMAIL_RE.match(email):
        log.warning("ADMIN_EMAIL is invalid (%s), skipping admin bootstrap", email)
        return None
    if len(password) < 8:
        log.warning("ADMIN_PASSWORD must be at least 8 chars, skipping admin bootstrap")
        return None
    existing = storage.get_user_by_email(email)
    if existing:
        if existing.get("role") != "admin":
            log.info("Promoting existing user %s to admin", email)
            return storage.promote_user_admin(str(existing["id"]))
        return existing
    pw_hash = crypto.hash_password(password)
    init_credits = billing.effective_initial_user_credits()
    try:
        user = storage.create_user(
            email,
            username,
            pw_hash,
            role="admin",
            initial_credits=init_credits,
            grant_reason="预设管理员初始化额度",
        )
        log.info("Bootstrapped preset admin account: %s", email)
        return user
    except IntegrityError:
        # Another worker created the bootstrap admin concurrently
        existing = storage.get_user_by_email(email)
        if existing and existing.get("role") != "admin":
            return storage.promote_user_admin(str(existing["id"]))
        return existing


@asynccontextmanager
async def lifespan(_: FastAPI):
    validate_startup_config()
    storage.init_db()
    if is_web_mode():
        ensure_bootstrap_admin()
    else:
        storage.recover_stale_jobs()
    yield


app = FastAPI(title="文枢 · 多智能体协同科研写作工作台", version=__version__, lifespan=lifespan)

# Optional CORS (configured strictly via CORS_ORIGINS env var)
_origins = get_cors_origins()
if _origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


@app.exception_handler(ValueError)
async def _value_error(_: Request, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(billing.InsufficientCreditsError)
async def _quota_error(_: Request, exc: billing.InsufficientCreditsError):
    return JSONResponse(status_code=402, content={"detail": str(exc), "code": "quota_exceeded"})


@app.exception_handler(RuntimeError)
async def _runtime_error(_: Request, exc: RuntimeError):
    return JSONResponse(status_code=409, content={"detail": _sanitize_web_error(exc)})


@app.exception_handler(Exception)
async def _unhandled_error(_: Request, exc: Exception):
    log.exception("Unhandled server error: %s", exc)
    if is_web_mode():
        return JSONResponse(status_code=500, content={"detail": "服务器内部错误，请稍后重试"})
    return JSONResponse(status_code=500, content={"detail": str(exc)})


@app.middleware("http")
async def _security_and_cache_middleware(request: Request, call_next):
    resp = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".html", ".js", ".css")):
        resp.headers["Cache-Control"] = "no-store"
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return resp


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


# ================================================================== System & Meta
@app.get("/api/v1/health")
def health():
    return ok({
        "version": __version__,
        "deploy_mode": get_deploy_mode(),
        "llm_ready": llm_ready(get_platform_llm_config()) if is_web_mode() else llm_ready(),
        "db": True,
    })


@app.get("/api/v1/meta")
async def meta_info(request: Request):
    web = is_web_mode()
    user_id = "local"
    if web:
        # Publicly readable meta: opportunistically resolve templates if logged in
        try:
            u = await auth.get_current_user(request)
            user_id = u.id
        except HTTPException:
            user_id = "__anon__"
    tpl_list = templates.list_templates(user_id=user_id if user_id != "__anon__" else "local")
    if web and user_id == "__anon__":
        tpl_list = [t for t in tpl_list if t.get("builtin")]
    return ok({
        "version": __version__,
        "deploy_mode": get_deploy_mode(),
        "auth_required": web,
        "allow_signup": billing.effective_allow_signup() if web else False,
        "require_email_verification": billing.effective_require_email_verification() if web else False,
        "smtp_ready": smtp_ready(),
        "platform_llm_ready": llm_ready(get_platform_llm_config()),
        "doc_types": DOC_TYPES,
        "degree_profiles": DEGREE_PROFILES,
        "doc_profiles": docprofiles.list_profiles(),
        "stages": [{"key": k, **prompts.role_info(k)} for k in STAGES],
        "templates": tpl_list,
    })


@app.get("/api/v1/config")
def get_config(user: auth.AuthUser = Depends(auth.get_current_user)):
    if is_web_mode():
        user_llm = billing.masked_user_llm_config(user.id)
        return ok({
            "deploy_mode": "web",
            "llm_ready": user_llm["llm_ready"],
            "llm_model": user_llm["llm_model"] if user_llm["effective_mode"] == "byok" else user_llm["platform_model"],
            "effective_mode": user_llm["effective_mode"],
            "platform_llm_ready": user_llm["platform_llm_ready"],
            "degree_profiles": DEGREE_PROFILES,
            "doc_types": DOC_TYPES,
        })
    return ok(masked_config())


@app.post("/api/v1/config")
def post_config(
    patch: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.require_admin),
):
    if is_web_mode():
        # In web mode, admins manage platform config via env vars; personal users use /me/llm-config
        raise HTTPException(403, "公网模式下请在个人设置中管理 BYOK 密钥，或通过服务器环境变量配置平台默认模型")
    save_config(patch)
    return ok(masked_config())


# ================================================================== Auth (Web SaaS)
@app.post("/api/v1/auth/send-code")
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


@app.post("/api/v1/auth/reset-password")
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


@app.post("/api/v1/auth/register")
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


@app.post("/api/v1/auth/login")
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


@app.post("/api/v1/auth/refresh")
def refresh(request: Request, response: Response):
    if not is_web_mode():
        return ok({"user": auth.LOCAL_USER.to_public()})
    return ok(auth.rotate_refresh_session(request, response))


@app.post("/api/v1/auth/logout")
def logout(request: Request, response: Response):
    raw_rt = request.cookies.get(auth.REFRESH_COOKIE) or ""
    if raw_rt:
        storage.revoke_refresh_token(crypto.sha256_hex(raw_rt))
    auth.clear_session_cookies(response)
    return ok({"logged_out": True})


# ================================================================== Personal Center (/me)
@app.get("/api/v1/me")
def get_me(user: auth.AuthUser = Depends(auth.get_current_user)):
    fresh = storage.get_user_by_id(user.id) if is_web_mode() else None
    balance = int(fresh["credit_balance"]) if fresh else user.credit_balance
    return ok({
        "user": {**user.to_public(), "credit_balance": balance},
        "usage": storage.summarize_user_usage(user.id),
        "llm": billing.masked_user_llm_config(user.id) if is_web_mode() else masked_config(),
        "min_start_credits": billing.effective_min_start_credits() if is_web_mode() else 0,
    })


@app.get("/api/v1/me/llm-config")
def get_my_llm_config(user: auth.AuthUser = Depends(auth.get_current_user)):
    if not is_web_mode():
        return ok(masked_config())
    return ok(billing.masked_user_llm_config(user.id))


@app.post("/api/v1/me/change-password")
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


@app.post("/api/v1/me/llm-test")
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
        from .config import load_config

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


@app.put("/api/v1/me/llm-config")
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


@app.get("/api/v1/me/credits/ledger")
def my_credit_ledger(
    limit: int = Query(100, ge=1, le=500),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if not is_web_mode():
        return ok([])
    return ok(storage.list_credit_ledger(user.id, limit=limit))


@app.get("/api/v1/me/tokens")
def list_my_tokens(user: auth.AuthUser = Depends(auth.get_current_user)):
    if not is_web_mode():
        return ok([])
    return ok(storage.list_api_tokens(user.id))


@app.post("/api/v1/me/tokens")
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


@app.delete("/api/v1/me/tokens/{tid}")
def delete_my_token(tid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    if not is_web_mode():
        return ok({"revoked": False})
    return ok({"revoked": storage.revoke_api_token(user.id, tid)})


# ================================================================== Admin Console
@app.get("/api/v1/admin/stats")
def admin_stats(_: auth.AuthUser = Depends(auth.require_admin)):
    return ok({
        **storage.list_user_stats(),
        "settings": billing.get_admin_settings_view(),
    })


@app.get("/api/v1/admin/settings")
def admin_get_settings(_: auth.AuthUser = Depends(auth.require_admin)):
    return ok(billing.get_admin_settings_view())


@app.put("/api/v1/admin/settings")
def admin_update_settings(
    body: AdminSettingsUpdatePayload,
    admin: auth.AuthUser = Depends(auth.require_admin),
):
    updates = body.model_dump(exclude_none=True)
    if updates:
        storage.upsert_system_settings(updates, updated_by=admin.email)
    return ok(billing.get_admin_settings_view())


@app.get("/api/v1/admin/users")
def admin_list_users(
    q: str = Query("", max_length=100),
    limit: int = Query(100, ge=1, le=500),
    _: auth.AuthUser = Depends(auth.require_admin),
):
    return ok(storage.list_users(query=q, limit=limit))


@app.post("/api/v1/admin/users/{uid}/credits")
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


@app.patch("/api/v1/admin/users/{uid}/status")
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


@app.post("/api/v1/admin/cleanup")
def admin_cleanup(
    days: int = Query(30, ge=1, le=365),
    export_days: int = Query(7, ge=1, le=180),
    _: auth.AuthUser = Depends(auth.require_admin),
):
    db_res = storage.cleanup_expired_records(retention_days=days)
    exp_removed = blob_store.cleanup_old_exports(max_age_days=export_days)
    return ok({**db_res, "old_exports": exp_removed})


@app.post("/api/v1/admin/redeem-codes")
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


@app.get("/api/v1/admin/redeem-codes")
def admin_list_redeem_codes(
    limit: int = Query(100, ge=1, le=500),
    _: auth.AuthUser = Depends(auth.require_admin),
):
    return ok(storage.list_redemption_codes(limit=limit))


@app.post("/api/v1/me/redeem")
def redeem_my_code(
    body: RedeemCodeUsePayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    if not is_web_mode():
        raise HTTPException(400, "本地单机模式无需兑换码充值")
    ratelimit.check_rate_limit(f"redeem:{user.id}", 10, 600)
    res = storage.redeem_code_atomic(user.id, body.code)
    return ok(res)


# ================================================================== Templates
@app.post("/api/v1/templates/extract-docx")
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
@app.get("/api/v1/templates")
def list_templates(user: auth.AuthUser = Depends(auth.get_current_user)):
    return ok(templates.list_templates(user_id=user.id))


@app.post("/api/v1/templates")
def save_template(
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    return ok(templates.save_template(payload, user_id=user.id))


@app.delete("/api/v1/templates/{name}")
def delete_template(name: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    return ok({"deleted": templates.delete_template(name, user_id=user.id)})


# ================================================================== Projects
@app.get("/api/v1/projects")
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


@app.post("/api/v1/projects")
def create_project(
    body: ProjectCreate,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = storage.create_project(body.model_dump(), user_id=user.id)
    storage.log_activity(proj["id"], "project", user.username, "create", proj["title"])
    return ok(proj)


@app.get("/api/v1/projects/{pid}")
def get_project(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    proj = auth.require_project_access(pid, user)
    return ok({
        "project": proj,
        "sections": storage.list_sections(pid),
        "references": storage.list_references(pid),
        "uploads": storage.list_uploads(pid),
        "manifest": orchestrator.pipeline_manifest(pid),
        "job": runner.get_job(pid),
    })


@app.patch("/api/v1/projects/{pid}")
def patch_project(
    pid: str,
    body: ProjectPatch,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = auth.require_project_access(pid, user)
    patch = body.model_dump(exclude_none=True)
    doc_fields = patch.pop("doc_fields", None)
    abstract = patch.pop("abstract", None)
    if doc_fields is not None or abstract is not None:
        meta = dict(proj.get("meta") or {})
        if doc_fields is not None:
            meta["doc_fields"] = doc_fields
        if abstract is not None:
            meta["abstract"] = abstract
        patch["meta"] = meta
    return ok(storage.update_project(pid, patch))


@app.delete("/api/v1/projects/{pid}")
async def delete_project(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    proj = auth.require_project_access(pid, user)
    await runner.cancel_job(pid)
    owner = str(proj.get("user_id") or user.id)
    deleted = storage.delete_project(pid, user_id=user.id if is_web_mode() else None)
    if deleted:
        blob_store.delete_project_files(owner, pid)
    return ok({"deleted": deleted})


@app.post("/api/v1/projects/{pid}/uploads")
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
    except Exception as exc:  # noqa: BLE001
        path.unlink(missing_ok=True)
        raise HTTPException(400, f"文件解析失败：{exc}") from exc
    rec = storage.add_upload(pid, name[:200], stored, len(data), len(text))
    block = summarize_material(text, 3000)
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
            warning = "合并后超出摘要上限，已保留开头核心背景与最新内容，中间部分省略（原始上传文件仍完整保存）"
    else:
        warning = "未提取到文字（可能是扫描件或纯图片 PDF），请改用可复制文本版或先做 OCR"
    return ok({**rec, "excerpt": text[:300], "merged": merged_ok, "truncated": truncated, "warning": warning})


@app.get("/api/v1/projects/{pid}/activities")
def list_activities(
    pid: str,
    limit: int = 300,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    return ok(storage.list_activities(pid, limit))


@app.post("/api/v1/projects/{pid}/activities")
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
@app.post("/api/v1/search")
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


@app.get("/api/v1/projects/{pid}/references")
def list_refs(
    pid: str,
    selected_only: bool = False,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    return ok(storage.list_references(pid, selected_only))


@app.post("/api/v1/projects/{pid}/references")
def add_refs(
    pid: str,
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    items = payload.get("items") if isinstance(payload.get("items"), list) else [payload]
    existing = {re.sub(r"\W", "", (r["title"] or "").lower())[:80] for r in storage.list_references(pid)}
    added = []
    for raw in items:
        ref = ReferenceCreate.model_validate(raw).model_dump()
        key = re.sub(r"\W", "", ref["title"].lower())[:80]
        if key in existing:
            continue
        existing.add(key)
        added.append(storage.add_reference(pid, ref))
    return ok({"added": len(added), "items": added})


def _insert_parsed_refs(pid: str, parsed: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int, int]:
    existing_rows = storage.list_references(pid)
    by_doi: dict[str, dict[str, Any]] = {}
    by_sig: dict[str, dict[str, Any]] = {}

    def _ref_sig(r: dict[str, Any]) -> str:
        t = re.sub(r"\W", "", (r.get("title") or "").lower())[:80]
        a = re.sub(r"\W", "", (str(r.get("authors") or "").split(",")[0]).lower())[:20]
        y = str(r.get("year") or "")[:4]
        return f"{t}|{a}|{y}"

    for r in existing_rows:
        d = str(r.get("doi") or "").strip().lower()
        if d:
            by_doi[d] = r
        by_sig[_ref_sig(r)] = r

    enrich_fields = ("authors", "source", "year", "volume", "issue", "pages", "url", "abstract", "doi")
    added: list[dict[str, Any]] = []
    with_abs = 0
    updated = 0
    for ref in parsed:
        t_key = re.sub(r"\W", "", (ref.get("title") or "").lower())[:80]
        if not t_key:
            continue
        d_key = str(ref.get("doi") or "").strip().lower()
        sig = _ref_sig(ref)
        # Prioritize normalized DOI match; fallback to (title, first_author, year) so different DOIs are not dropped
        hit = by_doi.get(d_key) if (d_key and d_key in by_doi) else (by_sig.get(sig) if not d_key else None)
        if hit is not None:
            patch = {k: ref[k] for k in enrich_fields if not str(hit.get(k) or "").strip() and str(ref.get(k) or "").strip()}
            if patch:
                storage.update_reference(hit["id"], patch)
                hit.update(patch)
                updated += 1
            continue
        if "selected" not in ref:
            ref = {**ref, "selected": not scholar.is_ref_unverified(ref)}
        saved = storage.add_reference(pid, ref)
        added.append(saved)
        if d_key:
            by_doi[d_key] = saved
        by_sig[sig] = saved
        if str(saved.get("abstract") or "").strip():
            with_abs += 1
    return added, with_abs, updated


@app.post("/api/v1/projects/{pid}/references/paste")
def paste_refs(
    pid: str,
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    fmt, parsed = scholar.parse_references_import(
        str(payload.get("text") or ""),
        origin=str(payload.get("origin") or "paste"),
    )
    if not parsed:
        raise HTTPException(
            400,
            "未能解析出文献条目，请确认粘贴的是知网导出（RefWorks / NoteExpress / EndNote / RIS / BibTeX）或 GB/T 7714 规范题录",
        )
    added, with_abs, updated = _insert_parsed_refs(pid, parsed)
    storage.log_activity(pid, "literature", user.username, "paste_refs", f"{fmt} (+{len(added)}, 补全{updated})")
    return ok({
        "format": fmt,
        "parsed": len(parsed),
        "added": len(added),
        "updated": updated,
        "with_abstract": with_abs,
        "items": added,
    })


@app.post("/api/v1/projects/{pid}/references/import-file")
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
    fmt, parsed = scholar.parse_references_import(text, origin="cnki")
    if not parsed:
        raise HTTPException(
            400,
            f"未能从「{name}」解析出有效文献条目，请确认是知网 RefWorks / NoteExpress / EndNote / RIS / BibTeX / GB/T 7714 导出文件",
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
        "items": added,
    })


@app.get("/api/v1/projects/{pid}/references/gbt7714")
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


@app.put("/api/v1/projects/{pid}/references/order")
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


@app.patch("/api/v1/references/{rid}")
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
    return ok(updated)


@app.delete("/api/v1/references/{rid}")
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
@app.post("/api/v1/projects/{pid}/outline/default")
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


@app.post("/api/v1/projects/{pid}/outline/restore")
def restore_outline(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(orchestrator.restore_outline_backup(pid))


@app.post("/api/v1/projects/{pid}/outline/orphans/restore")
def restore_orphans(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(orchestrator.restore_orphaned_sections(pid))


@app.delete("/api/v1/projects/{pid}/outline/orphans")
def clear_orphans(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    storage.update_project_meta(pid, {"orphaned_sections": []})
    return ok({"cleared": True})


@app.put("/api/v1/projects/{pid}/outline")
def save_outline(
    pid: str,
    payload: dict[str, Any] = Body(...),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    nodes = payload.get("outline") or []
    if not isinstance(nodes, list) or not nodes:
        raise HTTPException(400, "大纲不能为空")
    current = {s["id"]: s for s in storage.list_sections(pid)}
    by_heading = {orchestrator.norm_heading(s["heading"]): s for s in current.values()}
    clean = []
    for n in nodes:
        heading = str(n.get("heading") or "").strip()
        if not heading:
            continue
        prev = current.get(str(n.get("id") or "")) or by_heading.get(orchestrator.norm_heading(heading))
        clean.append({
            "id": (prev or {}).get("id"),
            "level": max(1, min(3, int(n.get("level") or 1))),
            "heading": heading[:120],
            "target_words": max(100, min(10000, int(n.get("target_words") or n.get("words") or 600))),
            "intent": str(n.get("intent") or (prev or {}).get("intent") or ""),
            "content": (prev or {}).get("content", ""),
        })
    if not clean:
        raise HTTPException(400, "大纲不能为空")
    return ok(storage.replace_sections(pid, clean))


@app.patch("/api/v1/sections/{sid}")
def patch_section(
    sid: str,
    body: SectionPatch,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_section_access(sid, user)
    patch = body.model_dump(exclude_none=True)
    if "content" in patch and "status" not in patch:
        patch["status"] = "done" if patch["content"].strip() else "pending"
    updated = storage.update_section(sid, patch, snapshot_reason="manual")
    if "content" in patch:
        pid = storage.get_section_project_id(sid)
        if pid:
            storage.update_project_meta(pid, {"review_stale": True})
    return ok(updated)


@app.get("/api/v1/sections/{sid}/revisions")
def list_section_revisions(
    sid: str,
    limit: int = Query(8, ge=1, le=20),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_section_access(sid, user)
    return ok(storage.list_section_revisions(sid, limit=limit))


@app.post("/api/v1/sections/{sid}/revisions/{rev_id}/restore")
def restore_section_revision(
    sid: str,
    rev_id: str,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_section_access(sid, user)
    restored = storage.restore_section_revision(sid, rev_id)
    if not restored:
        raise HTTPException(404, "历史版本不存在")
    return ok(restored)


@app.post("/api/v1/sections/{sid}/polish")
async def polish_section_excerpt(
    sid: str,
    body: SectionPolishPayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    sec, proj = auth.require_section_access(sid, user)
    if is_web_mode():
        ratelimit.check_rate_limit(f"polish:{user.id}", 40, 3600)
    cfg, billing_mode = billing.resolve_effective_llm_config(user.id)
    if not llm_ready(cfg):
        raise HTTPException(400, "尚未配置可用模型接口，请先在右上角「模型设置」中配置或开启 BYOK")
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
    return ok({
        "original": body.selected_text,
        "revised": res.content.strip(),
        "model": res.model,
        "prompt_tokens": res.prompt_tokens,
        "completion_tokens": res.completion_tokens,
        "total_tokens": res.total_tokens,
        "credits_used": credits_used,
        "balance_after": bal_after,
    })


@app.post("/api/v1/sections/{sid}/continue")
async def continue_section_draft(
    sid: str,
    body: SectionContinuePayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    sec, proj = auth.require_section_access(sid, user)
    if is_web_mode():
        ratelimit.check_rate_limit(f"continue:{user.id}", 20, 3600)
    cfg, billing_mode = billing.resolve_effective_llm_config(user.id)
    if not llm_ready(cfg):
        raise HTTPException(400, "尚未配置可用模型接口，请先在右上角「模型设置」中配置或开启 BYOK")
    if billing_mode == "platform":
        billing.check_sufficient_credits(user.id, min_credits=1)
    draft = (body.draft_text or sec.get("content") or "").strip()
    if not draft:
        raise HTTPException(400, "没有可续写的草稿内容")
    refs = storage.list_references(str(proj["id"]), selected_only=True)
    brief = prompts.build_continue_prompt(proj, sec, draft, refs=refs)
    try:
        client = llm.AsyncLLMClient(cfg)
        res = await client.chat(
            [{"role": "system", "content": brief["system"]}, {"role": "user", "content": brief["prompt"]}],
            stage="write",
            temperature=0.6,
            max_tokens=min(6000, max(1200, int(sec.get("target_words") or 800) * 2)),
        )
    except llm.LLMError as exc:
        raise HTTPException(502, _sanitize_web_error(exc)) from exc

    bal_after = billing.charge_usage(user.id, str(proj["id"]), "", "continue", res, billing_mode)
    credits_used = (
        billing.calculate_credits(res.model, res.prompt_tokens, res.completion_tokens)
        if billing_mode == "platform"
        else 0
    )
    tail = orchestrator.clean_body(res.content)
    merged = (draft.rstrip() + ("\n\n" if tail and not draft.endswith("\n") else "") + tail).strip()
    return ok({
        "continued_text": tail,
        "merged_text": merged,
        "finish_reason": res.finish_reason,
        "credits_used": credits_used,
        "balance_after": bal_after,
    })


@app.delete("/api/v1/projects/{pid}/drafts")
def clear_project_drafts(
    pid: str,
    kind: str = Query("all"),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    updates: dict[str, Any] = {}
    if kind in ("all", "truncated"):
        updates["truncated_drafts"] = []
    if kind in ("all", "pending"):
        updates["pending_drafts"] = []
    if updates:
        storage.update_project_meta(pid, updates)
    return ok({"cleared": list(updates.keys())})


@app.post("/api/v1/projects/{pid}/estimate")
def estimate_project_run(
    pid: str,
    body: EstimatePayload,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = auth.require_project_access(pid, user)
    secs = storage.list_sections(pid)
    stages = body.stages or list(STAGES)
    return ok(billing.estimate_run_cost(proj, secs, stages, user_id=user.id, only_empty=body.only_empty))


# ================================================================== Project Figures
@app.get("/api/v1/projects/{pid}/figures")
def list_project_figures(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    proj = auth.require_project_access(pid, user)
    owner = str(proj.get("user_id") or user.id)
    files = blob_store.list_project_files("figures", owner, pid)
    for f in files:
        f["url"] = f"/api/v1/projects/{pid}/figures/{quote(f['stored'])}"
        f["markdown"] = f"![图片说明](figure://{f['stored']})"
    return ok(files)


@app.post("/api/v1/projects/{pid}/figures")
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


@app.get("/api/v1/projects/{pid}/figures/{stored}")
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


# ================================================================== Pipeline protocol (Mode B)
@app.get("/api/v1/pipeline/stages")
def pipeline_stages():
    return ok([{"key": k, **prompts.role_info(k)} for k in STAGES])


@app.get("/api/v1/projects/{pid}/pipeline")
def pipeline_manifest(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(orchestrator.pipeline_manifest(pid))


@app.get("/api/v1/projects/{pid}/stages/{stage}/prompt")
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


@app.get("/api/v1/projects/{pid}/tasks")
def get_write_tasks(
    pid: str,
    group_size: int = Query(2, ge=1, le=6),
    only_empty: bool = False,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    tasks = orchestrator.build_tasks(pid, group_size=group_size, only_empty=only_empty)
    return ok({"count": len(tasks), "tasks": tasks})


@app.post("/api/v1/projects/{pid}/merge")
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


@app.post("/api/v1/projects/{pid}/stages/{stage}/submit")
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
@app.get("/api/v1/projects/{pid}/quality")
def quality(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(orchestrator.quality_check(pid))


@app.post("/api/v1/projects/{pid}/fix-terms")
def fix_terms(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(consistency.fix_terms(pid))


@app.post("/api/v1/projects/{pid}/renumber")
def renumber(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(orchestrator.finalize_text(pid, auto_fix_terms=False))


# ================================================================== Built-in agents (Mode A)
@app.post("/api/v1/projects/{pid}/run")
async def run_agents(
    pid: str,
    payload: dict[str, Any] = Body(default={}),
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    auth.require_project_access(pid, user)
    stages = payload.get("stages") or list(STAGES)
    job = await runner.start_job(pid, [str(s) for s in stages], payload.get("options") or {}, user_id=user.id)
    return ok(job)


@app.get("/api/v1/projects/{pid}/run")
def run_status(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok(runner.get_job(pid))


@app.post("/api/v1/projects/{pid}/run/cancel")
async def run_cancel(pid: str, user: auth.AuthUser = Depends(auth.get_current_user)):
    auth.require_project_access(pid, user)
    return ok({"cancelled": await runner.cancel_job(pid)})


@app.get("/api/v1/projects/{pid}/run/events")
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
@app.post("/api/v1/projects/{pid}/export")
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

    chk = consistency.check_consistency(proj, sections, refs)
    meta = dict(proj.get("meta") or {})
    history = list(meta.get("export_history") or [])
    next_ver = (max((int(h.get("version") or 0) for h in history), default=0)) + 1
    export_id = storage.new_id()
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
    archived_name = f"{pid}_v{next_ver}_{stamp}.{fmt}"
    archived_path = blob_store.target_path("exports", owner, pid, archived_name)
    latest_path = blob_store.target_path("exports", owner, pid, f"{pid}.{fmt}")

    if fmt == "md":
        exporter.build_markdown(proj, sections, refs, out_path=archived_path, user_id=owner)
        latest_path.write_bytes(archived_path.read_bytes())
        missing_figs: list[str] = []
    elif fmt == "docx":
        exporter.build_docx(proj, sections, refs, template_name=effective_tpl_name, out_path=archived_path, user_id=owner)
        latest_path.write_bytes(archived_path.read_bytes())
        missing_figs = list(getattr(exporter, "LAST_MISSING_FIGURES", []))
    else:
        raise HTTPException(400, "format 仅支持 docx / md")

    dl_url = f"/api/v1/projects/{pid}/export/download?format={fmt}&version_id={export_id}"
    total_chars = sum(consistency.count_chars(s.get("content") or "") for s in sections)
    entry = {
        "id": export_id,
        "version": next_ver,
        "format": fmt,
        "template": effective_tpl_name,
        "stored": archived_name,
        "filename": f"{sanitize_filename(proj.get('title') or '论文', 'paper')}_v{next_ver}.{fmt}",
        "size": archived_path.stat().st_size,
        "chars": total_chars,
        "references": len(refs),
        "is_draft": not bool(chk.get("can_export")),
        "created_at": time.time(),
        "download": dl_url,
    }
    history.insert(0, entry)
    storage.update_project_meta(pid, {"export_history": history[:20]})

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
        "export_history": history[:20],
    })


@app.get("/api/v1/projects/{pid}/export/download")
def export_download(
    pid: str,
    format: str = "docx",
    version_id: str | None = None,
    user: auth.AuthUser = Depends(auth.get_current_user),
):
    proj = auth.require_project_access(pid, user)
    fmt = "md" if format == "md" else "docx"
    owner = str(proj.get("user_id") or user.id)
    filename = f"{sanitize_filename(proj.get('title') or '论文', 'paper')}.{fmt}"
    stored_name = f"{pid}.{fmt}"
    if version_id:
        history = list((proj.get("meta") or {}).get("export_history") or [])
        hit = next((h for h in history if str(h.get("id")) == version_id), None)
        if not hit:
            raise HTTPException(404, "指定的历史导出版本不存在或已被清理")
        stored_name = str(hit.get("stored") or stored_name)
        fmt = "md" if hit.get("format") == "md" else "docx"
        filename = str(hit.get("filename") or filename)
    path = blob_store.resolve_existing("exports", owner, pid, stored_name)
    if not path:
        raise HTTPException(404, "请先导出")
    media = (
        "text/markdown; charset=utf-8"
        if fmt == "md"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return FileResponse(str(path), media_type=media, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
    })


# ================================================================== Static web
if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
