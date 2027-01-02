"""Shared pytest fixtures ensuring complete isolation from local data/ and .env."""
from __future__ import annotations

import os

import pytest

from paperforge import config, db_schema, event_bus, ratelimit, runner, storage


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PAPERFORGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("DEPLOY_MODE", "local")
    keep_db = os.getenv("PAPERFORGE_TEST_KEEP_DATABASE_URL") == "1" and bool(os.getenv("DATABASE_URL"))
    vars_to_clear = [
        "REDIS_URL",
        "APP_SECRET_KEY",
        "KEY_ENCRYPTION_SECRET",
        "INITIAL_USER_CREDITS",
        "MIN_START_CREDITS",
        "MAX_CONCURRENT_JOBS_PER_USER",
        "ALLOW_SIGNUP",
        "REQUIRE_EMAIL_VERIFICATION",
        "EMAIL_CODE_TTL_SECONDS",
        "COOKIE_SECURE",
        "CORS_ORIGINS",
        "ADMIN_EMAIL",
        "ADMIN_PASSWORD",
        "ADMIN_USERNAME",
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USER",
        "SMTP_PASSWORD",
        "SMTP_FROM",
        "SMTP_USE_SSL",
        "SMTP_USE_TLS",
        "MODEL_PRICING_JSON",
        "LLM_BASE_URL",
        "OPENAI_BASE_URL",
        "LLM_API_KEY",
        "OPENAI_API_KEY",
        "LLM_MODEL",
        "LLM_API_FORMAT",
        "OPENAI_API_FORMAT",
        "OPENALEX_MAILTO",
        "CROSSREF_MAILTO",
        "SEMANTIC_API_KEY",
        "LLM_MODEL_PLAN",
        "LLM_MODEL_LITERATURE",
        "LLM_MODEL_WRITE",
        "LLM_MODEL_REVIEW",
        "LLM_MODEL_EDIT",
    ]
    if not keep_db:
        vars_to_clear.insert(0, "DATABASE_URL")
    for var in vars_to_clear:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(config, "_DOTENV_CACHE", {})
    config._SESSION_SECRETS.clear()
    runner.ACTIVE_TASKS.clear()
    ratelimit.reset_rate_limiters()
    event_bus.reset_local_bus()
    storage.reset_engine()
    storage.init_db()
    if keep_db:
        eng = storage.get_engine()
        with eng.begin() as conn:
            for tbl in reversed(db_schema.metadata.sorted_tables):
                conn.execute(tbl.delete())
    yield data_dir
    config._SESSION_SECRETS.clear()
    runner.ACTIVE_TASKS.clear()
    ratelimit.reset_rate_limiters()
    event_bus.reset_local_bus()
    storage.reset_engine()
