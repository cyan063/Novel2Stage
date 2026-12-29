"""桌面创作工坊（Studio）数据契约模型（设计文档 6.9.10、6.15 节）。"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from n2s.core.stage_adaptation import AdaptationMode
from n2s.core.theme import ThemeSpec

MASKED_KEY_SENTINEL = "********"


def mask_secret(secret: str | None) -> str | None:
    """将 API Key 脱敏为前缀+星号+尾号，防止通过 GET 接口回显完整明文。"""
    if not secret:
        return None
    if len(secret) <= 8:
        return MASKED_KEY_SENTINEL
    return f"{secret[:3]}{MASKED_KEY_SENTINEL}{secret[-4:]}"


_SECRET_FIELD_NAMES = ("api_key", "token", "secret")


def _mask_backend_values(values: dict[str, Any]) -> dict[str, Any]:
    """后端配置的公开视图：任何形如密钥的字段只回显是否已配置。"""
    out: dict[str, Any] = {}
    for key, value in values.items():
        if any(s in key.lower() for s in _SECRET_FIELD_NAMES):
            out[f"{key}_configured"] = bool(value)
            out[key] = None
        else:
            out[key] = value
    out.setdefault("api_key_configured", False)
    out.setdefault("api_key", None)
    return out


class StudioSettings(BaseModel):
    """用户级全局配置（持久化于用户配置目录 ``studio_settings.json``，不进入工程包）。

    旧字段（``base_url`` / ``model`` / ``api_key`` 等）保持不变，旧配置文件可直接加载；
    连接中心新增字段（后端、预算、单价、隐私确认、演示模式）全部带默认值，未知字段忽略。
    """

    model_config = ConfigDict(extra="ignore")

    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-chat"
    map_vision_model: str = ""
    provider: str | None = None
    api_key: str | None = None
    api_key_env: str | None = "N2S_API_KEY"
    locality: Literal["local", "remote"] = "remote"
    allow_remote: bool = False
    max_cost_cny: float | None = None
    price_per_mtok_in: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    price_per_mtok_out: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    supports_max_tokens: bool = True
    reasoning_effort: Literal["disabled", "low", "medium", "high"] | None = None
    concurrency: int = Field(default=4, ge=1)
    image_concurrency: int = Field(default=4, ge=1, le=8, strict=True)
    active_theme: str = "default_ink_dark"
    window_resolution: str = "1920x1080"
    ui_scale: float = Field(default=1.0, ge=0.7, le=2.2)
    player_executable: str | None = None
    quality_tier: Literal["fast", "balanced", "fine"] = "balanced"
    demo_mode: bool = False
    backends: dict[str, str] = Field(default_factory=dict)
    backend_config: dict[str, dict[str, Any]] = Field(default_factory=dict)
    monthly_budget_cny: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    unit_prices: dict[str, Annotated[float, Field(ge=0, allow_inf_nan=False)]] = Field(
        default_factory=dict
    )
    remote_confirmed: dict[str, bool] = Field(default_factory=dict)
    library_dirs: list[str] = Field(default_factory=list)

    def to_public_dict(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["api_key_configured"] = bool(self.api_key)
        data["api_key"] = mask_secret(self.api_key)
        data["backend_config"] = {
            key: _mask_backend_values(values) for key, values in self.backend_config.items()
        }
        return data


class _ChapterSettings(BaseModel):
    chapter_mode: Literal["auto", "single", "custom", "length"] = "auto"
    custom_chapter_patterns: list[str] = Field(default_factory=list)
    chapter_target_chars: int = Field(default=4000, ge=100, le=100_000)

    def chapter_settings(self) -> dict[str, Any]:
        if self.chapter_mode == "length":
            return {"chapter_target_chars": self.chapter_target_chars}
        if self.chapter_mode == "single":
            return {"chapter_patterns": []}
        if self.chapter_mode == "custom" and self.custom_chapter_patterns:
            return {"chapter_patterns": self.custom_chapter_patterns}
        return {"chapter_rules": 2}


class ImportProjectRequest(_ChapterSettings):
    """新建/导入工程请求：支持本地文件导入或纯文本粘贴导入，附带详细切分与演出参数。"""

    source_path: str | None = Field(
        default=None, description="本地 TXT、Markdown、EPUB、DOCX 或 HTML 原文路径"
    )
    text_content: str | None = Field(default=None, description="直接粘贴的小说正文内容")
    source_filename: str = Field(default="pasted_novel.txt", description="粘贴导入时的保存文件名")
    title: str | None = Field(default=None, description="作品标题（缺省取文件名或首行）")
    project_slug: str | None = Field(default=None, description="自定义工程目录标识")
    encoding: str = Field(default="auto", description="auto / utf-8 / gb18030")
    max_heading_chars: int = Field(default=30, ge=1, le=200)
    sentence_max_chars: int = Field(default=120, ge=20, le=1000)
    pov_hint: Literal["auto", "first_person", "third_person"] = "auto"
    library_dirs: list[str] = Field(default_factory=list)
    ui_theme: str | None = None
    genre_preset: str | None = Field(default=None, description="可选题材预设 id")
    quality_tier: Literal["fast", "balanced", "fine"] | None = Field(
        default=None, description="可选质量档位"
    )
    adaptation_mode: AdaptationMode = Field(
        default="stage_condensed",
        description="舞台凝练、逐字原著或舞台精简",
    )
    license_spdx: str = "LicenseRef-Private"
    overwrite: bool = False

    @model_validator(mode="after")
    def _validate_source_choice(self) -> "ImportProjectRequest":
        has_file = bool(self.source_path and self.source_path.strip())
        has_text = bool(self.text_content and self.text_content.strip())
        if has_file == has_text:
            raise ValueError("Must provide exactly one of source_path or text_content")
        if self.chapter_mode == "custom" and not self.custom_chapter_patterns:
            raise ValueError("custom_chapter_patterns is required when chapter_mode='custom'")
        return self


PipelineJobKind = Literal[
    "extract_characters",
    "draft_story_brief",
    "build_story",
    "full_build",
    "rebuild_assets",
    "apply_exploration",
    "run_tool",
]
JobKind = PipelineJobKind | Literal["import_project"]


class JobSubmitRequest(BaseModel):
    """分步异步管线任务请求。"""

    kind: PipelineJobKind
    force: bool = False
    offline: bool = False
    scenes: list[str] | None = None
    asset_scope: Literal["all", "portrait", "background", "cg", "music", "exploration_map"] = "all"
    asset_target: str = ""
    rematch: bool = Field(default=False, strict=True)
    tool_id: str | None = None
    tool_params: dict[str, Any] = Field(default_factory=dict)


class JobRecord(BaseModel):
    """后台异步任务快照。"""

    job_id: str
    project_id: str
    kind: JobKind
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"] = "queued"
    current_stage: str | None = None
    progress: float = 0.0
    progress_indeterminate: bool = False
    stages_completed: list[str] = Field(default_factory=list)
    cost_cny: float = 0.0
    elapsed_s: float = 0.0
    logs: list[str] = Field(default_factory=list)
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
    error_type: str | None = None
    summary: dict[str, Any] = Field(default_factory=dict)
    generation: dict[str, Any] = Field(default_factory=dict)
    paused: bool = False
    cancel_requested: bool = False


ThemeManifest = ThemeSpec


class FXPackManifest(BaseModel):
    """L2 视觉转场遮罩与粒子预设包（``plugins/fx/<id>/fx.json``）。"""

    id: str
    name: str
    version: str = "1.0.0"
    transition_masks: dict[str, str] = Field(default_factory=dict)
    particle_presets: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ExportStandaloneRequest(BaseModel):
    """导出独立可玩作品目录请求。"""

    targets: set[Literal["windows", "web", "storypack"]] | None = Field(default=None, min_length=1)
    out_dir: str | None = None
    theme_id: str | None = None
    executable_name: str | None = None
    public: bool = False
    source_rights: Literal["original", "authorized", "declared"] | None = None

    @model_validator(mode="after")
    def _check_rights(self) -> "ExportStandaloneRequest":
        if self.public != (self.source_rights is not None):
            raise ValueError("公开发行须确认原著改编、原文回看和附带素材的分发授权")
        return self


class ReingestRequest(_ChapterSettings):
    """对已有工程实时重调 S0 切分参数与试水选章范围。"""

    sentence_max_chars: int = Field(default=120, ge=20, le=1000)
    selected_chapter_indices: list[int] | None = Field(
        default=None, description="0-based 全本章节索引子集；为空或 None 表示启用全本所有章节"
    )


class StudioToolParam(BaseModel):
    """工坊扩展工具声明式表单参数。"""

    name: str
    label: str
    type: Literal["string", "bool", "int"] = "string"
    default: str | bool | int = ""


class StudioToolManifest(BaseModel):
    """工坊侧 Python 扩展工具清单（``plugins/studio_tools/<id>/tool.json``）。"""

    id: str
    name: str
    version: str = "1.0.0"
    author: str = ""
    description: str = ""
    entry: str = "tool.py"
    params: list[StudioToolParam] = Field(default_factory=list)
