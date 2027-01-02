"""Authentication, JWT/Cookie session management, PAT tokens, and IDOR ownership guards."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import jwt
from fastapi import Depends, HTTPException, Request, Response

from . import storage
from .config import get_app_secret_key, get_cookie_secure, get_cors_origins, is_web_mode
from .crypto import generate_token, sha256_hex

ACCESS_COOKIE = "pf_access_token"
REFRESH_COOKIE = "pf_refresh_token"
PAT_PREFIX = "pf_live_"

ACCESS_TOKEN_TTL = 30 * 60           # 30 minutes
REFRESH_TOKEN_TTL = 14 * 24 * 3600   # 14 days


@dataclass
class AuthUser:
    id: str
    email: str
    username: str
    role: str
    credit_balance: int
    is_active: bool = True
    token_version: int = 1
    auth_via: str = "session"

    def to_public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "email": self.email,
            "username": self.username,
            "role": self.role,
            "credit_balance": self.credit_balance,
        }


LOCAL_USER = AuthUser(
    id="local",
    email="local@paperforge",
    username="本地用户",
    role="admin",
    credit_balance=999999999,
    is_active=True,
    auth_via="local",
)


def _user_from_row(row: dict[str, Any], *, auth_via: str = "session") -> AuthUser:
    return AuthUser(
        id=str(row["id"]),
        email=str(row["email"]),
        username=str(row["username"]),
        role=str(row.get("role") or "user"),
        credit_balance=int(row.get("credit_balance") or 0),
        is_active=bool(row.get("is_active", True)),
        token_version=int(row.get("token_version") or 1),
        auth_via=auth_via,
    )


def create_access_token(user: AuthUser) -> str:
    now_ts = int(time.time())
    payload = {
        "sub": user.id,
        "role": user.role,
        "tv": int(user.token_version or 1),
        "typ": "access",
        "iat": now_ts,
        "exp": now_ts + ACCESS_TOKEN_TTL,
    }
    return jwt.encode(payload, get_app_secret_key(), algorithm="HS256")


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        data = jwt.decode(token, get_app_secret_key(), algorithms=["HS256"])
        if data.get("typ") != "access" or not data.get("sub"):
            raise ValueError("invalid token type")
        return data
    except Exception as exc:
        raise HTTPException(401, "登录凭证无效或已过期") from exc


def issue_session(response: Response, user: AuthUser) -> dict[str, Any]:
    access_token = create_access_token(user)
    raw_refresh = generate_token("pf_rt_", nbytes=32)
    refresh_hash = sha256_hex(raw_refresh)
    storage.create_refresh_token(user.id, refresh_hash, time.time() + REFRESH_TOKEN_TTL)

    secure = get_cookie_secure()
    response.set_cookie(
        key=ACCESS_COOKIE,
        value=access_token,
        max_age=ACCESS_TOKEN_TTL,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=raw_refresh,
        max_age=REFRESH_TOKEN_TTL,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/api/v1/auth",
    )
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_TTL,
        "user": user.to_public(),
    }


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth")


def rotate_refresh_session(request: Request, response: Response) -> dict[str, Any]:
    raw_refresh = request.cookies.get(REFRESH_COOKIE) or ""
    if not raw_refresh:
        raise HTTPException(401, "未找到刷新令牌，请重新登录")
    token_hash = sha256_hex(raw_refresh)
    rec = storage.consume_refresh_token(token_hash)
    if not rec:
        clear_session_cookies(response)
        raise HTTPException(401, "刷新令牌无效或已过期，请重新登录")
    user_row = storage.get_user_by_id(str(rec["user_id"]))
    if not user_row or not user_row.get("is_active"):
        clear_session_cookies(response)
        raise HTTPException(401, "用户不可用")
    return issue_session(response, _user_from_row(user_row))


def _resolve_pat(raw_token: str) -> AuthUser:
    rec = storage.get_api_token_by_hash(sha256_hex(raw_token))
    if not rec or rec.get("revoked_at") is not None:
        raise HTTPException(401, "API 令牌无效或已吊销")
    exp = rec.get("expires_at")
    if exp is not None and float(exp) < time.time():
        raise HTTPException(401, "API 令牌已过期")
    user_row = storage.get_user_by_id(str(rec["user_id"]))
    if not user_row or not user_row.get("is_active"):
        raise HTTPException(401, "令牌关联用户不可用")
    try:
        storage.touch_api_token(str(rec["id"]))
    except Exception:
        pass
    return _user_from_row(user_row, auth_via="pat")


async def get_current_user(request: Request) -> AuthUser:
    if not is_web_mode():
        return LOCAL_USER

    auth_header = request.headers.get("Authorization") or ""
    token = ""
    auth_via = "cookie"
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        auth_via = "bearer"
        if token.startswith(PAT_PREFIX):
            return _resolve_pat(token)
    if not token:
        token = request.cookies.get(ACCESS_COOKIE) or ""
        auth_via = "cookie"
    if not token:
        raise HTTPException(401, "请先登录")

    claims = decode_access_token(token)
    user_row = storage.get_user_by_id(str(claims["sub"]))
    if not user_row or not user_row.get("is_active"):
        raise HTTPException(401, "账户不存在或已被禁用")
    if int(claims.get("tv") or 0) != int(user_row.get("token_version") or 1):
        raise HTTPException(401, "登录凭证已失效，请重新登录")
    return _user_from_row(user_row, auth_via=auth_via)


def _normalize_origin(raw: str) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    if val.lower() == "null":
        return "null"
    parsed = urlparse(val)
    if not parsed.scheme or not parsed.hostname:
        return ""
    scheme = parsed.scheme.lower()
    host = parsed.hostname.lower()
    port = parsed.port
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def guard_llm_invocation(
    request: Request,
    user: AuthUser,
    *,
    billing_mode: str,
    allow_pat_byok: bool = True,
) -> None:
    """Block PAT direct access to platform models and reject cross-site third-party callers."""
    if not is_web_mode():
        return
    if user.auth_via == "pat" and (billing_mode == "platform" or not allow_pat_byok):
        raise HTTPException(403, "外部 API 令牌仅限外部协作（Mode B）或自有 BYOK 接口，禁止直接调用平台内置模型")

    cors_allowed = {_normalize_origin(o) for o in get_cors_origins() if o}
    cors_allowed.discard("")
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc or "").split(",")[0].strip()
    req_origin = _normalize_origin(f"{proto}://{host}") if host else ""
    allowed = set(cors_allowed)
    if req_origin:
        allowed.add(req_origin)

    origin_hdr = request.headers.get("origin") or ""
    origin_norm = _normalize_origin(origin_hdr)
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in ("same-origin", "same-site", "none"):
        if not origin_norm or origin_norm not in cors_allowed:
            raise HTTPException(403, "拒绝跨站第三方来源调用模型接口")
    if origin_hdr:
        if origin_norm == "null" or not origin_norm or origin_norm not in allowed:
            raise HTTPException(403, "拒绝未授权第三方站点调用模型接口")
    else:
        ref_hdr = request.headers.get("referer") or ""
        if ref_hdr:
            ref_origin = _normalize_origin(ref_hdr)
            if ref_origin and ref_origin not in allowed:
                raise HTTPException(403, "拒绝未授权第三方站点调用模型接口")


def has_valid_session(request: Request) -> bool:
    """Lightweight non-throwing session check so /api/v1/meta prevents unauthenticated 401 noise."""
    if not is_web_mode():
        return True
    try:
        auth_header = request.headers.get("Authorization") or ""
        token = ""
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
            if token.startswith(PAT_PREFIX):
                rec = storage.get_api_token_by_hash(sha256_hex(token))
                if not rec or rec.get("revoked_at") is not None:
                    return False
                exp = rec.get("expires_at")
                if exp is not None and float(exp) < time.time():
                    return False
                urow = storage.get_user_by_id(str(rec["user_id"]))
                return bool(urow and urow.get("is_active"))
        if not token:
            token = request.cookies.get(ACCESS_COOKIE) or ""
        if token:
            try:
                data = jwt.decode(token, get_app_secret_key(), algorithms=["HS256"])
                if data.get("typ") == "access" and data.get("sub"):
                    urow = storage.get_user_by_id(str(data["sub"]))
                    if (
                        urow
                        and urow.get("is_active")
                        and int(data.get("tv") or 0) == int(urow.get("token_version") or 1)
                    ):
                        return True
            except Exception:
                pass
        raw_rt = request.cookies.get(REFRESH_COOKIE) or ""
        if raw_rt:
            rt = storage.get_refresh_token_by_hash(sha256_hex(raw_rt))
            if rt and rt.get("revoked_at") is None and float(rt.get("expires_at") or 0) >= time.time():
                urow = storage.get_user_by_id(str(rt["user_id"]))
                return bool(urow and urow.get("is_active"))
        return False
    except Exception:
        return False


async def require_admin(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if is_web_mode() and user.role != "admin":
        raise HTTPException(403, "仅管理员可访问此接口")
    return user


def require_project_access(pid: str, user: AuthUser) -> dict[str, Any]:
    """Return project only if it exists and belongs to the user (uniform 404 prevents IDOR probing)."""
    if is_web_mode():
        proj = storage.get_project(pid, user_id=user.id)
    else:
        proj = storage.get_project(pid)
    if not proj:
        raise HTTPException(404, "项目不存在")
    return proj


def require_section_access(sid: str, user: AuthUser) -> tuple[dict[str, Any], dict[str, Any]]:
    sec = storage.get_section(sid)
    if not sec:
        raise HTTPException(404, "章节不存在")
    proj = require_project_access(str(sec["project_id"]), user)
    return sec, proj


def require_reference_access(rid: str, user: AuthUser) -> tuple[dict[str, Any], dict[str, Any]]:
    ref = storage.get_reference(rid)
    if not ref:
        raise HTTPException(404, "文献不存在")
    proj = require_project_access(str(ref["project_id"]), user)
    return ref, proj
