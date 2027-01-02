"""Hybrid LLM resolution (platform default vs encrypted BYOK) and atomic credit billing."""
from __future__ import annotations

import math
import re
from typing import Any

from . import storage
from .config import (
    STAGES,
    get_allow_signup,
    get_initial_user_credits,
    get_min_start_credits,
    get_model_pricing,
    get_platform_llm_config,
    get_require_email_verification,
    is_web_mode,
    llm_ready,
    load_config,
    normalize_api_format,
    smtp_ready,
)
from .crypto import decrypt_secret, validate_external_base_url
from .llm import LLMResult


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


def get_admin_settings_view() -> dict[str, Any]:
    return {
        "initial_user_credits": effective_initial_user_credits(),
        "min_start_credits": effective_min_start_credits(),
        "allow_signup": effective_allow_signup(),
        "require_email_verification": effective_require_email_verification(),
        "smtp_ready": smtp_ready(),
    }


def resolve_effective_llm_config(user_id: str) -> tuple[dict[str, Any], str]:
    """Return (llm_config, billing_mode) where billing_mode is 'local' | 'byok' | 'platform'."""
    if not is_web_mode():
        return load_config(), "local"

    user_cfg = storage.get_user_llm_config(user_id)
    if user_cfg and user_cfg.get("use_byok"):
        base_url = str(user_cfg.get("base_url") or "").strip()
        enc_key = str(user_cfg.get("api_key_encrypted") or "").strip()
        if base_url and enc_key:
            safe_url = validate_external_base_url(base_url, allow_private=False)
            api_key = decrypt_secret(enc_key)
            stage_models_raw = user_cfg.get("stage_models") or {}
            platform = get_platform_llm_config()
            cfg = {
                "llm_base_url": safe_url,
                "llm_api_key": api_key,
                "llm_model": str(user_cfg.get("llm_model") or "deepseek-chat").strip(),
                "llm_api_format": normalize_api_format(user_cfg.get("api_format")),
                "llm_timeout": platform["llm_timeout"],
                "llm_max_concurrency": platform["llm_max_concurrency"],
                "stage_models": {s: str(stage_models_raw.get(s) or "").strip() for s in STAGES},
                "enforce_public_ip": True,
            }
            return cfg, "byok"

    return get_platform_llm_config(), "platform"


def masked_user_llm_config(user_id: str) -> dict[str, Any]:
    platform = get_platform_llm_config()
    platform_ready = llm_ready(platform)
    row = storage.get_user_llm_config(user_id)
    use_byok = bool(row and row.get("use_byok"))
    has_key = bool(row and row.get("api_key_encrypted"))
    base_url = str((row or {}).get("base_url") or "")
    llm_model = str((row or {}).get("llm_model") or platform["llm_model"] or "deepseek-chat")
    api_format = normalize_api_format((row or {}).get("api_format"))
    platform_api_format = normalize_api_format(platform.get("llm_api_format"))
    stage_raw = (row or {}).get("stage_models") or {}
    stage_models = {s: str(stage_raw.get(s) or "") for s in STAGES}
    effective_mode = "byok" if (use_byok and base_url and has_key) else "platform"
    return {
        "use_byok": use_byok,
        "base_url": base_url,
        "has_api_key": has_key,
        "llm_model": llm_model,
        "api_format": api_format,
        "llm_api_format": api_format if effective_mode == "byok" else platform_api_format,
        "platform_api_format": platform_api_format,
        "stage_models": stage_models,
        "effective_mode": effective_mode,
        "platform_llm_ready": platform_ready,
        "platform_model": platform["llm_model"],
        "llm_ready": (use_byok and bool(base_url) and has_key) or platform_ready,
    }


def calculate_credits(model: str, prompt_tokens: int, completion_tokens: int) -> int:
    pricing = get_model_pricing()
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
        "model": model,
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
