"""OpenAI 兼容的 LLM 客户端（设计文档 6.7 节）。

职责边界：只做请求、结构化输出的三级降级、修复重试、网络重试、缓存和记账。
不理解业务字段，也不做任何裁剪或猜测——出错就抛异常，由阶段决定怎么降级。
"""

import json
import os
import random
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from n2s.llm.cache import CachedResponse, CacheMode, RequestCache, cache_key
from n2s.llm.models import LLMEndpoint, LLMResult, RenderedPrompt, Sampling, TokenUsage
from n2s.llm.structured import BatchRepair, invalid_fields, validate_reply, wrap_list

T = TypeVar("T", bound=BaseModel)

# 中文按每字 1.5 token 保守估算（设计文档 6.7 节【假设】）。
TOKENS_PER_CHAR = 1.5
RETRY_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})


class PrivacyBlocked(RuntimeError):
    """目标端点是远程服务，而工程没有开启远程调用。"""


class LLMTransportError(RuntimeError):
    """网络失败、重试耗尽或回放模式缺缓存。"""


class LLMOutputInvalid(RuntimeError):
    """多次修复后仍然拿不到符合 Schema 的输出。"""

    def __init__(self, message: str, after_attempts: int) -> None:
        super().__init__(message)
        self.after_attempts = after_attempts


class ContextOverflow(RuntimeError):
    """估算的输入长度超过端点上下文窗口。"""


class BudgetExceeded(RuntimeError):
    """本次运行的费用或 HTTP 请求次数达到上限。"""


class GenerationBlocked(RuntimeError):
    """Permanent endpoint refusal. Do not publish heuristic output for a paid build."""


def estimate_tokens(text: str) -> int:
    return int(len(text) * TOKENS_PER_CHAR) + 1


def _decode_reply(text: str) -> tuple[Any, str]:
    """Preserve entire batches, including arrays surrounded by prose or fences."""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = [line for line in stripped.splitlines() if not line.strip().startswith("```")]
        stripped = "\n".join(lines).strip()
    start = stripped.find("{")
    bracket = stripped.find("[")
    if bracket != -1 and (start == -1 or bracket < start):
        # Never pick the first object out of a malformed JSON array.
        if stripped[bracket + 1 :].lstrip().startswith(("{", "]", "[", '"')) or bracket == 0:
            start = bracket
    if start == -1:
        raise ValueError("no JSON object in model output")
    raw, end = json.JSONDecoder().raw_decode(stripped, start)
    if stripped[end:].lstrip().startswith(("{", "[")):
        raise ValueError("expected a single JSON result")
    return raw, stripped[start:end]


def extract_json(text: str) -> str:
    return _decode_reply(text)[1]


def _repair_feedback(error: ValueError, batch: BatchRepair | None = None) -> tuple[str, str]:
    """Send only a few examples to the model. Keep only error counts in metrics."""
    if not isinstance(error, ValidationError):
        return str(error)[:240], "json_invalid:1"
    errors = error.errors(include_input=False, include_context=False, include_url=False)
    counts = Counter(item["type"] for item in errors)
    summary = ", ".join(f"{key}:{count}" for key, count in sorted(counts.items()))
    details = []
    for item in errors[:8]:
        loc = item["loc"]
        if batch and len(loc) > 1 and loc[0] == batch.key and loc[1] in batch.indices:
            loc = (batch.key, batch.indices.index(loc[1]), *loc[2:])
        path = ".".join(map(str, loc)) or "$"
        details.append(f"{path[:120]}: {item['msg'][:160]}")
    if len(errors) > len(details):
        details.append(f"另有 {len(errors) - len(details)} 处错误，请一并核对同类字段。")
    return "\n".join(details), summary


class LLMClient:
    """一个端点的结构化调用客户端。"""

    def __init__(
        self,
        endpoint: LLMEndpoint,
        *,
        api_key: str | None = None,
        allow_remote: bool = False,
        cache: RequestCache | None = None,
        mode: str = "live",
        timeout_s: float = 120.0,
        max_repair_attempts: int = 2,
        max_retries: int = 5,
        max_cost_cny: float | None = None,
        max_requests: int | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        if mode not in {"live", "record", "replay"}:
            raise ValueError(f"invalid mode: {mode}")
        if max_requests is not None and max_requests < 0:
            raise ValueError("max_requests must be nonnegative")
        self.max_requests = max_requests
        self.endpoint = endpoint
        self.cache = cache
        self.mode = mode
        self.max_repair_attempts = max_repair_attempts
        self.max_retries = max_retries
        self.max_cost_cny = max_cost_cny
        self._sleep = sleep
        self._rng = rng or random.Random(0)
        self._http = httpx.Client(timeout=timeout_s, transport=transport)
        self._api_key = api_key or (
            os.environ.get(endpoint.api_key_env) if endpoint.api_key_env else None
        )
        self._allow_remote = allow_remote
        self._level = 0 if endpoint.supports_json_schema else 1
        self.spent_cny = 0.0
        self.calls = 0
        self.cache_hits = 0
        self.usage = TokenUsage()
        self.requests = 0
        self.failed_requests = 0
        self.unmetered_requests = 0
        self.output_limit_overruns = 0
        self.unsupported_controls = 0
        self.stop_on_refusal = False
        self._blocked = ""
        self._condition = threading.Condition()
        self._inflight: dict[str, Future[None]] = {}
        self._active = 0
        self._limit = (
            1
            if max_cost_cny is not None
            and (endpoint.price_per_mtok_in or endpoint.price_per_mtok_out)
            else endpoint.concurrency
        )
        self._concurrency = self._limit
        self._completed = 0
        self._send_limit = endpoint.supports_max_tokens
        self._auto_thinking = endpoint.auto_disable_thinking
        self._unexpected_reasoning = False
        self._effort = "disabled" if self._auto_thinking else endpoint.reasoning_effort
        self._probe_lock = threading.Lock()
        self._probed = False
        self._context = threading.local()
        self._request_log: list[dict[str, Any]] = []
        self.on_usage: Callable[[dict[str, Any]], None] | None = None
        self.on_blocked: Callable[[str], None] | None = None
        self.before_request: Callable[[], None] | None = None

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "LLMClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _check_privacy(self) -> None:
        if self.endpoint.locality == "remote" and not self._allow_remote:
            raise PrivacyBlocked(
                f"endpoint {self.endpoint.name!r} is remote but remote calls are disabled; "
                "pass --allow-remote or set privacy.allow_remote = true"
            )

    def _check_budget(self, usage: TokenUsage) -> None:
        self.spent_cny += self.endpoint.cost(usage)
        if self.max_cost_cny is not None and self.spent_cny > self.max_cost_cny:
            raise BudgetExceeded(
                f"spent {self.spent_cny:.4f} CNY, over the {self.max_cost_cny:.4f} CNY budget"
            )

    def _payload(self, prompt: RenderedPrompt, messages: list[dict[str, Any]], sampling: Sampling):
        """按当前降级级别组装请求体。"""
        payload: dict = {
            "model": self.endpoint.upstream_model,
            "messages": messages,
            "temperature": sampling.temperature,
        }
        if sampling.max_tokens is not None and self._send_limit:
            payload["max_tokens"] = sampling.max_tokens
        if self._effort == "disabled":
            payload["thinking"] = {"type": "disabled"}
        elif self._effort:
            payload["reasoning_effort"] = self._effort
        if sampling.seed is not None:
            payload["seed"] = sampling.seed

        if self._level == 0 and prompt.json_schema:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": prompt.schema_name or "output",
                    "schema": prompt.json_schema,
                    "strict": True,
                },
            }
        elif self._level == 1:
            payload["response_format"] = {"type": "json_object"}
            schema_text = (
                json.dumps(prompt.json_schema, ensure_ascii=False, separators=(",", ":"))
                if prompt.json_schema
                else ""
            )
            if schema_text:
                payload["messages"] = [
                    *messages,
                    {"role": "user", "content": f"必须严格符合这个 JSON Schema：\n{schema_text}"},
                ]
        return payload

    def request_log(self, start: int = 0) -> list[dict[str, Any]]:
        """Actual HTTP attempts only. Excludes source, model responses and secrets."""
        with self._condition:
            return sorted(
                (r.copy() for r in self._request_log if r["index"] > start),
                key=lambda r: r["index"],
            )

    def metrics(self) -> dict[str, Any]:
        with self._condition:
            return {
                "requests": self.requests,
                "failed_requests": self.failed_requests,
                "unmetered_requests": self.unmetered_requests,
                "output_limit_overruns": self.output_limit_overruns,
                "unsupported_controls": self.unsupported_controls,
                "cache_hits": self.cache_hits,
                **self.usage.model_dump(),
                "estimated_cost_cny": round(self.spent_cny, 6)
                if (
                    self.endpoint.price_per_mtok_in is not None
                    and self.endpoint.price_per_mtok_out is not None
                    and not self.unmetered_requests
                )
                else None,
            }

    def _request(
        self, url: str, payload: dict, headers: dict[str, str]
    ) -> tuple[httpx.Response, tuple[str, TokenUsage, bool] | None]:
        with self._condition:
            self._condition.wait_for(lambda: self._blocked or self._active < self._concurrency)
            if self._blocked:
                raise GenerationBlocked(self._blocked)
            if self.max_cost_cny is not None and self.spent_cny >= self.max_cost_cny:
                raise BudgetExceeded("已达到任务预算上限，请调整预算后继续。")
            self._active += 1
        try:
            # A queued worker may have been paused or cancelled while waiting
            # for its HTTP slot. Never block completions on the job condition.
            if self.before_request:
                self.before_request()
            with self._condition:
                if self._blocked:
                    raise GenerationBlocked(self._blocked)
                # Reserve the slot atomically, including repairs, retries and format probes.
                if self.max_requests is not None and self.requests >= self.max_requests:
                    raise BudgetExceeded(f"已达到 HTTP 请求上限（{self.max_requests} 次）。")
                self.requests += 1
                request_index = self.requests
        except BaseException:
            with self._condition:
                self._active -= 1
                self._condition.notify_all()
            raise
        started = time.monotonic()
        response = None
        parsed = None
        try:
            response = self._http.post(url, json=payload, headers=headers)
            if response.status_code == 200:
                parsed = self._parse_response(response)
                with self._condition:
                    self.calls += 1
                    if not parsed[1].prompt_tokens or not parsed[1].completion_tokens:
                        self.unmetered_requests += 1
                    if (
                        "max_tokens" in payload
                        and parsed[1].completion_tokens > payload["max_tokens"]
                    ):
                        self.output_limit_overruns += 1
                    self.usage = self.usage + parsed[1]
                    self._check_budget(parsed[1])
                    if "thinking" in payload and parsed[1].reasoning_tokens and self._auto_thinking:
                        # One routed response can include reasoning even when other
                        # replies honor the control. Keep requesting the selected
                        # profile unless the server explicitly rejects the parameter.
                        if not self._unexpected_reasoning:
                            self.unsupported_controls += 1
                            self._unexpected_reasoning = True
                    elif "thinking" in payload and parsed[1].reasoning_tokens:
                        self.unsupported_controls += 1
                        self._blocked = "网关仍在计入推理用量，请检查关闭思考模式的设置后继续。"
                        raise GenerationBlocked(self._blocked)
            elif (
                response.status_code in (400, 422)
                and "thinking" in payload
                and "thinking" in response.text.lower()
                and not self._auto_thinking
            ):
                with self._condition:
                    self.unsupported_controls += 1
                    self._blocked = "网关不接受关闭思考模式的参数，请检查模型设置后继续。"
                raise GenerationBlocked(self._blocked)
            return response, parsed
        finally:
            with self._condition:
                self._request_log.append(
                    {
                        "index": request_index,
                        "response_format": payload.get("response_format", {}).get("type", "text"),
                        "stage": getattr(self._context, "stage", ""),
                        "purpose": getattr(self._context, "purpose", "initial"),
                        "reason": "transport_retry"
                        if getattr(self._context, "retry", 0)
                        else getattr(self._context, "reason", "initial"),
                        **(
                            {"repair_for": self._context.repair_for}
                            if getattr(self._context, "repair_for", "")
                            else {}
                        ),
                        "status": response.status_code if response is not None else None,
                        "truncated": bool(parsed and parsed[2]),
                        "elapsed_ms": round((time.monotonic() - started) * 1000),
                        **(parsed[1] if parsed else TokenUsage()).model_dump(),
                    }
                )
                self._context.last_record = self._request_log[-1]
                self._active -= 1
                if parsed is None or parsed[2]:
                    self.failed_requests += 1
                    self._completed = 0
                else:
                    self._completed += 1
                    if self._completed >= 8:
                        self._concurrency = min(self._limit, self._concurrency + 1)
                        self._completed = 0
                if response is not None:
                    status = response.status_code
                    quota = status in (402, 403, 429) and any(
                        s in response.text.lower()
                        for s in (
                            "insufficient_quota",
                            "quota is not enough",
                            "余额不足",
                            "额度不足",
                        )
                    )
                    if self.stop_on_refusal and (status in (401, 402, 403) or quota):
                        reason = (
                            "调用额度不足" if quota or status == 402 else "模型鉴权失败或无访问权限"
                        )
                        self._blocked = f"HTTP {status} {reason}，请检查连接设置后继续生成。"
                    if status in (429, 503):
                        self._concurrency = max(1, self._concurrency // 2)
                self._condition.notify_all()
            if self.on_usage:
                self.on_usage(self.metrics())

    def _post(self, payload: dict) -> tuple[str, TokenUsage]:
        try:
            return self._post_with_retries(payload)
        except (GenerationBlocked, BudgetExceeded) as error:
            if self.on_blocked:
                self.on_blocked(str(error))
            raise

    def _post_with_retries(self, payload: dict) -> tuple[str, TokenUsage]:
        """发一次请求，带 429/5xx 指数退避。返回 (content, usage)。"""
        url = self.endpoint.base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        if self.endpoint.effective_provider:
            headers["x-model-provider-id"] = self.endpoint.effective_provider

        last_error = "unknown error"
        for attempt in range(self.max_retries + 1):
            try:
                self._context.retry = attempt
                response, parsed = self._request(url, payload, headers)
            except httpx.HTTPError as error:
                last_error = f"{type(error).__name__}: {error}"
            else:
                if parsed is not None:
                    content, usage, truncated = parsed
                    if truncated:
                        raise ContextOverflow("模型输出被截断，请缩小批次或增加输出预算。")
                    return content, usage
                if self._blocked:
                    raise GenerationBlocked(self._blocked)
                last_error = f"HTTP {response.status_code}: {response.text[:300]}"
                if response.status_code not in RETRY_STATUS:
                    raise LLMTransportError(last_error)
                if attempt < self.max_retries:
                    self._backoff(attempt, response.headers.get("Retry-After"))
                    continue
            if attempt < self.max_retries:
                self._backoff(attempt, None)
        if self.stop_on_refusal:
            with self._condition:
                if not self._blocked:
                    self._blocked = "模型服务多次连接失败或持续繁忙，请检查网络或稍后继续生成。"
                self._condition.notify_all()
            raise GenerationBlocked(self._blocked)
        raise LLMTransportError(f"giving up after {self.max_retries + 1} attempts: {last_error}")

    def _backoff(self, attempt: int, retry_after: str | None) -> None:
        delay = min(float(2**attempt), 60.0) * (0.5 + self._rng.random() * 0.5)
        if retry_after:
            try:
                delay = max(delay, float(retry_after))
            except ValueError:
                pass
        self._sleep(delay)

    @staticmethod
    def _parse_response(response: httpx.Response) -> tuple[str, TokenUsage, bool]:
        try:
            data = response.json()
        except ValueError as error:
            raise LLMTransportError("模型网关未返回有效 JSON") from error
        try:
            content = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as error:
            raise LLMTransportError(f"unexpected response shape: {data}") from error
        raw_usage = data.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(raw_usage.get("prompt_tokens") or 0),
            completion_tokens=int(raw_usage.get("completion_tokens") or 0),
            reasoning_tokens=int(
                (raw_usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
            ),
        )

        return content, usage, data["choices"][0].get("finish_reason") == "length"

    def _request_key(
        self, prompt: RenderedPrompt, sampling: Sampling, messages: list[dict[str, Any]]
    ) -> str:
        return cache_key(
            model=self.endpoint.model,
            host=self.endpoint.host
            + (f":{self.endpoint.reasoning_profile}" if self.endpoint.reasoning_profile else ""),
            messages=messages,
            schema=prompt.json_schema,
            sampling=sampling,
        )

    def has_cached_response(self, prompt: RenderedPrompt, sampling: Sampling) -> bool:
        """Probe a fully rendered variant without changing usage or sending a request."""
        return (
            self.cache is not None
            and self.cache.get(self._request_key(prompt, sampling, prompt.messages())) is not None
        )

    def _call(
        self, prompt: RenderedPrompt, sampling: Sampling
    ) -> tuple[str, TokenUsage, bool, int]:
        """返回 (文本, 用量, 是否命中缓存, 尝试次数)。"""
        return self._call_with_messages(prompt, sampling, prompt.messages())

    def _call_with_messages(
        self, prompt: RenderedPrompt, sampling: Sampling, messages: list[dict[str, Any]]
    ) -> tuple[str, TokenUsage, bool, int]:
        """同 ``_call``，但允许替换消息列表（修复重试用）。"""
        self._context.last_record = None
        estimated = sum(
            estimate_tokens(content)
            if isinstance(content, str)
            else sum(
                estimate_tokens(part["text"]) if part["type"] == "text" else 1024
                for part in content
            )
            for message in messages
            for content in [message["content"]]
        )
        if estimated > self.endpoint.max_context_tokens:
            raise ContextOverflow(
                f"estimated {estimated} tokens, over the {self.endpoint.max_context_tokens} limit"
            )

        key = self._request_key(prompt, sampling, messages)
        if self.cache is not None:
            cached = self.cache.get(key)
            if cached is not None:
                with self._condition:
                    self.cache_hits += 1
                return cached.text, cached.usage, True, 1
        if self.mode == "replay":
            raise LLMTransportError(f"replay mode has no cached response for {self.endpoint.model}")

        text, usage = self._post_with_degrade(prompt, messages, sampling)
        return text, usage, False, 1

    def _post_with_degrade(
        self, prompt: RenderedPrompt, messages: list[dict[str, Any]], sampling: Sampling
    ) -> tuple[str, TokenUsage]:
        """结构化输出三级降级：json_schema → json_object → 纯文本。

        服务端不认 ``response_format`` 时通常返回 400/422，此时降一级重试。
        到纯文本一级仍然失败就抛出，说明问题不在输出格式（例如模型名写错）。
        """
        # The first normal request doubles as the compatibility check. Avoid
        # simultaneous workers repeatedly submitting a rejected parameter.
        if not self._probed:
            with self._probe_lock:
                if not self._probed:
                    result = self._send_compatible(prompt, messages, sampling)
                    self._probed = True
                    return result
        return self._send_compatible(prompt, messages, sampling)

    def _send_compatible(
        self, prompt: RenderedPrompt, messages: list[dict[str, Any]], sampling: Sampling
    ) -> tuple[str, TokenUsage]:
        while True:
            try:
                payload = self._payload(prompt, messages, sampling)
                return self._post(payload)
            except LLMTransportError as error:
                message = str(error)
                unsupported = "HTTP 400" in message or "HTTP 422" in message
                if not unsupported:
                    raise
                with self._condition:
                    self._context.reason = "control_fallback"
                    if (
                        self._auto_thinking
                        and "thinking" in payload
                        and "thinking" in message.lower()
                    ):
                        self.unsupported_controls += int(self._effort is not None)
                        self._effort = None
                    elif "reasoning_effort" in payload and "reasoning_effort" in message:
                        self.unsupported_controls += int(self._effort is not None)
                        self._effort = None
                    elif "max_tokens" in payload and "max_tokens" in message:
                        self.unsupported_controls += int(self._send_limit)
                        self._send_limit = False
                    elif "response_format" in payload and any(
                        term in message.lower()
                        for term in (
                            "response_format",
                            "json_schema",
                            "json_object",
                            "json schema",
                            "structured output",
                        )
                    ):
                        self._context.reason = "schema_fallback"
                        attempted = payload["response_format"]["type"]
                        self._level = max(self._level, 1 if attempted == "json_schema" else 2)
                    else:
                        raise

    def complete_structured(
        self,
        *,
        stage: str,
        prompt: RenderedPrompt,
        output_model: type[T],
        sampling: Sampling | None = None,
        repair_response: Callable[[dict], bool] | None = None,
    ) -> LLMResult[T]:
        """调用一次并解析成 ``output_model``。失败会修复重试，最多 ``max_repair_attempts`` 次。"""
        if self.mode != "replay":
            self._check_privacy()
        sampling = sampling or Sampling()
        initial_key = self._request_key(prompt, sampling, prompt.messages())
        owner = None
        if self.mode != "replay" and self.cache and self.cache.mode is CacheMode.READ_WRITE:
            with self._condition:
                pending = self._inflight.get(initial_key)
                if pending is None:
                    owner = self._inflight[initial_key] = Future()
            if pending is not None:
                # 等待首个请求完成校验和写回，各调用方独立解析，避免共享可变对象。
                pending.result()
        try:
            result = self._complete_validated(
                stage, prompt, output_model, sampling, repair_response, initial_key
            )
        except BaseException as error:
            if owner is not None:
                owner.set_exception(error)
            raise
        else:
            if owner is not None:
                owner.set_result(None)
            return result
        finally:
            if owner is not None:
                with self._condition:
                    del self._inflight[initial_key]

    def _complete_validated(
        self,
        stage: str,
        prompt: RenderedPrompt,
        output_model: type[T],
        sampling: Sampling,
        repair_response: Callable[[dict], bool] | None,
        initial_key: str,
    ) -> LLMResult[T]:
        started = time.monotonic()
        messages = prompt.messages()
        self._context.stage = stage
        self._context.purpose = sampling.purpose
        self._context.reason = "initial"
        self._context.repair_for = ""
        text, usage, cache_hit, _ = self._call(prompt, sampling)
        attempts = 1
        batch = None

        while True:
            data = None
            record = self._context.last_record
            try:
                raw, encoded = _decode_reply(text)
                decoded = wrap_list(output_model, raw)
                data = batch.merge(decoded) if batch else decoded
                parsed, normalized = validate_reply(
                    output_model, data, encoded if data is raw else None, repair_response
                )
                if normalized or decoded is not raw or batch:
                    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                if record is not None and (normalized or decoded is not raw):
                    with self._condition:
                        record["normalized"] = True
                if self.cache is not None and not cache_hit:
                    # 只把最终通过校验的响应写进原始请求的缓存，避免把半截 JSON 钉死在缓存里。
                    self.cache.put(initial_key, CachedResponse(text=text, usage=usage))
                return LLMResult(
                    value=parsed,
                    raw_text=text,
                    usage=usage,
                    cache_hit=cache_hit,
                    attempts=attempts,
                    latency_ms=int((time.monotonic() - started) * 1000),
                )  # type: ignore[return-value]
            except ValueError as problem:
                error = problem
                if record is not None:
                    with self._condition:
                        record["invalid_fields"] = invalid_fields(output_model, error)
            if attempts > self.max_repair_attempts:
                raise LLMOutputInvalid(
                    f"stage {stage}: output did not validate after {attempts} attempts: {error}",
                    after_attempts=attempts,
                ) from error
            attempts += 1
            if data is not None:
                batch = BatchRepair.select(data, error)
            feedback, self._context.repair_for = _repair_feedback(error, batch)
            previous = text
            if batch:
                previous = json.dumps(batch.subset(), ensure_ascii=False, separators=(",", ":"))
                feedback += "\n只返回上面的错误条目并保留 segment_id，其他条目不要重发。"
            repair_messages = [
                *messages,
                {"role": "assistant", "content": previous},
                {
                    "role": "user",
                    "content": (
                        "上面的输出不符合要求，错误是：\n"
                        f"{feedback}\n"
                        "请只输出修正后的 JSON，不要任何解释、不要 Markdown 代码块。"
                    ),
                },
            ]
            if self.mode == "replay":
                raise LLMTransportError(
                    f"stage {stage}: cached response is invalid and replay mode cannot repair"
                ) from error
            self._context.reason = "json_repair"
            text, extra, _, _ = self._call_with_messages(prompt, sampling, repair_messages)
            usage = usage + extra

    def complete(
        self,
        prompt: RenderedPrompt,
        output_model: type[T],
        *,
        sampling: Sampling | None = None,
        stage: str | None = None,
    ) -> LLMResult[T]:
        """complete_structured 的位置参数便捷包装。"""
        return self.complete_structured(
            stage=stage or prompt._stage or "llm",
            prompt=prompt,
            output_model=output_model,
            sampling=sampling,
        )
