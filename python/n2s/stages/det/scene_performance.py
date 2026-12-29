"""Bind directed performances to the lines and portraits just emitted."""

from n2s.core.models import (
    DialogueBlock,
    NarrationBlock,
    ThoughtBlock,
)
from n2s.core.models_internal import Issue
from n2s.core.performance import PerformanceStep, resolve_performance
from n2s.stages.det.assembly_source import _remap_char
from n2s.stages.det.reading import (
    bind_performance,
    defer_entry_gestures,
)
from n2s.stages.det.s5_staging import resolve_baseline_expression
from n2s.stages.det.scene_groups import TextGroup, TextSpan
from n2s.stages.det.scene_writer import SceneWriter


def bind_group_performance(
    writer: SceneWriter, group: TextGroup, span: TextSpan, seg_block_start_idx: int
) -> None:
    for source, annotation in zip(group.merged_group, group.merged_anns, strict=True):
        arriving = {
            cmd.character
            for cmd in writer.before_commands.get(source.id, [])
            if cmd.extensions.get("n2s.entrance")
        }
        if arriving:
            for line in writer.blocks[seg_block_start_idx:]:
                if (
                    isinstance(line, (NarrationBlock, DialogueBlock, ThoughtBlock))
                    and line.action in {"enter", "rush_in"}
                    and (line.actor if isinstance(line, NarrationBlock) else line.speaker)
                    in arriving
                    and any(ref.segment == source.id for ref in line.source_refs)
                ):
                    line.action = None
        if not writer.sc_dir.performances:
            continue
        primary = (
            annotation.speaker
            if annotation.block_type in ("thought", "dialogue")
            else annotation.actor
        )
        primary = _remap_char(primary, writer.story.redirects)
        lines = writer.blocks[seg_block_start_idx:]
        steps_by_actor: dict[str, list[PerformanceStep]] = {}
        baseline_face = annotation.expression is None or (
            annotation.expression == "neutral" and annotation.evidence != "override"
        )
        if primary and primary in writer.timed_faces and baseline_face:
            steps_by_actor[primary] = []
        for perf in writer.cues.performances.pop(source.id, []):
            try:
                if perf.stage_only and (
                    writer.options.effective_adaptation == "faithful"
                    or annotation.edited_text is not None
                    or annotation.presentation == "verbatim"
                ):
                    perf = perf.model_copy(update={"stage_only": False})
                end = resolve_performance(
                    perf, source.text, writer.story.char_by_id, writer.options.vocab
                )
                bind_performance(perf, source.char_start + end, lines)
            except ValueError as error:
                if writer.options.issues is not None:
                    writer.options.issues.append(
                        Issue(
                            level="warning",
                            code="S8_PERFORMANCE",
                            location=source.id,
                            message=f"{perf.actor}「{perf.after_text}」{error}",
                        )
                    )
                continue
            steps_by_actor.setdefault(perf.actor, []).extend(perf.steps)
        for actor, steps in steps_by_actor.items():
            character = writer.story.char_by_id[actor]
            variant = writer.plan.character_variants.get(actor)
            if any(step.expression for step in steps):
                writer.timed_faces.add(actor)
            if not writer.story.before_reveal(character, source.id):
                for step in steps:
                    if step.expression:
                        writer.assets.portrait(
                            character, variant, step.expression, action=step.action
                        )
            writer.suppressed_commands.update(
                defer_entry_gestures(
                    actor,
                    steps,
                    primary == actor and baseline_face and actor in writer.timed_faces,
                    lines if source.id == span.primary_ann.segment_id else [],
                    writer.before_commands.get(source.id, []),
                    writer.opening_portraits.get(actor) if actor not in writer.acted else None,
                    resolve_baseline_expression(character, variant),
                    writer.new_shows,
                )
            )
            if any(step.action == "turn_away" for step in steps):
                for cmd in writer.turned_placements.get((source.id, actor), []):
                    cmd.facing = "left" if cmd.facing == "right" else "right"
        if primary:
            writer.acted.add(primary)
