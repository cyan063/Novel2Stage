"""LLM 接入层的数据模型。"""

import re
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field, PrivateAttr

T = TypeVar("T", bound=BaseModel)


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0  # Subset of completion_tokens, never billed twice.

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def __add__(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
        )


class LLMEndpoint(BaseModel):
    """一个 OpenAI 兼容端点。``api_key`` 不落盘，只保存环境变量名。"""

    name: str
    base_url: str = Field(description="形如 http://127.0.0.1:11434/v1，不含 /chat/completions")
    model: str
    provider: str | None = Field(
        default=None, description="可选上游供应商标识（x-model-provider-id）"
    )
    api_key_env: str | None = Field(default=None, description="存放 API Key 的环境变量名")
    locality: Literal["local", "remote"] = "remote"
    supports_json_schema: bool = Field(
        default=True, description="服务端是否支持 response_format=json_schema"
    )
    max_context_tokens: int = 32768
    supports_max_tokens: bool = True
    reasoning_effort: Literal["disabled", "low", "medium", "high"] | None = None
    concurrency: int = Field(default=4, ge=1)
    price_per_mtok_in: float | None = Field(default=None, description="输入价格，元/百万 token")
    price_per_mtok_out: float | None = None

    @property
    def host(self) -> str:
        """缓存键里用它区分端点，避免把不同服务的响应混在一起。"""
        return self.base_url.split("://", 1)[-1].split("/", 1)[0]

    @property
    def effective_provider(self) -> str | None:
        """提取上游网关需要的供应商标识（支持显式 provider 或 provider/model 简写）。"""
        if self.provider:
            return self.provider
        known_providers = {
            "xiaomi",
            "volcengine_maas",
            "tongyi",
            "zhipuai",
            "deepseek",
            "oceanbase",
            "streamlake",
            "siliconflow",
            "moonshot",
            "ppio",
        }
        if "/" in self.model:
            prefix, _ = self.model.split("/", 1)
            if prefix in known_providers:
                return prefix
        return None

    @property
    def upstream_model(self) -> str:
        """发给上游网关的实际 model 字段值。"""
        if not self.provider and self.effective_provider and "/" in self.model:
            _, rest = self.model.split("/", 1)
            return rest
        return self.model

    @property
    def auto_disable_thinking(self) -> bool:
        """Only known hybrid families opt in. Explicit user choices take precedence."""
        model = self.upstream_model.rsplit("/", 1)[-1].lower()
        return self.reasoning_effort is None and bool(
            re.fullmatch(r"deepseek-v(?:3[.-][12]|4)(?:[.-].+)?", model)
        )

    @property
    def reasoning_profile(self) -> str:
        # An automatic fallback can contain reasoning. Keep it separate from a
        # user request that must never silently accept a thinking response.
        return "auto-disabled" if self.auto_disable_thinking else self.reasoning_effort or ""

    def cost(self, usage: TokenUsage) -> float:
        """按配置的价格估算费用（元）；价格未知时返回 0。"""
        money = 0.0
        if self.price_per_mtok_in is not None:
            money += usage.prompt_tokens / 1_000_000 * self.price_per_mtok_in
        if self.price_per_mtok_out is not None:
            money += usage.completion_tokens / 1_000_000 * self.price_per_mtok_out
        return money


class Sampling(BaseModel):
    """采样参数。缓存键包含这些值，改温度就会得到新的缓存条目。"""

    purpose: str = Field(default="initial", exclude=True)
    temperature: float = 0.0
    seed: int | None = None
    max_tokens: int | None = None


class RenderedPrompt(BaseModel):
    """渲染好的 Prompt（也可作为未绑定变量的模板调用 .render(**vars)）。"""

    system: str
    user: str
    schema_name: str | None = None
    json_schema: dict | None = Field(default=None, description="字段名避开 BaseModel.schema")
    image_data_url: str | None = Field(default=None, repr=False)
    _stage: str = PrivateAttr(default="")
    _user_template: str = PrivateAttr(default="")

    def render(self, **variables: object) -> "RenderedPrompt":
        from jinja2 import Environment, StrictUndefined

        env = Environment(undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True)
        raw_tpl = self._user_template or self.user
        rendered_user = env.from_string(raw_tpl).render(**variables).strip()
        out = self.model_copy(update={"user": rendered_user})
        out._user_template = raw_tpl
        return out

    def messages(self) -> list[dict[str, Any]]:
        user_message: str | list[dict[str, Any]] = self.user
        if self.image_data_url:
            user_message = [
                {"type": "text", "text": self.user},
                {"type": "image_url", "image_url": {"url": self.image_data_url}},
            ]
        return [
            {"role": "system", "content": self.system},
            {"role": "user", "content": user_message},
        ]


class LLMResult(BaseModel, Generic[T]):
    """一次结构化调用的结果。``cache_hit`` 为真时不产生费用。"""

    value: T
    raw_text: str
    usage: TokenUsage = Field(default_factory=TokenUsage)
    cache_hit: bool = False
    attempts: int = 1
    latency_ms: int = 0

    @property
    def parsed(self) -> T:
        return self.value
