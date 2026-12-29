"""ingest 各步骤的配置（对应 `n2s.toml` 的 `[ingest]` 节，设计文档 6.14 节）。

默认值即设计文档中的约定。修改会影响切分结果的配置（引号对、章节规则）后，
已有金标的片段 ID 可能失效，需要重新校验。
"""

from typing import Any

from pydantic import BaseModel, Field, model_validator

DEFAULT_QUOTE_PAIRS: list[tuple[str, str]] = [
    ("“", "”"),
    ("「", "」"),
    ("『", "』"),
    ("‘", "’"),
    # 英文双引号开闭同形：栈为空时视为开引号，栈顶为它时视为闭引号，即按奇偶配对。
    ('"', '"'),
]

LEGACY_CHAPTER_PATTERNS = [
    r"^第[零〇一二三四五六七八九十百千万0-9０-９]+[章节回卷部集幕]",
    r"^(序章|序幕|楔子|引子|尾声|后记|番外)",
    r"^#{1,3}\s",
]
DEFAULT_CHAPTER_PATTERNS = [
    *LEGACY_CHAPTER_PATTERNS,
    r"^(?:正文\s*)?第\s*[零〇一二两三四五六七八九十百千万\d]+\s*[章节回卷部集幕]",
    r"^(?i:chapter)\s+\d+(?:[\s:：.—-]+.*)?(?<![。.!！?？])$",
]

# fmt: off

THOUGHT_VERBS = [
    "心想", "暗想", "心道", "暗道", "暗忖", "暗自思忖", "默念",
    *(place + verb for place in ("心里", "心中")
      for verb in ("想", "暗想", "暗忖", "说", "道", "喊道", "问道")),
]
# Keep the final 道 in the same match, so it cannot outvote the thought verb.
THOUGHT_VERBS += [v + "道" for v in THOUGHT_VERBS if not v.endswith("道")]

# 说话动词。匹配时长词优先，例如“笑道”优先于“笑”。
DEFAULT_SPEECH_VERBS: list[str] = [
    "说", "道", "问", "答", "喊", "叫", "骂", "嚷", "叹", "笑", "吩咐", "嘱咐", "告诉",
    "说道", "问道", "答道", "喊道", "叫道", "骂道", "嚷道", "笑道", "叹道", "低声道", "念道",
    "回答", "大叫", "嘟囔", "支吾", "嚷着", "喊着", "说着", "说著", "絮絮", "唠叨", "埋怨", "抱怨",
    "应和道", "惊叫", "独语", "自言自语", "喃喃自语", "寻思道", *THOUGHT_VERBS,
    "开口", "出声", "发话", "追问", "质问", "询问", "反问", "试探道",
    "解释", "回应", "补充道", "提醒", "打断", "插嘴", "反驳", "劝道", "喝止",
    "插嘴道", "追问道", "质问道", "打断道", "询问道", "反问道", "回答道",
    "怒道", "大怒道", "急道", "喝道", "解释道", "反驳道", "提醒道", "冷哼道", "笑着说", "开口道",
    "怒吼", "低吼", "咆哮", "嘀咕", "嘟哝", "冷哼", "提示道", "斥道",
    "脱口而出", "接话道", "接着说", "接过话头", "接过话茬", "附和道", "反问道",
    "喊出声", "吼道", "答复", "禀告道", "禀报道", "启奏道", "回报道", "拜奏道", "奏道",
]

# 含说话动词、但本身不表示说话的常见词。动词匹配若落在这些词内部就忽略。
DEFAULT_BLOCKED_WORDS: list[str] = [
    "知道", "难道", "道理", "道路", "道士", "道歉", "味道", "街道", "一道", "说明",
    "说不定", "听说", "小说", "据说", "不必说", "问题", "学问", "笑话", "可笑", "好笑",
    "笑声", "笑容", "笑影", "笑貌", "叫做", "名叫", "叫伊", "答应", "答礼", "叹息", "说话",
    "说是", "道人", "口道", "说不清", "说不出", "说过", "道是", "答案",
]

# 代词和泛指主语。出现在动词小句开头时作为候选说话人（mention_source = "pronoun"）。
DEFAULT_PRONOUNS: list[str] = [
    "我们", "你们", "他们", "她们", "它们", "大家", "众人", "别人", "旁人", "有的", "有人",
    "咱们", "人们", "一个", "一人", "另一个", "另一人", "许多女人", "男人们", "酒客们",
    "我", "你", "他", "她", "伊",
]

# 小句开头的连词、副词和时间状语，找候选说话人前先去掉。
DEFAULT_CLAUSE_LEADING: list[str] = [
    "但是", "可是", "然而", "于是", "所以", "而且", "后来", "这时", "此时", "接着", "随后",
    "接著", "一面", "一边", "好一会", "便", "就", "又", "也", "但", "可", "而", "却", "还",
    "才", "只", "忽然", "突然", "立刻", "渐渐", "仿佛", "似乎", "好像", "之后", "此后",
]

# fmt: on


class QuoteConfig(BaseModel):
    """引号配对规则。每个引号字符只能属于一对。"""

    pairs: list[tuple[str, str]] = Field(default_factory=lambda: list(DEFAULT_QUOTE_PAIRS))

    @model_validator(mode="after")
    def _check_pairs(self) -> "QuoteConfig":
        owners: dict[str, str] = {}
        for open_char, close_char in self.pairs:
            if len(open_char) != 1 or len(close_char) != 1:
                raise ValueError(
                    f"quote marks must be single characters: {open_char!r}, {close_char!r}"
                )
            owner = open_char + close_char
            for char in {open_char, close_char}:
                if owners.setdefault(char, owner) != owner:
                    raise ValueError(f"quote mark {char!r} is used by more than one pair")
        return self

    def closers(self) -> dict[str, str]:
        """返回“开引号 → 闭引号”映射。"""
        return dict(self.pairs)


class ChapterConfig(BaseModel):
    """章节标题识别规则。段落匹配任一正则且不超过长度上限，就视为章节标题。"""

    patterns: list[str] = Field(default_factory=lambda: list(DEFAULT_CHAPTER_PATTERNS))
    max_heading_chars: int = Field(default=30, ge=1, description="防止把正文长句误判为标题")
    target_chars: int | None = Field(default=None, ge=1)

    @classmethod
    def from_workspace(cls, settings: dict[str, Any]) -> "ChapterConfig":
        # 老工程中的选章和覆盖记录仍指向原来的章节编号。
        patterns = settings.get("chapter_patterns")
        if not isinstance(patterns, list):
            patterns = (
                DEFAULT_CHAPTER_PATTERNS
                if settings.get("chapter_rules") == 2
                else LEGACY_CHAPTER_PATTERNS
            )
        return cls(
            patterns=[str(p) for p in patterns],
            max_heading_chars=settings.get("max_heading_chars", 30),
            target_chars=settings.get("chapter_target_chars"),
        )


class CueConfig(BaseModel):
    """说话线索抽取规则（设计文档 6.3 节“说话线索抽取”）。"""

    speech_verbs: list[str] = Field(default_factory=lambda: list(DEFAULT_SPEECH_VERBS))
    blocked_words: list[str] = Field(default_factory=lambda: list(DEFAULT_BLOCKED_WORDS))
    pronouns: list[str] = Field(default_factory=lambda: list(DEFAULT_PRONOUNS))
    clause_leading: list[str] = Field(default_factory=lambda: list(DEFAULT_CLAUSE_LEADING))
    known_names: list[str] = Field(default_factory=list, description="已知角色名和别名")
    window_chars: int = Field(default=24, ge=1, description="在引号前后多少个字符内找动词")
    mention_lookback_chars: int = Field(
        default=30, ge=1, description="从动词向前找候选说话人的最大距离（不跨句）"
    )


class IngestConfig(BaseModel):
    """`ingest()` 的全部配置。"""

    encoding: str = Field(default="auto", description="auto 表示自动识别")
    max_chars: int = Field(default=30_000, ge=1, description="超过时需要 allow_long 才继续")
    allow_long: bool = False
    sentence_max_chars: int = Field(default=120, ge=2)
    quotes: QuoteConfig = Field(default_factory=QuoteConfig)
    chapters: ChapterConfig = Field(default_factory=ChapterConfig)
    cues: CueConfig = Field(default_factory=CueConfig)
