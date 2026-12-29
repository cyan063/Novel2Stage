"""S3 场景切分与环境元数据规划（设计文档 6.5.3 节）。

支持：
1. 调用 LLM 按地点转换、时间跳跃与叙事时空切换
   （``present`` ↔ ``flashback`` ↔ ``imagined``）切分场景；
2. 离线或 LLM 失败时，自动按章节边界、场景分隔符或固定段落跨度 + 关键词启发式切分；
3. 程序强制执行 7 条边界与词表约束（首段必须为 ``p_000001``、严格递增、禁止跨章节、
   过短场景自动并入前一个、词表越界回退为 ``unknown``、新地点自动注册）。
"""

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from n2s.core.ids import location_id, paragraph_id
from n2s.core.models_internal import (
    EntityCharacter,
    EntityLocation,
    EntityTable,
    Issue,
    Paragraph,
    ScenePlan,
    ScenePlanDocument,
    SourceDocument,
)
from n2s.core.scene_lighting import narrative_time_cue
from n2s.core.story_brief import story_brief_context
from n2s.core.vocab import Vocab, load_vocab
from n2s.llm import ContextOverflow, LLMClient, LLMOutputInvalid, LLMTransportError, Sampling
from n2s.llm.prompts import load_prompt
from n2s.stages.ai.cast_profiles import AGE_MARKERS, outfit_changes, outfit_key
from n2s.stages.ai.cast_refs import CharacterRefs
from n2s.stages.ai.continuity import ordered_windows, read_continuity, reconcile_timelines
from n2s.stages.ai.s2_merge import _normalize_location_core, character_states

_FORWARD_TIME_GAP = re.compile(
    r"^(?:(?:又)?过了[零〇一二两三四五六七八九十百几数\d]+(?:天|日|夜|周|个月|年)"
    r"|[零〇一二两三四五六七八九十百几数\d]+(?:天|日|夜|周|个月|年)(?:之后|后)"
    r"|翌日|次日|第二[天日])"
)
_FLASHBACK_HINTS = ("回忆", "记得", "闪出一幅", "那时候", "从前", "少年时", "二十年前", "先前")
_OPEN_MEMORY = re.compile(
    r"^(?:我(?:又|忽然)?(?:想起|记起|忆起)|回想起|记忆中|那时候|那时的我)"
    r"|(?:记忆|往事|事迹|旧事|印象).{0,24}(?:浮现|涌上|联成|连成|涌现)"
)
_RESUME_FRAME = re.compile(r"^(?:我|他|她).{0,28}(?:惊醒|唤醒|回过神|回到现实)|^回到眼前")
_CALENDAR_CUT = re.compile(
    r"^(?:但|又|到了|等到)?(?:有一年|那一年|新的一年|新正将尽|又过了.+年|(?:春分|夏至|秋分|冬至|除夕|清明)(?:的|时|那天|，))"
)
_WEATHER_CUES = [
    (
        r"下(?:起了?|着|了)?[大小]?雪(?!白)|雪花.{0,6}[飘落飞]|[大风]雪(?:纷飞|漫天|交加)|飘着雪",
        "snow",
    ),
    (r"暴雨(?:如注|倾盆|滂沱)|[下是]着?(?:一场)?暴雨|大雨(?:如注|倾盆|滂沱)", "heavy_rain"),
    (r"下(?:起了?|着|了)?[大小细]?雨|[细小]雨(?:绵绵|淅沥)|雨(?:点|滴|水).{0,5}[落打敲]", "rain"),
    (r"起雾了|[浓大薄]雾(?:笼罩|弥漫|蒙蒙)|雾气弥漫", "fog"),
    (r"天(?:色|空|气)?阴(?:沉|暗|晦|了)|阴天", "overcast"),
    (r"晴空|晴天|天(?:色|空|气)?晴(?:朗|了)", "clear"),
]
_TIME_KEYWORDS: list[tuple[str, str]] = [
    ("黎明", "dawn"),
    ("清晨", "morning"),
    ("早晨", "morning"),
    ("上午", "morning"),
    ("正午", "noon"),
    ("午后", "afternoon"),
    ("下午", "afternoon"),
    ("黄昏", "dusk"),
    ("傍晚", "dusk"),
    ("深夜", "late_night"),
    ("午夜", "late_night"),
    ("凌晨", "late_night"),
    ("夜", "night"),
]
_MOOD_KEYWORDS: list[tuple[str, str]] = [
    ("严寒", "melancholy"),
    ("悲凉", "melancholy"),
    ("凄凉", "melancholy"),
    ("欢喜", "joyful"),
    ("神异", "mysterious"),
    ("惊惶", "fearful"),
    ("恐怖", "fearful"),
    ("恭敬", "solemn"),
    ("笑", "comic"),
]


class _LLMSceneItem(BaseModel):
    start_paragraph: str
    title: str
    scope: Literal["scene", "shot"] = "scene"
    evidence_text: str = ""
    location: str | None = None
    timeline: str = "present"
    continuity: str = "location_change"
    time_of_day: str = "unknown"
    weather: str = "unknown"
    mood: list[str] = Field(default_factory=list)
    characters_present: list[str] = Field(default_factory=list)
    character_variants: dict[str, str] = Field(default_factory=dict)

    @field_validator("start_paragraph", mode="before")
    @classmethod
    def _paragraph_address(cls, value: object) -> object:
        if type(value) is int and 0 < value < 1_000_000_000:
            return paragraph_id(value)
        if not isinstance(value, str):
            return value
        # Some compatible endpoints echo the formatted source line in the ID field.
        match = re.fullmatch(r"\[(p_\d+)\](?:\s+\(ch=[^)]*\).*)?", value.strip(), re.DOTALL)
        address = match[1] if match else value.strip()
        number = re.fullmatch(r"(?:p_)?([0-9]{1,9})", address)
        return paragraph_id(int(number[1])) if number else address


class _S3LLMResponse(BaseModel):
    scenes: list[_LLMSceneItem] = Field(default_factory=list)
    timeline_changes: list[_LLMSceneItem] = Field(default_factory=list)


def _validate_window(response: _S3LLMResponse, paragraphs: list[Paragraph]) -> None:
    texts = {p.id: p.text for p in paragraphs}
    if not response.scenes:
        raise LLMOutputInvalid("窗口内无分场起点", after_attempts=1)
    for item in (*response.scenes, *response.timeline_changes):
        if item.start_paragraph not in texts:
            raise LLMOutputInvalid("起点不在本窗口", after_attempts=1)
        if not item.evidence_text.strip() or item.evidence_text not in texts[item.start_paragraph]:
            raise LLMOutputInvalid("起点引文无法在对应段落定位", after_attempts=1)
    for items in (response.scenes, response.timeline_changes):
        unique: dict[str, _LLMSceneItem] = {}
        for item in items:
            first = unique.setdefault(item.start_paragraph, item)
            if first is item:
                continue
            if (
                first.scope != item.scope
                or first.timeline != item.timeline
                or first.continuity != item.continuity
                or first.location != item.location
                or first.time_of_day != item.time_of_day
                or first.weather != item.weather
                or set(first.characters_present) != set(item.characters_present)
                or first.character_variants != item.character_variants
            ):
                raise LLMOutputInvalid("窗口内重复起点冲突", after_attempts=1)
        items[:] = unique.values()


def _window_scenes(response: _S3LLMResponse, paragraphs: list[Paragraph]) -> list[_LLMSceneItem]:
    """Apply source-anchored narrative time to the physical shots in the same window."""
    shots = {s.start_paragraph: s for s in response.scenes}
    changes = {s.start_paragraph: s for s in response.timeline_changes}
    first = paragraphs[0]
    if first.id not in shots and first.id not in changes:
        # A structural opening carries no model evidence for an independent cut.
        shots[first.id] = _LLMSceneItem(
            start_paragraph=first.id, title=first.text[:16], continuity="continuous"
        )
    timeline = None
    result = []
    for paragraph in paragraphs:
        shot = shots.get(paragraph.id)
        change = changes.get(paragraph.id)
        if change and change.evidence_text and change.evidence_text in paragraph.text:
            timeline = change.timeline
            shot = (shot or change).model_copy(
                update={
                    "evidence_text": change.evidence_text,
                    "continuity": "timeline_shift",
                }
            )
        if shot:
            result.append(shot.model_copy(update={"timeline": timeline}) if timeline else shot)
    return result


@dataclass
class S3Config:
    window_paragraphs: int = 32
    overlap_paragraphs: int = 5
    min_paragraphs: int = 2
    fallback_scene_paragraphs: int = 12
    prompt_version: str = "v1"


def _infer_env_from_paragraphs(paragraphs: list[Paragraph]) -> tuple[str, str, str, list[str]]:
    joined = "\n".join(p.text for p in paragraphs)
    timeline = "flashback" if any(k in joined for k in _FLASHBACK_HINTS) else "present"
    # A character's forecast or a comparison is not a stage direction.
    narration = re.sub(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"', "", joined)
    clauses = [
        part
        for part in re.split(r"[，。！？；\n]", narration)
        if not re.search(r"仿佛|好[似像]|犹如|像是|如果|要是|没有|不会|明天", part)
    ]
    weather = next(
        (value for pattern, value in _WEATHER_CUES if any(re.search(pattern, c) for c in clauses)),
        "unknown",
    )
    time_of_day = "unknown"
    opening = []
    for paragraph in paragraphs:
        if paragraph.is_heading:
            continue
        if cue := narrative_time_cue(paragraph.text):
            if not opening:
                time_of_day = cue
            break
        opening.append(paragraph.text)
    if time_of_day == "unknown":
        opening_text = "\n".join(opening)
        for kw, val in _TIME_KEYWORDS:
            if kw in opening_text:
                time_of_day = val
                break
    moods: list[str] = []
    for kw, val in _MOOD_KEYWORDS:
        if kw in joined and val not in moods:
            moods.append(val)
        if len(moods) >= 2:
            break
    if not moods:
        moods = ["calm"]
    return timeline, time_of_day, weather, moods


def forward_time_gap(text: str) -> re.Match[str] | None:
    return _FORWARD_TIME_GAP.match(text.lstrip())


def _mention_index(entities: EntityTable):
    refs = CharacterRefs(entities.characters, [])
    names = sorted(
        (name for name, ids in refs.names.items() if ids - {"char_unknown", "char_crowd"}),
        key=lambda name: (-len(name), name),
    )
    unique = {name: cid for name in names if (cid := refs.unique(name))}
    pattern = re.compile("|".join(map(re.escape, names))) if names else None

    def mentioned(span: list[Paragraph]) -> list[str]:
        if pattern is None:
            return []
        return list(
            dict.fromkeys(
                cid
                for p in span
                for m in pattern.finditer(p.text)
                if (cid := refs.at_paragraph(m[0], p.id))
            )
        )

    return unique, mentioned


def _narration(document: SourceDocument) -> dict[str, list[str]]:
    text = defaultdict(list)
    for segment in document.segments:
        if segment.kind == "narration":
            text[segment.paragraph_id].append(segment.text)
    return text


def _fill_variants(
    scene: ScenePlan,
    span: list[Paragraph],
    characters: dict[str, EntityCharacter],
    narration: dict[str, list[str]],
    *,
    infer_states: bool,
) -> None:
    prose = "\n".join(line for p in span if not p.is_heading for line in narration.get(p.id, ()))
    for cid in scene.characters_present:
        ch = characters.get(cid)
        if not ch or len(ch.variants) <= 1 or cid in scene.character_variants:
            continue
        changes = outfit_changes(prose, [ch.display_name, *ch.aliases])
        if changes:
            variant = next(
                (v for v in ch.variants if outfit_key(v) == outfit_key(changes[-1])), None
            )
            if variant:
                scene.character_variants[cid] = variant
                continue
        if infer_states:
            relevant = "\n".join(
                p.text for p in span if any(n in p.text for n in [ch.display_name, *ch.aliases])
            )
            for state in character_states(relevant):
                if state in ch.variants:
                    scene.character_variants[cid] = state
                    break
        if cid not in scene.character_variants and AGE_MARKERS.keys() & ch.variants:
            names = "|".join(re.escape(n) for n in [ch.display_name, *ch.aliases] if n)
            for age, marker in AGE_MARKERS.items():
                if age in ch.variants and re.search(
                    rf"(?:{names})(?:今年|当时|已是|已到|正值|还是|才|已经|年仅)?(?:{marker})"
                    rf"|(?:{marker})(?:的)?(?:{names})",
                    prose,
                ):
                    scene.character_variants[cid] = age
                    break


def carry_outfits(scenes: list[ScenePlan], document: SourceDocument | None = None) -> None:
    order = {ch.id: i for i, ch in enumerate(document.chapters)} if document else {}
    previous = None
    looks = {}
    for scene in scenes:
        if (
            previous is None
            or (
                scene.chapter_id != previous.chapter_id
                and (not order or order[scene.chapter_id] != order[previous.chapter_id] + 1)
            )
            or scene.timeline != previous.timeline
            or scene.continuity != "continuous"
        ):
            looks.clear()
        for cid in scene.characters_present:
            if cid in scene.character_variants:
                vid = scene.character_variants[cid]
                if vid.startswith(("outfit_", "look_")):
                    looks[cid] = vid
                else:
                    looks.pop(cid, None)
            elif cid in looks:
                scene.character_variants[cid] = looks[cid]
        previous = scene


def carry_ages(scenes: list[ScenePlan], document: SourceDocument) -> None:
    """Only carry ages across contiguous present-day scenes, never into saved raw plans."""
    order = {ch.id: i for i, ch in enumerate(document.chapters)}
    ages = {}
    last = -1
    for scene in scenes:
        chapter = order[scene.chapter_id]
        if chapter > last + 1:
            ages.clear()
        last = chapter
        if scene.timeline != "present":
            continue
        for cid in scene.characters_present:
            if scene.character_variants.get(cid) in AGE_MARKERS:
                ages[cid] = scene.character_variants[cid]
            elif cid in ages:
                scene.character_variants.setdefault(cid, ages[cid])


def refresh_scene_cast(
    scenes: list[ScenePlan], document: SourceDocument, entities: EntityTable
) -> None:
    """Reconcile cached variants with the current cast before applying scene overrides."""
    characters = {c.id: c for c in entities.characters}
    for sc in scenes:
        if not sc.cast_from_mentions:
            sc.character_variants = {
                cid: variant
                for cid, variant in sc.character_variants.items()
                if (owner := characters.get(entities.id_redirects.get(cid, cid))) is None
                or variant in owner.variants
            }
    if not any(sc.cast_from_mentions for sc in scenes):
        return
    _, mentioned = _mention_index(entities)
    narration = _narration(document)
    positions = {p.id: i for i, p in enumerate(document.paragraphs)}
    for sc in scenes:
        if not sc.cast_from_mentions:
            continue
        start, end = positions[sc.start_paragraph], positions[sc.end_paragraph]
        span = document.paragraphs[start : end + 1]
        sc.characters_present = mentioned(span)
        sc.character_variants = {
            dest: variant
            for cid, variant in sc.character_variants.items()
            if (dest := entities.id_redirects.get(cid, cid)) in sc.characters_present
            and variant in characters[dest].variants
            and variant not in AGE_MARKERS
        }
        _fill_variants(sc, span, characters, narration, infer_states=True)


def plan_scenes(
    document: SourceDocument,
    entities: EntityTable,
    llm: LLMClient | None = None,
    cfg: S3Config | None = None,
    *,
    work_title: str = "",
    story_brief: str = "",
    preceding_scene: dict[str, str] | None = None,
    known_locations: list[EntityLocation] | None = None,
    vocab: Vocab | None = None,
    issues: list[Issue] | None = None,
    on_progress: Callable[[int], None] | None = None,
    on_review: Callable[[int], None] | None = None,
) -> ScenePlanDocument:
    """运行 S3 场景切分并返回经程序强校验后的 ``ScenePlanDocument``。"""
    config = cfg or S3Config()
    voc = vocab or load_vocab()
    sink = issues if issues is not None else []
    paragraphs = document.paragraphs
    if not paragraphs:
        return ScenePlanDocument(scenes=[])

    char_by_id = {character.id: character for character in entities.characters}
    unique_names, mentioned_characters = _mention_index(entities)
    char_name_to_id = {
        **unique_names,
        **{cid: cid for cid in char_by_id if cid not in ("char_unknown", "char_crowd")},
    }
    if "char_narrator_self" in char_by_id:
        char_name_to_id["我"] = "char_narrator_self"

    raw_items: list[_LLMSceneItem] = []
    overlap_openings: set[int] = set()
    used_llm = False

    uncovered = set(range(len(paragraphs)))
    if llm is not None:
        prompt = load_prompt("s3_scenes", config.prompt_version)
        locations = entities.locations if known_locations is None else known_locations
        if on_progress:
            on_progress(0)
        size = max(1, config.window_paragraphs)
        step = max(1, size - max(0, config.overlap_paragraphs))
        windows = []
        start = 0
        for stop, paragraph in enumerate(paragraphs, 1):
            if stop < len(paragraphs) and paragraphs[stop].chapter_id == paragraph.chapter_id:
                continue
            while start + size < stop:
                windows.append((start, start + size))
                start += step
            windows.append((start, stop))
            start = stop

        def request(bounds: tuple[int, int]):
            start, stop = bounds
            win = paragraphs[start:stop]
            window_text = "\n".join(p.text for p in win)
            local_chars = [char_by_id[cid] for cid in mentioned_characters(win)]
            variant_hints = [
                f"{c.display_name}({','.join(v for v in c.variants if v != 'default')})"
                for c in local_chars
                if len(c.variants) > 1
            ]
            rendered = prompt.render(
                work_title=work_title or document.source_name,
                characters=[c.display_name for c in local_chars],
                character_variant_hints=variant_hints,
                locations=[
                    loc.display_name
                    for loc in locations
                    if any(
                        name and name in window_text for name in (loc.display_name, *loc.aliases)
                    )
                ],
                prev_scene_context=preceding_scene if not start else None,
                preceding_text=paragraphs[start - 1].text[-360:] if start else "",
                paragraphs=[
                    {
                        "id": p.id,
                        "chapter_id": p.chapter_id or "ch_0001",
                        "summary": p.text
                        if len(p.text) <= 1400
                        else f"{p.text[:900]}…{p.text[-500:]}",
                    }
                    for p in win
                ],
            )
            if story_brief:
                rendered.user += "\n\n" + story_brief_context(story_brief)

            # Validate source addresses before the client caches a syntactically valid reply.
            class WindowResponse(_S3LLMResponse):
                @model_validator(mode="after")
                def check_source(self):
                    _validate_window(self, win)
                    return self

            try:
                res = llm.complete(rendered, WindowResponse, sampling=Sampling(temperature=0.0))
                if not isinstance(res.parsed, WindowResponse):
                    _validate_window(res.parsed, win)
                return _window_scenes(res.parsed, win)
            except (LLMOutputInvalid, LLMTransportError, ContextOverflow) as error:
                return Issue(
                    level="warning",
                    code="S3_FALLBACK",
                    message=f"分场窗口 {win[0].id}–{win[-1].id} 局部回退：{error}",
                    location=win[0].id,
                )

        for (start, stop), result in zip(
            windows, ordered_windows(llm, windows, request), strict=True
        ):
            if isinstance(result, Issue):
                sink.append(result)
            else:
                if start not in uncovered:
                    overlap_openings.add(start)
                raw_items.extend(result)
                uncovered.difference_update(range(start, stop))
            if on_progress:
                on_progress(stop)
        used_llm = bool(raw_items)

    if uncovered:
        step_len = max(1, config.min_paragraphs, config.fallback_scene_paragraphs)
        titles = {chapter.id: chapter.title for chapter in document.chapters}
        for start in sorted(uncovered):
            if (
                start
                and start - 1 in uncovered
                and paragraphs[start - 1].chapter_id == paragraphs[start].chapter_id
            ):
                continue
            end = start + 1
            while end in uncovered and paragraphs[end].chapter_id == paragraphs[start].chapter_id:
                end += 1
            for offset in range(start, end, step_len):
                sub_paras = paragraphs[offset : min(end, offset + step_len)]
                timeline, tod, weather, moods = _infer_env_from_paragraphs(sub_paras)
                first_line = sub_paras[0].text.strip()
                for ch in "，。！？；：":
                    first_line = first_line.split(ch)[0]
                title = (first_line[:14] or titles.get(sub_paras[0].chapter_id) or "场景").strip()[
                    :16
                ]
                raw_items.append(
                    _LLMSceneItem(
                        start_paragraph=sub_paras[0].id,
                        continuity="continuous" if offset > start else "location_change",
                        title=title,
                        location=entities.locations[0].display_name if entities.locations else None,
                        timeline=timeline,
                        time_of_day=tod,
                        weather=weather,
                        mood=moods,
                    )
                )

    # 程序校验 1–7：对齐段落下标、强制章节首段为场景起点、合并过短场景、约束词表
    pid_to_idx = {p.id: i for i, p in enumerate(paragraphs)}
    by_start_idx: dict[int, _LLMSceneItem] = {}
    grounded: set[int] = set()
    for item in raw_items:
        if item.start_paragraph in pid_to_idx:
            idx = pid_to_idx[item.start_paragraph]
            if idx in grounded:
                # A previous window already proposed this cut independently.
                overlap_openings.discard(idx)
            else:
                by_start_idx[idx] = item
                if (
                    used_llm
                    and item.evidence_text.strip()
                    and item.evidence_text in paragraphs[idx].text
                ):
                    grounded.add(idx)

    if used_llm and llm is not None:
        review = read_continuity(
            paragraphs,
            [c.display_name for c in entities.characters],
            llm,
            sink,
            story_brief=story_brief,
            on_progress=on_review,
        )
        for frame in review:
            start_idx = pid_to_idx[f"p_{frame.first:06d}"]
            end_idx = pid_to_idx[f"p_{frame.last:06d}"]
            if start_idx not in by_start_idx and frame.change != "continue":
                by_start_idx[start_idx] = _LLMSceneItem(
                    start_paragraph=paragraphs[start_idx].id,
                    title=frame.place or frame.evidence,
                    scope="shot",
                    continuity={
                        "time": "timeline_shift",
                        "place": "location_change",
                        "cast": "continuous",
                    }[frame.change],
                )
            previous_shot = None
            for i in range(start_idx, end_idx + 1):
                if i not in by_start_idx:
                    continue
                shot = by_start_idx[i]
                facts = {
                    "timeline": {
                        "now": "present",
                        "remembered": "flashback",
                        "imagined": "imagined",
                    }[frame.time],
                    "characters_present": frame.cast,
                }
                if frame.place:
                    facts["location"] = frame.place
                if i == start_idx:
                    facts["evidence_text"] = frame.evidence
                    grounded.add(i)
                elif (
                    previous_shot
                    and "continuity" not in shot.model_fields_set
                    and shot.scope != "shot"
                    and frame.place
                    and shot.location
                    and shot.location == previous_shot.location
                    and shot.timeline == previous_shot.timeline
                    and shot.time_of_day == previous_shot.time_of_day
                    and shot.weather == previous_shot.weather
                    and not forward_time_gap(paragraphs[i].text)
                ):
                    # A missing field defaults to location_change. Do not invent a
                    # move inside a verified unbroken frame at the same location.
                    facts["continuity"] = "continuous"
                by_start_idx[i] = shot.model_copy(update=facts)
                previous_shot = shot

    # 强制全文第一段与每个章节首段为场景边界
    by_start_idx.setdefault(
        0,
        _LLMSceneItem(
            start_paragraph=paragraphs[0].id,
            title=(work_title or "开篇")[:16],
        ),
    )
    for chap in document.chapters:
        if chap.paragraph_ids:
            first_pid = chap.paragraph_ids[0]
            if first_pid in pid_to_idx:
                c_idx = pid_to_idx[first_pid]
                by_start_idx.setdefault(
                    c_idx,
                    _LLMSceneItem(
                        start_paragraph=first_pid,
                        title=(chap.title or f"章节 {chap.id}")[:16],
                    ),
                )

    chapter_starts = {
        pid_to_idx[chap.paragraph_ids[0]]
        for chap in document.chapters
        if chap.paragraph_ids and chap.paragraph_ids[0] in pid_to_idx
    }

    narration = _narration(document)
    exempt_single_para_indices: set[int] = set()
    names = [
        name
        for name, cid in unique_names.items()
        if any(v.startswith("outfit_") for v in char_by_id[cid].variants)
    ]
    if names:
        for i, p in enumerate(paragraphs):
            if not i or p.is_heading or paragraphs[i - 1].is_heading:
                continue
            if any(outfit_changes(line, names) for line in narration.get(p.id, ())):
                exempt_single_para_indices.add(i)
                if not used_llm:
                    by_start_idx.setdefault(
                        i,
                        _LLMSceneItem(
                            start_paragraph=p.id,
                            title=p.text[:16],
                            continuity="continuous",
                            scope="shot",
                        ),
                    )
    # Offline mode recognizes explicit temporal cues. A live director supplies its own cuts.
    if not used_llm:
        timeline = "present"
        for i, paragraph in enumerate(paragraphs):
            text = paragraph.text.strip()
            if i in chapter_starts:
                timeline = "present"
            old_timeline = timeline
            if _RESUME_FRAME.search(text):
                timeline = "present"
            elif _OPEN_MEMORY.search(text):
                timeline = "flashback"
            if timeline != old_timeline or _CALENDAR_CUT.match(text):
                exempt_single_para_indices.add(i)
                item = by_start_idx.get(i) or _LLMSceneItem(
                    start_paragraph=paragraph.id, title=text[:16], scope="shot"
                )
                by_start_idx[i] = item.model_copy(
                    update={
                        "continuity": "timeline_shift" if timeline != old_timeline else "time_jump",
                    }
                )
            if i in by_start_idx:
                by_start_idx[i] = by_start_idx[i].model_copy(update={"timeline": timeline})

    continued_quotes = {seg.paragraph_id for seg in document.segments if seg.continues_from}
    current = by_start_idx[0]
    for idx, paragraph in enumerate(paragraphs[1:], start=1):
        proposed = by_start_idx.get(idx)
        if proposed is not None:
            current = proposed
        if (
            used_llm
            or not forward_time_gap(paragraph.text)
            or paragraph.is_heading
            or paragraphs[idx - 1].is_heading
            or paragraph.id in continued_quotes
            or current.timeline != "present"
        ):
            continue
        exempt_single_para_indices.add(idx)
        current = (
            proposed.model_copy(update={"continuity": "time_jump"})
            if proposed is not None
            else _LLMSceneItem(
                start_paragraph=paragraph.id,
                title=paragraph.text.strip()[:16],
                location=current.location,
                continuity="time_jump",
            )
        )
        by_start_idx[idx] = current

    sorted_indices = sorted(by_start_idx.keys())
    filtered_indices: list[int] = []
    for idx in sorted_indices:
        if not filtered_indices:
            filtered_indices.append(idx)
            continue
        prev_idx = filtered_indices[-1]
        is_exempt = (
            idx in chapter_starts
            or (idx in uncovered) != (prev_idx in uncovered)
            or idx in grounded
            or prev_idx in grounded
            or by_start_idx[idx].timeline != by_start_idx[prev_idx].timeline
            or idx in exempt_single_para_indices
            or prev_idx in exempt_single_para_indices
        )
        if not is_exempt and (idx - prev_idx) < config.min_paragraphs:
            continue
        filtered_indices.append(idx)

    # 构建地点名称 -> location_id 映射（支持人物别名+宅邸归一化）
    char_alias_to_canon = {name: char_by_id[cid].display_name for name, cid in unique_names.items()}

    loc_name_to_id: dict[str, str] = {}
    taken_loc_ids: set[str] = {loc.id for loc in entities.locations}
    for loc in entities.locations:
        loc_name_to_id[loc.display_name] = loc.id
        loc_name_to_id[_normalize_location_core(loc.display_name, char_alias_to_canon)] = loc.id
        for alias in loc.aliases:
            loc_name_to_id[alias] = loc.id
            loc_name_to_id[_normalize_location_core(alias, char_alias_to_canon)] = loc.id
    default_loc_id = entities.locations[0].id if entities.locations else None

    scenes: list[ScenePlan] = []
    for pos, start_idx in enumerate(filtered_indices):
        end_idx = (
            filtered_indices[pos + 1] - 1
            if pos + 1 < len(filtered_indices)
            else len(paragraphs) - 1
        )
        raw_sc = by_start_idx[start_idx]
        span_paras = paragraphs[start_idx : end_idx + 1]
        inf_timeline, inf_tod, inf_weather, inf_moods = _infer_env_from_paragraphs(span_paras)

        timeline = raw_sc.timeline if raw_sc.timeline in voc.timelines else inf_timeline

        tod = (
            raw_sc.time_of_day
            if raw_sc.time_of_day in voc.time_of_day and raw_sc.time_of_day != "unknown"
            else inf_tod
        )
        weather = (
            raw_sc.weather
            if raw_sc.weather in voc.weather and raw_sc.weather != "unknown"
            else inf_weather
        )
        moods = [m for m in raw_sc.mood if m in voc.moods][:2] or inf_moods

        loc_id = default_loc_id
        if raw_sc.location:
            norm_loc = _normalize_location_core(raw_sc.location, char_alias_to_canon)
            if raw_sc.location in loc_name_to_id:
                loc_id = loc_name_to_id[raw_sc.location]
            elif norm_loc in loc_name_to_id:
                loc_id = loc_name_to_id[norm_loc]
            else:
                new_lid = location_id(norm_loc, taken_loc_ids)
                taken_loc_ids.add(new_lid)
                loc_name_to_id[raw_sc.location] = new_lid
                loc_name_to_id[norm_loc] = new_lid
                entities.locations.append(
                    EntityLocation(
                        id=new_lid,
                        display_name=norm_loc,
                        aliases=[raw_sc.location] if raw_sc.location != norm_loc else [],
                        description="S3 新增场景地点",
                        needs_review=True,
                    )
                )
                loc_id = new_lid

        span_text = "\n".join(p.text for p in span_paras)
        present_chars: list[str] = []
        char_variants: dict[str, str] = {}
        if used_llm and raw_sc.characters_present:
            for raw_cname in raw_sc.characters_present:
                cid = char_name_to_id.get(raw_cname.strip())
                if not cid or cid in present_chars:
                    continue
                present_chars.append(cid)
            if (
                start_idx not in grounded
                and "char_narrator_self" in char_by_id
                and "char_narrator_self" not in present_chars
                and "我" in span_text
                and timeline == "present"
            ):
                present_chars.insert(0, "char_narrator_self")

        from_mentions = not present_chars and start_idx not in grounded
        if from_mentions:
            present_chars = mentioned_characters(span_paras)

        for raw_cname, raw_var in (raw_sc.character_variants or {}).items():
            cid = char_name_to_id.get(raw_cname.strip())
            if cid and cid in present_chars:
                for variant in char_by_id[cid].variants:
                    if outfit_key(variant) == outfit_key(raw_var):
                        char_variants[cid] = variant
                        break

        chap_id = span_paras[0].chapter_id or (
            document.chapters[0].id if document.chapters else "ch_0001"
        )
        valid_cont = ("location_change", "time_jump", "timeline_shift", "continuous")
        cont_val = raw_sc.continuity if raw_sc.continuity in valid_cont else "location_change"
        if start_idx in overlap_openings and cont_val in ("continuous", "location_change"):
            # A window opening is mandatory. Compare resolved places after continuity review.
            previous_location = scenes[-1].location_id
            if not raw_sc.location:
                loc_id = previous_location
            cont_val = "continuous" if loc_id == previous_location else "location_change"
        if not scenes and timeline != "present":
            cont_val = "timeline_shift"
        scenes.append(
            ScenePlan(
                scene_key=span_paras[0].id,
                scope=raw_sc.scope,
                boundary_evidence=raw_sc.evidence_text if start_idx in grounded else "",
                chapter_id=chap_id,
                start_paragraph=span_paras[0].id,
                end_paragraph=span_paras[-1].id,
                title=(raw_sc.title or "场景")[:16],
                location_id=loc_id,
                timeline=timeline,
                continuity=cont_val,  # type: ignore[arg-type]
                time_of_day=tod,
                weather=weather,
                mood=moods,
                characters_present=present_chars,
                cast_from_mentions=from_mentions,
                character_variants=char_variants,
                needs_review=start_idx in uncovered,
            )
        )

    reconcile_timelines(scenes)
    merged_scenes: list[ScenePlan] = []
    for sc in scenes:
        if not merged_scenes or (used_llm and sc.continuity != "continuous"):
            merged_scenes.append(sc)
            continue
        prev = merged_scenes[-1]
        sc_start_idx = pid_to_idx.get(sc.start_paragraph, 0)
        sc_end_idx = pid_to_idx.get(sc.end_paragraph, sc_start_idx)
        sc_para_count = sc_end_idx - sc_start_idx + 1
        same_context = (
            sc.needs_review == prev.needs_review
            and sc.chapter_id == prev.chapter_id
            and sc.timeline == prev.timeline
            and sc.location_id == prev.location_id
            and sc_start_idx not in chapter_starts
            and sc_start_idx not in exempt_single_para_indices
        )
        is_subset_cast = set(sc.characters_present).issubset(set(prev.characters_present))
        if (
            sc.boundary_evidence and set(sc.characters_present) != set(prev.characters_present)
        ) or any(
            vid.startswith("outfit_") or vid == "default" for vid in sc.character_variants.values()
        ):
            merged_scenes.append(sc)
            continue
        if same_context and (
            used_llm or (sc.continuity != "time_jump" and (sc_para_count <= 2 or is_subset_cast))
        ):
            combined_present = list(
                dict.fromkeys([*prev.characters_present, *sc.characters_present])
            )
            combined_variants = {**prev.character_variants, **sc.character_variants}
            merged_scenes[-1] = prev.model_copy(
                update={
                    "end_paragraph": sc.end_paragraph,
                    "characters_present": combined_present,
                    "cast_from_mentions": prev.cast_from_mentions and sc.cast_from_mentions,
                    "character_variants": combined_variants,
                }
            )
        else:
            merged_scenes.append(sc)

    # 为合并后的每个场景补齐角色年龄/境遇阶段变体映射
    for sc in merged_scenes:
        s_idx = pid_to_idx.get(sc.start_paragraph, 0)
        e_idx = pid_to_idx.get(sc.end_paragraph, s_idx)
        _fill_variants(
            sc, paragraphs[s_idx : e_idx + 1], char_by_id, narration, infer_states=not used_llm
        )

    return ScenePlanDocument(scenes=merged_scenes)
