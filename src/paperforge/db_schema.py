"""Unified SQLAlchemy 2.0 Core schema supporting both SQLite WAL (local) and PostgreSQL (web)."""
from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    Float,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
)

metadata = MetaData()

# ------------------------------------------------------------------ Core workspace tables
projects = Table(
    "projects",
    metadata,
    Column("id", Text, primary_key=True),
    Column("user_id", Text, nullable=False, server_default="local"),
    Column("doc_type", Text, nullable=False, server_default="毕业初稿"),
    Column("title", Text, nullable=False),
    Column("material", Text, nullable=False, server_default=""),
    Column("language", Text, nullable=False, server_default="中文"),
    Column("degree", Text, nullable=False, server_default="本科"),
    Column("words", Integer, nullable=False, server_default="10000"),
    Column("school_template", Text, nullable=False, server_default="通用"),
    Column("status", Text, nullable=False, server_default="draft"),
    Column("meta", Text, nullable=False, server_default="{}"),
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False),
    Index("idx_proj_user", "user_id"),
    Index("idx_proj_user_updated", "user_id", "updated_at"),
)

references_ = Table(
    "references_",
    metadata,
    Column("id", Text, primary_key=True),
    Column("project_id", Text, nullable=False),
    Column("title", Text, nullable=False, server_default=""),
    Column("authors", Text, nullable=False, server_default=""),
    Column("source", Text, nullable=False, server_default=""),
    Column("year", Text, nullable=False, server_default=""),
    Column("volume", Text, nullable=False, server_default=""),
    Column("issue", Text, nullable=False, server_default=""),
    Column("pages", Text, nullable=False, server_default=""),
    Column("doi", Text, nullable=False, server_default=""),
    Column("url", Text, nullable=False, server_default=""),
    Column("abstract", Text, nullable=False, server_default=""),
    Column("lang", Text, nullable=False, server_default="zh"),
    Column("kind", Text, nullable=False, server_default="学术期刊"),
    Column("cites", Integer, nullable=False, server_default="0"),
    Column("selected", Integer, nullable=False, server_default="1"),
    Column("origin", Text, nullable=False, server_default="search"),
    Column("sort_key", Integer, nullable=True),
    Column("created_at", Float, nullable=False),
    Index("idx_ref_project", "project_id"),
)

sections = Table(
    "sections",
    metadata,
    Column("id", Text, primary_key=True),
    Column("project_id", Text, nullable=False),
    Column("idx", Integer, nullable=False),
    Column("level", Integer, nullable=False, server_default="1"),
    Column("heading", Text, nullable=False),
    Column("target_words", Integer, nullable=False, server_default="800"),
    Column("intent", Text, nullable=False, server_default=""),
    Column("content", Text, nullable=False, server_default=""),
    Column("status", Text, nullable=False, server_default="pending"),
    Column("updated_at", Float, nullable=False),
    Index("idx_sec_project", "project_id"),
)

section_revisions = Table(
    "section_revisions",
    metadata,
    Column("id", Text, primary_key=True),
    Column("section_id", Text, nullable=False),
    Column("project_id", Text, nullable=False),
    Column("heading", Text, nullable=False, server_default=""),
    Column("content", Text, nullable=False, server_default=""),
    Column("reason", Text, nullable=False, server_default="manual"),
    Column("created_at", Float, nullable=False),
    Index("idx_secrev_sec_time", "section_id", "created_at"),
)

uploads = Table(
    "uploads",
    metadata,
    Column("id", Text, primary_key=True),
    Column("project_id", Text, nullable=False),
    Column("filename", Text, nullable=False),
    Column("stored", Text, nullable=False),
    Column("size", Integer, nullable=False, server_default="0"),
    Column("chars", Integer, nullable=False, server_default="0"),
    Column("created_at", Float, nullable=False),
    Index("idx_up_project", "project_id"),
)

activities = Table(
    "activities",
    metadata,
    Column("id", Text, primary_key=True),
    Column("project_id", Text, nullable=False),
    Column("stage", Text, nullable=False, server_default=""),
    Column("actor", Text, nullable=False, server_default=""),
    Column("action", Text, nullable=False, server_default=""),
    Column("detail", Text, nullable=False, server_default=""),
    Column("payload", Text, nullable=False, server_default="{}"),
    Column("created_at", Float, nullable=False),
    Index("idx_act_project", "project_id"),
)

token_usage = Table(
    "token_usage",
    metadata,
    Column("id", Text, primary_key=True),
    Column("project_id", Text, nullable=False),
    Column("user_id", Text, nullable=False, server_default="local"),
    Column("job_id", Text, nullable=False, server_default=""),
    Column("billing_mode", Text, nullable=False, server_default="local"),
    Column("stage", Text, nullable=False, server_default=""),
    Column("model", Text, nullable=False, server_default=""),
    Column("prompt_tokens", Integer, nullable=False, server_default="0"),
    Column("completion_tokens", Integer, nullable=False, server_default="0"),
    Column("total_tokens", Integer, nullable=False, server_default="0"),
    Column("latency_ms", Integer, nullable=False, server_default="0"),
    Column("created_at", Float, nullable=False),
    Index("idx_tok_project", "project_id"),
    Index("idx_tok_user", "user_id"),
)

# ------------------------------------------------------------------ Web SaaS multi-tenant tables
users = Table(
    "users",
    metadata,
    Column("id", Text, primary_key=True),
    Column("email", Text, nullable=False, unique=True),
    Column("username", Text, nullable=False),
    Column("password_hash", Text, nullable=False),
    Column("role", Text, nullable=False, server_default="user"),
    Column("is_active", Integer, nullable=False, server_default="1"),
    Column("credit_balance", BigInteger, nullable=False, server_default="0"),
    Column("token_version", Integer, nullable=False, server_default="1"),
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False),
    Index("idx_users_email", "email"),
)

refresh_tokens = Table(
    "refresh_tokens",
    metadata,
    Column("id", Text, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("token_hash", Text, nullable=False, unique=True),
    Column("expires_at", Float, nullable=False),
    Column("revoked_at", Float, nullable=True),
    Column("created_at", Float, nullable=False),
    Index("idx_rt_user", "user_id"),
)

api_tokens = Table(
    "api_tokens",
    metadata,
    Column("id", Text, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("token_prefix", Text, nullable=False),
    Column("token_hash", Text, nullable=False, unique=True),
    Column("last_used_at", Float, nullable=True),
    Column("expires_at", Float, nullable=True),
    Column("revoked_at", Float, nullable=True),
    Column("created_at", Float, nullable=False),
    Index("idx_pat_user", "user_id"),
)

user_llm_configs = Table(
    "user_llm_configs",
    metadata,
    Column("user_id", Text, primary_key=True),
    Column("use_byok", Integer, nullable=False, server_default="0"),
    Column("base_url", Text, nullable=False, server_default=""),
    Column("api_key_encrypted", Text, nullable=False, server_default=""),
    Column("llm_model", Text, nullable=False, server_default=""),
    Column("api_format", Text, nullable=False, server_default="auto"),
    Column("stage_models", Text, nullable=False, server_default="{}"),
    Column("stage_configs", Text, nullable=False, server_default="{}"),
    Column("updated_at", Float, nullable=False),
)

user_templates = Table(
    "user_templates",
    metadata,
    Column("id", Text, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("payload", Text, nullable=False, server_default="{}"),
    Column("updated_at", Float, nullable=False),
    UniqueConstraint("user_id", "name", name="uq_user_template_name"),
    Index("idx_utpl_user", "user_id"),
)

credit_ledger = Table(
    "credit_ledger",
    metadata,
    Column("id", Text, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("project_id", Text, nullable=False, server_default=""),
    Column("job_id", Text, nullable=False, server_default=""),
    Column("delta", BigInteger, nullable=False),
    Column("balance_after", BigInteger, nullable=False),
    Column("reason", Text, nullable=False, server_default=""),
    Column("model", Text, nullable=False, server_default=""),
    Column("prompt_tokens", Integer, nullable=False, server_default="0"),
    Column("completion_tokens", Integer, nullable=False, server_default="0"),
    Column("created_at", Float, nullable=False),
    Index("idx_ledger_user_time", "user_id", "created_at"),
)

jobs = Table(
    "jobs",
    metadata,
    Column("id", Text, primary_key=True),
    Column("project_id", Text, nullable=False),
    Column("user_id", Text, nullable=False, server_default="local"),
    Column("stages", Text, nullable=False, server_default="[]"),
    Column("options", Text, nullable=False, server_default="{}"),
    Column("status", Text, nullable=False, server_default="queued"),
    Column("billing_mode", Text, nullable=False, server_default="local"),
    Column("error", Text, nullable=False, server_default=""),
    Column("cancel_requested", Integer, nullable=False, server_default="0"),
    Column("worker_id", Text, nullable=False, server_default=""),
    Column("heartbeat_at", Float, nullable=True),
    Column("started_at", Float, nullable=False),
    Column("finished_at", Float, nullable=True),
    Column("updated_at", Float, nullable=False),
    Index("idx_jobs_project", "project_id"),
    Index("idx_jobs_user_status", "user_id", "status"),
)

job_events = Table(
    "job_events",
    metadata,
    Column("id", Text, primary_key=True),
    Column("job_id", Text, nullable=False),
    Column("seq", Integer, nullable=False),
    Column("event", Text, nullable=False),
    Column("payload", Text, nullable=False, server_default="{}"),
    Column("created_at", Float, nullable=False),
    UniqueConstraint("job_id", "seq", name="uq_job_event_seq"),
    Index("idx_je_job_seq", "job_id", "seq"),
)

email_verifications = Table(
    "email_verifications",
    metadata,
    Column("id", Text, primary_key=True),
    Column("email", Text, nullable=False),
    Column("purpose", Text, nullable=False, server_default="register"),
    Column("code_hash", Text, nullable=False),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("expires_at", Float, nullable=False),
    Column("used_at", Float, nullable=True),
    Column("created_at", Float, nullable=False),
    Index("idx_ev_email_purpose", "email", "purpose"),
)

system_settings = Table(
    "system_settings",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", Text, nullable=False, server_default=""),
    Column("updated_by", Text, nullable=False, server_default=""),
    Column("updated_at", Float, nullable=False),
)

redemption_codes = Table(
    "redemption_codes",
    metadata,
    Column("id", Text, primary_key=True),
    Column("code", Text, nullable=False, unique=True),
    Column("credits", BigInteger, nullable=False),
    Column("note", Text, nullable=False, server_default=""),
    Column("created_by", Text, nullable=False, server_default=""),
    Column("used_by", Text, nullable=True),
    Column("used_at", Float, nullable=True),
    Column("expires_at", Float, nullable=True),
    Column("created_at", Float, nullable=False),
    Index("idx_redeem_created", "created_at"),
)
