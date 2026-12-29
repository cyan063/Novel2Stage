"""S1 实体抽取（设计文档 6.5.1 节）。

支持：
1. 按段落累积到 ``chunk_chars``（默认 4,000 字）分块调用 LLM 抽取角色与地点候选；
2. 某块 LLM 失败或离线无缓存时，自动降级为从原文线索与高频称谓中抽取候选；
3. 程序后处理统计每个名称及别名在全文中的精确出现次数 ``mention_count``，
   丢弃全文从未出现过的幻觉实体（``mention_count == 0``）。
"""

import re
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import groupby
from threading import Lock
from typing import get_args

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError, field_validator

from n2s.core.models import AppearanceKey
from n2s.core.models_internal import (
    EntitiesRawDocument,
    Issue,
    Paragraph,
    RawCharacterCandidate,
    RawLocationCandidate,
    SourceDocument,
    StoryNote,
)
from n2s.core.vocab import load_vocab
from n2s.ingest.cues import (
    CROWD_SUBJECTS,
    EPISODIC_TITLES,
    LISTENER_MODIFIER,
    PRONOUN_STOPWORDS,
    extract_open_speech_subjects,
    reporting_subject_name,
)
from n2s.ingest.reporting import reporting_modifier
from n2s.llm import (
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
    Sampling,
)
from n2s.llm.prompts import load_prompt
from n2s.stages.ai.cast_names import (
    _DESCRIPTIONS,
    continuing_speaker,
    introduced_names,
    name_grants,
    quoted_nicknames,
    unusual_names,
)
from n2s.stages.ai.quote_roles import quote_contexts

_HONORIFIC_RE = re.compile(
    r"(?:^|[，。！？；：“”\s的之旁里外])([一-龥]{1,2}(?:医生|老师|护士|经理|队长|哥儿|哥|姐|嫂|婶|叔|伯|爷|老爷|太太|小姐|先生|掌柜|大师|道长|真人|禅师|方丈|公子|少侠|姑娘|夫人|寨主|帮主|门主|庄主|教主|大人|将军|捕头|师兄|师姐|师父|师叔|师伯|妹子|阿[一-龥]))"
)
_BEFORE_TITLE = re.compile(
    r"^(?:知道|见过|见到|听见|听说|看见|叫住|多谢|多蒙|请问|请教|劳烦|拜见|拜托|"
    r"对|向|朝|冲|跟|同|与|给|替|把|被|叫|让|请|见|问|喊)"
)
_NICKNAME_APPOSITIVE_RE = re.compile(
    r"绰号[“「]([^”」]{1,6})[”」]的([一-龥]{2,3}?)(?=[盘膝摇着收起转身朝按着目光连眼皮指尖展开将说笑道问叹喝，。！？：])"
)
_APPOSITIVE_NAME_RE = re.compile(
    r"(?:僧人|道人|道士|名动[一-龥]{2,4}的|跟在身后的)([一-龥]{2,3}?)(?=[盘膝摇着收起转身朝按着目光连眼皮指尖展开将说笑道问叹喝，。！？：])"
)
_ACTION_SUBJECT_RE = re.compile(
    r"(?:^|[，。！？；：\s])([一-龥]{2,3}?)(?:反手|按住|端着|冷冷道|按着|目光|摇着|"
    r"冷喝一声|大喝一声|喝道|笑道|叹道|说道|问道|答道|低声道|沉声道|赔笑道|争辩道|"
    r"叫道|喊道|展开|握紧|回首|凝眉|站在|转身|抬头|低头|点头|摇头|走进|走出|推开)"
)
_NON_NAME_TOKENS = frozenset(
    {
        "什么",
        "这里",
        "那里",
        "自己",
        "他们",
        "我们",
        "大家",
        "众人",
        "话音",
        "未落",
        "黑影",
        "一晃",
        "此时",
        "就在",
        "三息",
        "之后",
        "次日",
        "清晨",
        "风雪",
        "初歇",
        "门扉",
        "一声",
        "心里",
        "暗暗",
        "跟在",
        "身后",
        "黑暗",
        "之中",
        "只听",
        "庙门",
        "大敞",
        "供桌",
    }
)
_LOCATION_RE = re.compile(
    r"(?:到|在|回|来到|走进|走出|坐在|踏入|拍打着|望向|苍茫的)(?:[一-龥]{0,6}?[的之])?([一-龥]{2,5}(?:屋|房|厅|堂|店|船上|沙地|镇|村|家|院|门外|阁|庙|寺|关|荒原|城|山|谷|庄|楼|铺|客栈|渡口|古刹|酒肆))"
)


class _LLMCharacterItem(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    variants: list[str] = Field(default_factory=lambda: ["default"])
    appearance_anchors: dict[str, str] = Field(default_factory=dict)
    variant_prompts: dict[str, str] = Field(default_factory=dict)
    default_anonymous_label: str | None = None
    first_named_quote: str | None = None
    group: str | None = None
    gender: str | None = None
    height_cm: int | None = None
    default_expression: str = "neutral"
    description: str = ""
    persona: str = ""
    catchphrases: list[str] = Field(default_factory=list)
    habits: list[str] = Field(default_factory=list)

    @field_validator("persona", mode="before")
    @classmethod
    def optional_persona(cls, value):
        # A missing trait or a list of phrases need not trigger another full cast request.
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            return "，".join(v.strip() for v in value if v.strip())
        return "" if value is None else value


_PAREN_EXAMPLE_RE = re.compile(r"[（(][^）)]*[）)]")
_STOP_CHARS = frozenset("的了着在是与和及或常爱喜习惯总多时后前人他她")


def is_near_duplicate_trait(
    candidate: str, existing: list[str], *, threshold: float = 0.42
) -> bool:
    """基于核心汉字重合率过滤同义复读特征短语。"""
    c_chars = {ch for ch in candidate if "一" <= ch <= "鿿" and ch not in _STOP_CHARS}
    if not c_chars:
        return candidate in existing
    for prev in existing:
        if candidate in prev or prev in candidate:
            return True
        p_chars = {ch for ch in prev if "一" <= ch <= "鿿" and ch not in _STOP_CHARS}
        if not p_chars:
            continue
        overlap = len(c_chars & p_chars) / min(len(c_chars), len(p_chars))
        if overlap >= threshold:
            return True
    return False


def _clean_trait_list(items: list[str], *, limit: int = 3, max_len: int = 28) -> list[str]:
    out: list[str] = []
    for raw in items:
        val = _PAREN_EXAMPLE_RE.sub("", (raw or "").strip()).strip("，,。；;：: ")
        if not val:
            continue
        clipped = val[:max_len]
        if not is_near_duplicate_trait(clipped, out):
            out.append(clipped)
        if len(out) >= limit:
            break
    return out


class _LLMLocationItem(BaseModel):
    name: str
    regions: list[str] = Field(default_factory=list)
    landmark: str = ""
    aliases: list[str] = Field(default_factory=list)
    description: str = ""
    tags: list[str] = Field(default_factory=list)


class _S1LLMResponse(BaseModel):
    # Gateways sometimes use "people" despite the JSON schema. A missing
    # collection or competing keys must trigger repair, never a silent empty cast.
    model_config = ConfigDict(extra="forbid")
    characters: list[_LLMCharacterItem] = Field(
        validation_alias=AliasChoices("characters", "people")
    )
    locations: list[_LLMLocationItem] = Field(default_factory=list)
    memories: list[object] = Field(default_factory=list)

    @field_validator("memories", mode="before")
    @classmethod
    def optional_notes(cls, value):
        # A malformed optional selection must not discard a valid cast.
        return value[:6] if isinstance(value, list) else []


@dataclass
class S1Config:
    chunk_chars: int = 4000
    overlap_paragraphs: int = 1
    prompt_version: str = "v3"


def build_chunks(paragraphs: list[Paragraph], cfg: S1Config) -> list[list[Paragraph]]:
    chunks: list[list[Paragraph]] = []
    start = 0
    n = len(paragraphs)
    while start < n:
        total = 0
        chapter_id = paragraphs[start].chapter_id
        end = start
        while (
            end < n
            and paragraphs[end].chapter_id == chapter_id
            and (total + len(paragraphs[end].text) <= cfg.chunk_chars or end == start)
        ):
            total += len(paragraphs[end].text)
            end += 1
        chunks.append(paragraphs[start:end])
        if end == n or paragraphs[end].chapter_id != chapter_id:
            start = end
        else:
            start = max(start + 1, end - cfg.overlap_paragraphs)
    return chunks


def _heuristic_candidates_from_chunk(
    paragraphs: list[Paragraph], known_mentions: dict[str, set[str]], reported_ends: set[int]
) -> tuple[list[RawCharacterCandidate], list[RawLocationCandidate]]:
    char_names: dict[str, set[str]] = {}
    loc_names: dict[str, set[str]] = {}

    for paragraph in paragraphs:
        for name in sorted(known_mentions.get(paragraph.id, ())):
            char_names.setdefault(name, set()).add(paragraph.id)

    aliases_by_canon: dict[str, list[str]] = {}
    for p in paragraphs:
        if p.is_heading:
            continue
        for name in unusual_names(p.text):
            char_names.setdefault(name, set()).add(p.id)
        for m_nick in _NICKNAME_APPOSITIVE_RE.finditer(p.text):
            nick, cname = m_nick.group(1).strip(), m_nick.group(2).strip()
            if len(cname) >= 2 and cname not in _NON_NAME_TOKENS:
                char_names.setdefault(cname, set()).add(p.id)
                if nick:
                    aliases_by_canon.setdefault(cname, []).append(nick)
        for match in re.finditer(
            r"[对向朝冲跟给](?:着)?([一-龥]{1,3}?(?:医生|老师|经理|主任|师傅|先生|小姐|夫人|婶|叔|嫂)|"
            rf"[老小阿][一-龥])(?={LISTENER_MODIFIER}(?:询问|解释|提醒|开口|说|喊|问|叫|道))",
            p.text,
        ):
            char_names.setdefault(match[1], set()).add(p.id)
        for pat in (_APPOSITIVE_NAME_RE, _ACTION_SUBJECT_RE, _HONORIFIC_RE):
            for match in pat.finditer(p.text):
                token = match.group(1).strip("的之在了着与和 ")
                if pat is _ACTION_SUBJECT_RE:
                    if p.char_start + match.end() in reported_ends:
                        continue
                    token = reporting_subject_name(token, p.text[match.end(1) : match.end()])
                if (
                    pat is _HONORIFIC_RE
                    and len(token) >= 3
                    and token not in known_mentions.get(p.id, ())
                ):
                    if token[-1] in "哥姐叔伯婶爷" and p.text.startswith(token[-1], match.end()):
                        continue
                    token = _BEFORE_TITLE.sub("", token, count=1)
                if len(token) >= 2 and token not in _NON_NAME_TOKENS and "的" not in token:
                    char_names.setdefault(token, set()).add(p.id)
        for match in _LOCATION_RE.finditer(p.text):
            loc = match.group(1).strip("的之在 ")
            if len(loc) >= 2 and "的" not in loc:
                loc_names.setdefault(loc, set()).add(p.id)

    # 若既抽到全名（如“苦竹”）又抽到带后缀称呼（如“苦竹大师”/“陆公子”），将后者合并为别名
    for k in char_names:
        aliases_by_canon.setdefault(k, [])
    to_drop: set[str] = set()
    sorted_names = sorted(char_names.keys(), key=lambda x: (len(x), x))
    honorific_tails = (
        "大师",
        "公子",
        "妹子",
        "少侠",
        "姑娘",
        "小姐",
        "先生",
        "老爷",
        "太太",
        "夫人",
        "道长",
        "真人",
        "将军",
        "大人",
        "师兄",
        "师姐",
    )
    primary_names = [
        name for name in sorted_names if len(name) >= 2 and not name.endswith(honorific_tails)
    ]
    # A surname alone is ambiguous, even when only one matching name has
    # been seen so far. Require a local appositive, or the full given name.
    by_pid = {p.id: p.text for p in paragraphs}
    for other in sorted_names:
        tail = next((v for v in honorific_tails if other.endswith(v)), None)
        if not tail:
            continue
        core = other.removesuffix(tail)
        matches = [
            name for name in primary_names if name == core or (len(core) >= 2 and name[1:] == core)
        ]
        if len(core) == 1:
            matches = [
                name
                for name in primary_names
                if name.startswith(core)
                and any(
                    re.search(
                        re.escape(name)
                        + r"[^。！？]{0,60}[。！？]?这位[^，。！？]{0,12}"
                        + re.escape(other),
                        by_pid[pid],
                    )
                    for pid in char_names[name] & char_names[other]
                )
            ]
        if len(matches) == 1:
            canon = matches[0]
            aliases_by_canon[canon].append(other)
            char_names[canon].update(char_names[other])
            to_drop.add(other)
    for d in to_drop:
        char_names.pop(d, None)

    chars = [
        RawCharacterCandidate(
            name=name,
            aliases=sorted(set(aliases_by_canon.get(name, []))),
            variants=["default"],
            mention_paragraphs=sorted(pids),
        )
        for name, pids in sorted(char_names.items())
    ]
    locs = [
        RawLocationCandidate(
            name=name,
            mention_paragraphs=sorted(pids),
        )
        for name, pids in sorted(loc_names.items())
    ]
    return chars, locs


def _compute_mentions(names: list[str], paragraphs: list[Paragraph]) -> tuple[int, list[str]]:
    clean_names = {n.strip() for n in names if n and n.strip()}
    if not clean_names:
        return 0, []
    total = 0
    matched_pids: list[str] = []
    for p in paragraphs:
        p_hits = sum(p.text.count(name) for name in clean_names)
        if p_hits > 0:
            total += p_hits
            matched_pids.append(p.id)
    return total, matched_pids


def add_speaking_subjects(
    document: SourceDocument,
    candidates: list[RawCharacterCandidate],
    reported: set[str] | None = None,
    *,
    fallback: set[str] | None = None,
) -> None:
    """Keep explicit naming across chapters. Only uncovered passages may supply guessed roles."""
    listed = {name for c in candidates for name in (c.name, *c.aliases)}
    order = {p.id: i for i, p in enumerate(document.paragraphs)}
    grants = name_grants(document)
    titles = listed & EPISODIC_TITLES
    if reported is None and (fallback or grants or titles):
        reported = _reported_quotes(document)
    all_offline = bool(fallback) and len(fallback) == len(document.paragraphs)
    signed = (
        extract_open_speech_subjects(document, excluded=reported)
        if all_offline or grants or titles
        else {}
    )
    subjects = signed.copy() if all_offline else {}
    if fallback and not all_offline:
        # Scope the evidence before counting signatures, including both halves of split tags.
        scope = document.model_copy(
            update={"segments": [s for s in document.segments if s.paragraph_id in fallback]}
        )
        subjects = extract_open_speech_subjects(scope, excluded=reported)
    # Already listed titles need their signed paragraphs for S2's local identity split.
    subjects.update((title, signed[title]) for title in titles & signed.keys())
    for proof in grants:
        if (
            proof.label not in listed
            and proof.label not in signed
            and proof.label not in _DESCRIPTIONS
        ):
            continue
        if any(proof.name in s.text and s.id != proof.segment_id for s in document.segments):
            subjects.setdefault(proof.name, set()).add(proof.paragraph_id)
            subjects.setdefault(proof.label, set()).add(proof.paragraph_id)
    introductions = introduced_names(document)
    for seg in document.segments:
        if name := introductions.get(seg.id):
            subjects.setdefault(name, set()).add(seg.paragraph_id)
    for proof, pids in quoted_nicknames(document, listed | subjects.keys()):
        subjects.setdefault(proof.label, set()).update(pids)
    for subject, pids in subjects.items():
        if subject in EPISODIC_TITLES and subject in listed:
            # A later chunk may have extracted this role without its earlier, signed turns.
            owners = [c for c in candidates if c.name == subject]
            missing = pids.difference(*(c.mention_paragraphs for c in owners))
            if owners and missing:
                owners[0].mention_paragraphs = sorted([*owners[0].mention_paragraphs, *missing])
                owners[0].mention_count += len(missing)
        if subject in listed or any(
            subject.endswith(name) and subject[: -len(name)] in {"那位", "那名", "这个", "那个"}
            for name in listed
        ):
            continue
        owner = continuing_speaker(subject, pids, candidates, document.paragraphs, order)
        if owner:
            owner.aliases.append(subject)
            owner.mention_paragraphs = sorted(set(owner.mention_paragraphs) | pids)
            owner.mention_count += len(pids)
            continue
        candidates.append(
            RawCharacterCandidate(
                name=subject, mention_count=len(pids), mention_paragraphs=sorted(pids)
            )
        )


def _reported_quotes(document: SourceDocument) -> set[str]:
    return {sid for sid, ctx in quote_contexts(document).items() if ctx.kind != "private_thought"}


def _signature_rosters(
    source: SourceDocument, reported: set[str]
) -> dict[str | None, dict[str, tuple[int, str]]]:
    segments = defaultdict(list)
    for segment in source.segments:
        segments[segment.paragraph_id].append(segment)
    rosters = {}
    roster = {}
    end = None
    for chapter_id, group in groupby(source.paragraphs, key=lambda p: p.chapter_id):
        paragraphs = list(group)
        if end is not None and source.text[end : paragraphs[0].char_start].strip():
            roster = {}
        end = paragraphs[-1].char_end
        # A later chapter must not retroactively corroborate a weak signature.
        chapter = source.model_copy(
            update={
                "paragraphs": paragraphs,
                "segments": [s for p in paragraphs for s in segments[p.id]],
            }
        )
        positions = {p.id: p.char_start for p in paragraphs if not p.is_heading}
        for name, pids in extract_open_speech_subjects(chapter, excluded=reported).items():
            if name not in roster and (evidence := pids & positions.keys()):
                roster[name] = min((positions[pid], pid) for pid in evidence)
        rosters[chapter_id] = roster
    return rosters


def extract_entities(
    document: SourceDocument,
    llm: LLMClient | None = None,
    cfg: S1Config | None = None,
    *,
    work_title: str = "",
    issues: list[Issue] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    signature_source: SourceDocument | None = None,
) -> EntitiesRawDocument:
    """运行 S1 实体抽取，保留每个分块内核验过的原文位置。"""
    config = cfg or S1Config()
    sink = issues if issues is not None else []
    pending = build_chunks(document.paragraphs, config)
    total = len(document.paragraphs)
    if on_progress and total:
        on_progress(0, total)
    chunks = []
    verified_chars: list[RawCharacterCandidate] = []
    verified_locs: list[RawLocationCandidate] = []
    known_mentions: dict[str, set[str]] = {}
    reported = _reported_quotes(document)
    reported_ends = set()
    tags = {s.id: s.paragraph_id for s in document.segments if s.kind == "narration"}
    sentences: dict[str, set[str]] = {}
    for seg in document.segments:
        if llm is not None and seg.kind == "narration":
            sentences.setdefault(seg.paragraph_id, set()).update(
                s.text.strip() for s in seg.sentences
            )
        for cue in seg.attribution_cues:
            if seg.id in reported:
                reported_ends.add(cue.char_end)
                continue
            if cue.mention_text and cue.mention_source == "known_name":
                pid = tags.get(cue.narration_segment_id, seg.paragraph_id)
                known_mentions.setdefault(pid, set()).add(cue.mention_text)

    prompt = load_prompt("s1_entities", config.prompt_version) if llm is not None else None
    valid_exprs = set(load_vocab().expressions) if prompt is not None else set()
    # Source signatures, unlike preceding model answers, are stable under parallel extraction.
    rosters = {}
    if prompt and (len(pending) > 1 or signature_source is not None):
        source = signature_source or document
        rosters = _signature_rosters(
            source, reported if source is document else _reported_quotes(source)
        )

    extracted = {}
    memories: dict[tuple[str, str], StoryNote] = {}
    covered: set[str] = set()
    sampling = Sampling(temperature=0.0)

    def render(chunk):
        text = "\n".join(p.text for p in chunk)
        return prompt.render(
            work_title=work_title or document.source_name,
            paragraphs=[{"id": p.id, "text": p.text} for p in chunk],
            signatures=[
                f"{name}（{pid}）"
                for name, (start, pid) in rosters.get(chunk[0].chapter_id, {}).items()
                if start < chunk[0].char_start and name in text
            ],
        )

    def retry_parts(chunk, replay):
        if len(chunk) < 2:
            return []
        limit = min(1500, sum(len(p.text) for p in chunk) // 2)
        parts = build_chunks(chunk, S1Config(chunk_chars=limit, overlap_paragraphs=0))
        if len(parts) < 2:
            return []
        # Truncated parent requests are not cached, even after multiple splits.
        if replay and not any(
            llm.has_cached_response(render(part), sampling) or retry_parts(part, True)
            for part in parts
        ):
            return []
        return parts

    progress_lock = Lock()

    def request(chunk):
        if llm is None:
            return [(chunk, None, None)]
        try:
            parsed = llm.complete(render(chunk), _S1LLMResponse, sampling=sampling).parsed
        except (ContextOverflow, LLMOutputInvalid, LLMTransportError, PrivacyBlocked) as err:
            replay = isinstance(err, LLMTransportError) and getattr(llm, "mode", None) == "replay"
            if isinstance(err, ContextOverflow) or replay:
                if parts := retry_parts(chunk, replay):
                    return [row for part in parts for row in request(part)]
            return [(chunk, None, str(err))]
        with progress_lock:
            before = len(covered)
            covered.update(p.id for p in chunk)
            if on_progress and len(covered) > before:
                on_progress(len(covered), total)
        return [(chunk, parsed, None)]

    # Report completed paragraphs immediately, but merge overlapping evidence in source order.
    endpoint = getattr(llm, "endpoint", None)
    workers = min(len(pending), getattr(endpoint, "concurrency", 1))
    if workers > 1 and getattr(llm, "mode", None) != "replay":
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(request, pending))
    else:
        results = map(request, pending)

    for batch in results:
        for chunk, parsed, error in batch:
            chunks.append(chunk)
            idx = len(chunks)
            if parsed is not None:
                raw_chars: list[RawCharacterCandidate] = []
                raw_locs: list[RawLocationCandidate] = []
                for c in parsed.characters:
                    clean_vars = list(
                        dict.fromkeys(
                            v.strip() for v in c.variants if re.fullmatch(r"[\w-]{1,64}", v.strip())
                        )
                    )
                    if "default" not in clean_vars:
                        clean_vars.insert(0, "default")
                    clean_vprompts: dict[str, str] = {}
                    for k, v in (c.variant_prompts or {}).items():
                        vk = k.strip()
                        vv = (v or "").strip()[:120]
                        if vv and re.fullmatch(r"[\w-]{1,64}", vk):
                            clean_vprompts[vk] = vv
                            if vk not in clean_vars:
                                clean_vars.append(vk)
                    def_expr = (c.default_expression or "neutral").strip()
                    if def_expr not in valid_exprs:
                        def_expr = "neutral"
                    raw_chars.append(
                        RawCharacterCandidate(
                            name=c.name.strip(),
                            aliases=[a.strip() for a in c.aliases if a.strip()],
                            variants=clean_vars,
                            appearance_anchors={
                                key: value
                                for key in get_args(AppearanceKey)
                                if (value := c.appearance_anchors.get(key, "").strip())
                                and len(value) <= 32
                            },
                            variant_prompts=clean_vprompts,
                            default_anonymous_label=(
                                c.default_anonymous_label.strip()
                                if c.default_anonymous_label and c.default_anonymous_label.strip()
                                else None
                            ),
                            first_named_quote=(
                                c.first_named_quote.strip()[:40]
                                if c.first_named_quote and c.first_named_quote.strip()
                                else None
                            ),
                            gender=c.gender,
                            height_cm=(
                                max(100, min(230, int(c.height_cm)))
                                if isinstance(c.height_cm, int)
                                else None
                            ),
                            group=(c.group.strip() if c.group and c.group.strip() else None),
                            default_expression=def_expr,
                            description=c.description.strip()[:40],
                            persona=c.persona.strip()[:40],
                            catchphrases=_clean_trait_list(c.catchphrases, limit=3, max_len=28),
                            habits=_clean_trait_list(c.habits, limit=3, max_len=28),
                        )
                    )
                for loc in parsed.locations:
                    raw_locs.append(
                        RawLocationCandidate(
                            name=loc.name.strip(),
                            regions=[r.strip() for r in loc.regions[:4]],
                            landmark=loc.landmark.strip(),
                            aliases=[a.strip() for a in loc.aliases if a.strip()],
                            description=loc.description[:40],
                            tags=loc.tags,
                        )
                    )
                paragraphs = {p.id: p.text for p in chunk if not p.is_heading}
                for item in getattr(parsed, "memories", []):
                    try:
                        note = StoryNote.model_validate(item)
                    except ValidationError:
                        continue
                    pid, quote = note.paragraph_id, note.evidence
                    if (
                        quote in sentences.get(pid, ())
                        and paragraphs.get(pid, "").count(quote) == 1
                        and note.grounded()
                    ):
                        memories[pid, quote] = note
                extracted[idx] = raw_chars, raw_locs
            elif error is not None:
                sink.append(
                    Issue(
                        level="warning",
                        code="S1_CHUNK_FALLBACK",
                        message=f"S1 chunk {idx} fell back to heuristic extraction: {error}",
                        location=chunk[0].id,
                    )
                )

    # A later successful window can cover the tail of an earlier failed one.
    fallback = {p.id for p in document.paragraphs} - covered
    for idx, chunk in enumerate(chunks, start=1):
        if idx in extracted:
            raw_chars, raw_locs = extracted.pop(idx)
            # S0 starts with the author's configured names, before any cast enrichment.
            known = {name for p in chunk for name in known_mentions.get(p.id, ())}
            listed = {name for c in raw_chars for name in (c.name, *c.aliases)}
            raw_chars.extend(RawCharacterCandidate(name=n) for n in sorted(known - listed))
        else:
            chunk = [p for p in chunk if p.id not in covered]
            if not chunk:
                continue
            covered.update(p.id for p in chunk)
            raw_chars, raw_locs = _heuristic_candidates_from_chunk(
                chunk, known_mentions, reported_ends
            )
            if on_progress:
                on_progress(len(covered), total)

        chunk_text = "\n".join(p.text for p in chunk)
        evidence = {p.id: p.text for p in chunk if not p.is_heading}
        named = unusual_names(chunk_text)
        for cand in raw_chars:
            if cand.name != "我" and (
                cand.name in PRONOUN_STOPWORDS | CROWD_SUBJECTS
                or (reporting_modifier(cand.name) and cand.name not in named)
            ):
                continue
            names = list(
                dict.fromkeys(
                    n
                    for n in [
                        cand.name,
                        *(a for a in cand.aliases if a not in PRONOUN_STOPWORDS | CROWD_SUBJECTS),
                    ]
                    if n and n in chunk_text and (not reporting_modifier(n) or n in named)
                )
            )
            if not names:
                continue
            count, pids = _compute_mentions(names, chunk)
            if not count:
                continue
            if names[0] != cand.name:
                # The model supplied a canonical name with no evidence in this chunk.
                # Keep the observed role and defer the identity link.
                verified_chars.append(
                    RawCharacterCandidate(
                        name=names[0], mention_count=count, mention_paragraphs=pids
                    )
                )
                continue
            verified_chars.append(
                cand.model_copy(
                    update={
                        "aliases": names[1:],
                        "appearance_anchors": {
                            key: value
                            for key, value in cand.appearance_anchors.items()
                            if any(value in evidence.get(pid, "") for pid in pids)
                        },
                        "mention_count": count,
                        "mention_paragraphs": pids,
                        "first_named_quote": (
                            cand.first_named_quote
                            if cand.first_named_quote and cand.first_named_quote in chunk_text
                            else None
                        ),
                    }
                )
            )
        for loc in raw_locs:
            count, pids = _compute_mentions([loc.name, *loc.aliases], chunk)
            if count:
                regions = list(dict.fromkeys(loc.regions))
                if any(
                    not r or len(r) > 80 or r == loc.name or not _compute_mentions([r], chunk)[0]
                    for r in regions
                ):
                    regions = []
                landmark = loc.landmark
                if len(landmark) > 80 or not _compute_mentions([landmark], chunk)[0]:
                    landmark = ""
                verified_locs.append(
                    loc.model_copy(
                        update={
                            "mention_count": count,
                            "mention_paragraphs": pids,
                            "regions": regions,
                            "landmark": landmark,
                        }
                    )
                )

    add_speaking_subjects(document, verified_chars, reported, fallback=fallback)

    if not verified_chars and work_title and len(work_title) <= 6 and fallback:
        count, pids = _compute_mentions(
            [work_title], [p for p in document.paragraphs if p.id in fallback and not p.is_heading]
        )
        if count:
            verified_chars.append(
                RawCharacterCandidate(
                    name=work_title,
                    variants=["default"],
                    mention_count=count,
                    mention_paragraphs=pids,
                )
            )

    if not verified_locs and document.paragraphs:
        verified_locs.append(
            RawLocationCandidate(
                name=f"{work_title or '故事'}场景",
                description="默认故事地点",
                tags=["default"],
                mention_paragraphs=[document.paragraphs[0].id],
                mention_count=1,
            )
        )

    return EntitiesRawDocument(
        characters=verified_chars, locations=verified_locs, memories=list(memories.values())
    )
