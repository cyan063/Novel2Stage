"""请求缓存（设计文档 6.7 节第 2 条）。

缓存键 = sha256(模型, 服务地址, messages, response_schema, 采样参数)。命中时直接返回
上次的响应文本和用量，因此 ``read_only`` 模式可以完全离线复现一次评测。
"""

import hashlib
import json
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from n2s.core.io import atomic_write_json
from n2s.llm.models import Sampling, TokenUsage


class CacheMode(StrEnum):
    OFF = "off"
    READ_ONLY = "read_only"
    READ_WRITE = "read_write"


class CachedResponse(BaseModel):
    text: str
    usage: TokenUsage = TokenUsage()


def cache_key(
    *,
    model: str,
    host: str,
    messages: list[dict[str, Any]],
    schema: dict | None,
    sampling: Sampling,
) -> str:
    payload = json.dumps(
        {
            "model": model,
            "host": host,
            "messages": messages,
            "schema": schema,
            "sampling": sampling.model_dump(),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RequestCache:
    """按两级目录保存的 JSON 缓存。"""

    def __init__(self, root: Path, mode: CacheMode = CacheMode.READ_WRITE) -> None:
        self.root = root
        self.mode = mode

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> CachedResponse | None:
        if self.mode is CacheMode.OFF:
            return None
        path = self._path(key)
        if not path.exists():
            return None
        return CachedResponse.model_validate_json(path.read_text(encoding="utf-8"))

    def put(self, key: str, response: CachedResponse) -> None:
        if self.mode is not CacheMode.READ_WRITE:
            return
        path = self._path(key)
        atomic_write_json(path, response)
