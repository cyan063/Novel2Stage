"""Compile one planned scene, in source order, to playable blocks."""

from n2s.core.ids import block_id
from n2s.core.models import (
    AssetRequest,
    ChoiceBlock,
    CommandBlock,
    EffectBlock,
    NarrationBlock,
    Scene,
    SceneEdge,
    SetBlock,
    SourceSpan,
    TransitionSpec,
)
from n2s.core.models_internal import Issue
from n2s.core.scene_lighting import TIME_CUE
from n2s.stages.ai.s6_direction import MOOD_TO_BGM
from n2s.stages.det.assembly_source import _remap_char, _unique_block_id
from n2s.stages.det.reading import (
    mark_reading_direction,
    repair_quote_seams,
    stage_dialogue_reactions,
)
from n2s.stages.det.scene_groups import TextGroup, read_group, text_span
from n2s.stages.det.scene_performance import bind_group_performance
from n2s.stages.det.scene_text import write_narration, write_spoken
from n2s.stages.det.scene_writer import SceneWriter


def write_group(writer: SceneWriter, group: TextGroup) -> None:
    seg_choices = writer.cues.choices_by_seg.get(group.seg.id, [])
    anchors = [s.id for s in group.merged_group]
    if group.following_quote_ann:
        anchors.append(group.following_quote_ann.segment_id)
    for sid in anchors:
        commands = writer.sc_staged.commands_by_segment.get(sid)
        if commands and sid not in writer.before_commands:
            writer.before_commands[sid] = [writer.stage_command(cmd, sid) for cmd in commands]

    for choice in seg_choices:
        if choice.position == "before" and not choice.replace_segment:
            writer.blocks.append(writer.choice_block(choice, group.seg, []))

    if writer.cg_groups and not any(gs.id in writer.cues.cgs_by_seg for gs in group.merged_group):
        writer.cg_groups -= 1
        if not writer.cg_remaining or not writer.cg_groups or seg_choices or group.ann.condition:
            writer.cg_groups = 0
            writer.blocks.append(
                CommandBlock(
                    id=_unique_block_id(
                        block_id(group.seg.id, "event_cg_end", 0), writer.used_block_ids
                    ),
                    command="background",
                    asset=writer.bg_id,
                    transition=TransitionSpec(type="dissolve", duration=0.55),
                    extensions={"n2s.event_cg_end": True},
                )
            )

    seg_block_start_idx = len(writer.blocks)
    for grp_seg in group.merged_group:
        writer.line_effects(grp_seg.id)
    line_cues = writer.cues.music_by_seg.get(group.seg.id, {})
    span = text_span(writer, group)
    if group.ann.block_type in ("dialogue", "thought"):
        write_spoken(writer, group, span, line_cues)
        if writer.cg_groups and group.ann.block_type == "dialogue":
            writer.cg_remaining -= 1
    elif not write_narration(writer, group, span, line_cues, seg_choices):
        return
    elif group.time_by_start:
        for block in writer.blocks[seg_block_start_idx:]:
            if isinstance(block, NarrationBlock) and block.source_refs:
                if period := group.time_by_start.get(block.source_refs[0].char_start):
                    block.extensions[TIME_CUE] = period
    bind_group_performance(writer, group, span, seg_block_start_idx)
    for grp_seg in group.merged_group:
        for cmd in writer.sc_staged.commands_after_segment.get(grp_seg.id, []):
            writer.stage_command(cmd, grp_seg.id)
    if replace_choices := [c for c in seg_choices if c.replace_segment]:
        captured = writer.blocks[seg_block_start_idx:]
        del writer.blocks[seg_block_start_idx:]
        for rc in replace_choices:
            writer.blocks.append(writer.choice_block(rc, group.seg, captured))

    for choice in seg_choices:
        if choice.position == "after" and not choice.replace_segment:
            writer.blocks.append(writer.choice_block(choice, group.seg, []))


def open_scene(writer: SceneWriter, anchor_base: str, sc_idx: int, prev_timeline: str):
    if writer.plan.timeline != prev_timeline or (
        writer.plan.scope == "shot" and writer.plan.continuity != "continuous"
    ):
        bg_trans = "dissolve"
    elif sc_idx > 1:
        bg_trans = "wipe_lr"
    else:
        bg_trans = "fade"
    writer.blocks.append(
        CommandBlock(
            id=_unique_block_id(block_id(anchor_base, "bg", 0), writer.used_block_ids),
            command="background",
            asset=writer.bg_id,
            transition=TransitionSpec(type=bg_trans, duration=0.8),
        )
    )
    if writer.scene_segments:
        for init_cmd in writer.sc_staged.initial_commands:
            opening = writer.stage_command(init_cmd, writer.scene_segments[0].id)
            if opening.command == "show" and opening.character:
                writer.opening_portraits[opening.character] = opening

    primary_mood = writer.plan.mood[0] if writer.plan.mood else "calm"
    bgm_tag = writer.sc_dir.music_tag or MOOD_TO_BGM.get(primary_mood, "calm_slow")
    bgm_id = writer.assets.music(bgm_tag, writer.plan.chapter_id, writer.sc_dir.music_asset)
    writer.blocks.append(
        CommandBlock(
            id=_unique_block_id(block_id(anchor_base, "bgm", 0), writer.used_block_ids),
            command="music",
            action="play" if bgm_id else "stop",
            asset=bgm_id,
            fade=1.5,
        )
    )
    if writer.sc_dir.ambient_tag:
        default_amb_id = f"amb.{writer.sc_dir.ambient_tag}"
        amb_id = writer.assets.overrides.get(default_amb_id, default_amb_id)
        writer.assets.requests[amb_id] = (
            AssetRequest(kind="ambient", tag=writer.sc_dir.ambient_tag),
            "#000000",
        )
        writer.blocks.append(
            CommandBlock(
                id=_unique_block_id(block_id(anchor_base, "amb", 0), writer.used_block_ids),
                command="ambient",
                action="play",
                asset=amb_id,
                fade=1.5,
            )
        )

    persistent_effects = [eff for eff in writer.sc_dir.effects if eff.at_segment is None]
    for p_idx, p_eff in enumerate(persistent_effects):
        writer.blocks.append(
            EffectBlock(
                id=_unique_block_id(
                    block_id(anchor_base, "eff_start", p_idx), writer.used_block_ids
                ),
                effect=p_eff.effect,
                action="start",
                params=dict(p_eff.params),
            )
        )


def compile_scene(
    writer: SceneWriter, sc_id: str, sc_idx: int, prev_timeline: str, next_scene_id: str | None
) -> Scene:
    anchor_base = f"{sc_id}:{writer.plan.start_paragraph}"
    open_scene(writer, anchor_base, sc_idx, prev_timeline)
    cursor = 0
    while cursor < len(writer.scene_segments):
        group = read_group(writer, cursor)
        write_group(writer, group)
        cursor = group.seg_cursor
    if writer.options.issues is not None:
        for unbound in writer.cues.performances.values():
            for perf in unbound:
                writer.options.issues.append(
                    Issue(
                        level="warning",
                        code="S8_PERFORMANCE",
                        location=perf.at_segment,
                        message=f"{perf.actor}「{perf.after_text}」触发片段没有显示文本",
                    )
                )
    active = {}
    for block in writer.blocks:
        if isinstance(block, EffectBlock):
            if block.action == "start":
                active[block.effect] = block
            elif block.action == "stop" and not block.condition:
                active.pop(block.effect, None)
    for p_idx, p_eff in enumerate(active.values()):
        writer.blocks.append(
            EffectBlock(
                id=_unique_block_id(
                    block_id(anchor_base, "eff_stop", p_idx), writer.used_block_ids
                ),
                effect=p_eff.effect,
                action="stop",
                params={},
            )
        )

    remapped_variants = {
        _remap_char(k, writer.story.redirects) or k: v
        for k, v in writer.plan.character_variants.items()
        if (_remap_char(k, writer.story.redirects) or k) in writer.story.char_by_id
    }
    next_edges = [SceneEdge(to=next_scene_id)] if next_scene_id is not None else []
    has_branching = any(
        isinstance(b, (ChoiceBlock, SetBlock)) or getattr(b, "condition", None) is not None
        for b in writer.blocks
    )
    if writer.suppressed_commands:
        writer.blocks = [b for b in writer.blocks if b.id not in writer.suppressed_commands]
    if writer.options.effective_adaptation != "faithful":
        stage_dialogue_reactions(writer.blocks, 2 - writer.waits)
    writer.blocks = repair_quote_seams(
        writer.blocks,
        writer.scene_segments,
        writer.story.ann_by_seg,
        writer.cues.beat_spans,
        writer.options.sentence_max_chars,
    )
    mark_reading_direction(writer.blocks, writer.cues.beat_spans, writer.options.sentence_max_chars)
    return Scene(
        id=sc_id,
        chapter_id=writer.plan.chapter_id,
        title=writer.story.public_title(writer.plan.title, writer.scene_segments[0].id)
        if writer.scene_segments
        else writer.plan.title,
        extensions={"n2s.shot": {"evidence": writer.plan.boundary_evidence}}
        if writer.plan.scope == "shot"
        else {},
        type="branching" if has_branching else "linear",
        location_id=writer.loc_id,
        timeline=writer.plan.timeline,
        time_of_day=writer.plan.time_of_day,
        weather=writer.plan.weather,
        mood=writer.plan.mood,
        character_variants=remapped_variants,
        source_span=SourceSpan(
            **{"from": writer.plan.start_paragraph, "to": writer.plan.end_paragraph}
        ),
        blocks=writer.blocks,
        next=next_edges,
    )
