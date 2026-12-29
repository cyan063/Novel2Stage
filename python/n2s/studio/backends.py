"""连接中心的外部能力后端注册表（设计文档 6.16.4）。

文本模型、立绘/背景生图、音乐生成、配音（TTS）统一为“能力（capability）”，
每个能力下可有多个“后端（backend）”声明。设置页按声明渲染表单，守护进程按声明校验与测试，
因此新增后端只需登记一条声明，不改设置模型与界面代码。

前向兼容：未知能力或后端 id 会被原样保留并忽略，不会使设置加载失败。
安全：配置里的 API Key 只保存在用户配置目录，公开接口一律脱敏。
"""

from dataclasses import dataclass, field
from typing import Any, Literal

FieldType = Literal["string", "secret", "url", "path", "select", "number", "bool"]

CAPABILITY_TEXT = "text"
CAPABILITY_IMAGE = "image"
CAPABILITY_MUSIC = "music"
CAPABILITY_VOICE = "voice"
CAPABILITIES: tuple[str, ...] = (
    CAPABILITY_TEXT,
    CAPABILITY_IMAGE,
    CAPABILITY_MUSIC,
    CAPABILITY_VOICE,
)

BACKEND_NONE = "none"


@dataclass(frozen=True)
class BackendField:
    """后端的一个配置项声明。"""

    name: str
    label: str
    type: FieldType = "string"
    default: Any = ""
    required: bool = False
    hint: str = ""
    options: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "type": self.type,
            "default": self.default,
            "required": self.required,
            "hint": self.hint,
            "options": list(self.options),
        }


@dataclass(frozen=True)
class BackendSpec:
    """某能力下的一个后端声明。"""

    id: str
    capability: str
    label: str
    locality: Literal["local", "remote", "none"] = "remote"
    description: str = ""
    fields: tuple[BackendField, ...] = ()
    testable: bool = True
    requires_license_declaration: bool = False
    unit: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def sends_content_remotely(self) -> bool:
        return self.locality == "remote"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "capability": self.capability,
            "label": self.label,
            "locality": self.locality,
            "description": self.description,
            "fields": [f.to_dict() for f in self.fields],
            "testable": self.testable,
            "requires_license_declaration": self.requires_license_declaration,
            "unit": self.unit,
        }


_URL = BackendField("base_url", "端点", "url", required=True)
_KEY = BackendField("api_key", "API Key", "secret")
_MODEL = BackendField("model", "模型", "string")
_LICENSE = BackendField(
    "model_license",
    "模型许可",
    "string",
    hint="必填：声明所用生成模型的许可证（SPDX 或自述），缺失则产物视为 unknown",
)

BUILTIN_BACKENDS: tuple[BackendSpec, ...] = (
    BackendSpec(
        CAPABILITY_TEXT,
        CAPABILITY_TEXT,
        "OpenAI 兼容文本模型",
        locality="remote",
        description="理解剧情、人物与演出编排",
        fields=(_URL, _KEY, _MODEL),
        unit="元/百万字",
    ),
    BackendSpec(
        "comfyui",
        CAPABILITY_IMAGE,
        "本地 ComfyUI",
        locality="local",
        description="使用本地工作流生成立绘与背景",
        fields=(
            BackendField("base_url", "地址", "url", "http://127.0.0.1:8188", required=True),
            BackendField("workflow", "工作流", "path", hint="工作流 JSON 路径"),
            _LICENSE,
        ),
        requires_license_declaration=True,
        unit="元/张",
    ),
    BackendSpec(
        "image_cloud",
        CAPABILITY_IMAGE,
        "云端图像 API",
        locality="remote",
        description="人设描述会发送到云端",
        fields=(
            _URL,
            _KEY,
            BackendField("model", "模型", "string", required=True),
            _LICENSE,
        ),
        requires_license_declaration=True,
        unit="元/张",
    ),
    BackendSpec(
        "debug_placeholder",
        CAPABILITY_IMAGE,
        "内置调试立绘",
        locality="local",
        description="零配置离线生成带角色专属配色与 15 种五官表情的半身调试立绘",
        testable=False,
        requires_license_declaration=False,
        unit="元/张",
    ),
    BackendSpec(
        BACKEND_NONE,
        CAPABILITY_IMAGE,
        "仅占位",
        locality="none",
        description="不生成，仅用素材库与占位素材",
        testable=False,
    ),
    BackendSpec(
        "music_cloud",
        CAPABILITY_MUSIC,
        "云端音乐 API",
        locality="remote",
        description="按“主题曲目”生成，要求可循环",
        fields=(_URL, _KEY, _MODEL, _LICENSE),
        requires_license_declaration=True,
        unit="元/首",
    ),
    BackendSpec(
        BACKEND_NONE,
        CAPABILITY_MUSIC,
        "不启用",
        locality="none",
        description="仅用素材库与占位合成",
        testable=False,
    ),
    BackendSpec(
        "tts_openai",
        CAPABILITY_VOICE,
        "兼容 audio/speech 的端点",
        locality="remote",
        description="台词会发送到该服务",
        fields=(_URL, _KEY, _MODEL),
        unit="元/句",
    ),
    BackendSpec(
        BACKEND_NONE,
        CAPABILITY_VOICE,
        "不启用",
        locality="none",
        description="默认关闭配音",
        testable=False,
    ),
)


class BackendRegistry:
    """能力 → 后端声明表。内置声明与扩展声明走同一条路径。"""

    def __init__(self, extra: list[BackendSpec] | None = None) -> None:
        self._specs: dict[tuple[str, str], BackendSpec] = {}
        for spec in BUILTIN_BACKENDS:
            self._specs[(spec.capability, spec.id)] = spec
        for spec in extra or []:
            self.register(spec)

    def register(self, spec: BackendSpec) -> bool:
        if spec.capability not in CAPABILITIES or not spec.id or " " in spec.id:
            return False
        key = (spec.capability, spec.id)
        if key in self._specs and self._specs[key] in BUILTIN_BACKENDS:
            return False
        self._specs[key] = spec
        return True

    def get(self, capability: str, backend_id: str) -> BackendSpec | None:
        return self._specs.get((capability, backend_id))

    def for_capability(self, capability: str) -> list[BackendSpec]:
        return [s for (cap, _), s in self._specs.items() if cap == capability]

    def describe(self) -> dict[str, list[dict[str, Any]]]:
        return {cap: [s.to_dict() for s in self.for_capability(cap)] for cap in CAPABILITIES}

    def default_backend(self, capability: str) -> str:
        if capability == CAPABILITY_TEXT:
            return CAPABILITY_TEXT
        return BACKEND_NONE


def mask_secret_fields(spec: BackendSpec | None, values: dict[str, Any]) -> dict[str, Any]:
    """返回脱敏副本：secret 类型字段只显示是否已配置。"""
    out = dict(values)
    secret_names = {f.name for f in spec.fields if f.type == "secret"} if spec else {"api_key"}
    for name in secret_names:
        if name in out:
            out[f"{name}_configured"] = bool(out[name])
            out[name] = None
    return out


def missing_required_fields(spec: BackendSpec, values: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for f in spec.fields:
        if f.required and not str(values.get(f.name, f.default) or "").strip():
            missing.append(f.name)
    if spec.requires_license_declaration and not str(values.get("model_license", "")).strip():
        missing.append("model_license")
    return missing
