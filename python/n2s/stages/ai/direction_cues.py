"""Validate, place and limit the performance cues of a single scene."""

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from n2s.core.entrance import covers_phases
from n2s.core.models import EffectAction
from n2s.core.models_internal import (
    DirectedBeat,
    DirectedBrief,
    DirectedCgIntent,
    DirectedEffectIntent,
    DirectedEntrance,
    DirectedItemPopupIntent,
    DirectedMusicCue,
    DirectedPerformance,
    Issue,
    SceneDirection,
    ScenePlan,
    Segment,
    SegmentAnnotation,
    performance_sentences,
)
from n2s.core.performance import (
    PERFORMANCE_ACTIONS,
    PerformanceStep,
    phrase_end,
    resolve_performance,
)
from n2s.core.stage_adaptation import grounded_summary
from n2s.core.vocab import Vocab, load_vocab
from n2s.stages.ai.direction_rules import MOOD_TO_BGM, _slug_prop_id
from n2s.stages.ai.direction_sfx import SoundBudget


@dataclass
class S6Config:
    prompt_version: str = "v1"
    max_effects_per_scene: int = 4
    fx_genre: str = ""


def _line_positions(
    segments: list[Segment], annotations: dict[str, SegmentAnnotation]
) -> dict[str, tuple[int, int]]:
    return {
        seg.id: (idx, max(1, len(performance_sentences(seg, annotations.get(seg.id)))))
        for idx, seg in enumerate(segments)
    }


def _scene_beats(
    beats: list[DirectedBeat], positions: dict[str, tuple[int, int]]
) -> list[DirectedBeat]:
    """Deduplicate valid positions; apply the emphasis budget once across all windows."""
    by_line = {}
    for beat in beats:
        line = positions.get(beat.at_segment)
        if line and beat.at_sentence < line[1]:
            if beat.kind == "center" and any(b.kind == "center" for b in by_line.values()):
                continue
            if beat.pause_sec:
                beat = beat.model_copy(update={"pause_sec": max(0.4, min(1.0, beat.pause_sec))})
            by_line.setdefault((line[0], beat.at_sentence), beat)
    ordered = [by_line[key] for key in sorted(by_line)]
    if len(ordered) > 3:
        return [ordered[0], ordered[len(ordered) // 2], ordered[-1]]
    return ordered


def _clean_music_cues(
    cues: list[DirectedMusicCue],
    positions: dict[str, tuple[int, int]],
    vocab: Vocab,
) -> list[DirectedMusicCue]:
    by_line: dict[tuple[int, int], DirectedMusicCue] = {}
    for cue in cues:
        position = positions.get(cue.at_segment)
        if position is None or cue.at_sentence >= position[1]:
            continue
        if cue.action == "play" and cue.tag not in vocab.music_tags:
            continue
        if cue.tag == "silence":
            cue = cue.model_copy(update={"action": "stop", "tag": None})
        elif cue.action == "stop" and cue.tag is not None:
            cue = cue.model_copy(update={"tag": None})
        by_line.setdefault((position[0], cue.at_sentence), cue)
    return [by_line[key] for key in sorted(by_line)]


def _clamp_effect_params(
    effect_name: str,
    raw_params: dict[str, Any],
    valid_characters: set[str],
    vocab: Vocab,
) -> dict[str, Any]:
    spec = vocab.effects.get(effect_name)
    if spec is None:
        return {}
    cleaned: dict[str, Any] = {}
    for pname, pspec in spec.params.items():
        val = raw_params.get(pname, pspec.default)
        if val is None:
            continue
        if pspec.type in ("number", "integer"):
            try:
                num = float(val)
            except (TypeError, ValueError):
                if pspec.default is not None:
                    cleaned[pname] = pspec.default
                continue
            if pspec.min is not None:
                num = max(float(pspec.min), num)
            if pspec.max is not None:
                num = min(float(pspec.max), num)
            cleaned[pname] = round(num) if pspec.type == "integer" else round(num, 3)
        elif pspec.type == "enum":
            if isinstance(val, str) and pspec.values and val in pspec.values:
                cleaned[pname] = val
            elif pspec.default is not None:
                cleaned[pname] = pspec.default
        elif pspec.type == "character_ref":
            if isinstance(val, str) and val in valid_characters:
                cleaned[pname] = val
    return cleaned


def _confirmed_entrances(
    scene_segments: list[Segment],
    annotations: dict[str, SegmentAnnotation],
    valid_characters: set[str],
):
    return {
        (seg.id, e.at_sentence, actor): (e, seg.sentences[e.at_sentence].text)
        for seg in scene_segments
        if (ann := annotations.get(seg.id))
        for e in ann.staging_events
        if (
            e.kind == "enter"
            and e.at_sentence is not None
            and 0 <= e.at_sentence < len(seg.sentences)
            and e.evidence_text
            and e.evidence_text in seg.sentences[e.at_sentence].text
        )
        for actor in e.subjects
        if actor in valid_characters
    }


def _direct_entrances(
    proposals: list[DirectedEntrance],
    scene_segments: list[Segment],
    annotations: dict[str, SegmentAnnotation],
    valid_characters: set[str],
    issues: list[Issue] | None,
) -> dict[tuple[str, int, str], DirectedEntrance]:
    confirmed = _confirmed_entrances(scene_segments, annotations, valid_characters)
    entrances = {}
    for entry in proposals:
        key = (entry.at_segment, entry.at_sentence, entry.actor)
        try:
            if key not in confirmed:
                raise ValueError("未匹配到该角色的入场原句")
            event, sentence = confirmed[key]
            entry = entry.model_copy(update={"steps": entry.timed_steps(sentence, event.origin)})
            if not entry.route and not covers_phases(entry.steps, event.phases, event.origin):
                raise ValueError("导演时序与已标注的走位或朝向不符，使用标注的动作顺序")
        except ValueError as error:
            if issues is not None:
                issues.append(
                    Issue(
                        level="warning",
                        code="S6_ENTRANCE",
                        location=entry.at_segment,
                        message=str(error),
                    )
                )
            continue
        entrances.setdefault(key, entry)
    return entrances


def grounded_brief(brief: DirectedBrief, seg: Segment, ann: SegmentAnnotation | None) -> bool:
    if (
        seg.kind != "narration"
        or not ann
        or ann.block_type != "narration"
        or ann.edited_text is not None
        or ann.presentation
        or ann.condition
        or ann.needs_review
        or ann.presence == "exit"
        or (
            ann.presence == "offscreen"
            and (
                brief.kind == "gesture"
                or ann.actor
                or ann.speaker
                or ann.target
                or ann.with_character
                or ann.staging_events
                or ann.action != "none"
            )
        )
    ):
        return False
    if brief.kind != "summary":
        return brief.excerpts == [seg.text] and bool(seg.text.strip())
    return grounded_summary(seg.text, brief.excerpts)


def postprocess_scene_direction(
    raw_dir: SceneDirection,
    plan: ScenePlan,
    scene_segments: list[Segment],
    valid_characters: set[str],
    *,
    vocab: Vocab | None = None,
    cfg: S6Config | None = None,
    annotations: dict[str, SegmentAnnotation] | None = None,
    issues: list[Issue] | None = None,
    redirects: dict[str, str] | None = None,
) -> SceneDirection:
    """按设计文档 6.5.5 节对单场景演出意图做词表过滤、参数裁剪、锚点校验与密度控制。"""
    voc = vocab or load_vocab()
    config = cfg or S6Config()
    music_positions = _line_positions(scene_segments, annotations or {})
    cleaned_sfx = SoundBudget().select(
        raw_dir, plan, scene_segments, annotations or {}, voc.sfx_tags
    )
    # An entrance or action inside a thought or citation did not happen on stage.
    scene_segments = [
        s
        for s in scene_segments
        if s.kind != "quote"
        or not (ann := (annotations or {}).get(s.id))
        or ann.block_type == "dialogue"
    ]
    seg_index = {s.id: idx for idx, s in enumerate(scene_segments)}
    positions = {sid: music_positions[sid] for sid in seg_index}

    primary_mood = plan.mood[0] if plan.mood else "calm"
    default_bgm = MOOD_TO_BGM.get(primary_mood, "calm_slow")
    music_tag = raw_dir.music_tag if (raw_dir.music_tag in voc.music_tags) else default_bgm

    kept = _effect_cues(raw_dir, voc, seg_index, valid_characters, plan, config)

    entrances = _direct_entrances(
        raw_dir.entrances, scene_segments, annotations or {}, valid_characters, issues
    )

    performances = _performance_cues(
        raw_dir, seg_index, scene_segments, valid_characters, voc, issues, annotations
    )

    cleaned_items = _item_cues(raw_dir, seg_index)

    cleaned_cgs = _event_images(raw_dir, seg_index, plan, valid_characters, redirects or {})

    counts = Counter(b.at_segment for b in raw_dir.briefs)
    briefs = []
    for brief in raw_dir.briefs:
        sid = brief.at_segment
        if (
            sid in seg_index
            and counts[sid] == 1
            and grounded_brief(brief, scene_segments[seg_index[sid]], (annotations or {}).get(sid))
        ):
            briefs.append(brief)
        elif issues is not None:
            issues.append(
                Issue(
                    level="warning",
                    code="S6_BRIEF",
                    location=sid,
                    message="精简建议与原句或标注冲突，已保留正文。",
                )
            )

    return SceneDirection(
        scene_key=plan.scene_key,
        briefs=briefs,
        background_asset=raw_dir.background_asset,
        prompt_hint=(raw_dir.prompt_hint or plan.title)[:60],
        music_tag=music_tag,
        music_asset=raw_dir.music_asset,
        music_cues=_clean_music_cues(raw_dir.music_cues, music_positions, voc),
        beats=_scene_beats(raw_dir.beats, positions),
        performances=performances,
        entrances=list(entrances.values()),
        ambient_tag=raw_dir.ambient_tag,
        sfx=cleaned_sfx,
        effects=[item[1] for item in kept],
        item_popups=cleaned_items,
        event_cgs=cleaned_cgs,
        attribution_tails=raw_dir.attribution_tails,
    )


def _effect_cues(raw_dir, voc, seg_index, valid_characters, plan, config):
    # 2. 过滤、裁剪参数并校验锚点
    candidates: list[tuple[int, int, DirectedEffectIntent]] = []
    stops: list[tuple[int, DirectedEffectIntent]] = []
    for idx, eff in enumerate(raw_dir.effects):
        espec = voc.effects.get(eff.effect)
        if espec is None:
            continue
        if espec.kind == "instant":
            if not eff.at_segment or eff.at_segment not in seg_index:
                continue
            action: EffectAction = "trigger"
            pos = seg_index[eff.at_segment]
        else:
            if eff.at_segment and eff.at_segment not in seg_index:
                continue
            action = eff.action if eff.action in ("start", "stop") else "start"
            pos = seg_index.get(eff.at_segment, 0) if eff.at_segment else 0
            if action == "stop":
                if eff.at_segment:
                    stops.append((pos, eff.model_copy(update={"params": {}})))
                continue

        params = _clamp_effect_params(eff.effect, eff.params, valid_characters, voc)
        if (eff.effect == "character_hit" and "target" not in params) or any(
            eff.params.get(key) and key not in params for key in ("target", "source")
        ):
            continue
        candidates.append(
            (
                pos,
                idx,
                eff.model_copy(update={"action": action, "params": params}),
            )
        )

    # 3. 补齐天气持续特效（规则 5：weather 为 rain/heavy_rain 或 snow 时确保有对应 persistent 特效）
    weather_eff: str | None = None
    if plan.weather in ("rain", "heavy_rain"):
        weather_eff = "rain"
    elif plan.weather == "snow":
        weather_eff = "snow"
    if weather_eff and not any(
        c[2].effect == weather_eff or (weather_eff == "rain" and c[2].effect == "downpour")
        for c in candidates
    ):
        candidates.append(
            (
                0,
                9999,
                DirectedEffectIntent(
                    effect=weather_eff,
                    action="start",
                    at_segment=None,
                    params={"intensity": 0.85 if plan.weather == "heavy_rain" else 0.5},
                    confidence=1.0,
                ),
            )
        )

    # 4. 密度控制（规则 4 & 6：instant 优先、置信度高优先、位置靠前优先）
    candidates.sort(
        key=lambda item: (
            0 if voc.effects[item[2].effect].kind == "instant" else 1,
            -item[2].confidence,
            item[0],
            item[1],
        )
    )

    kept: list[tuple[int, DirectedEffectIntent]] = []
    instant_positions: list[int] = []
    instants: set[tuple[int, int]] = set()
    by_effect_positions: dict[str, list[int]] = {}
    persistent_counts: dict[str, int] = {}

    for pos, _, eff in candidates:
        if len(kept) >= config.max_effects_per_scene:
            break
        espec = voc.effects[eff.effect]
        if espec.kind == "persistent":
            max_per = espec.max_per_scene or 1
            if persistent_counts.get(eff.effect, 0) >= max_per:
                continue
            persistent_counts[eff.effect] = persistent_counts.get(eff.effect, 0) + 1
            kept.append((pos, eff))
        else:
            anchor = (pos, eff.at_sentence or 0)
            if anchor in instants:
                continue
            min_int = espec.min_interval_blocks or 0
            prev_same = by_effect_positions.get(eff.effect, [])
            if any(abs(pos - p) < min_int for p in prev_same):
                continue
            # 检查任意 10 个片段窗口内 instant 特效数量不超过 max_instant_per_10_blocks
            trial = sorted([*instant_positions, pos])
            violates_window = False
            for w_pos in trial:
                in_win = sum(1 for p in trial if w_pos <= p < w_pos + 10)
                if in_win > voc.density.max_instant_per_10_blocks:
                    violates_window = True
                    break
            if violates_window:
                continue
            instant_positions.append(pos)
            instants.add(anchor)
            by_effect_positions.setdefault(eff.effect, []).append(pos)
            kept.append((pos, eff))

    def position(item):
        pos, cue = item
        return (-1 if cue.at_segment is None else pos, cue.at_sentence or 0)

    for stop in sorted(stops, key=position):
        previous = [
            item
            for item in kept
            if item[1].effect == stop[1].effect and position(item) < position(stop)
        ]
        if previous and max(previous, key=position)[1].action == "start":
            kept.append(stop)
    kept.sort(key=position)
    return kept


def _performance_cues(
    raw_dir, seg_index, scene_segments, valid_characters, voc, issues, annotations
):
    performances = []
    for cue in raw_dir.performances:
        index = seg_index.get(cue.at_segment)
        try:
            if index is None:
                raise ValueError("片段不在本场")
            source = scene_segments[index]
            end = resolve_performance(cue, source.text, valid_characters, voc)
        except ValueError as error:
            if issues is not None:
                issues.append(
                    Issue(
                        level="warning",
                        code="S6_PERFORMANCE",
                        location=cue.at_segment,
                        message=f"{cue.actor}「{cue.after_text}」{error}",
                    )
                )
            continue
        ann = (annotations or {}).get(cue.at_segment)
        if ann and ann.block_type == "narration" and ann.actor == cue.actor:
            still_end = (
                phrase_end(source.text, ann.stillness_evidence, None)
                if ann.stillness_evidence
                else None
            )
            still = bool(still_end and still_end - len(ann.stillness_evidence) < end <= still_end)
            if ann.stillness_evidence and ann.stillness_evidence in cue.after_text:
                still = (
                    cue.after_text.rstrip("。！？；，,.!? ").endswith(
                        ann.stillness_evidence.rstrip("。！？；，,.!? ")
                    )
                    or still
                )
            entry = next(
                (
                    e
                    for e in ann.staging_events
                    if e.kind == "enter"
                    and cue.actor in e.subjects
                    and e.at_sentence is not None
                    and 0 <= e.at_sentence < len(source.sentences)
                    and source.sentences[e.at_sentence].char_start
                    < source.char_start + end
                    <= source.sentences[e.at_sentence].char_end
                    and e.evidence_text
                    and e.evidence_text in cue.after_text
                ),
                None,
            )
            steps = []
            for step in cue.steps:
                if (still and step.action) or (entry and step.action == "step_forward"):
                    if not step.expression:
                        continue
                    step = step.model_copy(
                        update={"action": None, "hold_ms": 0, "intensity": "normal"}
                    )
                steps.append(step)
            if not steps:
                continue
            cue = cue.model_copy(update={"steps": steps})
        if cue not in performances:
            performances.append(cue)

    directed = {(cue.at_segment, cue.actor) for cue in performances}
    for source in scene_segments:
        ann = (annotations or {}).get(source.id)
        if (
            not ann
            or not ann.action_evidence
            or ann.block_type != "narration"
            or ann.actor not in valid_characters
            or ann.presence != "on_stage"
            or ann.action not in PERFORMANCE_ACTIONS
            or (source.id, ann.actor) in directed
            or source.text.count(ann.action_evidence) != 1
        ):
            continue
        performances.append(
            DirectedPerformance(
                at_segment=source.id,
                actor=ann.actor,
                after_text=ann.action_evidence,
                steps=[PerformanceStep(action=ann.action, intensity=ann.action_intensity)],
            )
        )
    return performances


def _item_cues(raw_dir, seg_index):
    cleaned_items: list[DirectedItemPopupIntent] = []
    seen_items: set[str] = set()
    items = (ip for ip in raw_dir.item_popups if ip.at_segment in seg_index)
    for item_p in sorted(items, key=lambda ip: seg_index[ip.at_segment]):
        if not item_p.label.strip():
            continue
        norm_id = re.sub(r"[^a-zA-Z0-9_]", "_", item_p.item_id.strip())
        if not norm_id.strip("_"):
            norm_id = _slug_prop_id(item_p.label)
        if norm_id in seen_items:
            continue
        seen_items.add(norm_id)
        cleaned_items.append(
            item_p.model_copy(
                update={
                    "item_id": norm_id,
                    "label": item_p.label.strip()[:24],
                    "description": item_p.description.strip()[:60],
                    "prompt_hint": (item_p.prompt_hint or item_p.label).strip()[:80],
                }
            )
        )
    return cleaned_items


def _event_images(raw_dir, seg_index, plan, valid_characters, redirects):
    cleaned_cgs: list[DirectedCgIntent] = []
    for cg_item in raw_dir.event_cgs:
        if cg_item.at_segment not in seg_index:
            continue
        norm_cg_id = re.sub(r"[^a-zA-Z0-9_]", "_", cg_item.cg_id.strip()) or f"{plan.scene_key}_cg"
        cast = dict.fromkeys(redirects.get(cid, cid) for cid in cg_item.characters)
        cleaned_cgs.append(
            cg_item.model_copy(
                update={
                    "cg_id": norm_cg_id,
                    "title": (cg_item.title or plan.title).strip()[:32],
                    "prompt_hint": cg_item.prompt_hint.strip()[:120],
                    "characters": [cid for cid in cast if cid in valid_characters],
                }
            )
        )
    return cleaned_cgs
