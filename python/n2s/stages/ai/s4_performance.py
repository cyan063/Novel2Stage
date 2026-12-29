"""S4 演出组装。只消费已锁定的发言和窗口建议，不发起模型请求。"""

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from n2s.core.entrance import grounded_phases
from n2s.core.models_internal import (
    BondChange,
    EntityCharacter,
    SceneAnnotationsDocument,
    Segment,
    SegmentAnnotation,
    StageEvent,
)
from n2s.core.vocab import Vocab
from n2s.ingest.cues import PRONOUN_STOPWORDS
from n2s.stages.ai.quote_roles import REPORTED
from n2s.stages.ai.s4_context import AnnotationScope, CharacterRefs

BlockLabel = Literal["dialogue", "thought", "narration"]


class _TimeCue(BaseModel):
    evidence_text: str
    period: str


class AnnotationItem(BaseModel):
    segment_id: str
    block_type: BlockLabel
    speaker: str | None = None
    actor: str | None = None
    target: str | None = None
    bond_change: BondChange | None = None
    time_changes: list[_TimeCue] = Field(default_factory=list)
    with_character: str | None = None
    staging_events: list[StageEvent] = Field(default_factory=list)
    referred_as: str | None = None
    expression: str | None = None
    action: str = "none"
    action_evidence: str | None = None
    action_intensity: Literal["restrained", "normal", "strong"] = "normal"
    stillness_evidence: str | None = None
    presence: Literal["on_stage", "silhouette", "offscreen", "exit"] | None = None
    delivery: str = "normal"
    event_summary: str | None = None
    self_confidence: float = Field(default=0.5, ge=0.0, le=1.0)


@dataclass(frozen=True)
class PerformanceSuggestion:
    """模型建议和该窗口实际看到的角色、原文一起流转。"""

    item: AnnotationItem
    candidates: frozenset[str] | None = None
    source: tuple[str, ...] | None = None

    def resolve(self, raw: str | None, refs: CharacterRefs) -> str | None:
        name = (raw or "").strip()
        cid = name if name in refs.characters else refs.unique(name)
        if (
            self.candidates is None
            or cid in self.candidates
            or cid in ("char_unknown", "char_crowd", "char_narrator_self")
        ):
            return cid
        return None


_VISIBLE_SUBJECT = re.compile(
    r"(?:^|[，。！？；：])(?P<subject>[\u4e00-\u9fff]{1,6}?)"
    r"(?:是)?(?:正(?:在)?|忽然|慢慢|已经|这时|轻轻|猛地)?"
    r"(?:(?:这|那|当|次)一?(?:夜|天|日|晚|时))?"
    r"(?:走进|走出|走到|站在|站起|坐在|坐下|推门|进门|跑进|回到|转过身|推开门)"
)


_EXPR_KEYWORDS: list[tuple[str, str]] = [
    ("怦然心动", "affection"),
    ("含情脉脉", "affection"),
    ("苦笑", "bitter"),
    ("凄凉", "bitter"),
    ("欢喜", "happy"),
    ("笑", "happy"),
    ("悲", "sad"),
    ("哭", "sad"),
    ("泪", "sad"),
    ("怒", "angry"),
    ("喝道", "angry"),
    ("吃惊", "surprised"),
    ("惊异", "surprised"),
    ("惶恐", "afraid"),
    ("惧", "afraid"),
    ("涨红了脸", "awkward"),
    ("局促", "awkward"),
    ("不安", "awkward"),
    ("阴沉", "gloomy"),
    ("严厉", "serious"),
    ("恭敬", "serious"),
    ("疑惑", "doubt"),
    ("想", "thinking"),
    ("得意", "proud"),
]

_ACTION_KEYWORDS: list[tuple[str, str]] = [
    ("点头", "nod"),
    ("摇头", "shake_head"),
    ("鞠躬", "bow"),
    ("恭敬", "bow"),
    ("作揖", "bow"),
    ("上前", "step_forward"),
    ("走近", "step_forward"),
    ("后退", "step_back"),
    ("退后", "step_back"),
    ("转身", "turn_away"),
    ("发抖", "tremble"),
    ("打颤", "tremble"),
    ("跳", "jump"),
    ("跌倒", "fall"),
    ("递", "give"),
    ("排出", "give"),
    ("接过", "take"),
    ("坐", "sit"),
    ("站住", "stand"),
    ("站起", "stand"),
    ("走进", "enter"),
    ("走入", "enter"),
    ("进门", "enter"),
    ("进来", "enter"),
    ("冲进", "rush_in"),
    ("闯进", "rush_in"),
    ("奔入", "rush_in"),
    ("离开", "leave"),
    ("走出", "leave"),
    ("离去", "leave"),
    ("去了", "leave"),
    ("逃走", "flee"),
    ("奔逃", "flee"),
    ("逃跑", "flee"),
    ("看", "look"),
    ("望", "look"),
]

_OFFSCREEN_KEYWORDS: tuple[str, ...] = ("门外", "窗外", "院外", "屋外", "墙外", "远处传来")
_EXIT_KEYWORDS: tuple[str, ...] = (
    "走出",
    "离开",
    "离去",
    "拂袖而去",
    "逃走",
    "奔逃",
    "倒下",
    "气绝",
    "毙命",
)


def _infer_presence(text: str) -> Literal["on_stage", "offscreen", "exit"]:
    if any(kw in text for kw in _EXIT_KEYWORDS):
        return "exit"
    if any(kw in text for kw in _OFFSCREEN_KEYWORDS):
        return "offscreen"
    return "on_stage"


def _infer_expression(text: str, default: str = "neutral") -> str:
    for kw, expr in _EXPR_KEYWORDS:
        if kw in text:
            return expr
    return default


def _infer_action(text: str) -> str:
    for kw, act in _ACTION_KEYWORDS:
        if kw in text:
            return act
    return "none"


def _infer_delivery(text: str) -> str:
    if "……" in text or "——" in text:
        return "hesitant"
    if "！" in text and len(text) <= 16:
        return "shout"
    return "normal"


def _only_names_a_place_owner(character: EntityCharacter, excerpt: str) -> bool:
    names = [n for n in (character.display_name, *character.aliases) if n and n in excerpt]
    if not names:
        return False
    pattern = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    remainder, removed = re.subn(
        rf"(?:{pattern})的(?:宅子|住所|房间|住处|家中|书房|故居|老宅)", "", excerpt
    )
    return bool(removed) and not any(n in remainder for n in names)


def _resolve_events(
    suggestion: PerformanceSuggestion,
    seg: Segment,
    ann: SegmentAnnotation,
    refs: CharacterRefs,
    voc: Vocab,
) -> list[StageEvent]:
    events = suggestion.item.staging_events
    primary = ann.speaker if ann.block_type in ("dialogue", "thought") else ann.actor
    evidence = ann.action_evidence
    motion = None
    if ann.action in {"enter", "rush_in"} and ann.presence == "on_stage":
        motion = "enter"
    elif (
        ann.presence == "exit"
        and ann.action in {"leave", "flee", "none"}
        and suggestion.item.presence in (None, "exit")
    ):
        motion = "exit"
    resolved: list[StageEvent] = []
    for event in events:
        subjects = [suggestion.resolve(ref, refs) for ref in event.subjects]
        anchors = [suggestion.resolve(ref, refs) for ref in event.anchors]
        if any(ref in (None, "char_unknown", "char_crowd") for ref in subjects + anchors):
            continue
        subject_ids = list(dict.fromkeys(ref for ref in subjects if ref is not None))
        anchor_ids = list(dict.fromkeys(ref for ref in anchors if ref is not None))
        if (
            event.kind == motion
            and event.evidence_text is None
            and (event.at_sentence is None or motion == "exit")
            and subject_ids == [primary]
            and evidence
            and evidence.strip()
            and seg.text.find(evidence) == seg.text.rfind(evidence)
            and sum(e.kind == motion for e in events) == 1
        ):
            for i, sentence in enumerate(seg.sentences):
                if evidence in sentence.text and event.at_sentence in (None, i):
                    event = event.model_copy(update={"at_sentence": i, "evidence_text": evidence})
                    break
        if event.at_sentence is not None or event.evidence_text is not None:
            index = event.at_sentence
            if (
                event.kind == "offscreen"
                or index is None
                or not 0 <= index < len(seg.sentences)
                or not (event.evidence_text or "").strip()
                or event.evidence_text not in seg.sentences[index].text
            ):
                continue
        if event.evidence_text and any(
            _only_names_a_place_owner(refs.characters[cid], event.evidence_text)
            for cid in subject_ids
        ):
            continue
        if set(subject_ids).intersection(anchor_ids):
            continue
        if event.entry_expression is not None and event.entry_expression not in voc.expressions:
            event = event.model_copy(update={"entry_expression": None})
        if (
            event.kind == "place"
            and event.origin is not None
            and ann.action in {"enter", "rush_in"}
            and subject_ids == [ann.actor]
            and event.at_sentence is not None
            and len(
                [e for e in events if e.kind in ("enter", "place") and e.subjects == event.subjects]
            )
            == 1
        ):
            event = event.model_copy(update={"kind": "enter"})
        if event.phases:
            sentence = (
                seg.sentences[event.at_sentence].text if event.at_sentence is not None else ""
            )
            if event.kind != "enter" or not grounded_phases(event.phases, sentence):
                event = event.model_copy(update={"phases": []})
        if event.departure and (
            event.kind != "exit"
            or not grounded_phases(event.departure.phases, event.evidence_text or "")
        ):
            event = event.model_copy(update={"departure": None})
        if event.portal and (
            event.kind not in ("enter", "exit") or event.portal not in (event.evidence_text or "")
        ):
            event = event.model_copy(update={"portal": None})
        if event.distance is not None and (
            event.kind != "move" or len(anchor_ids) != 1 or event.x is not None
        ):
            event = event.model_copy(update={"distance": None})
        if (
            not event.evidence_text
            or len(subject_ids) != 1
            or event.kind not in ("place", "enter", "move")
        ):
            event = event.model_copy(
                update={"x": None, "distance": None, "depth": None, "duration_ms": None}
            )
        resolved.append(event.model_copy(update={"subjects": subject_ids, "anchors": anchor_ids}))
    return _remove_early_placements(resolved)


def _remove_early_placements(events: list[StageEvent]) -> list[StageEvent]:
    """同句登场优先于站位。角色稍后才进场时，只有存在离场证据才保留预站位。"""
    entries: dict[str, set[int]] = {}
    departures = set()
    for event in events:
        if event.kind == "enter" and event.at_sentence is not None:
            for cid in event.subjects:
                entries.setdefault(cid, set()).add(event.at_sentence)
        elif event.kind in ("exit", "offscreen"):
            departures.update(event.subjects)
    result = []
    for event in events:
        index = event.at_sentence
        if event.kind == "place" and index is not None:
            remaining = [
                cid
                for cid in event.subjects
                if cid not in entries
                or (index not in entries[cid] and (cid in departures or max(entries[cid]) < index))
            ]
            if not remaining:
                continue
            event = event.model_copy(update={"subjects": remaining})
        result.append(event)
    return result


def _visible_subjects(seg: Segment, refs: CharacterRefs) -> list[StageEvent]:
    events = []
    for i, sentence in enumerate(seg.sentences):
        for match in _VISIBLE_SUBJECT.finditer(sentence.text):
            name = match["subject"]
            candidates = [
                role
                for alias in refs.mentions(name)
                if name.endswith(alias) and (role := refs.at_paragraph(alias, seg.paragraph_id))
            ]
            if name.endswith("我") and "char_narrator_self" in refs.characters:
                candidates = ["char_narrator_self"]
            if len(set(candidates)) == 1:
                events.append(
                    StageEvent(
                        kind="place",
                        subjects=[candidates[0]],
                        at_sentence=i,
                        evidence_text=match.group(),
                    )
                )
    return events


def _joint_exit(seg: Segment, actor: str, refs: CharacterRefs) -> StageEvent | None:
    for i, sentence in enumerate(seg.sentences):
        for clause in re.split("[，,。！？；]", sentence.text):
            shared = re.search(r"一起|一同|一道|结伴|并肩", clause)
            if not shared or _infer_action(clause[shared.end() :]) not in ("leave", "flee"):
                continue
            prefix = clause[: shared.start()]
            names = refs.mentions(prefix)
            if len(names) < 2 or not prefix.startswith(names[0]) or not prefix.endswith(names[-1]):
                continue
            if not all(any(join + name in prefix for join in "和与同跟、") for name in names[1:]):
                continue
            if re.search("没|不|别|未|拒绝|想|打算|约定|准备|希望|如果|独自|分别", clause):
                continue
            people = [refs.at_paragraph(name, seg.paragraph_id) for name in names]
            if people[0] == actor and all(people) and len(set(people)) == len(people):
                return StageEvent(kind="exit", subjects=people, at_sentence=i, evidence_text=clause)
    return None


def _stage_opening(
    ann: SegmentAnnotation, seg: Segment, refs: CharacterRefs, raw: AnnotationItem | None
) -> None:
    # A segment-wide mention cannot place a portrait before its first visible action.
    ann.stage_from_events = True
    ann.staging_events = [
        e
        for e in ann.staging_events
        if e.kind not in ("place", "enter") or e.at_sentence is not None
    ]
    if not ann.staging_events and raw is None:
        ann.staging_events = _visible_subjects(seg, refs)
    if ann.actor is None:
        ann.actor = next(
            (
                cid
                for event in ann.staging_events
                if event.kind in ("place", "enter", "move", "swap")
                for cid in event.subjects
            ),
            None,
        )


def _narration_actor(seg: Segment, refs: CharacterRefs) -> str | None:
    # Most mentions wins. Dict insertion order breaks ties by first appearance.
    counts: dict[str, int] = {}
    for name in refs.mentions(seg.text):
        if cid := refs.at_paragraph(name, seg.paragraph_id):
            counts[cid] = counts.get(cid, 0) + 1
    return max(counts, key=counts.get, default=None)


def _participants(
    ann: SegmentAnnotation,
    seg: Segment,
    suggestion: PerformanceSuggestion | None,
    refs: CharacterRefs,
    recent: list[str],
) -> None:
    if ann.block_type == "narration":
        if suggestion:
            actor = suggestion.resolve(suggestion.item.actor, refs)
            if actor not in ("char_unknown", "char_crowd"):
                ann.actor = actor
        else:
            ann.actor = _narration_actor(seg, refs)
    subject = ann.speaker or ann.actor
    if subject and subject not in ("char_unknown", "char_crowd"):
        if not recent or recent[-1] != subject:
            recent[:] = [*recent[-1:], subject]
        if not suggestion and len(recent) == 2:
            ann.target = recent[0]
    if not suggestion:
        return
    item = suggestion.item
    target = suggestion.resolve(item.target, refs)
    companion = suggestion.resolve(item.with_character, refs)
    ann.target = target if target != subject else None
    ann.with_character = companion if companion != subject else None
    if (
        ann.speaker
        and ann.target
        and ann.block_type == item.block_type == "dialogue"
        and item.self_confidence >= 0.85
        and ann.speaker == suggestion.resolve(item.speaker, refs)
    ):
        ann.bond_change = item.bond_change

    name = (item.referred_as or "").strip()
    if not name or name in PRONOUN_STOPWORDS or ann.speaker == "char_unknown":
        return
    # A spoken name may refer to the addressee. Only accept the speaker's own attested alias.
    if ann.speaker and (
        refs.unique(name) != ann.speaker
        or not any(c.mention_text == name for c in seg.attribution_cues)
    ):
        return
    if suggestion.source is not None and not any(name in line for line in suggestion.source):
        return
    character = refs.characters.get(subject or "")
    if not character or name != character.display_name:
        ann.referred_as = name
        if ann.speaker and not ann.display_name_override:
            ann.display_name_override = name


def _acting(
    ann: SegmentAnnotation,
    seg: Segment,
    text: str,
    raw: AnnotationItem | None,
    voc: Vocab,
    refs: CharacterRefs,
) -> None:
    expression = raw.expression if raw else _infer_expression(text)
    action = raw.action if raw else _infer_action(text)
    delivery = raw.delivery if raw else _infer_delivery(seg.text)
    ann.expression = expression if expression in voc.expressions else "neutral"
    ann.action = action if action in voc.actions else "none"
    if ann.speaker and delivery in voc.deliveries:
        ann.delivery = delivery
    if ann.action in ("leave", "flee"):
        ann.presence = "exit"
    elif raw:
        ann.presence = raw.presence or "on_stage"
    else:
        if ann.actor and len(seg.sentences) > 1:
            text = " ".join(
                s.text
                for s in seg.sentences
                if any(
                    refs.at_paragraph(n, seg.paragraph_id) == ann.actor
                    for n in refs.mentions(s.text)
                )
            )
        ann.presence = _infer_presence(text)
    if not raw:
        if ann.actor and ann.action != "none":
            ann.event_summary = seg.text[:20]
        return

    ann.event_summary = (raw.event_summary or "").strip()[:20] or None
    ann.action_intensity = raw.action_intensity
    stillness, evidence = raw.stillness_evidence, raw.action_evidence
    if stillness and seg.text.count(stillness) == 1:
        ann.stillness_evidence = stillness
        if evidence and (stillness in evidence or evidence in stillness):
            ann.action = "none"
    exit_only = raw.presence == "exit" and raw.action == "none" and not ann.stillness_evidence
    if (ann.action != "none" or exit_only) and evidence and evidence in seg.text:
        ann.action_evidence = evidence


def assemble_annotations(
    scope: AnnotationScope,
    refs: CharacterRefs,
    locked: dict[str, SegmentAnnotation],
    suggestions: dict[str, PerformanceSuggestion],
    voc: Vocab,
) -> SceneAnnotationsDocument:
    paragraphs = {p.id: p for p in scope.document.paragraphs}
    segments = scope.document.segments
    annotations: list[SegmentAnnotation] = []
    recent: list[str] = []
    current_scene = None
    for idx, seg in enumerate(segments):
        if scope.output_ids is not None and seg.id not in scope.output_ids:
            continue
        paragraph = paragraphs[seg.paragraph_id]
        scene = scope.scenes.get(paragraph.id)
        key = paragraph.chapter_id, scene.scene_key if scene else None
        if scope.scoped and key != current_scene:
            recent.clear()
            current_scene = key
        if not scope.requested(seg.id):
            recent.clear()
            if seg.id in scope.previous:
                annotations.append(scope.previous[seg.id].model_copy(deep=True))
                continue
        if paragraph.is_heading and seg.kind == "narration":
            annotations.append(
                SegmentAnnotation(segment_id=seg.id, block_type="title", evidence="heading")
            )
            continue

        ann = (
            locked[seg.id].model_copy()
            if seg.kind == "quote"
            else SegmentAnnotation(segment_id=seg.id, confidence=0.85)
        )
        annotations.append(ann)
        if ann.block_type == "thought":
            # An imagined action or listener must not change who is on stage.
            if ann.speaker not in (None, "char_unknown") and "thinking" in voc.expressions:
                ann.expression = "thinking"
            recent.clear()
            continue
        if ann.evidence == "quoted_mention":
            continue
        suggestion = suggestions.get(seg.id)
        following = locked.get(segments[idx + 1].id) if idx + 1 < len(segments) else None
        if (
            seg.kind == "narration"
            and following
            and following.speaker_basis in REPORTED
            and (segments[idx + 1].paragraph_id == paragraph.id or seg.text.endswith(("：", ":")))
        ):
            # Keep real actions before the clause introducing a remembered or hypothetical voice.
            prefix = re.sub(r"[^，,。！？；]+[，,]?$", "", seg.text)
            if not prefix:
                ann.stage_from_events = True
                continue
            seg = seg.model_copy(
                update={
                    "text": prefix,
                    "sentences": [
                        s for s in seg.sentences if s.char_end <= seg.char_start + len(prefix)
                    ],
                }
            )
            suggestion = None
        raw = suggestion.item if suggestion else None
        _participants(ann, seg, suggestion, refs, recent)
        text = seg.text
        if not raw and idx and segments[idx - 1].paragraph_id == paragraph.id:
            prior = locked.get(segments[idx - 1].id)
            if segments[idx - 1].kind == "narration" or (prior and prior.block_type == "dialogue"):
                text = segments[idx - 1].text + " " + text
        _acting(ann, seg, text, raw, voc, refs)
        if suggestion:
            ann.staging_events = _resolve_events(suggestion, seg, ann, refs, voc)
        if ann.block_type == "narration":
            if raw:
                ann.evidence = "llm"
                if seg.kind == raw.block_type == "narration" and raw.time_changes:
                    for i, sentence in enumerate(seg.sentences):
                        quote = sentence.text.strip()
                        hits = {c.period for c in raw.time_changes if c.evidence_text == quote}
                        if len(hits) == 1 and seg.text.count(quote) == 1:
                            period = hits.pop()
                            if period in voc.time_of_day and period != "unknown":
                                ann.time_changes[i] = period
            elif ann.actor and ann.action in ("leave", "flee") and not ann.staging_events:
                if event := _joint_exit(seg, ann.actor, refs):
                    ann.staging_events = [event]
            if (
                idx == 0
                and len(scope.grouped[paragraph.id]) == 1
                and seg.text.strip() in refs.names
            ):
                # A standalone title consisting of a name is not an entrance.
                ann.stage_from_events = True
                ann.staging_events = []
            elif (
                seg.sentences
                and scene
                and paragraph.id == scene.start_paragraph
                and not (raw and raw.presence in ("offscreen", "exit"))
            ):
                _stage_opening(ann, seg, refs, raw)
        if not (ann.speaker or ann.actor):
            ann.expression = None
    return SceneAnnotationsDocument(annotations=annotations)
