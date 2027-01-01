"""Pure-async OpenAI-compatible LLM client with concurrency limiting and JSON resilience."""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import load_config, resolve_stage_model


class LLMError(RuntimeError):
    """Raised when an LLM request cannot be completed."""


@dataclass
class LLMResult:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0


def extract_json(raw: str) -> dict[str, Any]:
    """Parse JSON robustly from raw LLM output (handling markdown code fences & extra prose)."""
    text = (raw or "").strip()
    if not text:
        raise LLMError("模型返回为空，无法解析 JSON")

    # Strip ```json ... ``` fences if present
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.S)
    if fenced:
        text = fenced.group(1).strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # Fallback: locate outermost JSON object
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise LLMError(f"JSON 解析失败：{exc}") from exc

    raise LLMError("模型未返回合法的 JSON 对象")


class AsyncLLMClient:
    """Async OpenAI-compatible chat client with per-stage model routing and retries."""

    RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}

    def __init__(self, cfg: dict[str, Any] | None = None):
        self._override_cfg = cfg
        limit = int((cfg or load_config()).get("llm_max_concurrency") or 3)
        self._sem = asyncio.Semaphore(max(1, limit))

    def _cfg(self) -> dict[str, Any]:
        return self._override_cfg if self._override_cfg is not None else load_config()

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        stage: str = "write",
        temperature: float = 0.6,
        max_tokens: int = 4000,
        json_mode: bool = False,
        model: str | None = None,
        retries: int = 2,
    ) -> LLMResult:
        cfg = self._cfg()
        base_url = str(cfg.get("llm_base_url") or "").strip().rstrip("/")
        api_key = str(cfg.get("llm_api_key") or "").strip()
        if not base_url or not api_key:
            raise LLMError("未配置 LLM_BASE_URL 或 LLM_API_KEY。请在设置中填写，或改用外部 Agent 模式。")

        chosen_model = model or resolve_stage_model(stage, cfg)
        timeout = float(cfg.get("llm_timeout") or 120)
        url = f"{base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": chosen_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        last_err: Exception | None = None
        async with self._sem:
            for attempt in range(retries + 1):
                t0 = time.perf_counter()
                try:
                    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                        resp = await client.post(url, headers=headers, json=payload)

                    # Some OpenAI-compatible endpoints reject response_format; retry once without it.
                    if resp.status_code == 400 and json_mode and "response_format" in payload:
                        payload.pop("response_format", None)
                        continue

                    if resp.status_code in self.RETRYABLE_STATUS and attempt < retries:
                        await asyncio.sleep(1.0 * (2**attempt))
                        continue

                    if resp.status_code >= 400:
                        raise LLMError(f"LLM 接口错误 HTTP {resp.status_code}: {resp.text[:300]}")

                    data = resp.json()
                    content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
                    usage = data.get("usage") or {}
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    return LLMResult(
                        content=content.strip(),
                        model=str(data.get("model") or chosen_model),
                        prompt_tokens=int(usage.get("prompt_tokens") or 0),
                        completion_tokens=int(usage.get("completion_tokens") or 0),
                        total_tokens=int(usage.get("total_tokens") or 0),
                        latency_ms=latency_ms,
                    )
                except LLMError:
                    raise
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_err = exc
                    if attempt < retries:
                        await asyncio.sleep(1.0 * (2**attempt))
                        continue
                    raise LLMError(f"LLM 网络/超时异常：{exc}") from exc
                except Exception as exc:
                    raise LLMError(f"LLM 调用失败：{exc}") from exc

        raise LLMError(f"LLM 重试后仍失败：{last_err}")

    async def test_connection(self, model: str | None = None) -> dict[str, Any]:
        cfg = self._cfg()
        chosen_model = (model or cfg.get("llm_model") or "deepseek-chat").strip()
        short_cfg = {**cfg, "llm_timeout": min(float(cfg.get("llm_timeout") or 20), 20.0)}
        orig = self._override_cfg
        self._override_cfg = short_cfg
        try:
            res = await self.chat(
                [{"role": "user", "content": "请回复 OK"}],
                stage="write",
                temperature=0.0,
                max_tokens=8,
                model=chosen_model,
                retries=0,
            )
            return {
                "ok": True,
                "model": res.model,
                "latency_ms": res.latency_ms,
                "reply": (res.content or "OK")[:80],
            }
        finally:
            self._override_cfg = orig

    async def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        stage: str = "plan",
        temperature: float = 0.3,
        max_tokens: int = 3500,
        model: str | None = None,
    ) -> tuple[dict[str, Any], LLMResult]:
        res = await self.chat(
            messages,
            stage=stage,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=True,
            model=model,
        )
        return extract_json(res.content), res
