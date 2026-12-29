"""Scene planning and selection for full and incremental builds."""

from dataclasses import dataclass, field

from n2s.core.ids import sha256_text
from n2s.core.io import atomic_write_json
from n2s.core.models_internal import (
    EntityTable,
    ScenePlanDocument,
    SourceDocument,
)
from n2s.pipeline.cache import _file_sha256, _overrides_hash
from n2s.pipeline.context import BuildContext
from n2s.pipeline.metrics import _StageMetricsTracker
from n2s.pipeline.overrides import (
    SCENE_OPS,
    apply_entity_overrides,
    apply_scene_overrides,
)
from n2s.pipeline.selection import _chapter_runs, _chapter_source_view, _resolve_target_scenes
from n2s.pipeline.source import SourceScope
from n2s.stages.ai.continuity import reconcile_timelines
from n2s.stages.ai.s2_merge import refine_scene_roles
from n2s.stages.ai.s3_scenes import S3Config, carry_ages, carry_outfits, refresh_scene_cast
from n2s.stages.det.story_ledger import StoryLedger


@dataclass
class SceneSelection:
    scene_plans: ScenePlanDocument
    entities: EntityTable
    only_scene_keys: set[str] | None
    only_seg_ids: set[str] | None
    preview_segments: set[str] | None
    ledger: StoryLedger = field(default_factory=StoryLedger)


def brief_key(build: BuildContext) -> str:
    brief = build.settings.story_brief
    return sha256_text(brief) if brief else ""


def brief_suffix(build: BuildContext) -> str:
    key = brief_key(build)
    return f":story_brief={key}" if key else ""


def scene_input_key(build: BuildContext, source: SourceScope) -> str:
    s2_path = build.art / "20_entities.json"
    return sha256_text(
        f"s3:v18:{source.scope_key}:{_file_sha256(s2_path)}:{build.llm_fp}"
        + (f":style={build.settings.style_s3}" if build.settings.style_s3 else "")
        + brief_suffix(build)
    )


def scene_effective_key(build: BuildContext, raw_key: str) -> str:
    return sha256_text(f"{raw_key}:age1:outfits4:{_overrides_hash(build.overrides, SCENE_OPS)}")


def build_scenes(
    build: BuildContext, source: SourceScope, entities: EntityTable, plan_scenes
) -> SceneSelection:
    s3_raw_cfg = build.settings.st_cfg.get("s3_scenes", {})
    reg_path = build.art / "id_registry.json"
    s2_raw_path = build.art / "20_entities.raw.json"
    s2_path = build.art / "20_entities.json"
    s3_raw_path = build.art / "30_scenes.raw.json"
    s3_path = build.art / "30_scenes.json"
    s3_raw_key = scene_input_key(build, source)
    s3_eff_key = scene_effective_key(build, s3_raw_key)
    s3_trk = _StageMetricsTracker(
        "s3_scenes", build.llm, prompt_version="v1", on_progress=build.on_progress
    )
    need_s3_raw, need_s3_eff = build.cache.decide(
        3, "s3_scenes", s3_raw_key, s3_eff_key, s3_path, s3_raw_path
    )
    if not need_s3_raw and not need_s3_eff:
        scene_plans = ScenePlanDocument.model_validate_json(s3_path.read_text(encoding="utf-8"))
        build.stage_records.append(s3_trk.finish(stage_cached=True))
    else:
        if need_s3_raw or not s3_raw_path.is_file():
            s3_cfg = S3Config(
                window_paragraphs=int(
                    s3_raw_cfg.get("window_paragraphs", S3Config.window_paragraphs)
                ),
                overlap_paragraphs=int(
                    s3_raw_cfg.get("overlap_paragraphs", S3Config.overlap_paragraphs)
                ),
                min_paragraphs=int(s3_raw_cfg.get("min_paragraphs", 2)),
                fallback_scene_paragraphs=int(s3_raw_cfg.get("fallback_scene_paragraphs", 12)),
                prompt_version=str(s3_raw_cfg.get("prompt_version", "v1")),
            )

            # S3 registers new locations in the effective table. They must not change retry prompts.
            raw_table = (
                EntityTable.model_validate_json(s2_raw_path.read_bytes())
                if s2_raw_path.is_file()
                else None
            )
            planned = 0
            total = len(source.pending_doc.paragraphs)

            def _plan(source: SourceDocument, preceding: dict[str, str] | None = None):
                nonlocal planned
                count = len(source.paragraphs)

                # Each contiguous chapter range is split, then reviewed before the next range.
                def report(done: int, review: bool) -> None:
                    processed = 2 * planned + (count if review else 0) + done
                    s3_trk.progress(
                        "复核场景衔接" if review else "划分场景",
                        done,
                        count,
                        "段",
                        stage_progress=processed / (2 * total),
                    )

                result = plan_scenes(
                    source,
                    entities,
                    llm=build.general_llm,
                    cfg=s3_cfg,
                    work_title=build.ws.title,
                    story_brief=build.settings.story_brief,
                    vocab=build.ws_vocab,
                    issues=build.all_issues,
                    preceding_scene=preceding,
                    known_locations=raw_table.locations if raw_table else None,
                    on_progress=lambda done: report(done, False),
                    on_review=lambda done: report(done, True),
                )
                planned += count
                return result

            if source.incremental:
                generated = source.pending_chapters or source.included_chapters
                kept = []
                if source.pending_chapters and source.previous_chapters and s3_raw_path.is_file():
                    previous = ScenePlanDocument.model_validate_json(
                        s3_raw_path.read_text(encoding="utf-8")
                    )
                    kept = source.stage_reuse.get("s3_scenes", source.reuse).scenes(previous).scenes
                    refresh_scene_cast(kept, source.stage_doc, entities)
                raw_scenes = ScenePlanDocument(scenes=kept)
                chapter_pos = {c.id: i for i, c in enumerate(source.doc.chapters)}
                location_names = {loc.id: loc.display_name for loc in entities.locations}
                character_names = {char.id: char.display_name for char in entities.characters}
                paragraphs = {paragraph.id: paragraph.text for paragraph in source.doc.paragraphs}
                previous_plans = (
                    source.stage_reuse.get("s3_scenes", source.reuse)
                    .scenes(
                        ScenePlanDocument.model_validate_json(s3_path.read_text(encoding="utf-8"))
                    )
                    .scenes
                    if kept and s3_path.is_file()
                    else kept
                )
                end_by_chapter = {
                    plan.chapter_id: plan
                    for plan in previous_plans
                    if plan.chapter_id not in generated
                }
                for run in _chapter_runs(source.doc, generated):
                    start = chapter_pos[run[0]]
                    prior = end_by_chapter.get(source.doc.chapters[start - 1].id) if start else None
                    preceding = None
                    if prior:
                        preceding = {
                            "title": prior.title,
                            "location": location_names.get(prior.location_id or "", ""),
                            "timeline": prior.timeline,
                            "cast": "、".join(
                                character_names[cid]
                                for cid in prior.characters_present
                                if cid in character_names
                            ),
                            "excerpt": paragraphs.get(prior.end_paragraph, "")[-180:],
                        }
                    raw_scenes.scenes.extend(
                        _plan(_chapter_source_view(source.doc, run), preceding).scenes
                    )
                order = {p.id: i for i, p in enumerate(source.doc.paragraphs)}
                raw_scenes.scenes.sort(key=lambda plan: order[plan.start_paragraph])
            else:
                raw_scenes = _plan(source.stage_doc)
            # Resolve against all chapters together, including reused scenes.
            # Split raw identities before applying any user edits so a later
            # override replay cannot silently undo the scene-specific IDs.
            if raw_table is not None and any(
                c.is_episodic and not c.portrait_source_id for c in entities.characters
            ):
                if refine_scene_roles(source.stage_doc, raw_table, raw_scenes, entities.locations):
                    atomic_write_json(s2_raw_path, raw_table)
                    updated = apply_entity_overrides(
                        raw_table, build.overrides, source.doc, build.all_issues
                    )
                    updated.locations = entities.locations
                    entities = updated
                    atomic_write_json(reg_path, entities.id_registry)
            atomic_write_json(s3_raw_path, raw_scenes)
            atomic_write_json(s2_path, entities)
            s3_raw_key = scene_input_key(build, source)
            s3_eff_key = scene_effective_key(build, s3_raw_key)
        else:
            raw_scenes = ScenePlanDocument.model_validate_json(
                s3_raw_path.read_text(encoding="utf-8")
            )
        if not need_s3_raw or source.pending_chapters:
            reconcile_timelines(raw_scenes.scenes)
        if not need_s3_raw:
            refresh_scene_cast(raw_scenes.scenes, source.stage_doc, entities)
        scene_plans = apply_scene_overrides(
            raw_scenes,
            build.overrides,
            source.doc,
            build.all_issues,
            within_chapters=source.cumulative,
        )
        valid = {c.id for c in entities.characters}
        for plan in scene_plans.scenes:
            plan.characters_present = list(
                dict.fromkeys(
                    dest
                    for cid in plan.characters_present
                    if (dest := entities.id_redirects.get(cid, cid)) in valid
                )
            )
            plan.character_variants = {
                dest: variant
                for cid, variant in plan.character_variants.items()
                if (dest := entities.id_redirects.get(cid, cid)) in valid
            }
        carry_outfits(scene_plans.scenes, source.doc)
        carry_ages(scene_plans.scenes, source.doc)
        atomic_write_json(s3_path, scene_plans)
        build.cache.state["s3_scenes"] = {
            "raw_key": s3_raw_key
            if need_s3_raw or build.cache.reuse_identity_edits
            else build.cache.state["s3_scenes"]["raw_key"],
            "effective_key": s3_eff_key,
        }
        build.stage_records.append(s3_trk.finish(stage_cached=not need_s3_raw))
    source.checkpoint(build, "s3_scenes", need_s3_raw)

    only_scene_keys, only_seg_ids = _resolve_target_scenes(
        build.options.scenes, scene_plans, source.doc, anchored=source.cumulative
    )
    if source.pending_chapters and not build.options.scenes:
        only_scene_keys = {
            plan.scene_key
            for plan in scene_plans.scenes
            if plan.chapter_id in source.pending_chapters
        }
        only_seg_ids = {seg.id for seg in source.pending_doc.segments}
    preview_segments = (
        {seg.id for seg in source.stage_doc.segments}
        if (build.preview or source.cumulative)
        else None
    )
    if only_seg_ids is None:
        only_seg_ids = preview_segments
    return SceneSelection(
        scene_plans=scene_plans,
        entities=entities,
        only_scene_keys=only_scene_keys,
        only_seg_ids=only_seg_ids,
        preview_segments=preview_segments,
    )
