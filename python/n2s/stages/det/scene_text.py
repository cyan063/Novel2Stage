"""Write spoken and narrated lines with their original source references."""

from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from n2s.core.ids import block_id
from n2s.core.models import (
    DialogueBlock,
    NarrationBlock,
    SourceRef,
    ThoughtBlock,
)
from n2s.core.models_internal import DirectedChoiceIntent, DirectedMusicCue
from n2s.core.scene_lighting import narrative_time_cue
from n2s.core.stage_adaptation import (
    adapt_pre_quote_narration,
    can_absorb_attribution,
    is_pure_post_quote_attribution,
    trim_suggested_tail,
)
from n2s.ingest.sentences import split_sentences
from n2s.stages.det.assembly_source import _remap_char, _unique_block_id
from n2s.stages.det.s5_staging import (
    is_center_epigraph,
    resolve_baseline_expression,
)
from n2s.stages.det.scene_groups import TextGroup, TextSpan
from n2s.stages.det.scene_writer import SceneWriter


def write_spoken(
    writer: SceneWriter, group: TextGroup, span: TextSpan, line_cues: dict[int, DirectedMusicCue]
) -> None:
    spk = _remap_char(group.ann.speaker, writer.story.redirects) or "char_unknown"
    if spk not in writer.story.char_by_id:
        spk = "char_unknown"
    if span.target_id == spk:
        span.target_id = None
    c_obj = writer.story.char_by_id.get(spk)
    var = writer.plan.character_variants.get(spk)
    expr = (
        group.ann.expression
        if (group.ann.expression and group.ann.expression != "neutral")
        else resolve_baseline_expression(c_obj, var)
    )
    is_anonymous = group.ann.presence == "silhouette" or (
        c_obj is not None
        and (
            writer.story.before_reveal(c_obj, group.seg.id)
            or (c_obj.first_named_segment_id == group.seg.id and not c_obj.is_narrator)
        )
    )
    if c_obj and not is_anonymous and spk not in ("char_unknown", "char_crowd", "char_narrator"):
        writer.assets.portrait(c_obj, var, expr, action=group.ann.action)

    effective_override = group.ann.display_name_override
    if is_anonymous and c_obj is not None:
        effective_override = writer.story.anonymous_name(c_obj, group.seg, effective_override)
    text_extensions: dict[str, Any] = {"n2s.anonymous": True} if is_anonymous else {}
    if span.is_edited:
        text_extensions["n2s.verbatim_text"] = span.span_text
    if spk == "char_crowd" and group.ann.speaker_members:
        members = list(
            dict.fromkeys(
                _remap_char(cid, writer.story.redirects) for cid in group.ann.speaker_members
            )
        )
        if len(members) > 1 and all(cid in writer.story.char_by_id for cid in members):
            text_extensions["n2s.speaker_members"] = members
    eff_action = group.ann.action if group.ann.action != "none" else None
    if (
        writer.pending_verbatim_lead is not None
        and writer.pending_verbatim_lead.get("quote_seg_id") == group.seg.id
    ):
        text_extensions["n2s.verbatim_lead"] = writer.pending_verbatim_lead["text"]
        text_extensions["n2s.absorbed_refs"] = list(writer.pending_verbatim_lead["refs"])
        lead_expr = writer.pending_verbatim_lead.get("expression")
        if (not group.ann.expression or group.ann.expression == "neutral") and (
            lead_expr and lead_expr != "neutral"
        ):
            expr = lead_expr
            if (
                c_obj
                and not is_anonymous
                and spk not in ("char_unknown", "char_crowd", "char_narrator")
            ):
                writer.assets.portrait(c_obj, var, expr, action=group.ann.action)
        lead_act = writer.pending_verbatim_lead.get("action")
        if eff_action is None and lead_act and lead_act != "none":
            eff_action = lead_act
    writer.pending_verbatim_lead = None

    ref = SourceRef(
        segment=group.seg.id,
        char_start=group.seg.char_start,
        char_end=group.seg.char_end,
        match=span.match_val,
    )
    paused_here = writer.music_cue(line_cues.get(0))
    writer.pause(group.seg.id, 0, already_paused=paused_here)
    block_type = DialogueBlock if group.ann.block_type == "dialogue" else ThoughtBlock
    spoken_blk = block_type(
        id=_unique_block_id(block_id(group.seg.id, group.ann.block_type, 0), writer.used_block_ids),
        speaker=spk,
        target=span.target_id,
        expression=expr,
        action=eff_action,
        delivery=group.ann.delivery,
        display_name_override=effective_override,
        text=span.text_val,
        presentation=span.pres_val,
        source_refs=[ref],
        confidence=group.ann.confidence,
        speaker_evidence=group.ann.evidence,
        condition=group.ann.condition,
        extensions=text_extensions,
    )
    writer.blocks.append(spoken_blk)
    writer.last_spoken_block = (spoken_blk, group.seg.paragraph_id)
    writer.emitted_text = True


def _append_tail(
    block: NarrationBlock | DialogueBlock | ThoughtBlock,
    text: str,
    refs: list[dict[str, Any]],
) -> None:
    ext = block.extensions
    ext["n2s.verbatim_tail"] = str(ext.get("n2s.verbatim_tail") or "") + text
    existing = ext.setdefault("n2s.absorbed_refs", [])
    if isinstance(existing, list):
        existing.extend(refs)


def _absorb_spacing(writer: SceneWriter, segment: str, start: int, text: str) -> bool:
    # S0 retains intra-paragraph spacing even when a page contains only whitespace.
    if text.strip():
        return False
    for block in reversed(writer.blocks):
        if isinstance(block, (NarrationBlock, DialogueBlock, ThoughtBlock)):
            _append_tail(
                block,
                text,
                [{"segment": segment, "char_start": start, "char_end": start + len(text)}],
            )
            return True
    return False


def write_narration(
    writer: SceneWriter,
    group: TextGroup,
    span: TextSpan,
    line_cues: dict[int, DirectedMusicCue],
    seg_choices: list[DirectedChoiceIntent],
) -> bool:
    writer.pending_verbatim_lead = None
    if (
        span.actor_id
        and span.primary_ann.expression
        and span.actor_id in writer.story.char_by_id
        and span.actor_id not in ("char_unknown", "char_crowd", "char_narrator")
    ):
        ac_obj = writer.story.char_by_id[span.actor_id]
        ac_var = writer.plan.character_variants.get(span.actor_id)
        writer.assets.portrait(
            ac_obj, ac_var, span.primary_ann.expression, action=span.primary_ann.action
        )
    if not span.is_edited and _absorb_spacing(writer, group.seg.id, span.span_start, span.text_val):
        return False
    extensions = _adapt_narration(writer, group, span, line_cues, seg_choices)
    if extensions is None:
        return False
    writer.last_spoken_block = None
    lines = _split_narration(writer, group, span, line_cues)
    if len(lines.ranges) <= 1:
        _write_whole_narration(writer, group, span, line_cues, extensions)
    else:
        _write_narration_lines(writer, group, span, line_cues, lines)
    return True


@dataclass
class NarrationLines:
    ranges: list[tuple[int, int]]
    cue_lines: dict[int, int]
    original_indices: dict[int, int]
    accent_bounds: set[int]


def _adapt_narration(
    writer: SceneWriter,
    group: TextGroup,
    span: TextSpan,
    line_cues: dict[int, DirectedMusicCue],
    seg_choices: list[DirectedChoiceIntent],
) -> dict[str, Any] | None:
    if span.is_edited:
        return {"n2s.verbatim_text": span.span_text}
    narration_extensions: dict[str, Any] = {}
    faithful = writer.options.effective_adaptation == "faithful"
    can_adapt_narration = (
        all(
            can_absorb_attribution(neighbor.speaker, neighbor.confidence)
            for pos in (group.seg_pos - 1, group.seg_cursor)
            if 0 <= pos < len(writer.scene_segments)
            and writer.scene_segments[pos].paragraph_id == group.seg.paragraph_id
            and (neighbor := writer.story.annotation(writer.scene_segments[pos])).block_type
            in ("dialogue", "thought")
        )
        and not group.sentence_commands
        and group.seg.id not in writer.cues.effects_by_seg
        and group.ann.presentation != "verbatim"
        and not span.primary_ann.condition
        and not seg_choices
        and not is_center_epigraph(span.text_val, group.seg_pos == 0, span.primary_ann.block_type)
        and not any(
            gs.id in writer.cues.performances or gs.id in writer.cues.accents_by_seg
            for gs in group.merged_group
        )
    )
    if can_adapt_narration:
        prev_spoken = writer.last_spoken_block[0] if writer.last_spoken_block else None
        actor = writer.story.char_by_id.get(prev_spoken.speaker) if prev_spoken else None
        if not faithful and group.ann.condensed_text and group.ann.condensed_text.strip():
            span.text_val = group.ann.condensed_text.strip()
            span.pres_val = "condensed"
            span.match_val = "derived"
            narration_extensions["n2s.verbatim_text"] = span.span_text
        elif group.adjacent_quote_ann is not None and not group.has_group_after_cmds:
            act_kind, adapted_str = adapt_pre_quote_narration(
                span.span_text, writer.story.known_char_names
            )
            tail = writer.sc_dir.attribution_tails.get(group.merged_group[-1].id)
            if tail and not line_cues and not writer.cues.sfx_by_seg.get(group.seg.id):
                trimmed = trim_suggested_tail(span.span_text, tail, writer.story.known_char_names)
                if trimmed:
                    act_kind, adapted_str = "condense", trimmed
            if act_kind == "absorb" and narrative_time_cue(span.span_text) is None:
                if faithful:
                    return {"n2s.condensed_text": ""}
                writer.music_cue(line_cues.get(0))
                writer.pending_verbatim_lead = {
                    "quote_seg_id": group.adjacent_quote_ann.segment_id,
                    "text": span.span_text,
                    "expression": span.primary_ann.expression,
                    "action": span.primary_ann.action,
                    "refs": [
                        {
                            "segment": gs.id,
                            "char_start": gs.char_start,
                            "char_end": gs.char_end,
                        }
                        for gs in group.merged_group
                    ],
                }
                return None
            if act_kind == "condense" and adapted_str != span.span_text:
                if faithful:
                    return {"n2s.condensed_text": adapted_str}
                span.text_val = adapted_str
                span.pres_val = "condensed"
                span.match_val = "derived"
                narration_extensions["n2s.verbatim_text"] = span.span_text
        elif (
            prev_spoken is not None
            and writer.last_spoken_block[1] == group.seg.paragraph_id
            and not group.has_group_after_cmds
            and (span.actor_id is None or span.actor_id == prev_spoken.speaker)
            and is_pure_post_quote_attribution(
                span.span_text,
                writer.story.known_char_names,
                speaker_name=prev_spoken.display_name_override
                or (actor.display_name if actor else ""),
                quote=prev_spoken.text,
            )
        ):
            if faithful:
                return {"n2s.condensed_text": ""}
            writer.music_cue(line_cues.get(0))
            _append_tail(
                prev_spoken,
                span.span_text,
                [
                    {
                        "segment": gs.id,
                        "char_start": gs.char_start,
                        "char_end": gs.char_end,
                    }
                    for gs in group.merged_group
                ],
            )
            return None
    return narration_extensions


def _split_narration(
    writer: SceneWriter, group: TextGroup, span: TextSpan, line_cues: dict[int, DirectedMusicCue]
) -> NarrationLines:
    original_indices = {}
    accent_bounds: set[int] = set()
    if span.is_edited or span.pres_val == "condensed":
        slices = [(0, len(span.text_val))]
        cue_lines = {0: 0}
    else:
        slices = split_sentences(span.span_text, writer.options.sentence_max_chars)
        timed_lines = (
            line_cues.keys()
            | group.sentence_commands.keys()
            | {cue.at_sentence for cue in writer.cues.sfx_by_seg.get(group.seg.id, [])}
            | {cue.at_sentence or 0 for cue in writer.cues.effects_by_seg.get(group.seg.id, [])}
        )
        cue_lines = {
            sentence.char_start - span.span_start: index
            for index, sentence in enumerate(group.seg.sentences)
            if index in timed_lines
        }
        if 0 in timed_lines:
            cue_lines[0] = 0
        if cue_lines:
            starts = {start for start, _ in slices}
            slices = list(pairwise(sorted(starts | cue_lines.keys() | {len(span.span_text)})))
        # A source sentence can lie inside an assembled slice (inline quotations,
        # or S0 and the player using different line lengths). Keep both its edges.
        accents = [
            (lo - span.span_start, hi - span.span_start)
            for part in group.merged_group
            for lo, hi in writer.cues.accents_by_seg.get(part.id, ())
        ]
        if accents:
            original_indices = {lo: i for i, (lo, _) in enumerate(slices)}
            accent_bounds = {edge for bounds in accents for edge in bounds}
            # Display a fitting accent in one piece, including when the default
            # word-wrap would have split it. Timed commands always retain their seam.
            starts = {
                start
                for start in original_indices
                if not any(
                    lo < start < hi and hi - lo <= writer.options.sentence_max_chars
                    for lo, hi in accents
                )
            }
            slices = list(
                pairwise(sorted(starts | cue_lines.keys() | accent_bounds | {len(span.span_text)}))
            )
    return NarrationLines(slices, cue_lines, original_indices, accent_bounds)


def _narration_action(span: TextSpan) -> str | None:
    # 退场已由 hide 播放，拆成多句时也不能在每句上重复挂动作。
    ann = span.primary_ann
    if not span.actor_id or ann.action in ("none", "leave", "flee"):
        return None
    return None if ann.action == "fall" and ann.presence == "exit" else ann.action


def _write_whole_narration(
    writer: SceneWriter,
    group: TextGroup,
    span: TextSpan,
    line_cues: dict[int, DirectedMusicCue],
    narration_extensions: dict[str, Any],
) -> None:
    for commands in group.sentence_commands.values():
        for cmd in commands:
            writer.before_commands.setdefault(group.seg.id, []).append(
                writer.stage_command(cmd, group.seg.id)
            )
    paused_here = writer.music_cue(line_cues.get(0))
    writer.pause(group.seg.id, 0, already_paused=paused_here)
    layout = (
        "center"
        if is_center_epigraph(span.text_val, group.seg_pos == 0, span.primary_ann.block_type)
        or (span.span_start, span.span_end) in writer.cues.center_spans
        else "default"
    )
    writer.blocks.append(
        NarrationBlock(
            id=_unique_block_id(block_id(group.seg.id, "narration", 0), writer.used_block_ids),
            text=span.text_val,
            presentation=span.pres_val,
            source_refs=[
                SourceRef(
                    segment=group.seg.id,
                    char_start=span.span_start,
                    char_end=span.span_end,
                    match=span.match_val,
                )
            ],
            confidence=span.primary_ann.confidence,
            actor=span.actor_id,
            target=span.target_id,
            expression=span.primary_ann.expression if span.actor_id else None,
            action=_narration_action(span),
            event_summary=span.primary_ann.event_summary,
            layout=layout,
            condition=span.primary_ann.condition,
            extensions=narration_extensions,
        )
    )
    writer.emitted_text = True


def _write_narration_lines(
    writer: SceneWriter,
    group: TextGroup,
    span: TextSpan,
    line_cues: dict[int, DirectedMusicCue],
    lines: NarrationLines,
) -> None:
    if span.target_id == span.actor_id:
        span.target_id = None
    actor_slice_idx = 0
    if span.actor_id and span.actor_id in writer.story.char_by_id:
        ac = writer.story.char_by_id[span.actor_id]
        ac_names = [n for n in [ac.display_name, *ac.aliases] if n]
        for s_i, (r_s, r_e) in enumerate(lines.ranges):
            if any(n in span.span_text[r_s:r_e] for n in ac_names):
                actor_slice_idx = s_i
                break
    sources = iter(group.merged_group)
    source = next(sources)
    for sub_idx, (rel_start, rel_end) in enumerate(lines.ranges):
        sub_start = span.span_start + rel_start
        sub_end = span.span_start + rel_end
        sl_text = span.span_text[rel_start:rel_end]
        while source.char_end <= sub_start:
            source = next(sources)
        if _absorb_spacing(writer, source.id, sub_start, sl_text):
            continue
        cue_line = lines.cue_lines.get(rel_start)
        paused_here = False
        if cue_line is not None:
            for cmd in group.sentence_commands.get(cue_line, []):
                writer.before_commands.setdefault(group.seg.id, []).append(
                    writer.stage_command(cmd, group.seg.id)
                )
            paused_here = writer.music_cue(line_cues.get(cue_line))
            if cue_line > 0:
                writer.line_effects(group.seg.id, cue_line)
        sent_idx_here = next(
            (idx for idx, s_obj in enumerate(group.seg.sentences) if s_obj.char_start == sub_start),
            0 if rel_start == 0 else -1,
        )
        if beat_span := writer.cues.beat_spans.get(sub_start):
            beat = beat_span[1]
            writer.pause(beat.at_segment, beat.at_sentence, already_paused=paused_here)
        is_actor_slice = sub_idx == actor_slice_idx
        if group.sentence_staged:
            is_actor_slice = any(
                e.at_sentence == sent_idx_here and span.actor_id in e.subjects
                for e in group.ann.staging_events
            )
        bid = block_id(group.seg.id, "narration", sub_idx)
        if lines.accent_bounds:
            # Keep existing block addresses for their original slice starts.
            bid = (
                block_id(group.seg.id, "narration", lines.original_indices[rel_start])
                if rel_start in lines.original_indices
                else block_id(group.seg.id, "narration_cut", rel_start)
            )
        writer.blocks.append(
            NarrationBlock(
                id=_unique_block_id(bid, writer.used_block_ids),
                text=sl_text,
                layout="center"
                if any(lo <= sub_start and sub_end <= hi for lo, hi in writer.cues.center_spans)
                else "default",
                presentation=span.primary_ann.presentation or "excerpt",
                source_refs=[
                    SourceRef(
                        segment=source.id,
                        char_start=sub_start,
                        char_end=sub_end,
                        match=span.match_val,
                    )
                ],
                confidence=span.primary_ann.confidence,
                actor=span.actor_id if is_actor_slice else None,
                target=span.target_id if is_actor_slice else None,
                expression=(
                    span.primary_ann.expression if (span.actor_id and is_actor_slice) else None
                ),
                action=_narration_action(span) if is_actor_slice else None,
                event_summary=(span.primary_ann.event_summary if is_actor_slice else None),
                condition=span.primary_ann.condition,
            )
        )
        writer.emitted_text = True
