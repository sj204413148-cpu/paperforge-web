"""Pydantic v2 data contracts shared across API, agents, storage, and exporter."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


ParadigmType = Literal["engineering", "empirical", "theoretical", "review"]
SeverityType = Literal["error", "warning", "info"]


class GlossaryEntry(BaseModel):
    canonical: str = Field(..., min_length=1, description="标准统一写法")
    variants: list[str] = Field(default_factory=list, description="应避免或自动统一的同义/混写形式")
    definition: str = Field(default="", description="简要口径定义")

    @field_validator("canonical")
    @classmethod
    def _strip_canon(cls, v: str) -> str:
        return v.strip()

    @field_validator("variants", mode="before")
    @classmethod
    def _norm_variants(cls, v: Any) -> list[str]:
        if isinstance(v, str):
            return [x.strip() for x in v.split(",") if x.strip()]
        if isinstance(v, list):
            return [str(x).strip() for x in v if str(x).strip()]
        return []


class ChapterSpec(BaseModel):
    level: int = Field(default=1, ge=1, le=4)
    heading: str = Field(..., min_length=1)
    words: int = Field(default=800, ge=100, le=10000)
    intent: str = Field(default="", description="本节要论证或交代的核心内容")


class ResearchPlan(BaseModel):
    discipline: str = Field(default="综合")
    paradigm: ParadigmType = Field(default="review")
    gap: str = Field(default="")
    innovations: list[str] = Field(default_factory=list)
    technical_route: list[str] = Field(default_factory=list)
    glossary: list[GlossaryEntry] = Field(default_factory=list)
    invariants: list[str] = Field(default_factory=list, description="全文必须一致遵守的事实/口径/边界约束")
    chapters: list[ChapterSpec] = Field(default_factory=list)

    @field_validator("paradigm", mode="before")
    @classmethod
    def _norm_paradigm(cls, v: Any) -> str:
        val = str(v or "review").strip().lower()
        if val in ("engineering", "empirical", "theoretical", "review"):
            return val
        if val in ("design", "system", "algorithm"):
            return "engineering"
        return "review"


class LiteraturePlan(BaseModel):
    queries: list[str] = Field(default_factory=list)
    keep_criteria: str = Field(default="")
    drop_criteria: str = Field(default="")
    allocation: dict[str, list[int]] = Field(default_factory=dict)


class ReviewIssue(BaseModel):
    type: str = Field(default="逻辑")
    section: str = Field(default="")
    detail: str = Field(default="")
    fix: str = Field(default="")
    severity: SeverityType = Field(default="warning")


class ReviewReport(BaseModel):
    verdict: Literal["pass", "revise"] = Field(default="pass")
    summary: str = Field(default="")
    issues: list[ReviewIssue] = Field(default_factory=list)


class AbstractBundle(BaseModel):
    abstract_zh: str = Field(default="")
    keywords_zh: str = Field(default="")
    abstract_en: str = Field(default="")
    keywords_en: str = Field(default="")


class ProjectCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    doc_type: str = Field(default="毕业初稿")
    material: str = Field(default="")
    language: str = Field(default="中文")
    degree: str = Field(default="本科")
    words: int = Field(default=10000, ge=800, le=100000)
    school_template: str = Field(default="通用")
    doc_fields: dict[str, str] = Field(default_factory=dict)


class ProjectPatch(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=200)
    doc_type: str | None = None
    material: str | None = None
    language: str | None = None
    degree: str | None = None
    words: int | None = Field(default=None, ge=800, le=100000)
    school_template: str | None = None
    status: str | None = None
    doc_fields: dict[str, str] | None = None
    abstract: AbstractBundle | None = None


class ReferenceCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=400)
    authors: str = Field(default="")
    source: str = Field(default="")
    year: str = Field(default="")
    volume: str = Field(default="")
    issue: str = Field(default="")
    pages: str = Field(default="")
    doi: str = Field(default="")
    url: str = Field(default="")
    abstract: str = Field(default="")
    lang: str = Field(default="zh")
    kind: str = Field(default="学术期刊")
    selected: bool = Field(default=True)
    origin: str = Field(default="custom")


class SectionPatch(BaseModel):
    heading: str | None = None
    level: int | None = Field(default=None, ge=1, le=4)
    target_words: int | None = Field(default=None, ge=100, le=10000)
    intent: str | None = None
    content: str | None = None
    status: str | None = None


class MergePayload(BaseModel):
    results: list[str] | str
    auto_fix_terms: bool = Field(default=False)


class LiteratureSubmitPayload(BaseModel):
    queries: list[str] = Field(default_factory=list)
    limit: int = Field(default=25, ge=5, le=60)
    respect_user_selection: bool = Field(default=True)
    keep_criteria: str = Field(default="")
    drop_criteria: str = Field(default="")
    allocation: dict[str, list[int]] = Field(default_factory=dict)


class EditSubmitPayload(BaseModel):
    sections: dict[str, str] = Field(default_factory=dict)
    abstract: AbstractBundle | None = None
    auto_fix_terms: bool = Field(default=True)


class ReferencePatchPayload(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=400)
    authors: str | None = Field(default=None, max_length=300)
    source: str | None = Field(default=None, max_length=200)
    year: str | None = Field(default=None, max_length=20)
    volume: str | None = Field(default=None, max_length=20)
    issue: str | None = Field(default=None, max_length=20)
    pages: str | None = Field(default=None, max_length=40)
    doi: str | None = Field(default=None, max_length=160)
    url: str | None = Field(default=None, max_length=500)
    abstract: str | None = Field(default=None, max_length=2000)
    kind: str | None = Field(default=None, max_length=40)
    lang: str | None = Field(default=None, max_length=10)
    selected: bool | None = None


class EstimatePayload(BaseModel):
    stages: list[str] = Field(default_factory=list)
    only_empty: bool = Field(default=False)


# ------------------------------------------------------------------ Web Auth / BYOK / Admin payloads
class SendCodePayload(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    purpose: Literal["register", "reset_password"] = Field(default="register")


class ResetPasswordPayload(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    email_code: str = Field(..., min_length=6, max_length=12)
    new_password: str = Field(..., min_length=8, max_length=128)


class ChangePasswordPayload(BaseModel):
    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class AdminUserStatusPayload(BaseModel):
    is_active: bool


class LLMTestPayload(BaseModel):
    use_byok: bool = Field(default=False)
    base_url: str = Field(default="", max_length=300)
    api_key: str = Field(default="", max_length=300)
    clear_api_key: bool = Field(default=False)
    llm_model: str = Field(default="deepseek-chat", max_length=120)
    api_format: str = Field(default="auto", max_length=32)
    stage: str = Field(default="", max_length=24)
    use_form_config: bool = Field(default=False)
    primary_base_url: str = Field(default="", max_length=300)
    primary_api_key: str = Field(default="", max_length=300)
    primary_clear_api_key: bool = Field(default=False)
    primary_model: str = Field(default="", max_length=120)
    primary_api_format: str = Field(default="", max_length=32)


class RegisterPayload(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    username: str = Field(default="", max_length=40)
    password: str = Field(..., min_length=8, max_length=128)
    email_code: str = Field(default="", max_length=12)


class LoginPayload(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)


class StageLLMConfigItem(BaseModel):
    base_url: str = Field(default="", max_length=300)
    api_key: str = Field(default="", max_length=300)
    clear_api_key: bool = Field(default=False)
    model: str = Field(default="", max_length=120)
    api_format: str = Field(default="", max_length=32)


class UserLLMConfigPayload(BaseModel):
    use_byok: bool = Field(default=False)
    base_url: str = Field(default="", max_length=300)
    api_key: str = Field(default="", max_length=300)
    clear_api_key: bool = Field(default=False)
    llm_model: str = Field(default="deepseek-chat", max_length=120)
    api_format: str = Field(default="auto", max_length=32)
    stage_models: dict[str, str] = Field(default_factory=dict)
    stage_configs: dict[str, StageLLMConfigItem] = Field(default_factory=dict)


class ApiTokenCreatePayload(BaseModel):
    name: str = Field(default="External Agent", min_length=1, max_length=60)
    expires_days: int | None = Field(default=90, ge=1, le=3650)


class AdminCreditAdjustPayload(BaseModel):
    delta: int = Field(..., ge=-100000000, le=100000000)
    reason: str = Field(default="管理员调整额度", max_length=200)


class AdminSettingsUpdatePayload(BaseModel):
    initial_user_credits: int | None = Field(default=None, ge=0, le=100000000)
    min_start_credits: int | None = Field(default=None, ge=0, le=10000000)
    allow_signup: bool | None = None
    require_email_verification: bool | None = None
    llm_run_rate_limit_per_hour: int | None = Field(default=None, ge=1, le=200)


class AdminPlatformLLMUpdatePayload(BaseModel):
    alias: str | None = Field(default=None, max_length=40)
    base_url: str | None = Field(default=None, max_length=300)
    api_key: str = Field(default="", max_length=300)
    clear_api_key: bool = Field(default=False)
    llm_model: str | None = Field(default=None, max_length=120)
    api_format: str | None = Field(default=None, max_length=32)
    llm_timeout: int | None = Field(default=None, ge=10, le=600)
    llm_max_concurrency: int | None = Field(default=None, ge=1, le=10)
    stage_configs: dict[str, StageLLMConfigItem] = Field(default_factory=dict)
    model_pricing: dict[str, dict[str, float]] | None = None


class AdminPlatformLLMTestPayload(BaseModel):
    stage: str = Field(default="", max_length=24)
    base_url: str = Field(default="", max_length=300)
    api_key: str = Field(default="", max_length=300)
    clear_api_key: bool = Field(default=False)
    llm_model: str = Field(default="", max_length=120)
    api_format: str = Field(default="", max_length=32)
    use_form_config: bool = Field(default=False)
    primary_base_url: str = Field(default="", max_length=300)
    primary_api_key: str = Field(default="", max_length=300)
    primary_clear_api_key: bool = Field(default=False)
    primary_model: str = Field(default="", max_length=120)
    primary_api_format: str = Field(default="", max_length=32)


class SectionPolishPayload(BaseModel):
    selected_text: str = Field(..., min_length=1, max_length=6000)
    action: Literal["polish", "expand", "shorten", "cite", "custom"] = Field(default="polish")
    instruction: str = Field(default="", max_length=600)
    context_before: str = Field(default="", max_length=800)
    context_after: str = Field(default="", max_length=800)


class SectionContinuePayload(BaseModel):
    draft_text: str = Field(default="", max_length=30000)
    draft_id: str | None = Field(default=None, max_length=64)
    section_ids: list[str] | None = Field(default=None)
    apply: bool = Field(default=False)


class RedeemCodeCreatePayload(BaseModel):
    credits: int = Field(..., ge=1, le=100000000)
    count: int = Field(default=1, ge=1, le=100)
    note: str = Field(default="", max_length=120)
    expires_days: int | None = Field(default=None, ge=1, le=3650)


class RedeemCodeUsePayload(BaseModel):
    code: str = Field(..., min_length=6, max_length=40)
