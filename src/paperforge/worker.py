"""ARQ distributed worker entry point for public Web mode.

Start with:
    arq paperforge.worker.WorkerSettings
"""
from __future__ import annotations

import logging

from arq.connections import RedisSettings

from . import runner, storage
from .config import get_redis_url, validate_startup_config

log = logging.getLogger(__name__)


async def run_paperforge_job(_ctx: dict, job_id: str) -> None:
    log.info("Executing PaperForge job %s", job_id)
    await runner.execute_job(job_id)


async def on_startup(_ctx: dict) -> None:
    validate_startup_config()
    storage.init_db()
    recovered = storage.recover_stale_jobs()
    if recovered:
        log.warning("Recovered %d stale running job(s) on worker startup", recovered)


class WorkerSettings:
    functions = [run_paperforge_job]
    on_startup = on_startup
    max_jobs = 10
    job_timeout = 1800
    keep_result = 300
    redis_settings = RedisSettings.from_dsn(get_redis_url() or "redis://127.0.0.1:6379/0")
