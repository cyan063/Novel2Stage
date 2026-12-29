"""Coordinate staging across scenes, chapters and timeline changes."""

from dataclasses import dataclass
from typing import Literal

from n2s.core.models import CommandBlock
from n2s.core.models_internal import (
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    Segment,
    SegmentAnnotation,
    SourceDocument,
    StagedScenePlan,
    StagedScenesDocument,
    performance_sentences,
)
from n2s.stages.ai.quote_roles import REPORTED
from n2s.stages.det.stage_layout import DEFAULT_ALLOCATION_ORDER as DEFAULT_ALLOCATION_ORDER
from n2s.stages.det.stage_layout import LEFT_WING_SLOTS as LEFT_WING_SLOTS
from n2s.stages.det.stage_layout import RIGHT_WING_SLOTS as RIGHT_WING_SLOTS
from n2s.stages.det.stage_layout import STAGE_SLOTS as STAGE_SLOTS
from n2s.stages.det.stage_layout import TURN_ORIGIN as TURN_ORIGIN
from n2s.stages.det.stage_layout import S5Config, _OnStageSlot
from n2s.stages.det.stage_layout import resolve_baseline_expression as resolve_baseline_expression
from n2s.stages.det.stage_tracker import StageTracker
from n2s.stages.identity import cast_for_scene


def is_center_epigraph(text: str, is_first_in_scene: bool, block_type: str) -> bool:
    """只认原文标题。正文的全屏呈现由导演或作者逐句指定。"""
    return block_type == "title" and bool(text.strip())


@dataclass
class _StageContextFrame:
    """跨场景舞台栈帧（保存切入回忆/梦境前的 present 舞台快照）。"""

    location_id: str | None
    slots: list[_OnStageSlot]
    out_of_view: set[str]
    exited: dict[str, tuple[str, str] | None]
    companion_of: dict[str, str]
    portals: dict[str, str]


def _scene_annotations(
    segments: list[Segment], ann_by_seg: dict[str, SegmentAnnotation]
) -> dict[str, SegmentAnnotation]:
    annotations = {}
    for segment in segments:
        ann = ann_by_seg.get(segment.id)
        if ann is None:
            continue
        if (
            segment.kind == "quote"
            and ann.block_type == "dialogue"
            and ann.speaker_basis in REPORTED
            and ann.evidence != "override"
        ):
            ann = ann.model_copy(update={"presence": "offscreen"})
        annotations[segment.id] = ann
    return annotations


def stage_all_scenes(
    document: SourceDocument,
    entities: EntityTable,
    scene_plans: ScenePlanDocument,
    annotations_doc: SceneAnnotationsDocument,
    *,
    cfg: S5Config | None = None,
    only_scenes: set[str] | None = None,
    previous: StagedScenesDocument | None = None,
    reset_at_chapter_gaps: bool = False,
    relations: dict[str, dict[tuple[str, str], str]] | None = None,
    cast_history: dict[str, dict[str, dict]] | None = None,
) -> StagedScenesDocument:
    """为全部（或指定的）场景推导舞台调度命令并输出 ``StagedScenesDocument``。"""
    config = cfg or S5Config()
    para_index = {p.id: i for i, p in enumerate(document.paragraphs)}
    seg_order = {s.id: i for i, s in enumerate(document.segments)}
    reveal_after = {s.id for s in document.segments if s.kind == "quote"}
    reveal_after.update(
        cue.narration_segment_id
        for s in document.segments
        for cue in s.attribution_cues
        if cue.type == "post"
    )
    seg_to_para = {s.id: s.paragraph_id for s in document.segments}
    segments_by_para: dict[str, list[Segment]] = {}
    for segment in document.segments:
        segments_by_para.setdefault(segment.paragraph_id, []).append(segment)
    ann_by_seg: dict[str, SegmentAnnotation] = {
        a.segment_id: a for a in annotations_doc.annotations
    }
    prev_by_key: dict[str, StagedScenePlan] = (
        {s.scene_key: s for s in previous.scenes} if previous is not None else {}
    )

    stage_stack: list[_StageContextFrame] = []
    prev_plan: ScenePlan | None = None
    previous_frame: _StageContextFrame | None = None

    staged_scenes: list[StagedScenePlan] = []
    chapter_order = {chapter.id: i for i, chapter in enumerate(document.chapters)}
    for plan in scene_plans.scenes:
        if (
            reset_at_chapter_gaps
            and prev_plan is not None
            and (chapter_order[plan.chapter_id] - chapter_order[prev_plan.chapter_id] > 1)
        ):
            prev_plan = None
            previous_frame = None
            stage_stack.clear()
        start_i = para_index.get(plan.start_paragraph, 0)
        end_i = para_index.get(plan.end_paragraph, len(document.paragraphs) - 1)
        scene_segments = [
            segment
            for paragraph in document.paragraphs[start_i : end_i + 1]
            for segment in segments_by_para.get(paragraph.id, ())
        ]
        scene_annotations = _scene_annotations(scene_segments, ann_by_seg)

        # 维护跨场景 Stage Context Stack（压栈 / 弹栈 / 同地继承）
        restored_frame: _StageContextFrame | None = None
        resumed_present = False
        if prev_plan is not None and previous_frame is not None:
            if prev_plan.timeline == "present" and plan.timeline in ("flashback", "imagined"):
                stage_stack.append(previous_frame)
            elif prev_plan.timeline in ("flashback", "imagined") and plan.timeline == "present":
                if stage_stack:
                    top = stage_stack.pop()
                    if plan.continuity != "time_jump" and (
                        top.location_id == plan.location_id
                        or top.location_id is None
                        or plan.location_id is None
                    ):
                        restored_frame = top
                        resumed_present = True
            elif (
                prev_plan.timeline == plan.timeline
                and plan.location_id is not None
                and plan.location_id == prev_plan.location_id
                and plan.continuity == "continuous"
            ):
                restored_frame = previous_frame

        narrator_mode = _narrator_mode(entities, scene_segments, scene_annotations, plan)

        present = scene_cast(plan, scene_segments, scene_annotations, entities.id_redirects)
        if narrator_mode == "offstage":
            present.discard("char_narrator_self")
        else:
            present.add("char_narrator_self")
        reset_roles = {
            c.id
            for c in entities.characters
            if c.is_episodic
            and prev_plan
            and (
                prev_plan.chapter_id != plan.chapter_id
                or prev_plan.location_id != plan.location_id
                or prev_plan.timeline != plan.timeline
                or plan.continuity == "time_jump"
            )
        }
        seed_current = not resumed_present or bool(plan.boundary_evidence)
        exited = (
            {c: path for c, path in restored_frame.exited.items() if c not in reset_roles}
            if restored_frame
            else {}
        )
        if exited and plan.boundary_evidence:
            for line in scene_annotations.values():
                if (
                    line.speaker in exited
                    and line.speaker in plan.characters_present
                    and line.block_type == "dialogue"
                    and line.presence == "on_stage"
                    and not (line.needs_review or line.condition)
                ):
                    exited.pop(line.speaker)
        profiles = cast_history.get(plan.scene_key, {}) if cast_history is not None else None
        tracker = StageTracker(
            scene_plan=plan,
            effective_present=present if plan.characters_present else set(),
            relations=(relations or {}).get(plan.scene_key, {})
            if plan.timeline == "present"
            else {},
            entities=cast_for_scene(entities, profiles),
            cfg=config,
            seg_order=seg_order,
            reveal_after=reveal_after,
            para_order=para_index,
            seg_to_para=seg_to_para,
            companion_of={
                a: b
                for a, b in restored_frame.companion_of.items()
                if a not in reset_roles and b not in reset_roles
            }
            if restored_frame
            else {},
            out_of_view=restored_frame.out_of_view - reset_roles if restored_frame else set(),
            exited_in_scene=exited,
            portals=restored_frame.portals.copy() if restored_frame else {},
            narrator_mode=narrator_mode,
        )
        anchor_seg_id = scene_segments[0].id if scene_segments else f"{plan.scene_key}.s00"
        if restored_frame:
            restored_slots = [s for s in restored_frame.slots if s.character_id not in reset_roles]
            if seed_current:
                restored_slots = [s for s in restored_slots if s.character_id in present]
            if restored_slots:
                tracker.restore_from_snapshot(restored_slots, anchor_seg_id)
                if not resumed_present and prev_plan:
                    for cmd in tracker.initial_commands:
                        cmd.extensions["n2s.continues_from"] = prev_plan.start_paragraph
        if seed_current:
            tracker.seed_initial_presence(scene_segments, scene_annotations)

        cmds_by_seg, cmds_by_sentence, cmds_after_seg = _segment_commands(
            scene_segments, scene_annotations, tracker
        )

        if (
            only_scenes is not None
            and plan.scene_key not in only_scenes
            and plan.scene_key in prev_by_key
        ):
            staged_scenes.append(prev_by_key[plan.scene_key].model_copy(deep=True))
        else:
            staged_scenes.append(
                StagedScenePlan(
                    scene_key=plan.scene_key,
                    initial_commands=tracker.mask_unrevealed(
                        tracker.initial_commands, anchor_seg_id
                    ),
                    commands_by_segment=cmds_by_seg,
                    commands_by_sentence=cmds_by_sentence,
                    commands_after_segment=cmds_after_seg,
                )
            )
        prev_plan = plan
        previous_frame = _StageContextFrame(
            location_id=plan.location_id,
            slots=[s.clone() for s in tracker.on_stage],
            out_of_view=tracker.out_of_view.copy(),
            exited=tracker.exited_in_scene.copy(),
            companion_of=tracker.companion_of.copy(),
            portals=tracker.portals,
        )

    return StagedScenesDocument(scenes=staged_scenes)


def _narrator_mode(entities, scene_segments, scene_annotations, plan):
    # 判定第一人称叙述者“我”（char_narrator_self）在本场景的三态模式：
    # interactive（亲历对话互动）| introspective（独处内省）| offstage（场外往事转述）
    has_narrator_char = any(c.id == "char_narrator_self" for c in entities.characters)
    narrator_mode: Literal["interactive", "introspective", "offstage"] = "offstage"
    if has_narrator_char:
        has_narr_dlg = False
        has_targeted_narr = False
        has_other_dlg = False
        has_narr_intro = False
        for s in scene_segments:
            a = scene_annotations.get(s.id)
            if a is None:
                continue
            spk_id = entities.id_redirects.get(a.speaker, a.speaker) if a.speaker else None
            act_id = entities.id_redirects.get(a.actor, a.actor) if a.actor else None
            tgt_id = entities.id_redirects.get(a.target, a.target) if a.target else None
            if a.block_type == "dialogue":
                if spk_id == "char_narrator_self":
                    has_narr_dlg = True
                elif spk_id not in (None, "char_unknown"):
                    has_other_dlg = True
            if tgt_id == "char_narrator_self" and (spk_id or act_id) not in (
                None,
                "char_narrator_self",
                "char_unknown",
                "char_crowd",
            ):
                has_targeted_narr = True
            if (a.block_type == "thought" and spk_id == "char_narrator_self") or (
                a.block_type == "narration" and act_id == "char_narrator_self"
            ):
                has_narr_intro = True
        if has_narr_dlg or has_targeted_narr:
            narrator_mode = "interactive"
        elif not has_other_dlg and (
            has_narr_intro or plan.characters_present == ["char_narrator_self"]
        ):
            narrator_mode = "introspective"
    return narrator_mode


def scene_cast(plan, scene_segments, scene_annotations, redirects) -> set[str]:
    """S3 是镜头概览，S4 的在场证据也适用于同地切镜和成品署名。"""
    present = set(plan.characters_present)
    for seg in scene_segments:
        ann = scene_annotations.get(seg.id)
        if ann is None:
            continue
        if ann.block_type == "dialogue" and ann.presence != "offscreen" and ann.speaker:
            present.add(ann.speaker)
            if ann.speaker == "char_crowd":
                present.update(ann.speaker_members)
        elif ann.actor and (
            ann.evidence == "override"
            or ann.action in ("enter", "rush_in", "leave", "flee", "fall")
            or ann.presence == "exit"
        ):
            present.add(ann.actor)
        for event in ann.staging_events:
            if event.kind in ("enter", "place", "move", "swap"):
                present.update(event.subjects)
                present.update(event.anchors)
            elif (
                event.kind == "exit"
                and not ann.condition
                and ann.presence != "offscreen"
                and (event.evidence_text or ann.evidence == "override")
            ):
                present.update(event.subjects)
    return {redirects.get(cid, cid) for cid in present}


def _segment_commands(scene_segments, scene_annotations, tracker):
    cmds_by_seg: dict[str, list[CommandBlock]] = {}
    cmds_by_sentence: dict[str, dict[int, list[CommandBlock]]] = {}
    cmds_after_seg: dict[str, list[CommandBlock]] = {}
    for seg in scene_segments:
        ann = scene_annotations.get(seg.id) or SegmentAnnotation(
            segment_id=seg.id,
            block_type="dialogue" if seg.kind == "quote" else "narration",
            speaker="char_unknown" if seg.kind == "quote" else None,
        )
        sentences = performance_sentences(seg, ann)
        if sentences and (
            ann.stage_from_events or any(e.at_sentence is not None for e in ann.staging_events)
        ):
            cmds_by_sentence[seg.id] = tracker.commands_for_sentences(ann, len(sentences))
        else:
            before_cmds = tracker.commands_before_segment(ann)
            if before_cmds:
                cmds_by_seg[seg.id] = before_cmds
        after_cmds = tracker.commands_after_segment(ann, len(sentences))
        if after_cmds:
            cmds_after_seg[seg.id] = after_cmds
    return cmds_by_seg, cmds_by_sentence, cmds_after_seg
