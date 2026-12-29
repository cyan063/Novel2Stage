"""工程目录中间产物的数据模型（手写，设计文档 5.5.3 节）。

这些模型描述 `artifacts/00_source.json` 等中间产物，不属于对外分发的故事包规范。
所有字符偏移都是**规范化文本**中的下标，左闭右开 ``[char_start, char_end)``，
按 Python 字符串（Unicode 码点）计数。
"""

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from n2s.core.entrance import (
    DirectedDeparture,
    EntrancePhase,
    EntranceStep,
    EntranceTiming,
    Origin,
    TimedEntrancePhase,
    directed_steps,
    grounded_phases,
)
from n2s.core.models import (
    AppearanceKey,
    ChoiceOption,
    CommandBlock,
    EffectAction,
    PresentationType,
)
from n2s.core.performance import PhrasePerformance
from n2s.core.story_brief import UNCERTAIN_NARRATION

IssueLevel = Literal["error", "warning", "info"]
SegmentKind = Literal["quote", "narration"]
CueType = Literal["pre", "post", "inner"]
MentionSource = Literal["known_name", "pronoun"]


class Issue(BaseModel):
    """各阶段产生的问题记录，最终汇总到 `artifacts/issues.json` 供审核队列使用。"""

    level: IssueLevel
    code: str = Field(description="稳定的错误码，例如 ING_QUOTE_UNCLOSED")
    message: str
    location: str | None = Field(default=None, description="相关对象 ID，例如段落或片段 ID")


class LineOffset(BaseModel):
    """规范化文本中一行与原始文本中对应区间的映射。

    原始区间指解码后的原始字符串中，去掉首尾空白后的那一段。NFC 和零宽字符删除
    可能让两段长度不同，因此行内只能按整行定位，不能逐字符换算。
    """

    norm_start: int
    norm_end: int
    raw_start: int
    raw_end: int


class NormalizedText(BaseModel):
    """规范化结果。``sha256`` 用于检测原文变化以及金标与切分版本是否一致。"""

    text: str
    normalizer_version: str
    sha256: str
    offset_map: list[LineOffset] = Field(default_factory=list)


class Chapter(BaseModel):
    """章节。没有识别到章节标题时，整篇作为一个无标题章节。"""

    id: str
    title: str | None = Field(default=None, description="标题文本（去掉 Markdown 的 # 前缀）")
    heading_paragraph_id: str | None = Field(
        default=None, description="标题所在段落；标题段本身也保留在段落列表中"
    )
    paragraph_ids: list[str] = Field(default_factory=list)


class Paragraph(BaseModel):
    """段落：规范化文本中的一个非空行。"""

    id: str
    chapter_id: str | None = None
    is_heading: bool = Field(default=False, description="是否为章节标题行")
    char_start: int
    char_end: int
    text: str


class AttributionCue(BaseModel):
    """规则抽取的说话线索，只是候选证据，最终说话人由 S4 判断。

    - ``pre``：引号前的叙述，例如 ``闰土说：“……”``；
    - ``post``：引号后的叙述，例如 ``“……”母亲笑道``；
    - ``inner``：同一句话被叙述打断后的后半段，例如 ``“……，”他说，“……”`` 中的
      第二个引号；同一个动词对第一个引号记为 ``post``。

    ``char_start``/``char_end`` 覆盖从候选说话人到说话动词的范围，无候选时只覆盖动词。
    """

    type: CueType
    strength: Literal["strong", "medium", "weak"] = "medium"
    addressee_hint: str | None = None
    verb: str
    mention_text: str | None = Field(default=None, description="弱候选说话人，可能为代词")
    mention_source: MentionSource | None = Field(
        default=None,
        description="候选来源：已知角色名（known_name）或代词（pronoun）",
    )
    char_start: int
    char_end: int
    narration_segment_id: str | None = None
    is_inner_monologue: bool = False


class Sentence(BaseModel):
    """叙述片段的显示单位（分句结果）。拼接后严格等于片段原文。"""

    char_start: int
    char_end: int
    text: str


class Segment(BaseModel):
    """片段：段落内的引号部分或叙述部分。

    引号片段的 ``text`` 包含引号本身。``kind`` 只区分有无引号，
    引号内是对白、心理还是引用由 S4 判断。
    """

    id: str
    paragraph_id: str
    kind: SegmentKind
    quote_style: str | None = Field(default=None, description="外层开引号字符，叙述片段为空")
    char_start: int
    char_end: int
    text: str
    attribution_cues: list[AttributionCue] = Field(default_factory=list)
    continues_from: str | None = Field(
        default=None, description="跨段续接时指向上一段未闭合的引号片段"
    )
    sentences: list[Sentence] = Field(default_factory=list, description="仅叙述片段填充")


class SourceDocument(BaseModel):
    """S0 接入阶段的完整产物（`artifacts/00_source.json`）。"""

    source_name: str
    encoding: str
    normalizer_version: str
    segmenter_version: str
    normalized_sha256: str
    char_count: int
    text: str = Field(description="规范化全文；所有偏移以它为准")
    offset_map: list[LineOffset] = Field(default_factory=list)
    chapters: list[Chapter] = Field(default_factory=list)
    paragraphs: list[Paragraph] = Field(default_factory=list)
    segments: list[Segment] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# S1–S6 工程目录中间产物模型（设计文档 5.5.3 与 6.5–6.6 节）
# ---------------------------------------------------------------------------


class RawCharacterCandidate(BaseModel):
    """S1 抽取的单块角色候选。"""

    name: str
    aliases: list[str] = Field(default_factory=list)
    variants: list[str] = Field(default_factory=list)
    appearance_anchors: dict[AppearanceKey, str] = Field(default_factory=dict)
    variant_prompts: dict[str, str] = Field(default_factory=dict)
    default_anonymous_label: str | None = None
    first_named_quote: str | None = None
    gender: str | None = None
    height_cm: int | None = Field(default=None, ge=100, le=230)
    group: str | None = Field(
        default=None, description="角色归属阵营或家庭分组标签（用于舞台同组聚拢与敌对分翼）"
    )
    default_expression: str = "neutral"
    description: str = ""
    persona: str = ""
    catchphrases: list[str] = Field(default_factory=list)
    habits: list[str] = Field(default_factory=list)
    mention_paragraphs: list[str] = Field(default_factory=list)
    mention_count: int = 0


class RawLocationCandidate(BaseModel):
    """S1 抽取的单块地点候选。"""

    name: str
    regions: list[str] = Field(default_factory=list)
    landmark: str = ""
    aliases: list[str] = Field(default_factory=list)
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    mention_paragraphs: list[str] = Field(default_factory=list)
    mention_count: int = 0


class StoryNote(BaseModel):
    """A source sentence selected for recall, never an inferred fact."""

    paragraph_id: str
    kind: Literal["world", "organization", "location", "character", "goal", "event", "vacancy"]
    subject: str = Field(min_length=1, max_length=24)
    evidence: str = Field(min_length=3, max_length=96)
    title: str | None = Field(default=None, exclude_if=lambda v: v is None)
    holder: str | None = Field(default=None, exclude_if=lambda v: v is None)

    def grounded(self) -> bool:
        parts = {self.subject}
        if self.title is not None or self.holder is not None:
            parts.update((self.title, self.holder))
            if self.kind != "organization" or len(parts) != 3:
                return False
        return all(v and v == v.strip() and v in self.evidence for v in parts)


class EntitiesRawDocument(BaseModel):
    """S1 产物（artifacts/10_entities_raw.json）。"""

    characters: list[RawCharacterCandidate] = Field(default_factory=list)
    locations: list[RawLocationCandidate] = Field(default_factory=list)
    memories: list[StoryNote] = Field(default_factory=list)

    @field_validator("memories")
    @classmethod
    def verified_memories(cls, notes: list[StoryNote]) -> list[StoryNote]:
        return [note for note in notes if not UNCERTAIN_NARRATION.search(note.evidence)]


class MergeDecision(BaseModel):
    """S2 实体归并决策记录。"""

    canonical_id: str
    canonical_name: str
    candidate_id: str | None = None
    evidence_paragraphs: list[str] = Field(default_factory=list)
    evidence_excerpt: str = ""
    merged_names: list[str] = Field(default_factory=list)
    confidence: float = 1.0
    needs_review: bool = False
    reason: str = "rule"


class EntityCharacter(BaseModel):
    """S2 归并后的正式角色条目。"""

    id: str
    display_name: str
    aliases: list[str] = Field(default_factory=list)
    address_terms: list[str] = Field(default_factory=list, description="只用于识别直接呼语的尊称")
    is_episodic: bool = Field(default=False, description="无唯一身份的临时职务角色")
    unresolved_labels: list[str] = Field(
        default_factory=list, exclude_if=lambda v: not v, description="归属存在冲突的原文称谓"
    )
    portrait_source_id: str | None = Field(
        default=None, description="可复用立绘的角色 ID，不共享人物状态"
    )
    description: str = ""
    persona: str = ""
    catchphrases: list[str] = Field(default_factory=list)
    habits: list[str] = Field(default_factory=list)
    style_tags: list[str] = Field(default_factory=list)
    appearance_anchors: dict[AppearanceKey, str] = Field(default_factory=dict)
    variant_prompts: dict[str, str] = Field(default_factory=dict)
    default_expression: str = "neutral"
    expressions: list[str] = Field(default_factory=lambda: ["neutral"])
    variants: list[str] = Field(default_factory=lambda: ["default"])
    first_named_paragraph: str | None = None
    first_named_segment_id: str | None = None
    default_anonymous_label: str | None = None
    group: str | None = Field(
        default=None, description="角色归属阵营或家庭分组标签（用于舞台同组聚拢与敌对分翼）"
    )
    height_cm: int | None = Field(default=None, ge=100, le=230)
    name_color: str = "#C0803A"
    is_narrator: bool = False
    mention_count: int = 0
    mention_paragraphs: list[str] = Field(default_factory=list)

    def merge_looks(self, other: "EntityCharacter") -> None:
        """A linked identity can supply missing traits and looks, never replace the master."""
        self.variants = list(dict.fromkeys(self.variants + other.variants))
        for key, value in other.appearance_anchors.items():
            self.appearance_anchors.setdefault(key, value)
        for variant, prompt in other.variant_prompts.items():
            self.variant_prompts.setdefault(variant, prompt)


class EntityLocation(BaseModel):
    """S2 归并后的正式地点条目。"""

    id: str
    display_name: str
    regions: list[str] = Field(default_factory=list)
    landmark: str = ""
    aliases: list[str] = Field(default_factory=list)
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    mention_count: int = 0
    needs_review: bool = False


class EntityTable(BaseModel):
    """S2 产物（artifacts/20_entities.json）。"""

    characters: list[EntityCharacter] = Field(default_factory=list)
    locations: list[EntityLocation] = Field(default_factory=list)
    merge_decisions: list[MergeDecision] = Field(default_factory=list)
    id_registry: dict[str, str] = Field(default_factory=dict)
    id_redirects: dict[str, str] = Field(default_factory=dict)


class ScenePlan(BaseModel):
    """S3 单个场景切分与环境计划。"""

    scene_key: str = Field(description="稳定场景键，取 start_paragraph")
    scope: Literal["scene", "shot"] = "scene"
    boundary_evidence: str = ""
    chapter_id: str
    start_paragraph: str
    end_paragraph: str
    title: str
    location_id: str | None = None
    timeline: str = "present"
    continuity: Literal["location_change", "time_jump", "timeline_shift", "continuous"] = (
        "location_change"
    )
    time_of_day: str = "unknown"
    weather: str = "unknown"
    mood: list[str] = Field(default_factory=list)
    characters_present: list[str] = Field(default_factory=list)
    cast_from_mentions: bool = False
    character_variants: dict[str, str] = Field(default_factory=dict)
    needs_review: bool = False


class ScenePlanDocument(BaseModel):
    """S3 产物（artifacts/30_scenes.json）。"""

    scenes: list[ScenePlan] = Field(default_factory=list)


BondChange = Literal["close", "estranged", "hostile"]
StageRelation = Literal["beside", "across", "apart", "between", "around", "left_of", "right_of"]


class StageEvent(BaseModel):
    """A spatial cue anchored to its containing segment."""

    kind: Literal["place", "enter", "move", "swap", "look", "offscreen", "exit"]
    subjects: list[str] = Field(min_length=1)
    anchors: list[str] = Field(default_factory=list)
    relation: StageRelation | None = None
    at_sentence: int | None = None
    evidence_text: str | None = None
    origin: Origin | None = None
    arc: bool = False
    entry_expression: str | None = None
    departure: DirectedDeparture | None = None
    portal: str | None = Field(default=None, min_length=1, max_length=32)
    x: float | None = Field(default=None, ge=0.05, le=0.95)
    distance: float | None = Field(default=None, ge=0.05, le=0.9)
    depth: float | None = Field(default=None, ge=0, le=1)
    duration_ms: int | None = Field(default=None, ge=60, le=3500)
    phases: list[EntrancePhase] = Field(default_factory=list)


class SegmentAnnotation(BaseModel):
    """S4 全片段多维语义标注条目（6.5.4 节）。"""

    segment_id: str
    block_type: Literal["dialogue", "thought", "narration", "title"] = "narration"
    speaker: str | None = None
    actor: str | None = None
    target: str | None = None
    bond_change: BondChange | None = Field(default=None, exclude_if=lambda v: v is None)
    time_changes: dict[int, str] = Field(default_factory=dict, exclude_if=lambda v: not v)
    with_character: str | None = None
    staging_events: list[StageEvent] = Field(default_factory=list)
    # The narration may mention actors who are not visible in the current shot.
    stage_from_events: bool = False
    expression: str | None = None
    action: str = "none"
    action_evidence: str | None = None
    action_intensity: Literal["restrained", "normal", "strong"] = "normal"
    stillness_evidence: str | None = None
    presence: Literal["on_stage", "silhouette", "offscreen", "exit"] = "on_stage"
    delivery: str = "normal"
    event_summary: str | None = None
    referred_as: str | None = None
    display_name_override: str | None = None
    presentation: PresentationType | None = None
    condensed_text: str | None = None
    edited_text: str | None = None
    condition: str | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    evidence: str = "deterministic"
    speaker_basis: str | None = None
    speaker_anchor: str | None = None
    speaker_reviewed: bool = False
    speaker_can_anchor: bool = False
    speaker_members: list[str] = Field(default_factory=list, exclude_if=lambda members: not members)
    needs_review: bool = False

    @field_validator("action", mode="before")
    @classmethod
    def normalize_legacy_action(cls, value: Any) -> Any:
        # Older storyboard overrides saved “no action” as null in the S4 artifact.
        return "none" if value is None else value


def performance_sentences(seg: Segment, ann: SegmentAnnotation | None) -> list[Sentence]:
    """Return individually addressable source sentences. Other blocks have one cue at index 0."""
    if seg.kind != "narration" or (
        ann
        and (
            ann.block_type in ("dialogue", "thought")
            or ann.edited_text is not None
            or ann.presentation == "condensed"
        )
    ):
        return []
    return seg.sentences


class SceneAnnotationsDocument(BaseModel):
    """S4 产物（artifacts/40_annotations.json）。"""

    annotations: list[SegmentAnnotation] = Field(default_factory=list)


class StagedScenePlan(BaseModel):
    """S5 单个场景的舞台命令序列（artifacts/50_staging/<scene_key>.json）。"""

    scene_key: str
    initial_commands: list[CommandBlock] = Field(default_factory=list)
    commands_by_segment: dict[str, list[CommandBlock]] = Field(default_factory=dict)
    commands_by_sentence: dict[str, dict[int, list[CommandBlock]]] = Field(default_factory=dict)
    commands_after_segment: dict[str, list[CommandBlock]] = Field(default_factory=dict)


class StagedScenesDocument(BaseModel):
    """S5 汇总产物（artifacts/50_staging.json）。"""

    scenes: list[StagedScenePlan] = Field(default_factory=list)


class DirectedSfxIntent(BaseModel):
    """S6 单个即时音效意图。"""

    tag: str
    at_segment: str
    at_sentence: int = Field(default=0, ge=0)
    occurrence: int = Field(default=1, ge=1)


class DirectedMusicCue(BaseModel):
    """Change the music before an existing source line."""

    at_segment: str
    at_sentence: int = Field(default=0, ge=0)
    action: Literal["play", "stop"] = "play"
    tag: str | None = None


class DirectedBeat(BaseModel):
    """A source line that merits its own page or an on-stage listener reaction."""

    at_segment: str
    at_sentence: int = Field(default=0, ge=0)
    kind: Literal["accent", "listener", "center"]
    pause_sec: float | None = Field(default=None, ge=0.0, le=2.5)


class DirectedBrief(BaseModel):
    """An extractive intertitle or an entirely stageable passage of narration."""

    at_segment: str
    kind: Literal["summary", "setting", "gesture"]
    excerpts: list[str]


class DirectedEntrance(BaseModel):
    at_segment: str
    at_sentence: int = Field(ge=0)
    actor: str
    steps: list[EntranceStep] = Field(default_factory=list)
    route: list[TimedEntrancePhase] = Field(default_factory=list)

    def timed_steps(self, sentence: str, origin: Origin | None) -> list[EntranceStep]:
        if not self.route:
            return EntranceTiming(steps=self.steps).steps
        if not grounded_phases(self.route, sentence):
            raise ValueError("导演动作拍缺少按顺序可定位的原文")
        return EntranceTiming(steps=directed_steps(self.route, origin)).steps


class DirectedPerformance(PhrasePerformance):
    """Start an actor's ordered steps when a literal source phrase has been revealed."""

    at_segment: str
    stage_only: bool = False


class DirectedEffectIntent(BaseModel):
    """S6 单个视觉特效意图（已通过词表校验与密度裁剪）。"""

    effect: str
    action: EffectAction = "trigger"
    at_segment: str | None = None
    at_sentence: int | None = Field(default=None, ge=0)
    evidence_text: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class DirectedItemPopupIntent(BaseModel):
    """S6 关键叙事信物/器物特写浮窗意图（密度严格受控）。"""

    at_segment: str
    item_id: str
    label: str
    description: str = ""
    prompt_hint: str = ""


class DirectedCgIntent(BaseModel):
    """剧情 CG 的起点与对白轮数。"""

    at_segment: str
    cg_id: str
    turns: int = Field(default=2, ge=1, le=6)
    title: str = ""
    prompt_hint: str = ""
    characters: list[str] = Field(default_factory=list)


class DirectedChoiceIntent(BaseModel):
    """S6/Overrides 挂载在指定片段上的双模分支意图。"""

    id: str
    at_segment: str
    position: Literal["before", "after"] = "after"
    replace_segment: bool = False
    prompt: str | None = None
    canon_option_text: str | None = None
    options: list[ChoiceOption] = Field(default_factory=list)
    extensions: dict[str, Any] = Field(default_factory=dict)


class SceneDirection(BaseModel):
    """S6 单个场景演出编排产物（artifacts/60_direction/<scene_key>.json）。"""

    scene_key: str
    briefs: list[DirectedBrief] = Field(default_factory=list)
    attribution_tails: dict[str, str] = Field(default_factory=dict)
    background_asset: str | None = None
    prompt_hint: str = ""
    music_tag: str | None = None
    music_asset: str | None = None
    music_cues: list[DirectedMusicCue] = Field(default_factory=list)
    beats: list[DirectedBeat] = Field(default_factory=list)
    performances: list[DirectedPerformance] = Field(default_factory=list)
    entrances: list[DirectedEntrance] = Field(default_factory=list)
    ambient_tag: str | None = None
    sfx: list[DirectedSfxIntent] = Field(default_factory=list)
    effects: list[DirectedEffectIntent] = Field(default_factory=list)
    item_popups: list[DirectedItemPopupIntent] = Field(default_factory=list)
    event_cgs: list[DirectedCgIntent] = Field(default_factory=list)
    choices: list[DirectedChoiceIntent] = Field(default_factory=list)


class SceneDirectionDocument(BaseModel):
    """S6 汇总产物（artifacts/60_direction.json）。"""

    scenes: list[SceneDirection] = Field(default_factory=list)
    asset_overrides: dict[str, str] = Field(default_factory=dict)
