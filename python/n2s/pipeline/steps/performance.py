"""Stage, direct, and optionally prepare exploration for a package."""

from n2s.core.exploration_map import (
    effective_exploration,
    load_exploration_plan,
)
from n2s.core.ids import sha256_text
from n2s.core.io import atomic_write_json, dump_canonical_json
from n2s.core.models_internal import (
    SceneAnnotationsDocument,
    SceneDirectionDocument,
    StagedScenesDocument,
)
from n2s.pipeline.automatic_exploration import plan_automatic_exploration
from n2s.pipeline.cache import (
    SCENE_DIRECTION_REVISION,
    STAGING_REVISION,
    _file_sha256,
    _overrides_hash,
)
from n2s.pipeline.context import BuildContext
from n2s.pipeline.metrics import _StageMetricsTracker
from n2s.pipeline.overrides import (
    DIRECTION_OPS,
    apply_direction_overrides,
)
from n2s.pipeline.source import SourceScope
from n2s.pipeline.steps.scenes import SceneSelection, brief_key, brief_suffix
from n2s.stages.ai.direction_music import score_reprises
from n2s.stages.ai.direction_sfx import pace_foley
from n2s.stages.ai.s6_direction import S6Config
from n2s.stages.det.assembly_source import bind_event_cgs
from n2s.stages.det.s5_staging import S5Config, stage_all_scenes


def build_exploration(
    build: BuildContext,
    source: SourceScope,
    selection: SceneSelection,
    annotations_doc: SceneAnnotationsDocument,
):
    authored_exploration = load_exploration_plan(build.ws.root)
    exploration_tracker: _StageMetricsTracker | None = None

    def exploration_progress() -> None:
        nonlocal exploration_tracker
        exploration_tracker = _StageMetricsTracker(
            "exploration", build.llm, prompt_version="v4", on_progress=build.on_progress
        )

    automatic_exploration = plan_automatic_exploration(
        build.art,
        source.doc,
        selection.scene_plans,
        annotations_doc,
        selection.entities,
        authored_exploration,
        story_context=selection.ledger.after,
        visit_memory=selection.ledger.visits,
        story_brief=build.settings.story_brief,
        included=set(build.options.chapter_ids)
        if build.options.chapter_ids is not None
        else source.included_chapters or None,
        requested=set(build.options.chapter_ids or build.options.selected_chapters or []),
        llm=build.general_llm
        if build.options.auto_exploration and build.cache.from_idx <= 4
        else None,
        issues=build.all_issues,
        on_progress=exploration_progress,
    )
    if exploration_tracker is not None:
        build.stage_records.append(exploration_tracker.finish(stage_cached=False))
    return effective_exploration(authored_exploration, automatic_exploration)


def build_staging(
    build: BuildContext,
    source: SourceScope,
    selection: SceneSelection,
    annotations_doc: SceneAnnotationsDocument,
) -> StagedScenesDocument:
    s5_raw_cfg = build.settings.st_cfg.get("s5_staging", {})
    s2_path = build.art / "20_entities.json"
    s3_path = build.art / "30_scenes.json"
    s4_path = build.art / "40_annotations.json"
    s5_path = build.art / "50_staging.json"
    memory_path = build.art / "41_speaker_memory.json"
    s5_max_on_stage = int(s5_raw_cfg.get("max_on_stage", 7))
    s5_raw_key = sha256_text(
        f"{_file_sha256(memory_path)}:{_file_sha256(build.art / 'story_ledger.json')}:"
        f"{STAGING_REVISION}:{s5_max_on_stage}:{_file_sha256(s2_path)}:{_file_sha256(s3_path)}:{_file_sha256(s4_path)}"
    )
    s5_trk = _StageMetricsTracker("s5_staging", None, on_progress=build.on_progress)
    need_s5, _ = build.cache.decide(5, "s5_staging", s5_raw_key, s5_raw_key, s5_path)
    if not need_s5:
        staged_doc = StagedScenesDocument.model_validate_json(s5_path.read_text(encoding="utf-8"))
        build.stage_records.append(s5_trk.finish(stage_cached=True))
    else:
        prev_staged = (
            StagedScenesDocument.model_validate_json(s5_path.read_text(encoding="utf-8"))
            if s5_path.is_file()
            and build.cache.state.get("s5_staging", {}).get("revision") == STAGING_REVISION
            else None
        )
        s5_cfg = S5Config(max_on_stage=s5_max_on_stage)
        staged_doc = stage_all_scenes(
            source.doc,
            selection.entities,
            selection.scene_plans,
            annotations_doc,
            cfg=s5_cfg,
            relations=selection.ledger.relations,
            cast_history=selection.ledger.traits,
            # A manual correction can change the state inherited by later scenes.
            only_scenes=None
            if source.pending_chapters or build.options.replay_semantics
            else selection.only_scene_keys,
            previous=prev_staged,
            reset_at_chapter_gaps=source.cumulative,
        )
        atomic_write_json(s5_path, staged_doc)
        build.cache.state["s5_staging"] = {
            "raw_key": s5_raw_key,
            "effective_key": s5_raw_key,
            "revision": STAGING_REVISION,
        }
        build.stage_records.append(s5_trk.finish(stage_cached=False))
    return staged_doc


def build_direction(
    build: BuildContext,
    source: SourceScope,
    selection: SceneSelection,
    annotations_doc: SceneAnnotationsDocument,
    staging: StagedScenesDocument,
    direct_scenes,
) -> SceneDirectionDocument:
    s6_raw_cfg = build.settings.st_cfg.get("s6_direction", {})
    s2_path = build.art / "20_entities.json"
    s3_path = build.art / "30_scenes.json"
    s4_path = build.art / "40_annotations.json"
    s6_raw_path = build.art / "60_direction.raw.json"
    s6_path = build.art / "60_direction.json"
    s6_prompt_version = str(s6_raw_cfg.get("prompt_version", "v1"))
    context_keys = {}
    for plan in selection.scene_plans.scenes:
        key = plan.scene_key
        lines = selection.ledger.before.get(key, [])
        profiles = selection.ledger.traits.get(key, {})
        if lines or profiles:
            context_keys[key] = sha256_text(dump_canonical_json([lines, profiles]))
    prior_context = build.cache.state.get("s6_direction", {}).get("context_keys", {})
    s6_raw_key = sha256_text(
        f"s6:{SCENE_DIRECTION_REVISION}:{s6_prompt_version}:"
        f"{_file_sha256(s2_path)}:{_file_sha256(s3_path)}:{_file_sha256(s4_path)}:{build.llm_fp}"
        + (f":style={build.settings.style_s6}" if build.settings.style_s6 else "")
        + f":fx={build.settings.fx_genre}"
        + brief_suffix(build)
        + (dump_canonical_json(context_keys) if context_keys else "")
    )
    s6_eff_key = sha256_text(
        f"{s6_raw_key}:{_file_sha256(build.art / '50_staging.json')}:"
        f"{_overrides_hash(build.overrides, DIRECTION_OPS)}"
    )
    s6_trk = _StageMetricsTracker(
        "s6_direction", build.llm, prompt_version=s6_prompt_version, on_progress=build.on_progress
    )
    need_s6_raw, need_s6_eff = build.cache.decide(
        6, "s6_direction", s6_raw_key, s6_eff_key, s6_path, s6_raw_path
    )
    targets = selection.only_scene_keys
    if not need_s6_raw and not need_s6_eff:
        direction_doc = SceneDirectionDocument.model_validate_json(
            s6_path.read_text(encoding="utf-8")
        )
        build.stage_records.append(s6_trk.finish(stage_cached=True))
    else:
        reuse = source.stage_reuse.get("s6_direction", source.reuse)
        prev_raw_dir = (
            SceneDirectionDocument.model_validate_json(s6_raw_path.read_text(encoding="utf-8"))
            if s6_raw_path.is_file()
            else None
        )
        if need_s6_raw or prev_raw_dir is None:
            if prev_raw_dir and source.pending_chapters:
                prev_raw_dir = reuse.direction(prev_raw_dir)
            s6_cfg = S6Config(
                prompt_version=s6_prompt_version,
                fx_genre=build.settings.fx_genre,
                max_effects_per_scene=int(s6_raw_cfg.get("max_effects_per_scene", 4)),
            )
            if source.pending_chapters and targets is not None:
                relocate = reuse.paragraphs
                old = {relocate[k]: v for k, v in prior_context.items() if k in relocate}
                targets = targets | {
                    k for k in old.keys() | context_keys.keys() if old.get(k) != context_keys.get(k)
                }
            elif build.cache.state.get("s6_direction", {}).get("story_brief_key", "") != brief_key(
                build
            ):
                targets = None
            raw_dir_doc = direct_scenes(
                source.doc,
                selection.entities,
                selection.scene_plans,
                annotations_doc,
                llm=build.general_llm,
                cfg=s6_cfg,
                work_title=build.ws.title,
                story_brief=build.settings.story_brief,
                story_context=selection.ledger.before,
                cast_history=selection.ledger.traits,
                vocab=build.ws_vocab,
                issues=build.all_issues,
                only_scenes=targets,
                previous=prev_raw_dir,
                staging=staging,
                on_progress=lambda done, total: s6_trk.progress(
                    "编排视听与转场", done, total, "幕"
                ),
            )
            atomic_write_json(s6_raw_path, raw_dir_doc)
        else:
            raw_dir_doc = prev_raw_dir
            if any("beats" not in scene.model_fields_set for scene in raw_dir_doc.scenes):
                raw_dir_doc = direct_scenes(
                    source.doc,
                    selection.entities,
                    selection.scene_plans,
                    annotations_doc,
                    only_scenes=set(),
                    previous=raw_dir_doc,
                    staging=staging,
                )
                atomic_write_json(s6_raw_path, raw_dir_doc)
        edited_cgs = any(e.op == "set_event_cg" for e in build.overrides.entries)
        gallery = {}
        if edited_cgs and s6_path.is_file():
            # A manual hold can outlive the nomination, so the published cue owns its ID.
            prior = SceneDirectionDocument.model_validate_json(s6_path.read_bytes())
            for scene in prior.scenes:
                for cg in scene.event_cgs:
                    sid = reuse.segment(cg.at_segment) if source.pending_chapters else cg.at_segment
                    if sid:
                        gallery[sid] = cg.cg_id
        direction_doc = apply_direction_overrides(
            raw_dir_doc,
            selection.scene_plans,
            build.overrides,
            source.doc,
            build.all_issues,
            gallery=gallery,
        )
        pace_foley(
            source.doc, selection.scene_plans.scenes, annotations_doc, direction_doc, build.ws_vocab
        )
        if not need_s6_raw or edited_cgs:
            bind_event_cgs(
                source.doc,
                selection.entities,
                selection.scene_plans,
                annotations_doc,
                direction_doc,
                staging,
            )
        redirects = selection.entities.id_redirects
        valid = {c.id for c in selection.entities.characters}
        for scene in direction_doc.scenes:
            for cue in (*scene.entrances, *scene.performances):
                cue.actor = redirects.get(cue.actor, cue.actor)
            scene.entrances = [cue for cue in scene.entrances if cue.actor in valid]
            scene.performances = [cue for cue in scene.performances if cue.actor in valid]
            for effect in scene.effects.copy():
                spec = build.ws_vocab.effects.get(effect.effect)
                if not spec:
                    continue
                for key, param in spec.params.items():
                    if param.type != "character_ref" or key not in effect.params:
                        continue
                    cid = effect.params[key]
                    if not isinstance(cid, str) or redirects.get(cid, cid) not in valid:
                        scene.effects.remove(effect)
                        break
                    effect.params[key] = redirects.get(cid, cid)
        atomic_write_json(s6_path, direction_doc)
        build.cache.state["s6_direction"] = {
            "revision": SCENE_DIRECTION_REVISION,
            "context_keys": context_keys if need_s6_raw or prev_raw_dir is None else prior_context,
            "story_brief_key": (
                brief_key(build)
                if need_s6_raw or prev_raw_dir is None
                else build.cache.state.get("s6_direction", {}).get("story_brief_key", "")
            ),
            "raw_key": s6_raw_key
            if need_s6_raw or build.cache.reuse_identity_edits
            else build.cache.state["s6_direction"]["raw_key"],
            "effective_key": s6_eff_key,
        }
        build.stage_records.append(s6_trk.finish(stage_cached=not need_s6_raw))
    ledger = selection.ledger
    plans = selection.scene_plans.scenes
    reprises = score_reprises(
        source.doc, selection.entities, plans, annotations_doc, direction_doc, ledger
    )
    ledger.music_sources = reprises
    if reprises:
        by_key = {d.scene_key: d for d in direction_doc.scenes}
        for plan in plans:
            if origin := reprises.get(plan.scene_key):
                chapter = ledger.chapters[plan.chapter_id]
                chapter.setdefault("music_motifs", {})[plan.scene_key] = {
                    "source_scene": origin,
                    "tag": by_key[origin].music_tag,
                }
        atomic_write_json(
            build.art / "story_ledger.json", ledger.snapshot(build.settings.visual_style)
        )
    source.checkpoint(build, "s6_direction", need_s6_raw, targets)
    return direction_doc
