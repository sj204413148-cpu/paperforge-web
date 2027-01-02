"""Mode A: built-in asynchronous multi-agent runner backed by persistent jobs, event bus, and billing.

Each agent call runs with an isolated context built from project state.
- In DEPLOY_MODE=local (or when REDIS_URL is unset): jobs run as background asyncio tasks.
- In DEPLOY_MODE=web with REDIS_URL set: jobs are enqueued to Redis ARQ workers.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from . import billing, consistency, orchestrator, prompts, storage
from .config import (
    get_max_concurrent_jobs_per_user,
    get_redis_url,
    is_web_mode,
    llm_ready,
)
from .event_bus import event_bus
from .llm import AsyncLLMClient, LLMError, LLMResult

log = logging.getLogger(__name__)

STAGE_ORDER = ["plan", "literature", "write", "review", "edit"]
MAX_REVISE_SECTIONS = 10
MIN_CHARS_FOR_REVISION = 60

ACTIVE_TASKS: dict[str, asyncio.Task] = {}


def _should_use_arq() -> bool:
    return is_web_mode() and bool(get_redis_url())


def get_job(pid: str) -> dict[str, Any] | None:
    return storage.get_latest_project_job(pid)


def get_job_by_id(job_id: str) -> dict[str, Any] | None:
    rec = storage.get_job(job_id)
    if rec:
        rec["events"] = storage.count_job_events(job_id)
    return rec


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

    current = storage.get_latest_project_job(pid)
    if current and current.get("status") in ("queued", "running"):
        raise RuntimeError("该项目已有正在运行的任务，请等待完成或先取消")

    if is_web_mode():
        max_jobs = get_max_concurrent_jobs_per_user()
        if storage.count_active_user_jobs(user_id) >= max_jobs:
            raise RuntimeError(f"您同时最多可运行 {max_jobs} 个写作任务，请等待当前任务完成或取消后再试")

    cfg, billing_mode = billing.resolve_effective_llm_config(user_id)
    strict_llm_stages = [s for s in ordered_stages if s != "edit"]
    will_use_llm = bool(strict_llm_stages) or ("edit" in ordered_stages and llm_ready(cfg))
    if strict_llm_stages and not llm_ready(cfg):
        if is_web_mode():
            raise RuntimeError("平台暂未配置默认模型接口，请在右上角「模型设置」中开启并填写您的自有 API Key (BYOK)。")
        raise RuntimeError("未配置大模型接口（LLM_BASE_URL / LLM_API_KEY），无法运行内置智能体；可在设置中配置，或使用外部 Agent 协议。")

    if will_use_llm and billing_mode == "platform":
        billing.check_sufficient_credits(user_id)

    job = storage.create_job(
        pid,
        user_id,
        ordered_stages,
        options or {},
        billing_mode=billing_mode,
        status="queued",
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
            storage.update_job(job_id, status="error", error=f"任务入队失败：{exc}", finished_at=time.time())
            raise RuntimeError(f"任务队列暂不可用：{exc}") from exc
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
    # Immediately finalize queued jobs so they cannot stay stuck blocking subsequent runs
    if was_queued and (not task or task.done() or not _should_use_arq()):
        storage.update_job(job_id, status="cancelled", cancel_requested=True, finished_at=time.time())
        await event_bus.publish(job_id, "job_cancelled", message="任务已在排队阶段取消")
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


async def execute_job(job_id: str) -> None:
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
    billing_mode = str(job.get("billing_mode") or "local")
    try:
        cfg, effective_mode = billing.resolve_effective_llm_config(user_id)
        billing_mode = effective_mode
    except Exception as exc:
        msg = f"模型配置加载失败：{exc}"
        storage.update_job(job_id, status="error", error=msg, finished_at=time.time())
        await event_bus.publish(job_id, "job_error", message=msg)
        return

    storage.update_job(job_id, status="running", billing_mode=billing_mode)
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

    def _check_abort(self) -> None:
        if event_bus.is_cancel_requested(self.job_id):
            raise JobCancelled()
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

    # ---------------------------------------------------------------- main loop
    async def run(self) -> None:
        self._has_partial_issue = False
        self._partial_messages: list[str] = []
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
            credits_used = 0
            balance_after = None
            if self.billing_mode == "platform":
                ledger_rows = storage.list_credit_ledger(self.user_id, limit=200)
                credits_used = sum(-int(r["delta"]) for r in ledger_rows if r.get("job_id") == self.job_id and int(r.get("delta") or 0) < 0)
                urow = storage.get_user_by_id(self.user_id)
                balance_after = int(urow["credit_balance"]) if urow else 0
            storage.update_job(self.job_id, status="done", finished_at=time.time())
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
            msg = str(exc)
            storage.log_activity(self.pid, "job", "runner", "error", msg)
            storage.update_job(self.job_id, status="error", error=msg, finished_at=time.time())
            await event_bus.publish(self.job_id, "job_error", message=msg, code="quota_exceeded")
        except Exception as exc:  # noqa: BLE001
            msg = str(exc) or exc.__class__.__name__
            storage.log_activity(self.pid, "job", "runner", "error", msg)
            storage.update_job(self.job_id, status="error", error=msg, finished_at=time.time())
            await event_bus.publish(self.job_id, "job_error", message=msg)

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
                # Protect original manuscript when output is truncated by max_tokens
                if str(res.finish_reason or "").lower() == "length":
                    orchestrator.append_truncated_draft(
                        self.pid,
                        job_id=self.job_id,
                        task_id=task["task_id"],
                        sections=task["sections"],
                        content=res.content,
                        stage="write",
                    )
                    msg = f"模型输出因长度上限截断（finish_reason=length），已保存候选稿并保留原稿，请续写或调高 max_tokens：{heads}"
                    await self._agent_event("write", "error", msg, agent=name, task_id=task["task_id"], truncated=True)
                    return {"task_id": task["task_id"], "ok": False, "truncated": True, "filled": 0, "error": msg}

                text = res.content
                report = orchestrator.merge_results(self.pid, [text], allowed_section_ids=allowed_ids)
                if report.get("rejected_headings"):
                    msg = f"模型返回了非目标章节 {report['rejected_headings']}，已拦截并保存候选稿，未覆盖原稿"
                    await self._agent_event("write", "error", msg, agent=name, task_id=task["task_id"])
                if not report["filled"]:
                    err_detail = (
                        f"未能匹配并写入目标章节（可能存在错章/歧义/空输出）："
                        f"未匹配={report['unknown_headings']}，被拦截={report.get('rejected_headings', [])}"
                    )
                    await self._agent_event("write", "error", err_detail, agent=name, task_id=task["task_id"])
                    return {"task_id": task["task_id"], "ok": False, "filled": 0, "error": err_detail}

                await self._agent_event(
                    "write", "done", f"完成 {report['filled']}/{len(task['sections'])} 节",
                    agent=name, task_id=task["task_id"], filled=report["filled"], unknown=report["unknown_headings"],
                )
                return {"task_id": task["task_id"], "ok": True, "filled": report["filled"]}
            except (LLMError, billing.InsufficientCreditsError) as exc:
                await self._agent_event("write", "error", str(exc), agent=name, task_id=task["task_id"])
                return {"task_id": task["task_id"], "ok": False, "error": str(exc)}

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
                results.append(await _one(t))
                if self.quota_exhausted:
                    break
        else:
            results = await asyncio.gather(*(_one(t) for t in tasks))
        if self.quota_exhausted:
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
        if self.client is not None and not self.quota_exhausted:
            grouped = orchestrator.issues_by_section(self.pid, review, machine)
            ref_count = len(storage.list_references(self.pid, selected_only=True))
            scoped_ids = set(self.options.get("section_ids") or [])
            all_targets = [
                s for s in storage.list_sections(self.pid)
                if s["id"] in grouped and (s.get("content") or "").strip()
                and (not scoped_ids or s["id"] in scoped_ids)
            ]
            if scoped_ids and not all_targets:
                all_targets = [
                    s for s in storage.list_sections(self.pid)
                    if s["id"] in scoped_ids and (s.get("content") or "").strip()
                ]
                for s in all_targets:
                    grouped.setdefault(s["id"], [{"type": "润色", "detail": "按审稿结论精修", "fix": "优化表达与论证衔接"}])
            targets = all_targets[:MAX_REVISE_SECTIONS]
            pending_revs = [s["id"] for s in all_targets[MAX_REVISE_SECTIONS:]]

            async def _revise(sec: dict[str, Any]) -> None:
                name = f"编辑·{sec['heading'][:12]}"
                p = prompts.build_section_revision_prompt(proj, sec, grouped[sec["id"]], ref_count)
                await self._agent_event("edit", "start", f"返修：{sec['heading']}", agent=name, prompt=p)
                try:
                    res = await self._chat_text_result(
                        "edit", prompts.system_prompt("edit"), p, temperature=0.5,
                        max_tokens=min(8000, int(sec["target_words"]) * 2 + 600),
                    )
                    if str(res.finish_reason or "").lower() == "length":
                        orchestrator.append_truncated_draft(
                            self.pid,
                            job_id=self.job_id,
                            task_id=f"REV-{sec['id'][:6]}",
                            sections=[sec],
                            content=res.content,
                            stage="edit",
                        )
                        truncated_rev_ids.append(sec["id"])
                        self._has_partial_issue = True
                        self._partial_messages.append(f"返修「{sec['heading']}」因长度上限截断，已保留原稿")
                        await self._agent_event(
                            "edit", "error",
                            f"返修输出因长度上限截断（finish_reason=length），已保存候选稿并保留原稿：{sec['heading']}",
                            agent=name, truncated=True,
                        )
                        return
                    text = orchestrator.clean_body(res.content)
                    if consistency.count_chars(text) >= MIN_CHARS_FOR_REVISION:
                        storage.update_section(
                            sec["id"],
                            {"content": text, "status": "done"},
                            snapshot_reason="ai_edit",
                        )
                        revised.append(sec["heading"])
                        await self._agent_event("edit", "done", f"已返修：{sec['heading']}", agent=name)
                    else:
                        await self._agent_event("edit", "error", f"返修结果过短，保留原文：{sec['heading']}", agent=name)
                except (LLMError, billing.InsufficientCreditsError) as exc:
                    await self._agent_event("edit", "error", f"{sec['heading']}：{exc}", agent=name)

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
            pending_revs = list(dict.fromkeys(truncated_rev_ids + pending_revs))
            storage.update_project_meta(self.pid, {"pending_revisions": pending_revs})

        fin = orchestrator.finalize_text(self.pid, auto_fix_terms=True)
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
                await self._agent_event("edit", "error", f"摘要生成失败：{exc}", agent="摘要编辑")
        if self.quota_exhausted:
            raise billing.InsufficientCreditsError("平台积分余额已耗尽，已完成返修已保留。请补充额度或开启 BYOK 继续。")
        storage.update_project_meta(self.pid, {"edited_at": time.time()})
        secs_now = storage.list_sections(self.pid)
        has_body = any(consistency.count_chars(s.get("content") or "") >= 30 for s in secs_now)
        if not abstract_ok and has_body and self.client is None and not pending_revs and not truncated_rev_ids:
            storage.update_project(self.pid, {"status": "ready"})

        return {
            "revised": revised,
            "pending_revisions": pending_revs,
            "truncated_revisions": truncated_rev_ids,
            "abstract": abstract_ok,
            **fin,
        }
