"""Configuration management and path security utilities.

Precedence: OS environment variables > .env file > data/config.json > defaults.
Supports dual deployment modes:
- DEPLOY_MODE=local (default): single-user offline-friendly workbench using SQLite WAL
- DEPLOY_MODE=web: public multi-user SaaS mode with auth, BYOK encryption, billing, and Redis/ARQ
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parents[2]
WEB_DIR = BASE_DIR / "web"

STAGES = ("plan", "literature", "write", "review", "edit")
API_FORMATS = ("auto", "responses", "chat_completions")


def normalize_api_format(val: Any) -> str:
    """Normalize configured LLM wire protocol to auto | responses | chat_completions."""
    raw = str(val or "").strip().lower().rstrip("/")
    if not raw or raw == "auto":
        return "auto"
    if raw in ("responses", "response", "/responses", "/v1/responses"):
        return "responses"
    if raw in ("chat_completions", "chat", "chat/completions", "/chat/completions", "/v1/chat/completions"):
        return "chat_completions"
    return "auto"

DEFAULT_MODEL_PRICING: dict[str, dict[str, float]] = {
    "default": {"input": 1.0, "output": 2.0},
    "deepseek-chat": {"input": 1.0, "output": 2.0},
    "deepseek-reasoner": {"input": 2.0, "output": 8.0},
}

DEFAULTS: dict[str, Any] = {
    "llm_base_url": "",
    "llm_api_key": "",
    "llm_model": "deepseek-chat",
    "llm_api_format": "auto",
    "llm_timeout": 120,
    "llm_max_concurrency": 3,
    "stage_models": {s: "" for s in STAGES},
    "openalex_mailto": "",
    "crossref_mailto": "",
    "semantic_api_key": "",
    "sources_enabled": {
        "openalex": True,
        "crossref": True,
        "semantic": False,
    },
    "default_ref_count": 25,
}

DEGREE_PROFILES: dict[str, dict[str, Any]] = {
    "专科": {"words": 6000, "depth": "practical", "chapters": 4},
    "本科": {"words": 10000, "depth": "standard", "chapters": 5},
    "硕士": {"words": 25000, "depth": "deep", "chapters": 6},
    "博士": {"words": 45000, "depth": "research", "chapters": 7},
}

DOC_TYPES: dict[str, str] = {
    "毕业初稿": "毕业论文",
    "开题报告": "开题报告",
    "设计方案报告": "本科毕业论文（设计）方案报告",
    "课程文章": "课程论文",
    "文献综述": "文献综述",
    "期刊文稿": "期刊论文",
    "任务书": "任务书",
    "实践报告": "实践报告",
}

_DOTENV_CACHE: dict[str, str] | None = None


def _load_dotenv() -> dict[str, str]:
    global _DOTENV_CACHE
    if _DOTENV_CACHE is not None:
        return _DOTENV_CACHE
    env_path = BASE_DIR / ".env"
    parsed: dict[str, str] = {}
    if env_path.exists():
        for raw in env_path.read_text("utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k:
                parsed[k] = v
    _DOTENV_CACHE = parsed
    return parsed


def _env(key: str) -> str | None:
    val = os.getenv(key)
    if val is not None and val != "":
        return val
    return _load_dotenv().get(key) or None


def get_data_dir() -> Path:
    override = os.getenv("PAPERFORGE_DATA_DIR")
    d = Path(override) if override else (BASE_DIR / "data")
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_db_path() -> Path:
    return get_data_dir() / "app.db"


def get_config_path() -> Path:
    return get_data_dir() / "config.json"


def get_exports_dir() -> Path:
    d = get_data_dir() / "exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_uploads_dir() -> Path:
    d = get_data_dir() / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_templates_dir() -> Path:
    d = get_data_dir() / "templates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_child_path(base_dir: Path, filename: str) -> Path:
    """Resolve a single-segment filename strictly inside base_dir.

    Raises ValueError on any path traversal attempt or invalid filename.
    """
    if not filename or "\x00" in filename:
        raise ValueError("无效的文件名")
    if "/" in filename or "\\" in filename or filename in (".", ".."):
        raise ValueError("文件名不能包含路径分隔符")
    base = base_dir.resolve()
    target = (base / filename).resolve()
    if target.parent != base:
        raise ValueError("非法的路径访问")
    return target


def sanitize_filename(name: str, fallback: str = "file") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return (cleaned[:80] or fallback)


def load_config() -> dict[str, Any]:
    cfg: dict[str, Any] = json.loads(json.dumps(DEFAULTS))
    saved = _load_file_config_decoded()
    if saved:
        for k, v in saved.items():
            if k == "stage_models" and isinstance(v, dict):
                cfg["stage_models"].update({s: str(v.get(s) or "") for s in STAGES})
            elif k == "sources_enabled" and isinstance(v, dict):
                cfg["sources_enabled"].update({sk: bool(sv) for sk, sv in v.items()})
            elif k in DEFAULTS:
                cfg[k] = v

    # Apply in-memory session-only secrets (never written to disk)
    for sk, sv in _SESSION_SECRETS.items():
        if sk in DEFAULTS and sv:
            cfg[sk] = sv

    # Strict layer priority: DEFAULTS < config.json < .env < os.environ
    # Within each layer, LLM_* always takes precedence over OPENAI_* aliases.
    dotenv = _load_dotenv()
    alias_pairs = [
        ("OPENAI_BASE_URL", "llm_base_url"),
        ("LLM_BASE_URL", "llm_base_url"),
        ("OPENAI_API_KEY", "llm_api_key"),
        ("LLM_API_KEY", "llm_api_key"),
        ("LLM_MODEL", "llm_model"),
        ("OPENAI_API_FORMAT", "llm_api_format"),
        ("LLM_API_FORMAT", "llm_api_format"),
        ("OPENALEX_MAILTO", "openalex_mailto"),
        ("CROSSREF_MAILTO", "crossref_mailto"),
        ("SEMANTIC_API_KEY", "semantic_api_key"),
    ]
    for source_map in (dotenv, os.environ):
        for env_key, cfg_key in alias_pairs:
            v = source_map.get(env_key)
            if v is not None and v != "":
                cfg[cfg_key] = v
    cfg["llm_api_format"] = normalize_api_format(cfg.get("llm_api_format"))

    for int_env, cfg_key, lo, hi in (
        ("LLM_TIMEOUT", "llm_timeout", 10, 600),
        ("LLM_MAX_CONCURRENCY", "llm_max_concurrency", 1, 10),
    ):
        v = _env(int_env)
        if v:
            try:
                cfg[cfg_key] = max(lo, min(hi, int(v)))
            except ValueError:
                pass

    for stage in STAGES:
        v = _env(f"LLM_MODEL_{stage.upper()}")
        if v:
            cfg["stage_models"][stage] = v

    return cfg


_SESSION_SECRETS: dict[str, str] = {}
_ENC_PREFIX = "enc:"


def _get_local_fernet():
    from cryptography.fernet import Fernet

    key_file = get_data_dir() / ".local_fernet.key"
    if key_file.exists():
        raw = key_file.read_bytes().strip()
    else:
        raw = Fernet.generate_key()
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_bytes(raw)
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
    return Fernet(raw)


def _encrypt_local_secret(value: str) -> str:
    if not value:
        return ""
    if value.startswith(_ENC_PREFIX):
        return value
    return _ENC_PREFIX + _get_local_fernet().encrypt(value.encode("utf-8")).decode("ascii")


def _decrypt_local_secret(value: str) -> str:
    if not value or not value.startswith(_ENC_PREFIX):
        return value
    try:
        return _get_local_fernet().decrypt(value[len(_ENC_PREFIX):].encode("ascii")).decode("utf-8")
    except Exception:
        return ""


def _load_file_config_decoded() -> dict[str, Any]:
    cfg_path = get_config_path()
    if not cfg_path.exists():
        return {}
    try:
        raw = json.loads(cfg_path.read_text("utf-8"))
        if not isinstance(raw, dict):
            return {}
        for sk in ("llm_api_key", "semantic_api_key"):
            if isinstance(raw.get(sk), str) and raw[sk].startswith(_ENC_PREFIX):
                raw[sk] = _decrypt_local_secret(raw[sk])
        return raw
    except Exception:
        return {}


def save_config(patch: dict[str, Any]) -> dict[str, Any]:
    cfg_path = get_config_path()
    current: dict[str, Any] = {}
    if cfg_path.exists():
        try:
            current = json.loads(cfg_path.read_text("utf-8"))
        except Exception:
            current = {}

    session_only = bool(patch.get("session_only"))
    for k, v in patch.items():
        if k not in DEFAULTS:
            continue
        # Empty api key in patch preserves existing saved key unless explicitly cleared via clear_api_key
        if k in ("llm_api_key", "semantic_api_key"):
            if v is None or v == "":
                continue
            secret_val = str(v).strip()
            if session_only:
                _SESSION_SECRETS[k] = secret_val
                current.pop(k, None)
            else:
                _SESSION_SECRETS.pop(k, None)
                current[k] = _encrypt_local_secret(secret_val)
            continue
        if k == "stage_models" and isinstance(v, dict):
            merged = dict(current.get("stage_models") or {s: "" for s in STAGES})
            for s in STAGES:
                if s in v:
                    merged[s] = str(v[s] or "").strip()
            current["stage_models"] = merged
        elif k == "sources_enabled" and isinstance(v, dict):
            merged = dict(DEFAULTS["sources_enabled"])
            merged.update(current.get("sources_enabled") or {})
            for sk in ("openalex", "crossref", "semantic"):
                if sk in v:
                    merged[sk] = bool(v[sk])
            current["sources_enabled"] = merged
        elif k == "llm_timeout":
            current[k] = max(10, min(600, int(v)))
        elif k == "llm_max_concurrency":
            current[k] = max(1, min(10, int(v)))
        elif k == "llm_api_format":
            current[k] = normalize_api_format(v)
        else:
            current[k] = v

    if patch.get("clear_api_key"):
        _SESSION_SECRETS.pop("llm_api_key", None)
        current["llm_api_key"] = ""
    if patch.get("clear_semantic_key"):
        _SESSION_SECRETS.pop("semantic_api_key", None)
        current["semantic_api_key"] = ""

    # Upgrade any legacy plaintext key still sitting in config.json on next save
    for sk in ("llm_api_key", "semantic_api_key"):
        val = current.get(sk)
        if isinstance(val, str) and val and not val.startswith(_ENC_PREFIX):
            current[sk] = _encrypt_local_secret(val)

    cfg_path.write_text(json.dumps(current, ensure_ascii=False, indent=2), "utf-8")
    try:
        os.chmod(cfg_path, 0o600)
    except OSError:
        pass
    return load_config()


def llm_ready(cfg: dict[str, Any] | None = None) -> bool:
    c = cfg if cfg is not None else load_config()
    return bool(str(c.get("llm_base_url") or "").strip() and str(c.get("llm_api_key") or "").strip())


def resolve_stage_model(stage: str, cfg: dict[str, Any] | None = None) -> str:
    c = cfg if cfg is not None else load_config()
    override = (c.get("stage_models") or {}).get(stage, "").strip()
    return override or str(c.get("llm_model") or "deepseek-chat").strip()


def masked_config() -> dict[str, Any]:
    cfg = load_config()
    safe = {k: v for k, v in cfg.items() if "key" not in k}
    safe["has_api_key"] = bool(cfg.get("llm_api_key"))
    safe["has_semantic_key"] = bool(cfg.get("semantic_api_key"))
    safe["llm_ready"] = llm_ready(cfg)
    safe["degree_profiles"] = DEGREE_PROFILES
    safe["doc_types"] = DOC_TYPES
    return safe


# ------------------------------------------------------------------ Dual-mode (local | web) settings
def get_deploy_mode() -> str:
    mode = (_env("DEPLOY_MODE") or "local").strip().lower()
    return "web" if mode == "web" else "local"


def is_web_mode() -> bool:
    return get_deploy_mode() == "web"


def get_database_url() -> str:
    raw = (_env("DATABASE_URL") or "").strip()
    if raw:
        # Normalize legacy postgres:// or bare postgresql:// URLs to psycopg3 driver
        if raw.startswith("postgres://"):
            return "postgresql+psycopg://" + raw[len("postgres://"):]
        if raw.startswith("postgresql://"):
            return "postgresql+psycopg://" + raw[len("postgresql://"):]
        return raw
    db_path = get_db_path().resolve().as_posix()
    return f"sqlite:///{db_path}"


def get_redis_url() -> str:
    return (_env("REDIS_URL") or "").strip()


def get_app_secret_key() -> str:
    val = (_env("APP_SECRET_KEY") or "").strip()
    if val:
        return val
    return "local-dev-insecure-secret-key-do-not-use-in-web"


def get_encryption_secret() -> str:
    val = (_env("KEY_ENCRYPTION_SECRET") or "").strip()
    if val:
        return val
    return "local-dev-insecure-encryption-key-do-not-use-in-web"


def get_int_env(key: str, default: int, lo: int = 0, hi: int = 10**12) -> int:
    raw = _env(key)
    if not raw:
        return default
    try:
        return max(lo, min(hi, int(raw)))
    except ValueError:
        return default


def get_bool_env(key: str, default: bool = False) -> bool:
    raw = _env(key)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def get_initial_user_credits() -> int:
    return get_int_env("INITIAL_USER_CREDITS", 50000, lo=0)


def get_min_start_credits() -> int:
    return get_int_env("MIN_START_CREDITS", 500, lo=0)


def get_max_concurrent_jobs_per_user() -> int:
    return get_int_env("MAX_CONCURRENT_JOBS_PER_USER", 1, lo=1, hi=10)


def get_allow_signup() -> bool:
    return get_bool_env("ALLOW_SIGNUP", True)


def get_cookie_secure() -> bool:
    return get_bool_env("COOKIE_SECURE", False)


def get_cors_origins() -> list[str]:
    raw = (_env("CORS_ORIGINS") or "").strip()
    if not raw:
        return []
    return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]


def get_admin_bootstrap() -> tuple[str, str, str]:
    email = (_env("ADMIN_EMAIL") or "").strip().lower()
    password = _env("ADMIN_PASSWORD") or ""
    username = (_env("ADMIN_USERNAME") or "管理员").strip()[:40] or "管理员"
    return email, password, username


def get_require_email_verification() -> bool:
    return get_bool_env("REQUIRE_EMAIL_VERIFICATION", True)


def get_email_code_ttl_seconds() -> int:
    return get_int_env("EMAIL_CODE_TTL_SECONDS", 600, lo=60, hi=3600)


def get_smtp_config() -> dict[str, Any]:
    host = (_env("SMTP_HOST") or "").strip()
    port = get_int_env("SMTP_PORT", 465, lo=1, hi=65535)
    user = (_env("SMTP_USER") or "").strip()
    password = _env("SMTP_PASSWORD") or ""
    from_addr = (_env("SMTP_FROM") or user).strip()
    use_ssl = get_bool_env("SMTP_USE_SSL", port == 465)
    use_tls = get_bool_env("SMTP_USE_TLS", False)
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "from_addr": from_addr,
        "use_ssl": use_ssl,
        "use_tls": use_tls,
    }


def smtp_ready() -> bool:
    cfg = get_smtp_config()
    return bool(cfg["host"] and cfg["from_addr"])


def get_model_pricing() -> dict[str, dict[str, float]]:
    pricing: dict[str, dict[str, float]] = {
        k: dict(v) for k, v in DEFAULT_MODEL_PRICING.items()
    }
    raw = (_env("MODEL_PRICING_JSON") or "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for model_name, rates in parsed.items():
                    if isinstance(rates, dict):
                        pricing[str(model_name).strip().lower()] = {
                            "input": max(0.0, float(rates.get("input", 1.0))),
                            "output": max(0.0, float(rates.get("output", 2.0))),
                        }
        except Exception:
            pass
    return pricing


def get_platform_llm_config() -> dict[str, Any]:
    """Return platform-level LLM config (never polluted by personal web user overrides)."""
    cfg = load_config()
    return {
        "llm_base_url": str(cfg.get("llm_base_url") or "").strip(),
        "llm_api_key": str(cfg.get("llm_api_key") or "").strip(),
        "llm_model": str(cfg.get("llm_model") or "deepseek-chat").strip(),
        "llm_api_format": normalize_api_format(cfg.get("llm_api_format")),
        "llm_timeout": int(cfg.get("llm_timeout") or 120),
        "llm_max_concurrency": int(cfg.get("llm_max_concurrency") or 3),
        "stage_models": dict(cfg.get("stage_models") or {s: "" for s in STAGES}),
    }


def validate_startup_config() -> None:
    """Fail fast on insecure or missing production settings when DEPLOY_MODE=web."""
    if not is_web_mode():
        return
    secret = (_env("APP_SECRET_KEY") or "").strip()
    enc = (_env("KEY_ENCRYPTION_SECRET") or "").strip()
    if len(secret) < 16:
        raise RuntimeError(
            "DEPLOY_MODE=web 必须配置长度至少 16 位的 APP_SECRET_KEY（用于 JWT 签名）"
        )
    if len(enc) < 16:
        raise RuntimeError(
            "DEPLOY_MODE=web 必须配置长度至少 16 位的 KEY_ENCRYPTION_SECRET（用于加密用户 BYOK API Key）"
        )
