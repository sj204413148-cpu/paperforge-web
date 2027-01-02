"""Mode A: built-in asynchronous multi-agent runner backed by persistent jobs, event bus, and billing.

Each agent call runs with an isolated context built from project state.
- In DEPLOY_MODE=local (or when REDIS_URL is unset): jobs run as background asyncio tasks.
- In DEPLOY_MODE=web with REDIS_URL set: jobs are enqueued to Redis ARQ workers.
"""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

import redis

from . import billing, consistency, crypto, orchestrator, prompts, storage
from .config import (
    get_max_concurrent_jobs_per_user,
    get_redis_url,
    is_web_mode,
    llm_ready,
    normalize_api_format,
    resolve_stage_llm_config,
)
from .event_bus import event_bus
from .llm import AsyncLLMClient, LLMError, LLMResult, is_abnormal_finish_reason, sanitize_error_message

log = logging.getLogger(__name__)

STAGE_ORDER = ["plan", "literature", "write", "review", "edit"]
MAX_REVISE_SECTIONS = 10
MIN_CHARS_FOR_REVISION = 60
JOB_HEARTBEAT_INTERVAL = 20

ACTIVE_TASKS: dict[str, asyncio.Task] = {}
_START_JOB_LOCKS_GUARD = threading.Lock()
_START_JOB_LOCKS: dict[str, threading.Lock] = {}
_UNLOCK_LUA = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
end
return 0
"""


def _get_local_start_lock(user_id: str) -> threading.Lock:
    with _START_JOB_LOCKS_GUARD:
        lock = _START_JOB_LOCKS.get(user_id)
        if lock is None:
            lock = threading.Lock()
            _START_JOB_LOCKS[user_id] = lock
        return lock


@contextmanager
def _user_start_job_lock(user_id: str, timeout_s: float = 10.0, ttl_s: int = 30) -> Iterator[None]:
    """Serialize start_job check+create across workers to prevent concurrency-limit TOCTOU."""
    redis_url = get_redis_url() if is_web_mode() else None
    if redis_url:
        token = secrets.token_hex(16)
        lock_key = f"paperforge:lock:start_job:{user_id}"
        client: redis.Redis | None = None
        acquired = False
        try:
            client = redis.from_url(redis_url, socket_timeout=2)
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                if client.set(lock_key, token, nx=True, ex=ttl_s):
                    acquired = True
                    break
                time.sleep(0.05)
            if not acquired:
                raise RuntimeError("正在提交写作任务，请稍后重试")
        except RuntimeError:
            if client is not None:
                client.close()
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Redis start_job lock unavailable (%s); falling back to process lock", exc)
            if client is not None:
                client.close()
                client = None
        if acquired and client is not None:
            try:
                yield
            finally:
                try:
                    client.eval(_UNLOCK_LUA, 1, lock_key, token)
                except Exception:
                    pass
                finally:
                    client.close()
            return
    with _get_local_start_lock(user_id):
        yield


def _should_use_arq() -> bool:
    return is_web_mode() and bool(get_redis_url())


def get_job(pid: str) -> dict[str, Any] | None:
    return storage.get_latest_project_job(pid)


def sanitize_job_for_client(job: dict[str, Any] | None) -> dict[str, Any] | None:
    """Strip internal underscore-prefixed options (such as _auth_snapshot) from API responses."""
    if not job:
        return job
    safe = dict(job)
    opts = safe.get("options")
    if isinstance(opts, dict):
        safe["options"] = {k: v for k, v in opts.items() if not str(k).startswith("_")}
    return safe


def get_job_by_id(job_id: str) -> dict[str, Any] | None:
    rec = storage.get_job(job_id)
    if rec:
        rec["events"] = storage.count_job_events(job_id)
    return rec


def _reap_dead_local_job(job: dict[str, Any] | None, *, mark_status: str = "error") -> bool:
    """In single-process local mode, immediately reap orphaned running/queued jobs after a crash."""
    if not job or _should_use_arq():
        return False
    if job.get("status") not in ("queued", "running"):
        return False
    jid = str(job["id"])
    t = ACTIVE_TASKS.get(jid)
    if t is not None and not t.done():
        return False
    err_msg = "" if mark_status == "cancelled" else "上次进程异常退出，任务已自动回收解锁，已完成章节已保留。"
    storage.update_job(
        jid,
        status=mark_status,
        cancel_requested=(mark_status == "cancelled"),
        error=err_msg,
        finished_at=time.time(),
    )
    return True


async def start_job(
    pid: str,
    stages: list[str],
    options: dict[str, Any] | None = None,
    *,
    user_id: str = "local",
) -> dict[str, Any]:
    proj = storage.get_project(pid, user_id=user_id if is_web_mode() else None)
    if not proj:
        raise ValueError("项目不存在")

    ordered_stages = [s for s in STAGE_ORDER if s in set(stages)]
    if not ordered_stages:
        raise ValueError("请至少选择一个阶段")

    with _user_start_job_lock(user_id):
        current = storage.get_latest_project_job(pid)
        if current and current.get("status") in ("queued", "running"):
            if not _reap_dead_local_job(current, mark_status="error"):
                raise RuntimeError("该项目已有正在运行的任务，请等待完成或先取消")

        cfg, billing_mode = billing.resolve_effective_llm_config(user_id)
        strict_llm_stages = [s for s in ordered_stages if s != "edit"]
        missing_stages = [s for s in strict_llm_stages if not llm_ready(cfg, stage=s)]
        will_use_llm = bool(strict_llm_stages) or ("edit" in ordered_stages and llm_ready(cfg, stage="edit"))
        if missing_stages:
            missing_lbl = "、".join(missing_stages)
            if is_web_mode():
                raise RuntimeError(f"阶段（{missing_lbl}）暂未配置可用模型接口，请在右上角「模型设置」中补全主通道或对应阶段密钥。")
            raise RuntimeError(f"阶段（{missing_lbl}）未配置大模型接口或 API Key，无法运行内置智能体；可在设置中配置，或使用外部 Agent 协议。")

        if will_use_llm and billing_mode == "platform":
            billing.check_sufficient_credits(user_id)

        raw_key = str(cfg.get("llm_api_key") or "").strip()
        stage_fp_src = "|".join(
            f"{s}:{r['base_url']}:{crypto.sha256_hex(r['api_key'])[:16] if r['api_key'] else ''}:{r['model']}:{r['api_format']}"
            for s in STAGE_ORDER
            for r in (resolve_stage_llm_config(s, cfg),)
        )
        auth_snap = {
            "billing_mode": billing_mode,
            "base_url": str(cfg.get("llm_base_url") or "").strip().rstrip("/"),
            "llm_model": str(cfg.get("llm_model") or "").strip(),
            "api_format": normalize_api_format(cfg.get("llm_api_format")),
            "key_fp": crypto.sha256_hex(raw_key)[:16] if raw_key else "",
            "stage_fp": crypto.sha256_hex(stage_fp_src)[:24],
        }
        job_opts = {**(options or {}), "_auth_snapshot": auth_snap}
        max_jobs = get_max_concurrent_jobs_per_user() if is_web_mode() else None
        job = storage.create_job_atomic(
            pid,
            user_id,
            ordered_stages,
            job_opts,
            billing_mode=billing_mode,
            status="queued",
            max_user_jobs=max_jobs,
        )
    job_id = job["id"]

    if _should_use_arq():
        try:
            from arq import create_pool
            from arq.connections import RedisSettings

            pool = await create_pool(RedisSettings.from_dsn(get_redis_url()))
            try:
                await pool.enqueue_job("run_paperforge_job", job_id, _job_id=f"pf_{job_id}")
            finally:
                await pool.close()
        except Exception as exc:
            safe_exc = sanitize_error_message(f"任务入队失败（{exc.__class__.__name__}）")
            storage.update_job(job_id, status="error", error=safe_exc, finished_at=time.time())
            raise RuntimeError("任务队列暂不可用，请稍后重试") from exc
    else:
        task = asyncio.create_task(execute_job(job_id))
        ACTIVE_TASKS[job_id] = task
        task.add_done_callback(lambda _t, jid=job_id: ACTIVE_TASKS.pop(jid, None))

    latest = get_job_by_id(job_id)
    assert latest is not None
    return latest


async def cancel_job(pid: str) -> bool:
    job = storage.get_latest_project_job(pid)
    if not job or job.get("status") not in ("queued", "running"):
        return False
    job_id = job["id"]
    was_queued = job.get("status") == "queued"
    marked = await event_bus.request_cancel(job_id)
    task = ACTIVE_TASKS.get(job_id)
    if task and not task.done():
        task.cancel()
    if (not _should_use_arq()) and (task is None or task.done() or was_queued):
        _reap_dead_local_job(job, mark_status="cancelled")
        await event_bus.publish(job_id, "job_cancelled", message="任务已取消")
        return True
    return marked


async def clear_active_tasks() -> None:
    """Cancel and drain any local background tasks (used by pytest teardown)."""
    tasks = list(ACTIVE_TASKS.values())
    for t in tasks:
        if not t.done():
            t.cancel()
    for t in tasks:
        try:
            await t
        except (asyncio.CancelledError, Exception):
            pass
    ACTIVE_TASKS.clear()


class StageSkipped(Exception):
    pass


class JobCancelled(Exception):
    pass


async def execute_job(job_id: str, *, worker_id: str = "") -> None:
    job = storage.get_job(job_id)
    if not job:
        return
    if job.get("status") in ("done", "error", "cancelled"):
        return
    if job.get("cancel_requested"):
        storage.update_job(job_id, status="cancelled", finished_at=time.time())
        await event_bus.publish(job_id, "job_cancelled", message="任务已取消")
        return

    user_id = str(job.get("user_id") or "local")
    locked_mode = str(job.get("billing_mode") or "local")
    auth_snap = (job.get("options") or {}).get("_auth_snapshot") or {}
    try:
        cfg, effective_mode = billing.resolve_effective_llm_config(user_id)
        if is_web_mode() and auth_snap:
            if effective_mode != locked_mode:
                raise RuntimeError(
                    f"任务排队期间计费模式已变更（提交时为 {locked_mode}，当前为 {effective_mode}），"
                    "已暂停执行以保护您的费用边界，请重新确认后发起。"
                )
            if locked_mode == "byok":
                cur_key = str(cfg.get("llm_api_key") or "").strip()
                cur_fp = crypto.sha256_hex(cur_key)[:16] if cur_key else ""
                cur_url = str(cfg.get("llm_base_url") or "").strip().rstrip("/")
                cur_fmt = normalize_api_format(cfg.get("llm_api_format"))
                snap_fmt = auth_snap.get("api_format")
                fmt_changed = bool(snap_fmt and cur_fmt != snap_fmt)
                cur_stage_fp_src = "|".join(
                    f"{s}:{r['base_url']}:{crypto.sha256_hex(r['api_key'])[:16] if r['api_key'] else ''}:{r['model']}:{r['api_format']}"
                    for s in STAGE_ORDER
                    for r in (resolve_stage_llm_config(s, cfg),)
                )
                cur_stage_fp = crypto.sha256_hex(cur_stage_fp_src)[:24]
                snap_stage_fp = auth_snap.get("stage_fp")
                stage_changed = bool(snap_stage_fp and cur_stage_fp != snap_stage_fp)
                if not llm_ready(cfg) or cur_fp != auth_snap.get("key_fp") or cur_url != auth_snap.get("base_url") or fmt_changed or stage_changed:
                    raise RuntimeError("任务排队期间 BYOK 模型配置或分阶段密钥已变更，已暂停执行，请重新确认后发起。")
            elif locked_mode == "platform":
                billing.check_sufficient_credits(user_id)
        billing_mode = locked_mode if (is_web_mode() and auth_snap) else effective_mode
    except Exception as exc:
        msg = sanitize_error_message(str(exc) or exc.__class__.__name__)
        storage.update_job(job_id, status="error", error=msg, finished_at=time.time())
        await event_bus.publish(job_id, "job_error", message=msg)
        return

    eff_worker_id = worker_id or f"local:{os.getpid()}"
    storage.update_job(
        job_id,
        status="running",
        billing_mode=billing_mode,
        worker_id=eff_worker_id,
        heartbeat_at=time.time(),
    )
    runner = AgentRunner(job, cfg, billing_mode)
    await runner.run()


class AgentRunner:
    def __init__(self, job: dict[str, Any], cfg: dict[str, Any], billing_mode: str):
        self.job_id = str(job["id"])
        self.pid = str(job["project_id"])
        self.user_id = str(job.get("user_id") or "local")
        self.stages = list(job.get("stages") or [])
        self.options = dict(job.get("options") or {})
        self.cfg = cfg
        self.billing_mode = billing_mode
        self.client = AsyncLLMClient(cfg) if llm_ready(cfg) else None
        self.quota_exhausted = False
        self._has_partial_issue = False
        self._partial_messages: list[str] = []
        self._protected_section_ids: set[str] = set()
        if bool(self.options.get("only_empty")):
            self._protected_section_ids = {
                str(s["id"])
                for s in storage.list_sections(self.pid)
                if (s.get("content") or "").strip()
            }

    def _check_cancel(self) -> None:
        if event_bus.is_cancel_requested(self.job_id) or storage.is_job_cancel_requested(self.job_id):
            raise JobCancelled()

    def _check_abort(self) -> None:
        self._check_cancel()
        if self.quota_exhausted:
            raise billing.InsufficientCreditsError("平台积分余额已耗尽，已完成章节已保留。请补充额度或开启 BYOK 继续。")

    def _project(self) -> dict[str, Any]:
        proj = storage.get_project(self.pid)
        if not proj:
            raise RuntimeError("项目已被删除")
        return proj

    async def _record(self, stage: str, res: LLMResult) -> None:
        bal_after = billing.charge_usage(
            self.user_id,
            self.pid,
            self.job_id,
            stage,
            res,
            self.billing_mode,
        )
        if bal_after is not None and bal_after <= 0 and self.billing_mode == "platform":
            self.quota_exhausted = True
            await event_bus.publish(
                self.job_id,
                "quota_exceeded",
                stage=stage,
                balance_after=bal_after,
                message="平台积分已耗尽，当前调用已完成，后续阶段将停止执行。",
            )

    async def _agent_event(
        self,
        stage: str,
        status: str,
        message: str,
        agent: str = "",
        prompt: str = "",
        **payload: Any,
    ) -> None:
        info = prompts.role_info(stage)
        await event_bus.publish(
            self.job_id,
            "agent",
            stage=stage,
            role=info["role"],
            agent=agent or info["role"],
            status=status,
            message=message,
            prompt=prompt[:2000],
            payload=payload,
        )
        if status in ("done", "error"):
            storage.log_activity(self.pid, stage, agent or info["role"], status, message, payload)

    async def _chat_json(
        self,
        stage: str,
        system: str,
        prompt: str,
        temperature: float = 0.3,
        max_tokens: int = 4000,
    ) -> dict[str, Any]:
        self._check_abort()
        assert self.client is not None
        from .llm import extract_json

        # Always record token usage before attempting JSON parsing (so failed parses still count!)
        res = await self.client.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            stage=stage,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=True,
        )
        await self._record(stage, res)
        if getattr(res, "usage_missing", False):
            await self._agent_event(stage, "progress", "上游模型未返回 token usage，已记入待核算记录")
        # Never discard an already-billed successful response when credits hit exactly 0
        self._check_cancel()
        return extract_json(res.content)

    async def _chat_text_result(
        self,
        stage: str,
        system: str,
        prompt: str,
        temperature: float = 0.7,
        max_tokens: int = 4000,
    ) -> LLMResult:
        self._check_abort()
        assert self.client is not None
        res = await self.client.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            stage=stage,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        await self._record(stage, res)
        if getattr(res, "usage_missing", False):
            await self._agent_event(stage, "progress", "上游模型未返回 token usage，已记入待核算记录")
        # Preserve already-billed output even if this call brought balance to exactly 0
        self._check_cancel()
        return res

    async def _chat_text(
        self,
        stage: str,
        system: str,
        prompt: str,
        temperature: float = 0.7,
        max_tokens: int = 4000,
    ) -> str:
        res = await self._chat_text_result(stage, system, prompt, temperature=temperature, max_tokens=max_tokens)
        return res.content

    async def _job_heartbeat_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(JOB_HEARTBEAT_INTERVAL)
                storage.update_job(self.job_id, heartbeat_at=time.time())
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("Job heartbeat update failed for %s: %s", self.job_id, exc)

    # ---------------------------------------------------------------- main loop
    async def run(self) -> None:
        self._has_partial_issue = False
        self._partial_messages: list[str] = []
        hb_task = asyncio.create_task(self._job_heartbeat_loop())
        await event_bus.publish(
            self.job_id,
            "job_start",
            stages=self.stages,
            llm=self.client is not None,
            billing_mode=self.billing_mode,
        )
        try:
            for stage in self.stages:
                self._check_abort()
                await event_bus.publish(self.job_id, "stage_start", stage=stage, **prompts.role_info(stage))
                t0 = time.perf_counter()
                try:
                    result = await getattr(self, f"stage_{stage}")()
                except StageSkipped as skip:
                    await event_bus.publish(self.job_id, "stage_skip", stage=stage, message=str(skip))
                    continue
                await event_bus.publish(
                    self.job_id,
                    "stage_done",
                    stage=stage,
                    result=result,
                    seconds=round(time.perf_counter() - t0, 1),
                    manifest=orchestrator.pipeline_manifest(self.pid),
                )
            # All requested stages completed; only abort on explicit user cancellation
            self._check_cancel()
            credits_used = 0
            balance_after = None
            if self.billing_mode == "platform":
                credits_used = storage.sum_job_credits(self.user_id, self.job_id)
                urow = storage.get_user_by_id(self.user_id)
                balance_after = int(urow["credit_balance"]) if urow else 0
            storage.update_job(
                self.job_id,
                status="done",
                options={
                    **self.options,
                    "_result_summary": {
                        "partial": bool(self._has_partial_issue),
                        "message": "；".join(self._partial_messages) if self._has_partial_issue else "",
                        "credits_used": credits_used,
                        "balance_after": balance_after,
                    },
                },
                finished_at=time.time(),
            )
            await event_bus.publish(
                self.job_id,
                "job_done",
                manifest=orchestrator.pipeline_manifest(self.pid),
                credits_used=credits_used,
                balance_after=balance_after,
                partial=self._has_partial_issue,
                message="；".join(self._partial_messages) if self._has_partial_issue else "",
            )
        except (asyncio.CancelledError, JobCancelled):
            storage.update_job(self.job_id, status="cancelled", finished_at=time.time())
            await event_bus.publish(self.job_id, "job_cancelled", message="任务已取消")
        except billing.InsufficientCreditsError as exc:
            msg = sanitize_error_message(str(exc))
            storage.log_activity(self.pid, "job", "runner", "error", msg)
            storage.update_job(self.job_id, status="error", error=msg, finished_at=time.time())
            await event_bus.publish(self.job_id, "job_error", message=msg, code="quota_exceeded")
        except Exception as exc:  # noqa: BLE001
            msg = sanitize_error_message(str(exc) or exc.__class__.__name__)
            storage.log_activity(self.pid, "job", "runner", "error", msg)
            storage.update_job(self.job_id, status="error", error=msg, finished_at=time.time())
            await event_bus.publish(self.job_id, "job_error", message=msg)
        finally:
            hb_task.cancel()
            try:
                await hb_task
            except (asyncio.CancelledError, Exception):
                pass

    # ---------------------------------------------------------------- stages
    async def stage_plan(self) -> dict[str, Any]:
        proj = self._project()
        refs = storage.list_references(self.pid, selected_only=True)
        brief = prompts.build_plan_prompt(proj, refs)
        await self._agent_event("plan", "start", "分析选题、范式与研究缺口，设计章节树", prompt=brief["prompt"])
        data = await self._chat_json("plan", brief["system"], brief["prompt"], temperature=0.35, max_tokens=5000)
        result = orchestrator.apply_plan(self.pid, data)
        plan = prompts.plan_of(self._project())
        await self._agent_event(
            "plan", "done",
            f"{plan.get('discipline', '')} · {plan.get('paradigm', '')}；{result['sections']} 节，"
            f"术语 {result['glossary']} 条，约束 {result['invariants']} 条",
            **result,
        )
        return result

    async def stage_literature(self) -> dict[str, Any]:
        proj = self._project()
        sections = storage.list_sections(self.pid)
        if not sections:
            raise RuntimeError("请先完成规划阶段")
        selected = storage.list_references(self.pid, selected_only=True)
        respect = bool(self.options.get("respect_user_selection", True))
        min_refs = orchestrator.min_refs_for_project(proj)
        if respect and len(selected) >= min_refs:
            raise StageSkipped(f"已有 {len(selected)} 篇用户选定文献（达当前模板建议数 {min_refs} 篇），跳过自动检索")
        brief = prompts.build_literature_prompt(proj, sections, len(selected))
        await self._agent_event("literature", "start", "生成检索式", prompt=brief["prompt"])
        data = await self._chat_json("literature", brief["system"], brief["prompt"], temperature=0.3, max_tokens=1500)
        queries = [str(q) for q in (data.get("queries") or []) if str(q).strip()] or [proj.get("title", "")]
        await self._agent_event("literature", "progress", f"检索式 {len(queries)} 条，正在真实检索…", queries=queries)
        limit = int(self.options.get("ref_limit") or self.cfg.get("default_ref_count") or 25)
        result = await orchestrator.run_literature_search(
            self.pid,
            queries,
            limit=limit,
            respect_user_selection=respect,
            keep_criteria=str(data.get("keep_criteria") or ""),
            drop_criteria=str(data.get("drop_criteria") or ""),
        )
        if result.get("all_sources_failed") and not storage.list_references(self.pid, selected_only=True) and not self.options.get("allow_no_refs"):
            err_detail = "；".join(f"{k}:{v}" for k, v in (result.get("source_errors") or {}).items())
            msg = f"自动文献检索数据源全部失败或受限（{err_detail or '请检查网络'}），当前无可用文献，已暂停后续写作。请稍后重试或手动粘贴导入题录。"
            await self._agent_event("literature", "error", msg, **result)
            raise RuntimeError(msg)
        await self._agent_event(
            "literature", "done",
            f"入库 {result.get('added', 0)} 篇，自动勾选 {result.get('selected_added', 0)} 篇",
            **result,
        )
        return result

    async def stage_write(self) -> dict[str, Any]:
        only_empty = bool(self.options.get("only_empty", False))
        group_size = int(self.options.get("group_size") or 2)
        section_ids = self.options.get("section_ids") or None
        tasks = orchestrator.build_tasks(
            self.pid, group_size=group_size, only_empty=only_empty, section_ids=section_ids
        )
        if not tasks:
            raise StageSkipped("没有需要写作的章节")
        await event_bus.publish(
            self.job_id,
            "write_plan",
            stage="write",
            count=len(tasks),
            tasks=[{"task_id": t["task_id"], "sections": t["sections"]} for t in tasks],
        )

        async def _one(task: dict[str, Any]) -> dict[str, Any]:
            name = f"撰稿人 {task['task_id']}"
            heads = "、".join(s["heading"] for s in task["sections"])
            await self._agent_event(
                "write", "start", f"写作：{heads}", agent=name, prompt=task["prompt"], task_id=task["task_id"]
            )
            allowed_ids = [s["id"] for s in task["sections"]]
            try:
                res = await self._chat_text_result(
                    "write", task["system"], task["prompt"], temperature=0.7,
                    max_tokens=min(8000, int(task["word_budget"] * 2.2) + 600),
                )
                # Protect original manuscript when output ends abnormally or is empty
                raw_fr = str(res.finish_reason or "").strip()
                empty_out = not (res.content or "").strip()
                if is_abnormal_finish_reason(raw_fr) or empty_out:
                    eff_fr = raw_fr or "empty"
                    if not empty_out:
                        orchestrator.append_truncated_draft(
                            self.pid,
                            job_id=self.job_id,
                            task_id=task["task_id"],
                            sections=task["sections"],
                            content=res.content,
                            stage="write",
                            finish_reason=eff_fr,
                        )
                    reason_lbl = "模型返回空内容" if empty_out else f"模型异常结束（finish_reason={eff_fr}）"
                    msg = f"{reason_lbl}，{'已保存候选稿并' if not empty_out else '未'}保留原稿，请续写或重试：{heads}"
                    await self._agent_event("write", "error", msg, agent=name, task_id=task["task_id"], truncated=True, finish_reason=eff_fr)
                    return {"task_id": task["task_id"], "ok": False, "truncated": True, "filled": 0, "error": msg}

                text = res.content
                report = orchestrator.merge_results(
                    self.pid,
                    [text],
                    allowed_section_ids=allowed_ids,
                    baseline_hashes=task.get("section_baselines"),
                    only_empty=only_empty,
                    source_ref_ids=task.get("ref_snapshot_ids"),
                )
                if report.get("rejected_headings"):
                    msg = f"模型返回了非目标章节 {report['rejected_headings']}，已拦截并保存候选稿，未覆盖原稿"
                    await self._agent_event("write", "error", msg, agent=name, task_id=task["task_id"])
                if report.get("conflict_headings"):
                    msg = f"检测到在途人工修改冲突 {report['conflict_headings']}，已保存候选稿并保留您的最新原稿"
                    await self._agent_event("write", "error", msg, agent=name, task_id=task["task_id"])
                expected_ids = set(allowed_ids)
                filled_ids = set(report.get("filled_ids") or [])
                missing_ids = expected_ids - filled_ids
                if not report["filled"]:
                    err_detail = (
                        f"未能匹配并写入目标章节（可能存在错章/歧义/冲突/空输出）："
                        f"未匹配={report['unknown_headings']}，被拦截={report.get('rejected_headings', [])}，冲突={report.get('conflict_headings', [])}"
                    )
                    await self._agent_event("write", "error", err_detail, agent=name, task_id=task["task_id"])
                    return {"task_id": task["task_id"], "ok": False, "filled": 0, "error": err_detail}

                if missing_ids:
                    missing_heads = [s["heading"] for s in task["sections"] if s["id"] in missing_ids]
                    part_msg = f"完成 {len(filled_ids)}/{len(expected_ids)} 节，遗漏或冲突：{', '.join(missing_heads)}"
                    await self._agent_event(
                        "write", "error", part_msg,
                        agent=name, task_id=task["task_id"], filled=len(filled_ids), unknown=report["unknown_headings"],
                    )
                    return {"task_id": task["task_id"], "ok": False, "partial": True, "filled": len(filled_ids), "error": part_msg}

                await self._agent_event(
                    "write", "done", f"完成 {len(filled_ids)}/{len(expected_ids)} 节",
                    agent=name, task_id=task["task_id"], filled=len(filled_ids), unknown=report["unknown_headings"],
                )
                return {"task_id": task["task_id"], "ok": True, "filled": len(filled_ids)}
            except (LLMError, billing.InsufficientCreditsError) as exc:
                safe_err = sanitize_error_message(str(exc))
                is_quota = isinstance(exc, billing.InsufficientCreditsError)
                await self._agent_event("write", "error", safe_err, agent=name, task_id=task["task_id"])
                return {"task_id": task["task_id"], "ok": False, "quota_error": is_quota, "error": safe_err}

        low_balance_serial = False
        if self.billing_mode == "platform":
            user_row = storage.get_user_by_id(self.user_id)
            bal = int((user_row or {}).get("credit_balance") or 0)
            threshold = max(billing.effective_min_start_credits() * 4, 2000)
            low_balance_serial = bal < threshold

        if low_balance_serial and len(tasks) > 1:
            await self._agent_event("write", "progress", "当前积分余量偏紧，已自动降级为顺序单并发写作以防超扣")
            results = []
            for t in tasks:
                if self.quota_exhausted:
                    break
                results.append(await _one(t))
        else:
            results = await asyncio.gather(*(_one(t) for t in tasks))
        has_skipped_or_quota_fail = (len(results) < len(tasks)) or any(r.get("quota_error") for r in results)
        if self.quota_exhausted and has_skipped_or_quota_fail:
            raise billing.InsufficientCreditsError("平台积分余额已耗尽，已完成分片已保留。请补充额度或开启 BYOK 继续。")
        failed = [r for r in results if not r["ok"]]
        if failed and len(failed) == len(results):
            raise RuntimeError(f"所有写作任务均失败：{failed[0]['error']}")
        if failed:
            self._has_partial_issue = True
            self._partial_messages.append(f"写作阶段部分完成：{len(results) - len(failed)}/{len(results)} 个分片成功，{len(failed)} 个分片失败或被截断")
        return {
            "tasks": len(tasks),
            "failed": len(failed),
            "partial": bool(failed),
            "failed_tasks": [r["task_id"] for r in failed],
            "filled": sum(r.get("filled", 0) for r in results),
        }

    async def stage_review(self) -> dict[str, Any]:
        proj = self._project()
        sections = storage.list_sections(self.pid)
        if not any((s.get("content") or "").strip() for s in sections):
            raise RuntimeError("正文尚未写作，无法审稿")
        machine = orchestrator.quality_check(self.pid)
        refs = storage.list_references(self.pid, selected_only=True)
        brief = prompts.build_review_prompt(proj, sections, machine, refs=refs)
        await self._agent_event(
            "review", "start", f"机器质检发现 {len(machine['issues'])} 项，开始深度审稿", prompt=brief["prompt"]
        )
        data = await self._chat_json("review", brief["system"], brief["prompt"], temperature=0.2, max_tokens=4000)
        report = orchestrator.apply_review(self.pid, data, machine)
        await self._agent_event(
            "review", "done",
            f"结论 {report['verdict']}，问题 {len(report['issues'])} 条：{report['summary'][:60]}",
            verdict=report["verdict"], issues=len(report["issues"]),
        )
        return {"verdict": report["verdict"], "issues": len(report["issues"]), "machine_issues": len(machine["issues"])}

    async def stage_edit(self) -> dict[str, Any]:
        proj = self._project()
        review = (proj.get("meta") or {}).get("review") or {}
        machine = orchestrator.quality_check(self.pid)
        revised: list[str] = []

        pending_revs: list[str] = []
        truncated_rev_ids: list[str] = []
        failed_rev_ids: list[str] = []
        conflict_rev_ids: list[str] = []
        conflict_drafts: list[dict[str, Any]] = []
        protected = self._protected_section_ids
        if self.client is not None and not self.quota_exhausted:
            grouped = orchestrator.issues_by_section(self.pid, review, machine)
            ref_count = len(storage.list_references(self.pid, selected_only=True))
            scoped_ids = set(self.options.get("section_ids") or [])
            all_targets = [
                s for s in storage.list_sections(self.pid)
                if s["id"] in grouped and (s.get("content") or "").strip()
                and s["id"] not in protected
                and (not scoped_ids or s["id"] in scoped_ids)
            ]
            if scoped_ids and not all_targets:
                all_targets = [
                    s for s in storage.list_sections(self.pid)
                    if s["id"] in scoped_ids and (s.get("content") or "").strip() and s["id"] not in protected
                ]
                for s in all_targets:
                    grouped.setdefault(s["id"], [{"type": "润色", "detail": "按审稿结论精修", "fix": "优化表达与论证衔接"}])
            targets = all_targets[:MAX_REVISE_SECTIONS]
            pending_revs = [s["id"] for s in all_targets[MAX_REVISE_SECTIONS:]]

            async def _revise(sec: dict[str, Any]) -> None:
                name = f"编辑·{sec['heading'][:12]}"
                base_hash = crypto.sha256_hex(str(sec.get("content") or ""))[:16]
                p = prompts.build_section_revision_prompt(proj, sec, grouped[sec["id"]], ref_count)
                await self._agent_event("edit", "start", f"返修：{sec['heading']}", agent=name, prompt=p)
                try:
                    res = await self._chat_text_result(
                        "edit", prompts.system_prompt("edit"), p, temperature=0.5,
                        max_tokens=min(8000, int(sec["target_words"]) * 2 + 600),
                    )
                    raw_fr = str(res.finish_reason or "").strip()
                    empty_out = not (res.content or "").strip()
                    if is_abnormal_finish_reason(raw_fr) or empty_out:
                        eff_fr = raw_fr or "empty"
                        if not empty_out:
                            orchestrator.append_truncated_draft(
                                self.pid,
                                job_id=self.job_id,
                                task_id=f"REV-{sec['id'][:6]}",
                                sections=[sec],
                                content=res.content,
                                stage="edit",
                                finish_reason=eff_fr,
                            )
                        truncated_rev_ids.append(sec["id"])
                        self._has_partial_issue = True
                        reason_lbl = "返回空内容" if empty_out else f"异常结束（finish_reason={eff_fr}）"
                        self._partial_messages.append(f"返修「{sec['heading']}」{reason_lbl}，已保留原稿")
                        await self._agent_event(
                            "edit", "error",
                            f"返修输出{reason_lbl}，已保留原稿{'并保存候选稿' if not empty_out else ''}：{sec['heading']}",
                            agent=name, truncated=True, finish_reason=eff_fr,
                        )
                        return
                    text = orchestrator.clean_body(res.content)
                    if consistency.count_chars(text) >= MIN_CHARS_FOR_REVISION:
                        # Optimistic concurrency guard: do not overwrite human edits made during AI revision
                        fresh = storage.get_section(sec["id"]) or sec
                        cur_hash = crypto.sha256_hex(str(fresh.get("content") or ""))[:16]
                        if cur_hash != base_hash:
                            conflict_rev_ids.append(sec["id"])
                            failed_rev_ids.append(sec["id"])
                            conflict_drafts.append({
                                "id": storage.new_id(),
                                "heading": sec["heading"],
                                "target_id": sec["id"],
                                "reason": "edit_conflict",
                                "content": text,
                                "base_hash": base_hash,
                                "ts": time.time(),
                            })
                            self._has_partial_issue = True
                            c_msg = f"检测到返修期间人工修改冲突「{sec['heading']}」，已保留最新手稿并将 AI 返修稿存为待确认候选稿"
                            self._partial_messages.append(c_msg)
                            await self._agent_event("edit", "error", c_msg, agent=name, conflict=True)
                            return
                        storage.update_section(
                            sec["id"],
                            {"content": text, "status": "done"},
                            snapshot_reason="ai_edit",
                        )
                        revised.append(sec["heading"])
                        await self._agent_event("edit", "done", f"已返修：{sec['heading']}", agent=name)
                    else:
                        failed_rev_ids.append(sec["id"])
                        self._has_partial_issue = True
                        self._partial_messages.append(f"返修「{sec['heading']}」结果过短，已保留原文")
                        await self._agent_event("edit", "error", f"返修结果过短，保留原文：{sec['heading']}", agent=name)
                except (LLMError, billing.InsufficientCreditsError) as exc:
                    safe_err = sanitize_error_message(str(exc))
                    failed_rev_ids.append(sec["id"])
                    self._has_partial_issue = True
                    self._partial_messages.append(f"返修「{sec['heading']}」失败：{safe_err}")
                    await self._agent_event("edit", "error", f"{sec['heading']}：{safe_err}", agent=name)

            if targets:
                low_balance_serial = False
                if self.billing_mode == "platform" and len(targets) > 1:
                    user_row = storage.get_user_by_id(self.user_id)
                    bal = int((user_row or {}).get("credit_balance") or 0)
                    threshold = max(billing.effective_min_start_credits() * 4, 2000)
                    low_balance_serial = bal < threshold
                if low_balance_serial:
                    await self._agent_event("edit", "progress", "当前积分余量偏紧，已自动降级为顺序单并发返修以防超扣")
                    for s in targets:
                        if self.quota_exhausted:
                            break
                        await _revise(s)
                else:
                    await asyncio.gather(*(_revise(s) for s in targets))
            pending_revs = list(dict.fromkeys(truncated_rev_ids + failed_rev_ids + pending_revs))
            meta_patch: dict[str, Any] = {"pending_revisions": pending_revs}
            if conflict_drafts:
                cur_meta = self._project().get("meta") or {}
                existing_pending = orchestrator.normalize_pending_drafts(cur_meta.get("pending_drafts"))
                existing_pending.extend(conflict_drafts)
                meta_patch["pending_drafts"] = existing_pending[-20:]
            storage.update_project_meta(self.pid, meta_patch)

        exclude_ids = set(protected) | set(conflict_rev_ids)
        fin = orchestrator.finalize_text(self.pid, auto_fix_terms=True, exclude_section_ids=exclude_ids)
        await self._agent_event(
            "edit", "done",
            f"术语统一 {((fin.get('term_fix') or {}).get('replacements') or 0)} 处；"
            f"引用重排：{'是' if fin['renumber'].get('changed') else '无需'}",
            **{k: v for k, v in fin.items()},
        )

        abstract_ok = False
        if self.client is not None and not self.quota_exhausted:
            proj = self._project()
            p = prompts.build_abstract_prompt(proj, storage.list_sections(self.pid))
            await self._agent_event("edit", "start", "生成中英文摘要与关键词", agent="摘要编辑", prompt=p)
            try:
                data = await self._chat_json("edit", prompts.system_prompt("edit"), p, temperature=0.4, max_tokens=2000)
                orchestrator.apply_edit(self.pid, {}, data, auto_fix_terms=False)
                abstract_ok = True
                await self._agent_event("edit", "done", "摘要已生成", agent="摘要编辑")
            except (LLMError, ValueError, billing.InsufficientCreditsError) as exc:
                safe_err = sanitize_error_message(str(exc))
                self._has_partial_issue = True
                self._partial_messages.append(f"摘要生成失败：{safe_err}")
                await self._agent_event("edit", "error", f"摘要生成失败：{safe_err}", agent="摘要编辑")
        if self.quota_exhausted:
            raise billing.InsufficientCreditsError("平台积分余额已耗尽，已完成返修已保留。请补充额度或开启 BYOK 继续。")
        self._check_abort()
        storage.update_project_meta(self.pid, {"edited_at": time.time(), "edit_stale": bool(pending_revs or self._has_partial_issue)})
        secs_now = storage.list_sections(self.pid)
        all_secs_done = bool(secs_now) and all(
            consistency.count_chars(s.get("content") or "") >= orchestrator.MIN_SECTION_CHARS for s in secs_now
        )
        if not abstract_ok and all_secs_done and self.client is None and not pending_revs and not truncated_rev_ids:
            storage.update_project(self.pid, {"status": "ready"})
        elif not all_secs_done or pending_revs or self._has_partial_issue:
            if proj.get("status") == "ready":
                storage.update_project(self.pid, {"status": "written"})

        return {
            "revised": revised,
            "pending_revisions": pending_revs,
            "truncated_revisions": truncated_rev_ids,
            "failed_revisions": failed_rev_ids,
            "abstract": abstract_ok,
            **fin,
        }
