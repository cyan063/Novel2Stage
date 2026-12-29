"""LLM 接入层（设计文档 6.7 节）。

只依赖 OpenAI 兼容的 Chat Completions 协议，因此 DeepSeek、通义、Ollama、vLLM 都能用。
这一层只负责“发请求、拿 JSON、记账、缓存”，不理解任何业务字段。
"""

from n2s.llm.cache import CacheMode, RequestCache
from n2s.llm.client import (
    BudgetExceeded,
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
)
from n2s.llm.models import LLMEndpoint, LLMResult, RenderedPrompt, Sampling, TokenUsage

__all__ = [
    "BudgetExceeded",
    "CacheMode",
    "ContextOverflow",
    "LLMClient",
    "LLMEndpoint",
    "LLMOutputInvalid",
    "LLMResult",
    "LLMTransportError",
    "PrivacyBlocked",
    "RenderedPrompt",
    "RequestCache",
    "Sampling",
    "TokenUsage",
]
