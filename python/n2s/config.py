"""读取工程级 `n2s.toml`（设计文档 6.8 与 6.14 节）。

读取隐私闸门、缓存目录、LLM 端点及资产解析配置（[assets]）。
读入未知配置不报错，避免文档和代码不同步时阻塞开发。
"""

import tomllib
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from n2s.llm.models import LLMEndpoint

DEFAULT_CONFIG_NAME = "n2s.toml"


class AssetsConfig(BaseModel):
    """[assets] 资产解析配置（6.8 节）。"""

    chain: list[str] = Field(default_factory=lambda: ["local_library", "placeholder"])
    library_dirs: list[Path] = Field(default_factory=list)
    min_score: float = Field(default=0.5, ge=0.0, le=1.0)
    pin: bool = Field(default=True)


class ProjectConfig(BaseModel):
    allow_remote: bool = Field(default=False, description="[privacy] allow_remote")
    cache_dir: Path = Field(default=Path(".n2s/cache"), description="[cache] dir")
    endpoints: dict[str, LLMEndpoint] = Field(default_factory=dict)
    assets: AssetsConfig = Field(default_factory=AssetsConfig)

    def endpoint(self, name: str) -> LLMEndpoint:
        if name not in self.endpoints:
            known = "、".join(sorted(self.endpoints)) or "（没有配置任何端点）"
            raise KeyError(f"unknown endpoint {name!r}; configured: {known}")
        return self.endpoints[name]


def load_config(path: Path | None = None) -> ProjectConfig:
    """读取配置文件；文件不存在时返回默认配置（远程调用关闭）。"""
    target = path or Path(DEFAULT_CONFIG_NAME)
    if not target.exists():
        return ProjectConfig()
    data = tomllib.loads(target.read_text(encoding="utf-8"))

    privacy = data.get("privacy") or {}
    cache = data.get("cache") or {}
    llm = data.get("llm") or {}
    assets_raw = data.get("assets") or {}
    endpoints: dict[str, LLMEndpoint] = {}
    for raw in llm.get("endpoints") or []:
        try:
            endpoint = LLMEndpoint.model_validate(raw)
        except ValidationError as error:
            raise SystemExit(f"invalid endpoint in {target}: {error}") from error
        if endpoint.name in endpoints:
            raise SystemExit(f"duplicate endpoint name {endpoint.name!r} in {target}")
        endpoints[endpoint.name] = endpoint

    base_dir = target.parent
    raw_dirs = assets_raw.get("library_dirs") or []
    resolved_dirs: list[Path] = []
    for d in raw_dirs:
        p = Path(str(d))
        resolved_dirs.append(p if p.is_absolute() else (base_dir / p))

    assets_cfg = AssetsConfig(
        chain=list(assets_raw.get("chain") or ["local_library", "placeholder"]),
        library_dirs=resolved_dirs,
        min_score=float(assets_raw.get("min_score", 0.5)),
        pin=bool(assets_raw.get("pin", True)),
    )

    return ProjectConfig(
        allow_remote=bool(privacy.get("allow_remote", False)),
        cache_dir=Path(cache.get("dir") or ".n2s/cache"),
        endpoints=endpoints,
        assets=assets_cfg,
    )
