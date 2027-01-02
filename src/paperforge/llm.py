"""Pure-async LLM client supporting OpenAI Responses API (/v1/responses) and Chat Completions."""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from httpcore._backends.anyio import AnyIOBackend

from . import crypto
from .config import STAGES, load_config, normalize_api_format, resolve_stage_llm_config


class _SSRFSafeAsyncBackend(AnyIOBackend):
    """Pin DNS resolution to a validated public IP at TCP connect time to defeat DNS rebinding."""

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> Any:
        try:
            pinned_ip = await asyncio.to_thread(crypto.resolve_and_validate_public_ip, host, port)
        except ValueError as exc:
            raise LLMError(str(exc)) from exc
        return await super().connect_tcp(
            pinned_ip,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


def _build_ssrf_safe_transport() -> httpx.AsyncHTTPTransport:
    transport = httpx.AsyncHTTPTransport()
    pool = getattr(transport, "_pool", None)
    if pool is None or not hasattr(pool, "_network_backend"):
        raise LLMError("当前 HTTP 运行时不支持连接级 SSRF 防护")
    pool._network_backend = _SSRFSafeAsyncBackend()
    return transport


class LLMError(RuntimeError):
    """Raised when an LLM request cannot be completed."""


_SECRET_SCRUB_RE = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._\-]{8,}|sk-[A-Za-z0-9_\-]{6,}|pf_(?:live|rt)_[A-Za-z0-9_\-]{6,}|"
    r"(?:api[_-]?key|token|password|secret)\s*[:=]\s*[^\s,;\"'&]+)",
    re.I,
)

# Hosts whose official public endpoints currently serve Chat Completions only.
_CHAT_ONLY_HOSTS = (
    "api.deepseek.com",
    "dashscope.aliyuncs.com",
    "api.moonshot.cn",
    "api.siliconflow.cn",
    "open.bigmodel.cn",
)

_REASONING_MODEL_RE = re.compile(
    r"(?:^|/)(?:o[134](?:[-.]|$)|gpt-5(?:[-.]|$)|codex(?:[-.]|$)|qwq(?:[-.]|$))|reasoner|thinking",
    re.I,
)

_AUTO_FORMAT_CACHE: dict[str, str] = {}
_AUTO_FORMAT_CACHE_MAX = 256


def _cache_auto_format(base_url: str, wire_fmt: str) -> None:
    key = base_url.strip().rstrip("/").lower()
    if not key or wire_fmt not in ("responses", "chat_completions"):
        return
    if key not in _AUTO_FORMAT_CACHE and len(_AUTO_FORMAT_CACHE) >= _AUTO_FORMAT_CACHE_MAX:
        _AUTO_FORMAT_CACHE.pop(next(iter(_AUTO_FORMAT_CACHE)), None)
    _AUTO_FORMAT_CACHE[key] = wire_fmt


def _is_reasoning_model(model_name: str) -> bool:
    return bool(_REASONING_MODEL_RE.search(str(model_name or "").strip()))


def _resolve_wire_candidates(base_url: str, configured_format: str) -> list[str]:
    norm_fmt = normalize_api_format(configured_format)
    if norm_fmt == "responses":
        return ["responses"]
    if norm_fmt == "chat_completions":
        return ["chat_completions"]

    clean = base_url.strip().rstrip("/").lower()
    if clean.endswith("/responses"):
        return ["responses"]
    if clean.endswith("/chat/completions"):
        return ["chat_completions"]

    cached = _AUTO_FORMAT_CACHE.get(clean)
    if cached == "responses":
        return ["responses", "chat_completions"]
    if cached == "chat_completions":
        return ["chat_completions", "responses"]

    host = (urlparse(clean).hostname or "").lower()
    if host in _CHAT_ONLY_HOSTS:
        return ["chat_completions", "responses"]
    return ["responses", "chat_completions"]


def _build_endpoint_url(base_url: str, wire_fmt: str) -> str:
    clean = base_url.strip().rstrip("/")
    lower = clean.lower()
    if lower.endswith("/responses"):
        clean = clean[: -len("/responses")].rstrip("/")
    elif lower.endswith("/chat/completions"):
        clean = clean[: -len("/chat/completions")].rstrip("/")
    suffix = "/responses" if wire_fmt == "responses" else "/chat/completions"
    return f"{clean}{suffix}"


def _build_responses_payload(
    messages: list[dict[str, str]],
    *,
    model: str,
    temperature: float,
    max_tokens: int,
    json_mode: bool,
) -> dict[str, Any]:
    instructions_parts: list[str] = []
    input_items: list[dict[str, Any]] = []
    for msg in messages or []:
        role = str(msg.get("role") or "user").strip().lower()
        text = str(msg.get("content") or "")
        if role in ("system", "developer"):
            if text.strip():
                instructions_parts.append(text)
            continue
        if role == "assistant":
            input_items.append({
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text}],
            })
        else:
            input_items.append({
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            })

    if not input_items and instructions_parts:
        input_items.append({
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": "\n\n".join(instructions_parts)}],
        })
        instructions_parts = []

    is_reasoning = _is_reasoning_model(model)
    eff_max = max(16, int(max_tokens or 16))
    if is_reasoning:
        eff_max = max(eff_max, min(16384, eff_max * 2))

    instructions = "\n\n".join(instructions_parts).strip()
    if json_mode:
        combined_text = instructions + " " + " ".join(
            str(part.get("text") or "")
            for item in input_items
            for part in (item.get("content") or [])
            if isinstance(part, dict)
        )
        if "json" not in combined_text.lower():
            instructions = (instructions + "\n\n请仅输出合法的 JSON 对象。").strip()

    payload: dict[str, Any] = {
        "model": model,
        "input": input_items,
        "max_output_tokens": eff_max,
        "store": False,
        "stream": False,
    }
    if instructions:
        payload["instructions"] = instructions
    if not is_reasoning:
        payload["temperature"] = temperature
    if json_mode:
        payload["text"] = {"format": {"type": "json_object"}}
    return payload


def _build_chat_payload(
    messages: list[dict[str, str]],
    *,
    model: str,
    temperature: float,
    max_tokens: int,
    json_mode: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": max(1, int(max_tokens or 1)),
        "stream": False,
    }
    if not _is_reasoning_model(model):
        payload["temperature"] = temperature
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    return payload


_NORMAL_FINISH_REASONS = frozenset({"stop", "end_turn", "completed"})


def is_abnormal_finish_reason(reason: str | None) -> bool:
    """Return True when a model finish reason signals truncation, filtering, or error."""
    norm = str(reason or "").strip().lower()
    return bool(norm) and norm not in _NORMAL_FINISH_REASONS


def _extract_error_detail(raw_err: Any) -> str:
    if isinstance(raw_err, dict):
        return str(raw_err.get("message") or raw_err.get("code") or raw_err.get("type") or raw_err)
    return str(raw_err or "")


def _parse_responses_object(data: dict[str, Any], chosen_model: str) -> tuple[str, str, str, dict[str, Any], bool]:
    """Extract (content, model, finish_reason, normalized_usage, usage_missing) from a Responses payload."""
    if data.get("error"):
        err_msg = sanitize_error_message(_extract_error_detail(data.get("error")))
        raise LLMError(f"上游模型返回错误：{err_msg}")

    status = str(data.get("status") or "").lower()
    if status in ("failed", "cancelled"):
        raise LLMError(f"上游模型响应异常结束（status={status}）")

    parts: list[str] = []
    output_items = data.get("output")
    if isinstance(output_items, list):
        for item in output_items:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "").lower()
            if item_type == "reasoning":
                continue
            content_list = item.get("content")
            if isinstance(content_list, list):
                for block in content_list:
                    if not isinstance(block, dict):
                        continue
                    btype = str(block.get("type") or "").lower()
                    if btype in ("output_text", "text") and isinstance(block.get("text"), str):
                        parts.append(block["text"])
            elif isinstance(content_list, str) and item_type == "message":
                parts.append(content_list)
            elif item_type in ("output_text", "text") and isinstance(item.get("text"), str):
                parts.append(item["text"])

    content = "".join(parts).strip()
    if not content and isinstance(data.get("output_text"), str):
        content = data["output_text"].strip()
    if not content and isinstance(data.get("choices"), list) and data["choices"]:
        c0 = data["choices"][0] if isinstance(data["choices"][0], dict) else {}
        content = str((c0.get("message") or {}).get("content") or "").strip()

    inc_details = data.get("incomplete_details") if isinstance(data.get("incomplete_details"), dict) else {}
    inc_reason = str(inc_details.get("reason") or "").lower()
    if status == "incomplete":
        if inc_reason in ("", "max_output_tokens", "length"):
            finish_reason = "length"
        else:
            finish_reason = inc_reason
    elif status == "completed":
        finish_reason = "stop"
    elif isinstance(data.get("choices"), list) and data["choices"]:
        c0 = data["choices"][0] if isinstance(data["choices"][0], dict) else {}
        finish_reason = str(c0.get("finish_reason") or "")
    else:
        finish_reason = status

    raw_usage = data.get("usage")
    if isinstance(raw_usage, dict):
        p_tok = raw_usage.get("input_tokens")
        if p_tok is None:
            p_tok = raw_usage.get("prompt_tokens")
        c_tok = raw_usage.get("output_tokens")
        if c_tok is None:
            c_tok = raw_usage.get("completion_tokens")
        t_tok = raw_usage.get("total_tokens")
        usage_missing = p_tok is None and c_tok is None and t_tok is None
        p_val = int(p_tok or 0)
        c_val = int(c_tok or 0)
        t_val = int(t_tok if t_tok is not None else (p_val + c_val))
        usage = {"prompt_tokens": p_val, "completion_tokens": c_val, "total_tokens": t_val}
    else:
        usage_missing = True
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    model_name = str(data.get("model") or chosen_model)
    return content, model_name, finish_reason, usage, usage_missing


def _parse_sse_responses_stream(raw_text: str, chosen_model: str) -> tuple[str, str, str, dict[str, Any], bool]:
    """Fallback parser when an upstream Responses gateway always returns text/event-stream."""
    deltas: list[str] = []
    final_obj: dict[str, Any] | None = None
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s.startswith("data:"):
            continue
        payload_str = s[5:].strip()
        if not payload_str or payload_str == "[DONE]":
            continue
        try:
            ev = json.loads(payload_str)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        ev_type = str(ev.get("type") or "")
        if ev_type == "error" or ev.get("error"):
            err_msg = sanitize_error_message(_extract_error_detail(ev.get("error") or ev.get("message") or "SSE error"))
            raise LLMError(f"上游 SSE 返回错误：{err_msg}")
        if ev_type == "response.output_text.delta" and isinstance(ev.get("delta"), str):
            deltas.append(ev["delta"])
        elif ev_type == "response.failed":
            resp_obj = ev.get("response") if isinstance(ev.get("response"), dict) else {}
            err_msg = sanitize_error_message(_extract_error_detail(resp_obj.get("error") or ev.get("message") or "response.failed"))
            raise LLMError(f"上游模型响应失败：{err_msg}")
        elif ev_type in ("response.completed", "response.incomplete"):
            resp_obj = ev.get("response")
            if isinstance(resp_obj, dict):
                final_obj = resp_obj
        elif ev.get("object") == "response" or isinstance(ev.get("output"), list):
            final_obj = ev

    if final_obj is not None:
        content, model_name, finish_reason, usage, usage_missing = _parse_responses_object(final_obj, chosen_model)
        if not content and deltas:
            content = "".join(deltas).strip()
        return content, model_name, finish_reason, usage, usage_missing

    if deltas:
        return "".join(deltas).strip(), chosen_model, "incomplete", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}, True
    raise LLMError("上游 SSE 响应未包含有效文本内容")


def _parse_chat_object(data: dict[str, Any], chosen_model: str) -> tuple[str, str, str, dict[str, Any], bool]:
    if data.get("error"):
        err_msg = sanitize_error_message(_extract_error_detail(data.get("error")))
        raise LLMError(f"上游模型返回错误：{err_msg}")
    choices = data.get("choices")
    if not isinstance(choices, list) or len(choices) == 0:
        raise LLMError("上游模型未返回有效 choices 结果")
    choice0 = choices[0] if isinstance(choices[0], dict) else {}
    content = str((choice0.get("message") or {}).get("content") or "").strip()
    finish_reason = str(choice0.get("finish_reason") or "")
    raw_usage = data.get("usage")
    usage_missing = (
        not isinstance(raw_usage, dict)
        or all(raw_usage.get(k) is None for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
    )
    usage_src = raw_usage if isinstance(raw_usage, dict) else {}
    p_val = int(usage_src.get("prompt_tokens") or 0)
    c_val = int(usage_src.get("completion_tokens") or 0)
    t_val = int(usage_src.get("total_tokens") if usage_src.get("total_tokens") is not None else (p_val + c_val))
    return (
        content,
        str(data.get("model") or chosen_model),
        finish_reason,
        {"prompt_tokens": p_val, "completion_tokens": c_val, "total_tokens": t_val},
        usage_missing,
    )


def _should_fallback_protocol(status_code: int, body_text: str) -> bool:
    if status_code in (404, 405, 501):
        return True
    if status_code in (400, 422):
        low = (body_text or "").lower()
        return any(
            tok in low
            for tok in (
                "not support",
                "unsupported endpoint",
                "unknown endpoint",
                "invalid endpoint",
                "use /v1/responses",
                "use /v1/chat/completions",
                "responses api",
                "chat completions",
                "not found",
            )
        )
    return False


def sanitize_error_message(msg: str, max_len: int = 240) -> str:
    """Redact potential credentials, bearer tokens, and control chars from error messages."""
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", " ", str(msg or "")).strip()
    clean = _SECRET_SCRUB_RE.sub("[已脱敏凭据]", clean)
    clean = re.sub(r"([?&](?:key|api_key|token|access_token)=)[^&\s]+", r"\1[已脱敏]", clean, flags=re.I)
    return clean[:max_len]


@dataclass
class LLMResult:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0
    finish_reason: str = ""
    usage_missing: bool = False
    api_format: str = ""


def extract_json(raw: str) -> dict[str, Any]:
    """Parse JSON robustly from raw LLM output (handling markdown code fences & extra prose)."""
    text = (raw or "").strip()
    if not text:
        raise LLMError("模型返回为空，无法解析 JSON")

    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.S)
    if fenced:
        text = fenced.group(1).strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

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
    """Async LLM client supporting Responses API (/v1/responses) and Chat Completions."""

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
        resolved = resolve_stage_llm_config(stage, cfg)
        base_url = resolved["base_url"].rstrip("/")
        api_key = resolved["api_key"]
        if not base_url or not api_key:
            stage_hint = f"（阶段：{stage}）" if stage in STAGES else ""
            raise LLMError(f"未配置大模型接口地址或 API Key{stage_hint}。请在设置中填写，或改用外部 Agent 模式。")

        chosen_model = model or resolved["model"]
        timeout = float(cfg.get("llm_timeout") or 120)
        configured_fmt = resolved["api_format"]
        candidates = _resolve_wire_candidates(base_url, configured_fmt)
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        enforce_public_ip = bool(cfg.get("enforce_public_ip"))
        last_err: Exception | None = None

        async with self._sem:
            for cand_idx, wire_fmt in enumerate(candidates):
                url = _build_endpoint_url(base_url, wire_fmt)
                payload = (
                    _build_responses_payload(
                        messages,
                        model=chosen_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        json_mode=json_mode,
                    )
                    if wire_fmt == "responses"
                    else _build_chat_payload(
                        messages,
                        model=chosen_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        json_mode=json_mode,
                    )
                )
                has_fallback = cand_idx < (len(candidates) - 1)
                stripped_flags: set[str] = set()
                switch_protocol = False

                for attempt in range(retries + 1):
                    t0 = time.perf_counter()
                    try:
                        transport = _build_ssrf_safe_transport() if enforce_public_ip else None
                        async with httpx.AsyncClient(
                            timeout=timeout,
                            follow_redirects=False,
                            transport=transport,
                        ) as client:
                            resp = await client.post(url, headers=headers, json=payload)

                        # Strip optional fields rejected with HTTP 400 and retry once on the same protocol.
                        if resp.status_code == 400:
                            err_body = (resp.text or "").lower()
                            mutated = False
                            if wire_fmt == "responses":
                                if json_mode and "text" in payload and "text" not in stripped_flags:
                                    payload.pop("text", None)
                                    stripped_flags.add("text")
                                    mutated = True
                                elif "temperature" in payload and "temperature" not in stripped_flags and "temperature" in err_body:
                                    payload.pop("temperature", None)
                                    stripped_flags.add("temperature")
                                    mutated = True
                                elif "store" in payload and "store" not in stripped_flags and "store" in err_body:
                                    payload.pop("store", None)
                                    stripped_flags.add("store")
                                    mutated = True
                            elif json_mode and "response_format" in payload and "response_format" not in stripped_flags:
                                payload.pop("response_format", None)
                                stripped_flags.add("response_format")
                                mutated = True
                            elif "temperature" in payload and "temperature" not in stripped_flags and "temperature" in err_body:
                                payload.pop("temperature", None)
                                stripped_flags.add("temperature")
                                mutated = True

                            if mutated:
                                continue

                        if has_fallback and _should_fallback_protocol(resp.status_code, resp.text or ""):
                            switch_protocol = True
                            break

                        if resp.status_code in self.RETRYABLE_STATUS and attempt < retries:
                            await asyncio.sleep(1.0 * (2**attempt))
                            continue

                        if resp.status_code >= 400:
                            trace_id = secrets.token_hex(4)
                            code = resp.status_code
                            if code in (401, 403):
                                raise LLMError(f"上游模型鉴权失败 (HTTP {code}, trace={trace_id})，请检查 API Key 是否有效")
                            if code == 429:
                                raise LLMError(f"上游模型触发速率或额度限制 (HTTP 429, trace={trace_id})，请稍后重试")
                            if code in (400, 404, 422):
                                raise LLMError(f"上游模型请求参数或模型名不受支持 (HTTP {code}, trace={trace_id})")
                            raise LLMError(f"上游模型服务异常 (HTTP {code}, trace={trace_id})，请稍后重试")

                        ctype = (resp.headers.get("content-type") or "").lower()
                        raw_body = resp.text or ""
                        if wire_fmt == "responses" and ("text/event-stream" in ctype or raw_body.lstrip().startswith(("event:", "data:"))):
                            content, model_name, finish_reason, usage, usage_missing = _parse_sse_responses_stream(raw_body, chosen_model)
                        else:
                            data = resp.json()
                            if wire_fmt == "responses":
                                content, model_name, finish_reason, usage, usage_missing = _parse_responses_object(data, chosen_model)
                            else:
                                content, model_name, finish_reason, usage, usage_missing = _parse_chat_object(data, chosen_model)

                        if configured_fmt == "auto":
                            _cache_auto_format(base_url, wire_fmt)

                        latency_ms = int((time.perf_counter() - t0) * 1000)
                        return LLMResult(
                            content=content,
                            model=model_name,
                            prompt_tokens=int(usage.get("prompt_tokens") or 0),
                            completion_tokens=int(usage.get("completion_tokens") or 0),
                            total_tokens=int(usage.get("total_tokens") or 0),
                            latency_ms=latency_ms,
                            finish_reason=finish_reason,
                            usage_missing=usage_missing,
                            api_format=wire_fmt,
                        )
                    except LLMError:
                        raise
                    except (httpx.TimeoutException, httpx.TransportError) as exc:
                        last_err = exc
                        if attempt < retries:
                            await asyncio.sleep(1.0 * (2**attempt))
                            continue
                        trace_id = secrets.token_hex(4)
                        raise LLMError(f"LLM 网络/超时异常（{exc.__class__.__name__}，已重试 {retries} 次，trace={trace_id}）") from exc
                    except Exception as exc:
                        trace_id = secrets.token_hex(4)
                        raise LLMError(f"LLM 调用失败（{exc.__class__.__name__}，trace={trace_id}）") from exc

                if switch_protocol:
                    continue

        raise LLMError(f"LLM 重试后仍失败：{last_err}")

    async def test_connection(self, model: str | None = None, stage: str | None = None) -> dict[str, Any]:
        cfg = self._cfg()
        eff_stage = stage if (stage and stage in STAGES) else "__primary__"
        resolved = resolve_stage_llm_config(eff_stage, cfg)
        chosen_model = (model or resolved["model"] or "deepseek-chat").strip()
        short_cfg = {**cfg, "llm_timeout": min(float(cfg.get("llm_timeout") or 20), 20.0)}
        orig = self._override_cfg
        self._override_cfg = short_cfg
        try:
            res = await self.chat(
                [{"role": "user", "content": "请回复 OK"}],
                stage=eff_stage,
                temperature=0.0,
                max_tokens=256,
                model=chosen_model,
                retries=0,
            )
            reply_text = (res.content or "").strip()
            if not reply_text:
                raise LLMError("模型返回空内容，连通测试未通过")
            if is_abnormal_finish_reason(res.finish_reason):
                raise LLMError(f"模型异常结束（finish_reason={res.finish_reason}），连通测试未通过")
            return {
                "ok": True,
                "model": res.model,
                "api_format": res.api_format or resolved["api_format"],
                "latency_ms": res.latency_ms,
                "reply": reply_text[:80],
                "prompt_tokens": int(res.prompt_tokens or 0),
                "completion_tokens": int(res.completion_tokens or 0),
                "total_tokens": int(res.total_tokens or 0),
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
