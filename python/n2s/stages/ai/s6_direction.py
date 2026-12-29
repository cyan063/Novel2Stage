"""Direct scenes with deterministic fallbacks and chapter-level pacing."""

from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed

from n2s.core.models_internal import (
    EntityTable,
    Issue,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    Segment,
    SegmentAnnotation,
    SourceDocument,
    StagedScenesDocument,
)
from n2s.core.vocab import Vocab, load_vocab
from n2s.llm import LLMClient
from n2s.llm.prompts import load_prompt
from n2s.stages.ai.direction_cues import (
    S6Config,
    _line_positions,
    _scene_beats,
    postprocess_scene_direction,
)
from n2s.stages.ai.direction_pacing import _pace_chapters
from n2s.stages.ai.direction_rules import MOOD_TO_BGM as MOOD_TO_BGM
from n2s.stages.ai.direction_rules import _rule_direct_scene
from n2s.stages.ai.direction_sfx import inferred_sound_lines, sound_line
from n2s.stages.ai.direction_windows import LLMDirectionResponse as LLMDirectionResponse
from n2s.stages.ai.direction_windows import LLMEffectItem as LLMEffectItem
from n2s.stages.ai.direction_windows import LLMSfxItem as LLMSfxItem
from n2s.stages.ai.direction_windows import _direct_windows
from n2s.stages.ai.direction_windows import _restore_direction_anchors as _restore_direction_anchors
from n2s.stages.ai.direction_windows import (
    _restore_performance_anchors as _restore_performance_anchors,
)
from n2s.stages.identity import cast_for_scene


def direct_scenes(
    document: SourceDocument,
    entities: EntityTable,
    scene_plans: ScenePlanDocument,
    annotations_doc: SceneAnnotationsDocument,
    *,
    llm: LLMClient | None = None,
    cfg: S6Config | None = None,
    work_title: str = "",
    story_brief: str = "",
    story_context: dict[str, list[str]] | None = None,
    cast_history: dict[str, dict[str, dict]] | None = None,
    vocab: Vocab | None = None,
    issues: list[Issue] | None = None,
    only_scenes: set[str] | None = None,
    previous: SceneDirectionDocument | None = None,
    staging: StagedScenesDocument | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> SceneDirectionDocument:
    """运行 S6 演出编排并输出 ``SceneDirectionDocument``（支持单场景增量复用）。"""
    config = cfg or S6Config()
    voc = vocab or load_vocab()
    genres = voc.effect_genres()
    if config.fx_genre in genres:
        excluded = genres - {config.fx_genre}
        allowed = {
            name: spec
            for name, spec in voc.effects.items()
            if spec.category not in excluded or name in ("character_hit", "dust_puff")
        }
        voc = voc.model_copy(update={"effects": allowed})
    cue_map = {cue: name for name, spec in voc.effects.items() for cue in spec.cues}
    sink = issues if issues is not None else []

    para_index = {p.id: i for i, p in enumerate(document.paragraphs)}
    by_paragraph: dict[str, list[Segment]] = defaultdict(list)
    for seg in document.segments:
        by_paragraph[seg.paragraph_id].append(seg)
    ann_by_seg: dict[str, SegmentAnnotation] = {
        a.segment_id: a for a in annotations_doc.annotations
    }
    valid_characters = {c.id for c in entities.characters}
    prev_by_key: dict[str, SceneDirection] = (
        {d.scene_key: d for d in previous.scenes} if previous is not None else {}
    )

    template = load_prompt("s6_direction", config.prompt_version) if llm is not None else None

    if only_scenes is not None:
        only_scenes = only_scenes | {
            p.scene_key for p in scene_plans.scenes if p.scene_key not in prev_by_key
        }

    def direct(plan: ScenePlan) -> tuple[SceneDirection, list[Issue], set[str]]:
        notes: list[Issue] = []
        reused = (
            prev_by_key.get(plan.scene_key)
            if only_scenes is not None and plan.scene_key not in only_scenes
            else None
        )
        if reused is not None and "beats" in reused.model_fields_set:
            return reused.model_copy(deep=True), notes, set()

        start_i = para_index.get(plan.start_paragraph, 0)
        end_i = para_index.get(plan.end_paragraph, len(document.paragraphs) - 1)
        scene_segments = [
            s for p in document.paragraphs[start_i : end_i + 1] for s in by_paragraph[p.id]
        ]

        raw_dir = _rule_direct_scene(plan, scene_segments, ann_by_seg, voc, cue_map)
        inferred_sfx_lines = inferred_sound_lines(raw_dir.sfx)
        if reused is not None:
            # Upgrade the retained chapters locally. Keep their authored/cached
            # sound and effects, even when the caller selected an unrelated chapter.
            upgraded = reused.model_copy(deep=True)
            upgraded.beats = _scene_beats(
                raw_dir.beats, _line_positions(scene_segments, ann_by_seg)
            )
            by_id = {seg.id: seg for seg in scene_segments}
            upgraded.sfx = []
            for sound in reused.sfx:
                seg = by_id.get(sound.at_segment)
                if seg is not None:
                    index = sound_line(sound, seg, ann_by_seg.get(seg.id), inferred_sfx_lines)
                    if index is not None:
                        upgraded.sfx.append(sound.model_copy(update={"at_sentence": index}))
            return upgraded, notes, set()

        reviewed = set()
        if llm is not None and template is not None:
            profiles = cast_history.get(plan.scene_key, {}) if cast_history is not None else None
            reviewed = _direct_windows(
                scene_segments,
                ann_by_seg,
                raw_dir,
                template,
                work_title,
                document,
                plan,
                voc,
                cast_for_scene(entities, profiles),
                story_brief,
                llm,
                valid_characters,
                notes,
                inferred_sfx_lines,
                (story_context or {}).get(plan.scene_key),
            )
        cleaned = postprocess_scene_direction(
            raw_dir,
            plan,
            scene_segments,
            valid_characters,
            vocab=voc,
            cfg=config,
            annotations=ann_by_seg,
            issues=notes,
            redirects=entities.id_redirects,
        )
        return cleaned, notes, reviewed

    # Windows within a scene share beats and music. Only separate scenes are independent.
    plans = scene_plans.scenes
    total = len(plans)
    workers = min(total, getattr(getattr(llm, "endpoint", None), "concurrency", 1))
    if on_progress and total:
        on_progress(0, total)
    if workers > 1 and getattr(llm, "mode", None) != "replay":
        with ThreadPoolExecutor(max_workers=workers) as pool:
            jobs = [pool.submit(direct, plan) for plan in plans]
            for done, job in enumerate(as_completed(jobs), 1):
                job.result()
                if on_progress:
                    on_progress(done, total)
            results = [job.result() for job in jobs]
    else:
        results = []
        for plan in plans:
            results.append(direct(plan))
            if on_progress:
                on_progress(len(results), total)
    directed_list = []
    reviewed_images = set()
    for direction, notes, reviewed in results:
        directed_list.append(direction)
        reviewed_images.update(reviewed)
        sink.extend(notes)
    _pace_chapters(
        scene_plans,
        para_index,
        document,
        by_paragraph,
        directed_list,
        only_scenes,
        ann_by_seg,
        previous=previous,
        reviewed_images=reviewed_images,
    )

    direction_doc = SceneDirectionDocument(
        scenes=directed_list,
        asset_overrides=dict(previous.asset_overrides) if previous is not None else {},
    )
    if any(d.event_cgs for d in directed_list):
        from n2s.stages.det.assembly_source import bind_event_cgs
        from n2s.stages.det.s5_staging import stage_all_scenes

        bind_event_cgs(
            document,
            entities,
            scene_plans,
            annotations_doc,
            direction_doc,
            staging or stage_all_scenes(document, entities, scene_plans, annotations_doc),
        )
    return direction_doc
