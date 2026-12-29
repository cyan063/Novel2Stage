"""Group compatible source segments and determine their verbatim span and participants."""

from dataclasses import dataclass

from n2s.core.models import (
    CommandBlock,
    PresentationType,
)
from n2s.core.models_internal import (
    Segment,
    SegmentAnnotation,
    performance_sentences,
)
from n2s.stages.det.assembly_source import _remap_char
from n2s.stages.det.scene_writer import SceneWriter
from n2s.stages.identity import is_attribution_lead


@dataclass
class TextGroup:
    seg_pos: int
    seg_cursor: int
    seg: Segment
    ann: SegmentAnnotation
    merged_group: list[Segment]
    merged_anns: list[SegmentAnnotation]
    sentence_commands: dict[int, list[CommandBlock]]
    sentence_staged: bool
    time_by_start: dict[int, str]
    following_quote_ann: SegmentAnnotation | None
    adjacent_quote_ann: SegmentAnnotation | None
    has_group_after_cmds: bool


def read_group(writer: SceneWriter, seg_cursor: int) -> TextGroup:
    seg_pos = seg_cursor
    seg = writer.scene_segments[seg_cursor]
    ann = writer.story.annotation(seg)
    merged_group = [seg]
    merged_anns = [ann]
    sentence_commands = writer.sc_staged.commands_by_sentence.get(seg.id, {})
    sentence_staged = seg.id in writer.sc_staged.commands_by_sentence
    time_by_start = {}
    if ann.time_changes and ann.block_type == "narration" and not ann.condition:
        sentence_commands = sentence_commands.copy()
        for i, sentence in enumerate(performance_sentences(seg, ann)):
            period = ann.time_changes.get(i)
            if period in writer.options.vocab.time_of_day and period != "unknown":
                # Preserve the sentence boundary even without a stage command.
                sentence_commands.setdefault(i, [])
                time_by_start[sentence.char_start] = period
    seg_cursor += 1
    has_group_after_cmds = bool(writer.sc_staged.commands_after_segment.get(seg.id))
    if writer.can_merge_narration(seg, ann) and not (sentence_commands or has_group_after_cmds):
        while seg_cursor < len(writer.scene_segments):
            nxt_seg = writer.scene_segments[seg_cursor]
            nxt_ann = writer.story.annotation(nxt_seg)
            if (
                nxt_seg.paragraph_id != seg.paragraph_id
                or nxt_seg.char_start != merged_group[-1].char_end
                or nxt_ann.actor not in (None, merged_anns[-1].actor)
                or not writer.can_merge_narration(nxt_seg, nxt_ann)
                or nxt_ann.time_changes
                or writer.sc_staged.commands_after_segment.get(nxt_seg.id)
                or writer.sc_staged.commands_by_segment.get(nxt_seg.id)
                or writer.sc_staged.commands_by_sentence.get(nxt_seg.id)
                or nxt_seg.id in writer.cues.music_by_seg
                or nxt_seg.id in writer.cues.sfx_by_seg
                or nxt_seg.id in writer.cues.effects_by_seg
                or nxt_seg.id in writer.cues.items_by_seg
                or nxt_seg.id in writer.cues.cgs_by_seg
            ):
                break
            merged_group.append(nxt_seg)
            merged_anns.append(nxt_ann)
            seg_cursor += 1

    following_quote_ann = adjacent_quote_ann = None
    if (
        ann.block_type not in ("dialogue", "thought")
        and not has_group_after_cmds
        and not ann.condition
        and seg.id not in writer.cues.choices_by_seg
        and seg_cursor < len(writer.scene_segments)
        and writer.scene_segments[seg_cursor].paragraph_id == seg.paragraph_id
    ):
        cand_q_seg = writer.scene_segments[seg_cursor]
        cand_q_ann = writer.story.annotation(cand_q_seg)
        if (
            cand_q_ann.block_type in ("dialogue", "thought")
            and not cand_q_ann.condition
            and cand_q_seg.id not in writer.cues.choices_by_seg
            and (ann.presence == "silhouette") == (cand_q_ann.presence == "silhouette")
            and (ann.actor is None or ann.actor == cand_q_ann.speaker)
        ):
            adjacent_quote_ann = cand_q_ann
            if (
                cand_q_seg.id not in writer.story.reveal_segments
                and not sentence_staged
                and not time_by_start
                and not ann.stage_from_events
                and (
                    ann.actor is not None
                    or (len(merged_group) == 1 and is_attribution_lead(seg, cand_q_seg, ann))
                )
            ):
                following_quote_ann = cand_q_ann
    return TextGroup(
        seg_pos=seg_pos,
        seg_cursor=seg_cursor,
        seg=seg,
        ann=ann,
        merged_group=merged_group,
        merged_anns=merged_anns,
        sentence_commands=sentence_commands,
        sentence_staged=sentence_staged,
        time_by_start=time_by_start,
        following_quote_ann=following_quote_ann,
        adjacent_quote_ann=adjacent_quote_ann,
        has_group_after_cmds=has_group_after_cmds,
    )


@dataclass
class TextSpan:
    is_edited: bool
    span_text: str
    span_start: int
    span_end: int
    primary_ann: SegmentAnnotation
    text_val: str
    pres_val: PresentationType
    match_val: str
    actor_id: str | None
    target_id: str | None


def text_span(writer: SceneWriter, group: TextGroup) -> TextSpan:
    # 生成文本块（dialogue / thought / narration）
    is_edited = group.ann.edited_text is not None
    span_text = "".join(s.text for s in group.merged_group)
    span_start = group.merged_group[0].char_start
    span_end = group.merged_group[-1].char_end
    primary_ann = next((a for a in group.merged_anns if a.actor), group.ann)
    text_val = (
        group.ann.edited_text if is_edited and group.ann.edited_text is not None else span_text
    )
    pres_val: PresentationType = (
        group.ann.presentation
        if group.ann.presentation is not None
        else ("condensed" if is_edited else "verbatim")
    )
    match_val = "derived" if (is_edited or pres_val == "condensed") else "exact"

    raw_actor = primary_ann.actor
    raw_target = primary_ann.target
    if (
        raw_actor is None
        and group.following_quote_ann is not None
        and group.following_quote_ann.presence != "offscreen"
        and group.following_quote_ann.speaker
    ):
        raw_actor = group.following_quote_ann.speaker
        raw_target = raw_target or group.following_quote_ann.target

    actor_id = _remap_char(raw_actor, writer.story.redirects)
    if (
        group.sentence_staged
        and actor_id not in writer.on_stage
        and not any(actor_id in event.subjects for event in group.ann.staging_events)
    ):
        actor_id = None
    if actor_id and (
        actor_id not in writer.story.char_by_id
        or (writer.effective_present and actor_id not in writer.effective_present)
    ):
        actor_id = None
    target_id = _remap_char(raw_target, writer.story.redirects)
    if target_id and (
        target_id not in writer.story.char_by_id
        or (writer.effective_present and target_id not in writer.effective_present)
    ):
        target_id = None
    return TextSpan(
        is_edited=is_edited,
        span_text=span_text,
        span_start=span_start,
        span_end=span_end,
        primary_ann=primary_ann,
        text_val=text_val,
        pres_val=pres_val,
        match_val=match_val,
        actor_id=actor_id,
        target_id=target_id,
    )
