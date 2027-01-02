"""FastAPI application entrypoint mounting modular APIRouters for local & web SaaS modes."""
from __future__ import annotations

import logging
import mimetypes
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Body, Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError

from . import (
    __version__,
    auth,
    billing,
    crypto,
    docprofiles,
    ratelimit,
    storage,
    templates,
)
from .config import (
    DEGREE_PROFILES,
    DOC_TYPES,
    STAGES,
    WEB_DIR,
    get_admin_bootstrap,
    get_cors_origins,
    get_deploy_mode,
    get_platform_llm_config,
    is_web_mode,
    llm_ready,
    masked_config,
    save_config,
    smtp_ready,
    validate_startup_config,
)
from .routes import admin, auth_account, pipeline_export, projects_refs
from .routes.deps import (  # noqa: F401
    MAX_FIGURE_BYTES,
    MAX_MATERIAL_CHARS,
    MAX_REF_IMPORT_BYTES,
    MAX_TEMPLATE_DOCX_BYTES,
    MAX_UPLOAD_BYTES,
    _EMAIL_RE,
    _ensure_not_running,
    _insert_parsed_refs,
    _merge_material_preserving_head,
    _norm_email,
    _read_upload_limited,
    _sanitize_web_error,
    ok,
)

# Ensure proper JS MIME type for native ES Modules on Windows/minimal containers
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")

log = logging.getLogger(__name__)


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
def meta():
    return ok({
        "version": __version__,
        "deploy_mode": get_deploy_mode(),
        "auth_required": is_web_mode(),
        "allow_signup": billing.effective_allow_signup() if is_web_mode() else True,
        "require_email_verification": billing.effective_require_email_verification() if is_web_mode() else False,
        "smtp_ready": smtp_ready(),
        "stages": STAGES,
        "doc_types": DOC_TYPES,
        "degree_profiles": DEGREE_PROFILES,
        "doc_profiles": {k: docprofiles.get_profile(k) for k in DOC_TYPES},
        "templates": templates.list_templates(),
    })


@app.get("/api/v1/config")
def get_config(user: auth.AuthUser = Depends(auth.get_current_user)):
    if is_web_mode():
        return ok(billing.masked_user_llm_config(user.id))
    return ok(masked_config())


@app.post("/api/v1/config")
def put_config(
    payload: dict[str, Any] = Body(...),
    _: auth.AuthUser = Depends(auth.require_admin),
):
    if is_web_mode():
        return ok(masked_config())
    save_config(payload)
    return ok(masked_config())


# Mount modular domain routers
app.include_router(auth_account.router)
app.include_router(admin.router)
app.include_router(projects_refs.router)
app.include_router(pipeline_export.router)

# Static web (must stay last so API routes take precedence)
if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
