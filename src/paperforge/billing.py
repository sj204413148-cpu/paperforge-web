"""Hybrid LLM resolution (platform default vs encrypted BYOK) and atomic credit billing."""
from __future__ import annotations

import math
import re
from typing import Any

from . import storage
from .config import (
    STAGES,
    _url_origin,
    get_allow_signup,
    get_initial_user_credits,
    get_llm_run_rate_limit_per_hour,
    get_min_start_credits,
    get_model_pricing,
    get_platform_llm_config,
    get_platform_model_alias,
    get_require_email_verification,
    is_web_mode,
    llm_ready,
    load_config,
    normalize_api_format,
    resolve_stage_llm_config,
    smtp_ready,
    validate_stage_configs_keys,
)
from .crypto import decrypt_secret, encrypt_secret, validate_external_base_url
from .llm import LLMResult

PLATFORM_LLM_SETTING_KEY = "platform_llm_override"


class InsufficientCreditsError(RuntimeError):
    """Raised when a user lacks sufficient platform credits to launch or continue a job."""


# ------------------------------------------------------------------ Dynamic Admin-Controlled Settings
def effective_initial_user_credits() -> int:
    val = storage.get_system_setting("initial_user_credits")
    if val is None:
        return get_initial_user_credits()
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return get_initial_user_credits()


def effective_min_start_credits() -> int:
    val = storage.get_system_setting("min_start_credits")
    if val is None:
        return get_min_start_credits()
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return get_min_start_credits()


def effective_allow_signup() -> bool:
    val = storage.get_system_setting("allow_signup")
    if val is None:
        return get_allow_signup()
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def effective_require_email_verification() -> bool:
    val = storage.get_system_setting("require_email_verification")
    if val is None:
        return get_require_email_verification()
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _load_platform_override() -> dict[str, Any]:
    if not is_web_mode():
        return {}
    try:
        raw = storage.get_system_setting(PLATFORM_LLM_SETTING_KEY)
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def effective_platform_model_alias() -> str:
    ov = _load_platform_override()
    val = str(ov.get("alias") or "").strip()
    return val or get_platform_model_alias()


def effective_llm_run_rate_limit_per_hour() -> int:
    if not is_web_mode():
        return get_llm_run_rate_limit_per_hour()
    val = storage.get_system_setting("llm_run_rate_limit_per_hour")
    if val is None:
        return get_llm_run_rate_limit_per_hour()
    try:
        return max(1, min(200, int(val)))
    except (TypeError, ValueError):
        return get_llm_run_rate_limit_per_hour()


def effective_model_pricing() -> dict[str, dict[str, float]]:
    base = {k: dict(v) for k, v in get_model_pricing().items()}
    ov = _load_platform_override()
    custom = ov.get("model_pricing")
    if isinstance(custom, dict):
        for model_name, rates in custom.items():
            if isinstance(rates, dict):
                key = str(model_name).strip().lower()
                if key:
                    base[key] = {
                        "input": max(0.0, float(rates.get("input", 1.0))),
                        "output": max(0.0, float(rates.get("output", 2.0))),
                    }
    return base


def get_effective_platform_llm_config() -> dict[str, Any]:
    """Effective platform LLM config: admin DB override takes precedence over env vars."""
    cfg = get_platform_llm_config()
    ov = _load_platform_override()
    if not ov:
        return cfg

    ov_url = str(ov.get("base_url") or "").strip()
    if ov_url:
        cfg["llm_base_url"] = ov_url
    if ov.get("cleared_primary_key"):
        cfg["llm_api_key"] = ""
    elif str(ov.get("api_key_encrypted") or "").strip():
        cfg["llm_api_key"] = decrypt_secret(str(ov["api_key_encrypted"]))
    ov_model = str(ov.get("llm_model") or "").strip()
    if ov_model:
        cfg["llm_model"] = ov_model
    ov_fmt = str(ov.get("api_format") or "").strip()
    if ov_fmt:
        cfg["llm_api_format"] = normalize_api_format(ov_fmt)
    if ov.get("llm_timeout") is not None:
        try:
            cfg["llm_timeout"] = max(10, min(600, int(ov["llm_timeout"])))
        except (TypeError, ValueError):
            pass
    if ov.get("llm_max_concurrency") is not None:
        try:
            cfg["llm_max_concurrency"] = max(1, min(10, int(ov["llm_max_concurrency"])))
        except (TypeError, ValueError):
            pass

    ov_sc = ov.get("stage_configs") if isinstance(ov.get("stage_configs"), dict) else {}
    merged_sc: dict[str, dict[str, str]] = {}
    merged_sm: dict[str, str] = {}
    base_sc = cfg.get("stage_configs") or {}
    base_sm = cfg.get("stage_models") or {}
    for s in STAGES:
        b = dict(base_sc.get(s) or {"base_url": "", "api_key": "", "model": "", "api_format": ""})
        o = ov_sc.get(s) if isinstance(ov_sc.get(s), dict) else {}
        if "base_url" in o:
            b["base_url"] = str(o.get("base_url") or "").strip()
        if "model" in o:
            b["model"] = str(o.get("model") or "").strip()
        if "api_format" in o:
            fmt_raw = str(o.get("api_format") or "").strip()
            b["api_format"] = normalize_api_format(fmt_raw) if fmt_raw else ""
        if o.get("cleared_key"):
            b["api_key"] = ""
        elif str(o.get("api_key_encrypted") or "").strip():
            b["api_key"] = decrypt_secret(str(o["api_key_encrypted"]))
        merged_sc[s] = b
        merged_sm[s] = b["model"] if "model" in o else str(base_sm.get(s) or b["model"] or "")
    cfg["stage_configs"] = merged_sc
    cfg["stage_models"] = merged_sm
    return cfg


def get_admin_platform_llm_config_view() -> dict[str, Any]:
    """Masked platform LLM config for admin console editor (never returns plaintext/encrypted keys)."""
    eff = get_effective_platform_llm_config()
    ov = _load_platform_override()
    sc_eff = eff.get("stage_configs") or {}
    sc_view = {
        s: {
            "base_url": str((sc_eff.get(s) or {}).get("base_url") or ""),
            "model": str((sc_eff.get(s) or {}).get("model") or (eff.get("stage_models") or {}).get(s) or ""),
            "api_format": str((sc_eff.get(s) or {}).get("api_format") or ""),
            "has_api_key": bool((sc_eff.get(s) or {}).get("api_key")),
        }
        for s in STAGES
    }
    return {
        "alias": effective_platform_model_alias(),
        "base_url": str(eff.get("llm_base_url") or ""),
        "has_api_key": bool(eff.get("llm_api_key")),
        "llm_model": str(eff.get("llm_model") or "deepseek-chat"),
        "api_format": normalize_api_format(eff.get("llm_api_format")),
        "llm_timeout": int(eff.get("llm_timeout") or 120),
        "llm_max_concurrency": int(eff.get("llm_max_concurrency") or 3),
        "stage_configs": sc_view,
        "model_pricing": effective_model_pricing(),
        "ready": llm_ready(eff),
        "has_override": bool(ov),
    }


def save_admin_platform_llm_config(payload: dict[str, Any], *, updated_by: str = "") -> dict[str, Any]:
    """Persist admin-controlled platform LLM override (Fernet-encrypted keys) into system_settings."""
    ov = dict(_load_platform_override())
    env_base = get_platform_llm_config()

    if "alias" in payload and payload["alias"] is not None:
        ov["alias"] = str(payload["alias"]).strip()[:40]
    if "base_url" in payload and payload["base_url"] is not None:
        ov["base_url"] = str(payload["base_url"]).strip()
    if "llm_model" in payload and payload["llm_model"] is not None:
        ov["llm_model"] = str(payload["llm_model"]).strip() or "deepseek-chat"
    if "api_format" in payload and payload["api_format"] is not None:
        ov["api_format"] = normalize_api_format(payload["api_format"])
    if payload.get("llm_timeout") is not None:
        ov["llm_timeout"] = max(10, min(600, int(payload["llm_timeout"])))
    if payload.get("llm_max_concurrency") is not None:
        ov["llm_max_concurrency"] = max(1, min(10, int(payload["llm_max_concurrency"])))

    if payload.get("clear_api_key"):
        ov["api_key_encrypted"] = ""
        ov["cleared_primary_key"] = True
    elif str(payload.get("api_key") or "").strip():
        ov["api_key_encrypted"] = encrypt_secret(str(payload["api_key"]).strip())
        ov["cleared_primary_key"] = False

    prev_sc = ov.get("stage_configs") if isinstance(ov.get("stage_configs"), dict) else {}
    env_sc = env_base.get("stage_configs") or {}
    next_sc: dict[str, dict[str, Any]] = {}
    incoming_sc = payload.get("stage_configs") if isinstance(payload.get("stage_configs"), dict) else {}
    for s in STAGES:
        p_item = dict(prev_sc.get(s) or {}) if isinstance(prev_sc.get(s), dict) else {}
        inc = incoming_sc.get(s)
        if isinstance(inc, dict):
            p_item["base_url"] = str(inc.get("base_url") or "").strip()
            p_item["model"] = str(inc.get("model") or "").strip()
            fmt_raw = str(inc.get("api_format") or "").strip()
            p_item["api_format"] = normalize_api_format(fmt_raw) if fmt_raw else ""
            if inc.get("clear_api_key"):
                p_item["api_key_encrypted"] = ""
                p_item["cleared_key"] = True
            elif str(inc.get("api_key") or "").strip():
                p_item["api_key_encrypted"] = encrypt_secret(str(inc["api_key"]).strip())
                p_item["cleared_key"] = False
        next_sc[s] = p_item
    ov["stage_configs"] = next_sc

    if "model_pricing" in payload and payload["model_pricing"] is not None:
        if not isinstance(payload["model_pricing"], dict):
            raise ValueError("模型积分倍率必须为 JSON 对象")
        cleaned_pricing: dict[str, dict[str, float]] = {}
        for mname, rates in payload["model_pricing"].items():
            if not isinstance(rates, dict):
                raise ValueError(f"模型 {mname} 的倍率配置格式无效")
            mk = str(mname).strip().lower()
            if not mk:
                continue
            cleaned_pricing[mk] = {
                "input": max(0.0, float(rates.get("input", 1.0))),
                "output": max(0.0, float(rates.get("output", 2.0))),
            }
        ov["model_pricing"] = cleaned_pricing

    eff_primary_url = str(ov.get("base_url") or env_base.get("llm_base_url") or "").strip()
    sc_check: dict[str, dict[str, Any]] = {}
    for s in STAGES:
        it = next_sc[s]
        env_it = env_sc.get(s) or {}
        eff_s_url = str(it["base_url"] if "base_url" in it else (env_it.get("base_url") or "")).strip()
        if it.get("cleared_key"):
            has_s_key = False
        else:
            has_s_key = bool(str(it.get("api_key_encrypted") or "").strip() or str(env_it.get("api_key") or "").strip())
        sc_check[s] = {"base_url": eff_s_url, "has_api_key": has_s_key}
    validate_stage_configs_keys(eff_primary_url, sc_check)

    storage.upsert_system_settings({PLATFORM_LLM_SETTING_KEY: ov}, updated_by=updated_by)
    return get_admin_platform_llm_config_view()


def get_admin_settings_view() -> dict[str, Any]:
    return {
        "initial_user_credits": effective_initial_user_credits(),
        "min_start_credits": effective_min_start_credits(),
        "allow_signup": effective_allow_signup(),
        "require_email_verification": effective_require_email_verification(),
        "llm_run_rate_limit_per_hour": effective_llm_run_rate_limit_per_hour(),
        "smtp_ready": smtp_ready(),
    }


def _decrypt_user_stage_configs(raw_sc: Any) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    sc_map = raw_sc if isinstance(raw_sc, dict) else {}
    for s in STAGES:
        item = sc_map.get(s) if isinstance(sc_map.get(s), dict) else {}
        s_url = str(item.get("base_url") or "").strip()
        if s_url:
            s_url = validate_external_base_url(s_url, allow_private=False)
        enc_skey = str(item.get("api_key_encrypted") or "").strip()
        s_key = decrypt_secret(enc_skey) if enc_skey else ""
        s_fmt_raw = str(item.get("api_format") or "").strip()
        out[s] = {
            "base_url": s_url,
            "api_key": s_key,
            "model": str(item.get("model") or "").strip(),
            "api_format": normalize_api_format(s_fmt_raw) if s_fmt_raw else "",
        }
    return out


def resolve_effective_llm_config(user_id: str) -> tuple[dict[str, Any], str]:
    """Return (llm_config, billing_mode) where billing_mode is 'local' | 'byok' | 'platform'."""
    if not is_web_mode():
        return load_config(), "local"

    user_cfg = storage.get_user_llm_config(user_id)
    if user_cfg and user_cfg.get("use_byok"):
        base_url = str(user_cfg.get("base_url") or "").strip()
        enc_key = str(user_cfg.get("api_key_encrypted") or "").strip()
        stage_configs = _decrypt_user_stage_configs(user_cfg.get("stage_configs"))
        primary_ready = bool(base_url and enc_key)
        any_stage_ready = any(bool(v["base_url"] and v["api_key"]) for v in stage_configs.values())
        if primary_ready or any_stage_ready:
            safe_url = validate_external_base_url(base_url, allow_private=False) if base_url else ""
            api_key = decrypt_secret(enc_key) if enc_key else ""
            stage_models_raw = user_cfg.get("stage_models") or {}
            platform = get_effective_platform_llm_config()
            cfg = {
                "llm_base_url": safe_url,
                "llm_api_key": api_key,
                "llm_model": str(user_cfg.get("llm_model") or "deepseek-chat").strip(),
                "llm_api_format": normalize_api_format(user_cfg.get("api_format")),
                "llm_timeout": platform["llm_timeout"],
                "llm_max_concurrency": platform["llm_max_concurrency"],
                "stage_models": {
                    s: (stage_configs[s]["model"] or str(stage_models_raw.get(s) or "").strip())
                    for s in STAGES
                },
                "stage_configs": stage_configs,
                "enforce_public_ip": True,
            }
            return cfg, "byok"

    return get_effective_platform_llm_config(), "platform"


def public_model_name(real_model: str, *, billing_mode: str, is_admin: bool) -> str:
    """Mask underlying platform model names from non-admin users in web mode."""
    if is_web_mode() and not is_admin and billing_mode == "platform":
        return effective_platform_model_alias()
    return str(real_model or "").strip()


def get_admin_platform_engine_view() -> dict[str, Any]:
    """Return read-only platform engine overview for admins (never includes API keys)."""
    platform = get_effective_platform_llm_config()
    primary_url = str(platform.get("llm_base_url") or "").strip()
    primary_origin = _url_origin(primary_url)
    stage_view: dict[str, dict[str, Any]] = {}
    for s in STAGES:
        r = resolve_stage_llm_config(s, platform)
        s_origin = _url_origin(r["base_url"])
        stage_view[s] = {
            "model": r["model"],
            "api_format": r["api_format"],
            "host": s_origin,
            "independent": bool(s_origin and s_origin != primary_origin),
            "ready": bool(r["base_url"] and r["api_key"]),
        }
    return {
        "alias": effective_platform_model_alias(),
        "ready": llm_ready(platform),
        "primary_model": platform["llm_model"],
        "api_format": platform["llm_api_format"],
        "primary_host": primary_origin,
        "stages": stage_view,
    }


def masked_user_llm_config(user_id: str, *, is_admin: bool = False) -> dict[str, Any]:
    platform = get_effective_platform_llm_config()
    platform_ready = llm_ready(platform)
    alias = effective_platform_model_alias()
    hide_platform = is_web_mode() and not is_admin
    row = storage.get_user_llm_config(user_id)
    use_byok = bool(row and row.get("use_byok"))
    has_key = bool(row and row.get("api_key_encrypted"))
    base_url = str((row or {}).get("base_url") or "")
    user_own_model = str((row or {}).get("llm_model") or "").strip()
    api_format = normalize_api_format((row or {}).get("api_format"))
    platform_api_format = normalize_api_format(platform.get("llm_api_format"))
    stage_raw = (row or {}).get("stage_models") or {}
    sc_raw = (row or {}).get("stage_configs") or {}
    stage_configs_masked: dict[str, dict[str, Any]] = {}
    any_stage_ready = False
    for s in STAGES:
        item = sc_raw.get(s) if isinstance(sc_raw, dict) and isinstance(sc_raw.get(s), dict) else {}
        s_url = str(item.get("base_url") or "")
        s_has_key = bool(item.get("api_key_encrypted"))
        s_model = str(item.get("model") or stage_raw.get(s) or "")
        s_fmt = str(item.get("api_format") or "")
        if s_url and s_has_key:
            any_stage_ready = True
        stage_configs_masked[s] = {
            "base_url": s_url,
            "model": s_model,
            "api_format": s_fmt,
            "has_api_key": s_has_key,
        }
    stage_models = {s: stage_configs_masked[s]["model"] for s in STAGES}
    byok_ready = use_byok and ((bool(base_url) and has_key) or any_stage_ready)
    effective_mode = "byok" if byok_ready else "platform"
    shown_platform_model = alias if hide_platform else platform["llm_model"]
    shown_platform_fmt = "" if hide_platform else platform_api_format
    shown_llm_model = (
        (user_own_model or "deepseek-chat")
        if effective_mode == "byok"
        else shown_platform_model
    )
    shown_llm_fmt = api_format if effective_mode == "byok" else (shown_platform_fmt or "auto")
    return {
        "use_byok": use_byok,
        "base_url": base_url,
        "llm_base_url": base_url if effective_mode == "byok" else "",
        "has_api_key": has_key if effective_mode == "byok" else platform_ready,
        "llm_model": shown_llm_model,
        "byok_model": user_own_model,
        "api_format": api_format,
        "llm_api_format": shown_llm_fmt,
        "platform_api_format": shown_platform_fmt,
        "stage_models": stage_models,
        "stage_configs": stage_configs_masked,
        "effective_mode": effective_mode,
        "platform_llm_ready": platform_ready,
        "platform_model": shown_platform_model,
        "llm_ready": byok_ready or platform_ready,
    }


def calculate_credits(model: str, prompt_tokens: int, completion_tokens: int) -> int:
    pricing = effective_model_pricing()
    key = (model or "").strip().lower()
    rates = pricing.get(key) or pricing.get("default") or {"input": 1.0, "output": 2.0}
    raw = (max(0, int(prompt_tokens)) / 1000.0) * rates["input"] + (
        max(0, int(completion_tokens)) / 1000.0
    ) * rates["output"]
    return max(1, int(math.ceil(raw))) if (prompt_tokens > 0 or completion_tokens > 0) else 0


def estimate_run_cost(
    project: dict[str, Any],
    sections: list[dict[str, Any]],
    stages: list[str],
    user_id: str = "local",
    only_empty: bool = False,
    *,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Estimate token & credit usage range before launching a Mode A pipeline run."""
    cfg, mode = resolve_effective_llm_config(user_id)
    model = str(cfg.get("llm_model") or "deepseek-chat")
    target_words = int(project.get("words") or 8000)

    if only_empty and sections:
        pending_words = sum(
            int(s.get("target_words") or 600)
            for s in sections
            if len(re.sub(r"\s+", "", s.get("content") or "")) == 0
        )
    elif sections:
        pending_words = sum(int(s.get("target_words") or 600) for s in sections)
    else:
        pending_words = target_words

    stage_set = {s for s in (stages or []) if s in STAGES}
    prompt_est = 0
    completion_est = 0
    if "plan" in stage_set:
        prompt_est += 1800
        completion_est += 1600
    if "literature" in stage_set:
        prompt_est += 1200
        completion_est += 600
    if "write" in stage_set and pending_words > 0:
        out_w = max(500, pending_words)
        prompt_est += int(out_w * 1.4) + 1200
        completion_est += int(out_w * 1.8)
    if "review" in stage_set:
        prompt_est += int(max(800, pending_words) * 1.3) + 1000
        completion_est += 1200
    if "edit" in stage_set:
        prompt_est += int(max(800, pending_words) * 1.2) + 800
        completion_est += int(max(600, pending_words) * 1.0)

    tok_min = int((prompt_est + completion_est) * 0.75)
    tok_max = int((prompt_est + completion_est) * 1.35)

    if mode == "platform":
        cred_min = calculate_credits(model, int(prompt_est * 0.75), int(completion_est * 0.75))
        cred_max = calculate_credits(model, int(prompt_est * 1.35), int(completion_est * 1.35))
        user = storage.get_user_by_id(user_id)
        bal = int(user["credit_balance"]) if user else 0
    else:
        cred_min = 0
        cred_max = 0
        bal = 0

    return {
        "billing_mode": mode,
        "model": public_model_name(model, billing_mode=mode, is_admin=is_admin),
        "stages": [s for s in STAGES if s in stage_set],
        "estimated_tokens_min": tok_min,
        "estimated_tokens_max": tok_max,
        "estimated_credits_min": cred_min,
        "estimated_credits_max": cred_max,
        "current_balance": bal,
    }


def check_sufficient_credits(user_id: str, min_credits: int | None = None) -> int:
    user = storage.get_user_by_id(user_id)
    if not user:
        raise InsufficientCreditsError("用户不存在")
    bal = int(user.get("credit_balance") or 0)
    required = effective_min_start_credits() if min_credits is None else max(0, int(min_credits))
    if bal < required or bal <= 0:
        raise InsufficientCreditsError(
            f"平台积分余额不足（当前 {bal}，启动至少需要 {required}）。请补充额度或在设置中开启自有 API Key (BYOK)。"
        )
    return bal


def charge_usage(
    user_id: str,
    project_id: str,
    job_id: str,
    stage: str,
    res: LLMResult,
    billing_mode: str,
) -> int | None:
    """Persist token usage and atomically deduct credits when running on platform keys."""
    storage.record_usage(
        project_id,
        stage,
        res.model,
        res.prompt_tokens,
        res.completion_tokens,
        res.total_tokens,
        res.latency_ms,
        user_id=user_id,
        job_id=job_id,
        billing_mode=billing_mode,
    )
    if billing_mode != "platform":
        return None
    if getattr(res, "usage_missing", False):
        user = storage.get_user_by_id(user_id)
        bal = int(user["credit_balance"]) if user else 0
        # Record an explicit pending-reconciliation zero-delta ledger entry instead of silently treating unknown as zero
        storage.adjust_user_credits(
            user_id,
            0,
            f"AI 调用未返回 usage 待核算 ({stage})",
            project_id=project_id,
            job_id=job_id,
            model=res.model,
            prompt_tokens=0,
            completion_tokens=0,
        )
        return bal
    cost = calculate_credits(res.model, res.prompt_tokens, res.completion_tokens)
    if cost <= 0:
        user = storage.get_user_by_id(user_id)
        return int(user["credit_balance"]) if user else 0
    return storage.adjust_user_credits(
        user_id,
        -cost,
        f"AI 阶段消耗 ({stage})",
        project_id=project_id,
        job_id=job_id,
        model=res.model,
        prompt_tokens=res.prompt_tokens,
        completion_tokens=res.completion_tokens,
    )
