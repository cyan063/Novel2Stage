"""Assemble the playable package and publish its verification and run records."""

from datetime import UTC, datetime
from pathlib import Path

from n2s.core.exploration_map import bundle_map, load_map_hierarchy, map_hierarchy_path
from n2s.core.io import atomic_write_json
from n2s.core.models import (
    SPEC_VERSION,
    GenerationRun,
    GenerationRunsFile,
    StoryPackage,
)
from n2s.core.models_internal import (
    SceneAnnotationsDocument,
    SceneDirectionDocument,
    StagedScenesDocument,
)
from n2s.llm import LLMClient
from n2s.pipeline.cache import REQUEST_FAILURES, _override_files_key
from n2s.pipeline.chapter_cache import chapter_snapshot
from n2s.pipeline.context import BuildContext
from n2s.pipeline.metrics import _StageMetricsTracker
from n2s.pipeline.outfits import Outfits, apply_outfits
from n2s.pipeline.source import SourceScope
from n2s.pipeline.steps.assets import portrait_snapshot
from n2s.pipeline.steps.scene_replay import SceneReplay
from n2s.pipeline.steps.scenes import SceneSelection
from n2s.pipeline.workspace import CHAPTER_SELECTION_FILE
from n2s.stages.det.s8_assemble import FullAssemblyRequired, assemble_package


def assemble(
    build: BuildContext,
    source: SourceScope,
    selection: SceneSelection,
    annotations_doc: SceneAnnotationsDocument,
    staged_doc: StagedScenesDocument,
    direction_doc: SceneDirectionDocument,
    exploration,
    replay: SceneReplay | None = None,
) -> tuple[StoryPackage, Path]:
    s8_trk = _StageMetricsTracker("s8_assemble", None, on_progress=build.on_progress)
    effective_libs = (
        build.options.library_dirs
        if build.options.library_dirs is not None
        else (build.ws.library_dirs or [])
    )
    effective_chain = build.ws.resolver_chain or ["local_library", "placeholder"]
    target_pack_dir = build.pack_out_dir or build.ws.default_pack_dir

    def compile_package(reuse: tuple[str, StoryPackage] | None = None) -> StoryPackage:
        return assemble_package(
            source.doc,
            selection.entities,
            selection.scene_plans,
            annotations_doc,
            target_pack_dir,
            staged_doc=staged_doc,
            direction_doc=direction_doc,
            title=build.ws.title,
            license_spdx=build.ws.license_spdx,
            library_dirs=effective_libs,
            resolver_chain=effective_chain,
            min_score=build.ws.min_score,
            pin=build.ws.pin and (source.cumulative or not build.options.force),
            bundled_music=build.ws.bundled_music,
            music_tags=build.settings.music_tags,
            library_style=build.settings.library_style,
            issues=build.all_issues,
            chapter_ids=source.included_chapters
            if source.cumulative
            else set(build.options.chapter_ids)
            if build.options.chapter_ids
            else None,
            cumulative=source.cumulative,
            exploration=exploration,
            ledger=selection.ledger,
            replay=reuse,
            adaptation_mode=build.ws.adaptation_mode,
        )

    previous = None
    if replay and not (exploration and exploration.windows):
        previous = replay.reusable_package(
            build, source, selection, annotations_doc, staged_doc, direction_doc
        )
    if previous:
        start = len(build.all_issues)
        try:
            pkg = compile_package(previous)
        except FullAssemblyRequired:
            del build.all_issues[start:]
        else:
            build.recompiled_scene = previous[0]
    if build.recompiled_scene is None:
        pkg = compile_package()
        apply_outfits(build.ws, pkg, Outfits.read(build.ws.root))
        build.map_proposal = bundle_map(pkg, target_pack_dir, build.ws.root, automatic=True)
    build.stage_records.append(s8_trk.finish(stage_cached=False))
    build.save_issues()
    return pkg, target_pack_dir


def record_run(
    build: BuildContext,
    source: SourceScope,
    selection: SceneSelection,
    annotations_doc: SceneAnnotationsDocument,
    pkg: StoryPackage,
    target_pack_dir: Path,
) -> dict:
    run_finished_iso = datetime.now(UTC).isoformat()
    issues_summary = {
        "error": sum(1 for i in build.all_issues if i.level == "error"),
        "warning": sum(1 for i in build.all_issues if i.level == "warning"),
        "info": sum(1 for i in build.all_issues if i.level == "info"),
    }
    ts_compact = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    run_seq = len(list(build.runs_dir.glob("run_*.json"))) + 1
    run_id = f"run_{run_seq:04d}_{ts_compact}_{source.doc.normalized_sha256[:6]}"
    current_run = GenerationRun(
        run_id=run_id,
        started_at=build.run_started_iso,
        finished_at=run_finished_iso,
        n2s_version=SPEC_VERSION,
        stages=build.stage_records,
        issues_summary=issues_summary,
    )
    atomic_write_json(build.runs_dir / f"{run_id}.json", current_run)
    generation = {
        "chapters": len(source.stage_doc.chapters),
        "completed_chapters": len(source.stage_doc.chapters),
        "characters": sum(
            c.id not in ("char_unknown", "char_crowd") for c in selection.entities.characters
        ),
        "dialogues": sum(a.block_type == "dialogue" for a in annotations_doc.annotations),
        "unknown_speakers": sum(
            a.block_type == "dialogue" and a.speaker in (None, "char_unknown")
            for a in annotations_doc.annotations
        ),
        "pending_speakers": sum(
            a.needs_review and a.block_type in ("dialogue", "thought")
            for a in annotations_doc.annotations
        ),
        "pending_merges": sum(d.needs_review for d in selection.entities.merge_decisions),
        "fallbacks": sum(
            "FALLBACK" in issue.code
            or any(issue.code in codes for codes in REQUEST_FAILURES.values())
            for issue in build.all_issues
        ),
    }
    if isinstance(build.llm, LLMClient):
        generation.update(
            {
                k: v - build.initial_metrics[k] if v is not None else None
                for k, v in build.llm.metrics().items()
            }
        )
    requests = (
        build.llm.request_log(build.initial_metrics["requests"])
        if isinstance(build.llm, LLMClient)
        else []
    )
    atomic_write_json(
        build.runs_dir / f"metrics_{run_id}.json", {**generation, "request_log": requests}
    )

    all_runs: list[GenerationRun] = []
    for run_file in sorted(build.runs_dir.glob("run_*.json")):
        try:
            all_runs.append(GenerationRun.model_validate_json(run_file.read_text(encoding="utf-8")))
        except Exception:
            continue
    if not all_runs:
        all_runs = [current_run]
    pkg.runs = GenerationRunsFile(runs=all_runs)
    atomic_write_json(target_pack_dir / "provenance" / "generation-runs.json", pkg.runs)
    build.cache.save()
    return generation


def validate_build(
    build: BuildContext,
    source: SourceScope,
    pkg: StoryPackage,
    target_pack_dir: Path,
    generation: dict,
    validate_package,
):
    if build.on_progress is not None:
        build.on_progress({"stage": "s9_validate", "status": "running"})
    report = validate_package(
        pkg if build.recompiled_scene else target_pack_dir, strict=True, vocab=build.ws_vocab
    )
    if report.ok and build.recompiled_scene:
        sid = build.recompiled_scene
        atomic_write_json(
            target_pack_dir / pkg.manifest.files.scenes / f"{sid}.json", pkg.scenes[sid]
        )
    if report.ok and not build.preview:
        if build.map_proposal is not None:
            current = load_map_hierarchy(build.ws.root)
            if current.areas != build.map_proposal.previous or not current.auto_regions:
                raise ValueError("生成期间地图归属有变动，请重新生成")
            atomic_write_json(
                map_hierarchy_path(build.ws.scratch or build.ws.root), build.map_proposal
            )
        built_snapshot = {
            **chapter_snapshot(source.stage_doc),
            "source_key": source.s0_raw_key,
            "segmentation_key": source.segmentation_key,
            "llm": build.llm_fp,
            "replay_key": source.replay_key,
            "override_files_key": _override_files_key(build.ws),
        }
        build.cache.state["s0_ingest"]["built_chapters"] = built_snapshot
        build.cache.state["s0_ingest"].pop("partial_chapters", None)
        if target_pack_dir == build.ws.default_pack_dir:
            build.cache.state["s7_assets"] = portrait_snapshot(build.ws.root)
        build.cache.save()
    if source.cumulative and report.ok:
        atomic_write_json(
            build.art / CHAPTER_SELECTION_FILE,
            {
                "chapter_ids": [chapter.id for chapter in source.stage_doc.chapters],
                **built_snapshot,
                "use_full_source": source.use_full_source,
            },
        )
    if build.on_progress is not None:
        build.on_progress(
            {
                "stage": "s9_validate",
                "status": "completed",
                "ok": report.ok,
                "generation": generation,
                "detail": f"共 {generation['chapters']} 章，{generation['dialogues']} 句对白，"
                f"待确认 {generation['pending_speakers']} 句",
            }
        )
    return pkg, report
