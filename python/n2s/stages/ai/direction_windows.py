"""Build model windows, restore anchors and apply each completed direction."""

from collections import deque
from functools import partial

from pydantic import BaseModel, Field

from n2s.core.models_internal import (
    DirectedBeat,
    DirectedBrief,
    DirectedCgIntent,
    DirectedEffectIntent,
    DirectedEntrance,
    DirectedItemPopupIntent,
    DirectedMusicCue,
    DirectedPerformance,
    DirectedSfxIntent,
    Issue,
    Segment,
    SegmentAnnotation,
    performance_sentences,
)
from n2s.core.performance import (
    PERFORMANCE_ACTIONS,
    phrase_end,
)
from n2s.core.story_brief import story_brief_context
from n2s.llm import ContextOverflow, LLMOutputInvalid, LLMTransportError, Sampling
from n2s.stages.ai.direction_cues import (
    _clean_music_cues,
    _confirmed_entrances,
    _line_positions,
    _scene_beats,
)
from n2s.stages.ai.direction_music import music_family
from n2s.stages.ai.direction_sfx import sound_line


class LLMSfxItem(BaseModel):
    tag: str
    at_segment: str
    at_sentence: int = Field(default=0, ge=0)
    evidence_text: str | None = None


class LLMEffectItem(DirectedEffectIntent):
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


class LLMDirectionResponse(BaseModel):
    briefs: list[DirectedBrief] = Field(default_factory=list)
    attribution_tails: dict[str, str] = Field(default_factory=dict)
    prompt_hint: str = ""
    music_tag: str | None = None
    music_cues: list[DirectedMusicCue] = Field(default_factory=list)
    beats: list[DirectedBeat] = Field(default_factory=list)
    performances: list[DirectedPerformance] = Field(default_factory=list)
    entrances: list[DirectedEntrance] = Field(default_factory=list)
    ambient_tag: str | None = None
    sfx: list[LLMSfxItem] = Field(default_factory=list)
    effects: list[LLMEffectItem] = Field(default_factory=list)
    item_popups: list[DirectedItemPopupIntent] = Field(default_factory=list)
    event_cgs: list[DirectedCgIntent] = Field(default_factory=list)


def _scene_outline(segments: list[Segment], annotations: dict[str, SegmentAnnotation]) -> list[str]:
    """Give each window a bounded view of the opening, development and ending."""
    if not segments:
        return []
    excerpts: list[str] = []
    for i in sorted({step * (len(segments) - 1) // 5 for step in range(6)}):
        seg = segments[i]
        ann = annotations.get(seg.id)
        excerpts.append((ann.event_summary if ann and ann.event_summary else seg.text)[:80])
    return excerpts


def _restore_performance_anchors(window: list[Segment], reply: dict) -> bool:
    """Infer a missing anchor only from a unique literal phrase in this window."""
    rows = reply.get("performances")
    if not isinstance(rows, list):
        return False
    changed = False
    for row in rows:
        if not isinstance(row, dict) or "at_segment" in row:
            continue
        phrase = row.get("after_text")
        occurrence = row.get("occurrence")
        if (
            not isinstance(phrase, str)
            or not phrase.strip()
            or not any(c.isalnum() for c in phrase)
        ):
            continue
        if occurrence is not None and (type(occurrence) is not int or occurrence < 1):
            continue
        matches = [s for s in window if phrase in s.text]
        if len(matches) != 1 or phrase_end(matches[0].text, phrase, occurrence) is None:
            continue
        sid = matches[0].id
        if row.get("segment_id", sid) != sid:
            continue
        row["at_segment"] = sid
        changed = True
    return changed


def _restore_direction_anchors(window, annotations, valid_characters, reply):
    """Recover a missing entrance ID only when S4 proves a unique actor and sentence."""
    changed = _restore_performance_anchors(window, reply)
    rows = reply.get("entrances")
    if not isinstance(rows, list) or not rows:
        return changed
    confirmed = _confirmed_entrances(window, annotations, valid_characters)
    for row in rows:
        if not isinstance(row, dict) or "at_segment" in row:
            continue
        number = row.get("at_sentence")
        if type(number) is not int or not isinstance(row.get("actor"), str):
            continue
        matches = [sid for sid, pos, actor in confirmed if pos == number and actor == row["actor"]]
        if len(matches) != 1 or row.get("segment_id", matches[0]) != matches[0]:
            continue
        row["at_segment"] = matches[0]
        changed = True
    return changed


def _window_payload(window, ann_by_seg):
    seg_payload = []
    participants = set()
    for seg in window:
        ann = ann_by_seg.get(seg.id)
        if ann:
            participants.update(
                cid for cid in (ann.speaker, ann.actor, ann.target, ann.with_character) if cid
            )
            for event in ann.staging_events:
                participants.update(event.subjects)
                participants.update(event.anchors)
        summary = ann.event_summary if ann else None
        seg_payload.append(
            {
                "id": seg.id,
                "block_type": ann.block_type if ann else seg.kind,
                "speaker": ann.speaker if ann else None,
                "target": ann.target if ann else None,
                "actor": ann.actor if ann else None,
                "expression": ann.expression if ann else None,
                "entries": [
                    event.model_dump(exclude_none=True)
                    for event in ann.staging_events
                    if event.kind == "enter"
                    and event.at_sentence is not None
                    and event.evidence_text
                ]
                if ann
                else [],
                "action": ann.action if ann else "none",
                "action_evidence": ann.action_evidence if ann else None,
                "action_intensity": ann.action_intensity if ann else "normal",
                "stillness_evidence": ann.stillness_evidence if ann else None,
                "presence": ann.presence if ann else "on_stage",
                "delivery": ann.delivery if ann else "normal",
                "event_summary": summary if summary and summary not in seg.text else None,
                "summary": seg.text,
                "sentences": [s.text for s in performance_sentences(seg, ann)],
            }
        )
    return seg_payload, participants


def _apply_model_window(
    start,
    raw_dir,
    llm_val,
    voc,
    active_music,
    window,
    sink,
    ann_by_seg,
    valid_characters,
    inferred_sfx_lines,
):
    if start == 0:
        raw_dir.prompt_hint = llm_val.prompt_hint or raw_dir.prompt_hint
        if llm_val.music_tag in voc.music_tags:
            raw_dir.music_tag = llm_val.music_tag
        active_music = None if raw_dir.music_tag == "silence" else raw_dir.music_tag
        raw_dir.ambient_tag = llm_val.ambient_tag

    by_id = {seg.id: seg for seg in window}
    window_ids = by_id.keys()
    raw_dir.briefs.extend(b for b in llm_val.briefs if b.at_segment in window_ids)
    for seg in window:
        tail = llm_val.attribution_tails.get(seg.id)
        if tail and seg.kind == "narration" and len(seg.text) >= 36 and seg.text.endswith(tail):
            raw_dir.attribution_tails[seg.id] = tail
    # A completed model window owns its staging. Other windows keep
    # their deterministic fallback if a request fails independently.
    cues = llm_val.music_cues
    raw_dir.entrances.extend(e for e in llm_val.entrances if e.at_segment in window_ids)
    for perf in llm_val.performances:
        if perf.at_segment in window_ids:
            raw_dir.performances.append(perf)
        else:
            sink.append(
                Issue(
                    level="warning",
                    code="S6_PERFORMANCE",
                    location=perf.at_segment,
                    message=f"{perf.actor}「{perf.after_text}」触发片段不在本窗口",
                )
            )
    if "music_cues" not in llm_val.model_fields_set:
        cues = [c for c in raw_dir.music_cues if c.at_segment in window_ids]
    raw_dir.music_cues = [c for c in raw_dir.music_cues if c.at_segment not in window_ids]
    if "beats" in llm_val.model_fields_set:
        raw_dir.beats = [b for b in raw_dir.beats if b.at_segment not in window_ids]
    narration_ids = {seg.id for seg in window if seg.kind == "narration"}
    for beat in llm_val.beats:
        if beat.at_segment not in window_ids:
            continue
        ann = ann_by_seg.get(beat.at_segment)
        if beat.kind == "center" and (
            beat.at_segment not in narration_ids
            or (ann and (ann.block_type != "narration" or ann.actor or ann.action != "none"))
        ):
            continue
        if beat.kind == "listener" and not (
            ann
            and ann.block_type == "dialogue"
            and ann.target in valid_characters
            and ann.target != ann.speaker
            and not ann.needs_review
        ):
            continue
        # Model emphasis controls framing. Timed holds belong to a staged
        # reaction or music stop; explicit author overrides remain available.
        raw_dir.beats.append(beat.model_copy(update={"pause_sec": None}))
    for cue in _clean_music_cues(cues, _line_positions(window, ann_by_seg), voc):
        next_music = cue.tag if cue.action == "play" else None
        if music_family(next_music) != music_family(active_music):
            raw_dir.music_cues.append(cue)
            active_music = next_music

    raw_dir.sfx = [s for s in raw_dir.sfx if s.at_segment not in window_ids]
    for sound in llm_val.sfx:
        seg = by_id.get(sound.at_segment)
        index = seg and sound_line(
            sound, seg, ann_by_seg.get(seg.id), inferred_sfx_lines, sound.evidence_text
        )
        if index is None:
            sink.append(
                Issue(
                    level="warning",
                    code="S6_SFX_ANCHOR",
                    location=sound.at_segment,
                    message="音效未能定位到本窗口的唯一原句，已跳过",
                )
            )
            continue
        raw_dir.sfx.append(
            DirectedSfxIntent(tag=sound.tag, at_segment=sound.at_segment, at_sentence=index)
        )
    raw_dir.effects = [e for e in raw_dir.effects if e.at_segment not in window_ids]
    for effect in llm_val.effects:
        seg = by_id.get(effect.at_segment)
        ann = ann_by_seg.get(effect.at_segment)
        evidence = effect.evidence_text or ""
        if (
            not seg
            or not evidence.strip()
            or (
                ann
                and (ann.needs_review or ann.edited_text is not None or ann.presence == "offscreen")
            )
            or (ann and ann.block_type == "thought")
        ):
            continue
        anchors = [
            i
            for i, line in enumerate(performance_sentences(seg, ann))
            if evidence in line.text and effect.at_sentence in (None, i)
        ]
        if len(anchors) != 1 or (anchors[0] and seg.kind != "narration"):
            continue
        raw_dir.effects.append(effect.model_copy(update={"at_sentence": anchors[0]}))
    if "item_popups" in llm_val.model_fields_set:
        raw_dir.item_popups = [ip for ip in raw_dir.item_popups if ip.at_segment not in window_ids]
    for ip in llm_val.item_popups:
        if ip.at_segment in window_ids:
            raw_dir.item_popups.append(ip)
    for cg in llm_val.event_cgs:
        if cg.at_segment in window_ids:
            raw_dir.event_cgs.append(cg)
    return active_music


def _direct_windows(
    scene_segments,
    ann_by_seg,
    raw_dir,
    template,
    work_title,
    document,
    plan,
    voc,
    entities,
    story_brief,
    llm,
    valid_characters,
    sink,
    inferred_sfx_lines,
    history=None,
) -> set[str]:
    reviewed_images = set()
    outline = _scene_outline(scene_segments, ann_by_seg)
    scene_positions = _line_positions(scene_segments, ann_by_seg)
    active_music = raw_dir.music_tag
    windows = deque(
        (start, min(start + 40, len(scene_segments))) for start in range(0, len(scene_segments), 40)
    )

    def render(start, end):
        window = scene_segments[start:end]
        prior_beats = [
            beat
            for beat in raw_dir.beats
            if beat.at_segment in scene_positions and scene_positions[beat.at_segment][0] < start
        ]
        seg_payload, participants = _window_payload(window, ann_by_seg)
        prompt = template.render(
            work_title=work_title or document.source_name,
            scene_title=plan.title,
            timeline=plan.timeline,
            time_of_day=plan.time_of_day,
            weather=plan.weather,
            mood=plan.mood or ["calm"],
            first_window=start == 0,
            active_music=active_music,
            scene_outline=outline if len(window) < len(scene_segments) else [],
            previous_text=scene_segments[start - 1].text[-120:] if start else "",
            following_text=scene_segments[end].text[:120] if end < len(scene_segments) else "",
            prior_beats=_scene_beats(prior_beats, scene_positions),
            window_start=start + 1,
            scene_length=len(scene_segments),
            music_tags=sorted(voc.music_tags),
            sfx_tags=sorted(voc.sfx_tags),
            effect_names=sorted(voc.effects.keys()),
            expression_names=sorted(voc.expressions),
            cast_ids=plan.characters_present,
            character_variants={
                cid: plan.character_variants.get(cid, "default") for cid in plan.characters_present
            },
            cast_traits=[
                (c.id, c.persona[:100], "、".join(c.habits[:3]))
                for c in entities.characters
                if c.id in plan.characters_present
                and (c.persona or c.habits)
                and (
                    not participants
                    or c.id in participants
                    or any(
                        name and name in seg.text
                        for name in (c.display_name, *c.aliases)
                        for seg in window
                    )
                )
            ],
            gesture_names=sorted(voc.actions & PERFORMANCE_ACTIONS),
            segments=seg_payload,
        )
        if story_brief:
            prompt.user += "\n\n" + story_brief_context(story_brief)
        if history:
            prompt.user += (
                "\n\n此前原文摘录，仅用于保持演出连贯。以当前场景为准，勿据此添加人物、动作或台词。\n"
                + "\n".join(history)
            )
        return prompt

    while windows:
        start, end = windows.popleft()
        window = scene_segments[start:end]
        prompt = render(start, end)
        try:
            llm_val = llm.complete_structured(
                stage="s6_direction",
                prompt=prompt,
                output_model=LLMDirectionResponse,
                repair_response=partial(
                    _restore_direction_anchors, window, ann_by_seg, valid_characters
                ),
            ).value
        except (ContextOverflow, LLMTransportError, LLMOutputInvalid) as error:
            split = isinstance(error, ContextOverflow)
            middle = start + len(window) // 2
            if isinstance(error, LLMTransportError) and getattr(llm, "mode", None) == "replay":
                # Truncated responses are never cached. Look for the first successful subwindow.
                stop = middle
                while start < stop:
                    if llm.has_cached_response(render(start, stop), Sampling()):
                        split = True
                        break
                    stop = (start + stop) // 2
            if split and len(window) > 1:
                windows.appendleft((middle, end))
                windows.appendleft((start, middle))
                continue
            sink.append(
                Issue(
                    level="warning",
                    code="S6_LLM_FALLBACK",
                    message=(f"S6 {plan.scene_key} 从片段 {window[0].id} 起降级为规则：{error}"),
                    location=plan.scene_key,
                )
            )
            window_ids = {segment.id for segment in window}
            if any(cue.at_segment in window_ids for cue in raw_dir.music_cues):
                active_music = None  # The deterministic fallback only emits stops.
            continue

        if "event_cgs" in llm_val.model_fields_set:
            reviewed_images.update(seg.id for seg in window)
        active_music = _apply_model_window(
            start,
            raw_dir,
            llm_val,
            voc,
            active_music,
            window,
            sink,
            ann_by_seg,
            valid_characters,
            inferred_sfx_lines,
        )
    return reviewed_images
