"""故事包（StoryPackage）与补丁层（Overrides）的核心数据模型（设计文档 5.5.2、5.5.4、6.1 节）。

这些模型与 ``spec/schema/*.schema.json`` 一一对应，并通过 ``n2s schema export`` 与
``n2s schema check`` 保持同步。
"""

from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SPEC_VERSION = "0.1.0"

Visibility = Literal["private", "public"]
PresentationType = Literal["verbatim", "excerpt", "condensed"]
AppearanceKey = Literal["hair_color", "eye_color", "age_group", "signature"]
MatchType = Literal["exact", "derived", "fuzzy", "unaligned"]
AssetKind = Literal[
    "portrait",
    "background",
    "item",
    "cg",
    "bgm",
    "ambient",
    "sfx",
    "font",
    "cover",
]
CommandKind = Literal[
    "background",
    "show",
    "hide",
    "expression",
    "act",
    "move",
    "music",
    "ambient",
    "sfx",
    "item_popup",
    "wait",
]
EffectAction = Literal["start", "stop", "trigger"]
FacingDirection = Literal["left", "right"]
NarrationLayout = Literal["default", "center"]
SceneType = Literal["linear", "branching"]
ChoiceLineage = Literal["canon", "derived"]
SetOp = Literal["=", "+=", "-="]
ScalarValue = bool | int | float | str


class StrictModel(BaseModel):
    """故事包外部契约基类：禁止未声明的额外字段，支持按字段名和别名读写。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# ---------------------------------------------------------------------------
# manifest.json
# ---------------------------------------------------------------------------


class AuthorCredit(StrictModel):
    name: str
    role: str = "original_author"


class SourceLicenseInfo(StrictModel):
    spdx: str
    note: str | None = None


class GeneratorInfo(StrictModel):
    name: str = "n2s"
    version: str = SPEC_VERSION


class ParentPackageRef(StrictModel):
    package_id: str
    version: str
    content_hash: str


class PackageFileMap(StrictModel):
    characters: str = "story/characters.json"
    locations: str = "story/locations.json"
    chapters: str = "story/chapters.json"
    scenes: str = "story/scenes/"
    assets: str = "story/assets.json"


def default_vocab_versions() -> dict[str, str]:
    return {
        "actions": "0.1.0",
        "deliveries": "0.1.0",
        "effects": "0.1.0",
        "expressions": "0.1.0",
        "moods": "0.1.0",
        "music_tags": "0.1.0",
        "sfx_tags": "0.1.0",
        "timelines": "0.1.0",
        "transitions": "0.1.0",
    }


class Manifest(StrictModel):
    spec_version: str = SPEC_VERSION
    package_id: str
    title: str
    language: str = "zh-Hans"
    authors: list[AuthorCredit] = Field(default_factory=list)
    adapters: list[AuthorCredit] = Field(default_factory=list)
    visibility: Visibility = "private"
    source_license: SourceLicenseInfo
    entry_scene: str
    vocab_versions: dict[str, str] = Field(default_factory=default_vocab_versions)
    runtime_requirements: dict[str, str] = Field(
        default_factory=lambda: {"reference_player": ">=0.1.0"}
    )
    generator: GeneratorInfo = Field(default_factory=GeneratorInfo)
    parent: ParentPackageRef | None = None
    created_at: str
    files: PackageFileMap = Field(default_factory=PackageFileMap)
    extensions: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# story/characters.json
# ---------------------------------------------------------------------------


class CharacterSpec(StrictModel):
    id: str
    display_name: str
    aliases: list[str] = Field(default_factory=list)
    description: str = ""
    persona: str = ""
    catchphrases: list[str] = Field(default_factory=list)
    habits: list[str] = Field(default_factory=list)
    group: str | None = None
    height_cm: int | None = Field(default=None, ge=100, le=230)
    style_tags: list[str] = Field(default_factory=list)
    appearance_anchors: dict[AppearanceKey, str] = Field(
        default_factory=dict, exclude_if=lambda anchors: not anchors
    )
    variant_prompts: dict[str, str] = Field(default_factory=dict)
    default_expression: str = "neutral"
    expressions: list[str] = Field(default_factory=lambda: ["neutral"])
    variants: list[str] = Field(default_factory=lambda: ["default"])
    first_named_segment_id: str | None = None
    default_anonymous_label: str | None = None
    name_color: str = "#CCCCCC"
    is_narrator: bool = False
    asset_ids: dict[str, str] = Field(default_factory=dict)
    extensions: dict[str, Any] = Field(default_factory=dict)


class CharactersFile(StrictModel):
    characters: list[CharacterSpec] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# story/locations.json
# ---------------------------------------------------------------------------


class LocationSpec(StrictModel):
    id: str
    display_name: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    extensions: dict[str, Any] = Field(default_factory=dict)


class LocationsFile(StrictModel):
    locations: list[LocationSpec] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# story/chapters.json
# ---------------------------------------------------------------------------


class ChapterSpec(StrictModel):
    id: str
    title: str | None = None
    order: int = Field(ge=1)
    scene_ids: list[str] = Field(default_factory=list)


class ChaptersFile(StrictModel):
    chapters: list[ChapterSpec] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# story/scenes/<scene_id>.json
# ---------------------------------------------------------------------------


class SourceSpan(StrictModel):
    from_: str = Field(alias="from")
    to: str


class SourceRef(StrictModel):
    segment: str
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    match: MatchType = "exact"


class TransitionSpec(StrictModel):
    type: str = "fade"
    duration: float = Field(default=0.5, ge=0.0)


class NarrationBlock(StrictModel):
    id: str
    type: Literal["narration"] = "narration"
    text: str
    presentation: PresentationType = "verbatim"
    source_refs: list[SourceRef] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    actor: str | None = None
    target: str | None = None
    expression: str | None = None
    action: str | None = None
    event_summary: str | None = None
    layout: NarrationLayout = "default"
    condition: str | None = None
    extensions: dict[str, Any] = Field(default_factory=dict)


class DialogueBlock(StrictModel):
    id: str
    type: Literal["dialogue"] = "dialogue"
    speaker: str
    target: str | None = None
    expression: str | None = None
    action: str | None = None
    delivery: str | None = None
    display_name_override: str | None = None
    text: str
    presentation: PresentationType = "verbatim"
    source_refs: list[SourceRef] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    speaker_evidence: str | None = None
    condition: str | None = None
    extensions: dict[str, Any] = Field(default_factory=dict)


class ThoughtBlock(StrictModel):
    id: str
    type: Literal["thought"] = "thought"
    speaker: str
    target: str | None = None
    expression: str | None = None
    action: str | None = None
    delivery: str | None = None
    display_name_override: str | None = None
    text: str
    presentation: PresentationType = "verbatim"
    source_refs: list[SourceRef] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    speaker_evidence: str | None = None
    condition: str | None = None
    extensions: dict[str, Any] = Field(default_factory=dict)


class CommandBlock(StrictModel):
    id: str
    type: Literal["command"] = "command"
    command: CommandKind
    asset: str | None = None
    transition: TransitionSpec | None = None
    character: str | None = None
    expression: str | None = None
    variant: str | None = None
    backstage: bool = False
    position: str | None = None
    from_position: str | None = None
    to_position: str | None = None
    facing: FacingDirection | None = None
    action: str | None = None
    fade: float | None = Field(default=None, ge=0.0)
    duration: float | None = Field(default=None, ge=0.0)
    condition: str | None = None
    extensions: dict[str, Any] = Field(default_factory=dict)


class EffectBlock(StrictModel):
    id: str
    type: Literal["effect"] = "effect"
    effect: str
    action: EffectAction
    params: dict[str, Any] = Field(default_factory=dict)
    condition: str | None = None
    extensions: dict[str, Any] = Field(default_factory=dict)


class SetBlock(StrictModel):
    """运行时标量状态变量修改块。"""

    id: str
    type: Literal["set"] = "set"
    variable: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    op: SetOp = "="
    value: ScalarValue
    condition: str | None = None
    extensions: dict[str, Any] = Field(default_factory=dict)


InlineBlock = Annotated[
    NarrationBlock | DialogueBlock | ThoughtBlock | CommandBlock | EffectBlock | SetBlock,
    Field(discriminator="type"),
]


class ChoiceOption(StrictModel):
    """双模分支选项：支持场景内单层微分支汇合（blocks）与跨场景跳转（to）。"""

    id: str = "opt_01"
    text: str
    lineage: ChoiceLineage = "derived"
    condition: str | None = None
    disabled_hint: str | None = None
    flags: list[str] = Field(default_factory=list)
    set: dict[str, ScalarValue] | None = None
    blocks: list[InlineBlock] = Field(default_factory=list)
    to: str | None = None
    extensions: dict[str, Any] = Field(default_factory=dict)


class ChoiceBlock(StrictModel):
    """双模选择项块（v0.5.1 启用）。"""

    id: str
    type: Literal["choice"] = "choice"
    prompt: str | None = None
    source_refs: list[SourceRef] = Field(default_factory=list)
    options: list[ChoiceOption] = Field(default_factory=list)
    condition: str | None = None
    extensions: dict[str, Any] = Field(default_factory=dict)


SceneBlock = Annotated[
    NarrationBlock
    | DialogueBlock
    | ThoughtBlock
    | CommandBlock
    | EffectBlock
    | ChoiceBlock
    | SetBlock,
    Field(discriminator="type"),
]


class SceneEdge(StrictModel):
    to: str
    condition: str | None = None


class Scene(StrictModel):
    id: str
    chapter_id: str
    title: str
    type: SceneType = "linear"
    location_id: str | None = None
    timeline: str = "present"
    time_of_day: str = "unknown"
    weather: str = "unknown"
    mood: list[str] = Field(default_factory=list)
    character_variants: dict[str, str] = Field(default_factory=dict)
    source_span: SourceSpan
    blocks: list[SceneBlock] = Field(default_factory=list)
    next: list[SceneEdge] = Field(default_factory=list)
    extensions: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# story/assets.json
# ---------------------------------------------------------------------------


class AssetRequest(StrictModel):
    kind: AssetKind
    character: str | None = None
    variant: str | None = None
    expression: str | None = None
    action: str | None = None
    outfit: str | None = None
    location: str | None = None
    time_of_day: str | None = None
    weather: str | None = None
    tag: str | None = None
    tags: list[str] = Field(default_factory=list)
    prompt_hint: str | None = None
    base_asset_id: str | None = None


class AssetEntry(StrictModel):
    id: str
    kind: AssetKind
    file: str
    sha256: str
    request: AssetRequest
    resolver: str = "placeholder"
    license_ref: str
    extensions: dict[str, Any] = Field(default_factory=dict)


class AssetsFile(StrictModel):
    assets: list[AssetEntry] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# provenance/sources.json
# ---------------------------------------------------------------------------


class SourceEntry(StrictModel):
    source_id: str = "src_0001"
    title: str
    origin: str = "local"
    license: SourceLicenseInfo
    raw_sha256: str
    normalized_sha256: str
    normalizer_version: str
    char_count: int = Field(ge=0)
    paragraph_count: int = Field(ge=0)
    embedded_path: str | None = None


class SourcesFile(StrictModel):
    sources: list[SourceEntry] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# provenance/generation-runs.json
# ---------------------------------------------------------------------------


class StageRunRecord(StrictModel):
    stage: str
    model: str | None = None
    locality: Literal["local", "remote", "deterministic"] = "deterministic"
    prompt_version: str | None = None
    temperature: float | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_cny: float = 0.0
    duration_ms: int = 0
    cache_hit_rate: float = Field(default=0.0, ge=0.0, le=1.0)


class GenerationRun(StrictModel):
    run_id: str
    started_at: str
    finished_at: str | None = None
    n2s_version: str = SPEC_VERSION
    stages: list[StageRunRecord] = Field(default_factory=list)
    issues_summary: dict[str, int] = Field(default_factory=dict)


class GenerationRunsFile(StrictModel):
    runs: list[GenerationRun] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# licenses/assets.json
# ---------------------------------------------------------------------------


class AssetGeneratorInfo(StrictModel):
    model: str
    workflow: str | None = None
    seed: int | None = None


class LicenseEntry(StrictModel):
    spdx: str
    author: str | None = None
    source_url: str | None = None
    generator: AssetGeneratorInfo | None = None
    terms_note: str | None = None
    confirmed_by_user: bool = False


class LicensesFile(StrictModel):
    licenses: dict[str, LicenseEntry] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# overrides.json (工程目录补丁层，5.5.4 节)
# ---------------------------------------------------------------------------

OverrideOp = Literal[
    "rename_character",
    "merge_characters",
    "split_character",
    "set_alias",
    "set_character_field",
    "add_character",
    "split_scene",
    "merge_scene_with_next",
    "set_scene_field",
    "set_speaker",
    "suppress_memory",
    "set_block_type",
    "set_block_field",
    "set_presentation",
    "edit_text",
    "add_effect",
    "remove_effect",
    "set_effect_param",
    "set_asset",
    "set_music_cue",
    "set_event_cg",
    "set_scene_beat",
    "insert_choice",
    "update_choice",
    "remove_choice",
]


class OverrideAnchor(StrictModel):
    segment: str | None = None
    paragraph: str | None = None
    text_sha1: str | None = None
    text: str | None = None
    scene_start: str | None = None
    effect: str | None = None
    nth: int | None = None


class OverrideEntry(StrictModel):
    id: str
    op: OverrideOp
    anchor: OverrideAnchor | None = None
    target: str | None = None
    sources: list[str] | None = None
    field: str | None = None
    value: Any = None
    created_at: str | None = None
    note: str | None = None
    orphaned: bool = False


class OverridesFile(StrictModel):
    overrides_version: int = 1
    entries: list[OverrideEntry] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 内存中的完整故事包容器 (6.1 节)
# ---------------------------------------------------------------------------


class StoryPackage(BaseModel):
    """内存中的故事包结构。"""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    manifest: Manifest
    characters: list[CharacterSpec] = Field(default_factory=list)
    locations: list[LocationSpec] = Field(default_factory=list)
    chapters: list[ChapterSpec] = Field(default_factory=list)
    scenes: dict[str, Scene] = Field(default_factory=dict)
    assets: list[AssetEntry] = Field(default_factory=list)
    sources: SourcesFile = Field(default_factory=SourcesFile)
    runs: GenerationRunsFile = Field(default_factory=GenerationRunsFile)
    licenses: dict[str, LicenseEntry] = Field(default_factory=dict)
    embedded_sources: dict[str, str] = Field(default_factory=dict)
    root: Path | None = None
