"""Workspace build entry points and transactional chapter publication."""

import filecmp
import hashlib
import shutil
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from n2s.core.exploration_map import exploration_plan_path, map_hierarchy_path
from n2s.core.io import atomic_write_json, rename_with_retry
from n2s.core.loader import is_safe_relative_posix_path, load_package
from n2s.core.models import StoryPackage
from n2s.core.models_internal import (
    EntityTable,
    SourceDocument,
)
from n2s.core.stage_adaptation import AdaptationMode
from n2s.core.validate import ValidationReport, validate_package
from n2s.core.vocab import load_vocab
from n2s.ingest import ingest
from n2s.llm import LLMClient
from n2s.pipeline.cache import (
    ANNOTATION_REVISION,
    RAW_ARTIFACTS,
    SCENE_DIRECTION_REVISION,
    STAGING_REVISION,
    _chapter_history,
    _load_stage_cache,
    _override_files_key,
)
from n2s.pipeline.context import STAGE_ALIASES as STAGE_ALIASES
from n2s.pipeline.context import (
    STAGE_ORDER,
    BuildOptions,
    prepare_build,
    resolve_stage_index,
)
from n2s.pipeline.metrics import _StageMetricsTracker
from n2s.pipeline.source import SourceArtifact, prepare_source
from n2s.pipeline.steps.annotations import build_annotations
from n2s.pipeline.steps.assets import stage_assets
from n2s.pipeline.steps.entities import extract_cast, merge_cast
from n2s.pipeline.steps.performance import build_direction, build_exploration, build_staging
from n2s.pipeline.steps.publish import assemble, record_run, validate_build
from n2s.pipeline.steps.scene_replay import SceneReplay
from n2s.pipeline.steps.scenes import build_scenes
from n2s.pipeline.workspace import (
    CHAPTER_SELECTION_FILE,
    GENERATED_LIBRARY_DIRNAME,
    Workspace,
    _make_ingest_config,
    _source_input,
    init_workspace,
    load_workspace,
    sync_full_source,
)
from n2s.pipeline.workspace import MAX_DEFAULT_PACK_PATH as MAX_DEFAULT_PACK_PATH
from n2s.stages.ai.s1_entities import extract_entities
from n2s.stages.ai.s2_merge import merge_entities
from n2s.stages.ai.s3_scenes import plan_scenes
from n2s.stages.ai.s4_annotate import annotate_segments
from n2s.stages.ai.s6_direction import direct_scenes
from n2s.stages.ai.speaker_memory import SpeakerMemory

__all__ = [
    "GENERATED_LIBRARY_DIRNAME",
    "MAX_DEFAULT_PACK_PATH",
    "STAGE_ALIASES",
    "STAGE_ORDER",
    "Workspace",
    "apply_workspace_assets",
    "build_chapter_selection",
    "build_workspace",
    "import_novel",
    "ingest",
    "init_workspace",
    "load_workspace",
    "resolve_stage_index",
    "sync_full_source",
]


def build_workspace(
    ws: Workspace,
    *,
    llm: LLMClient | None = None,
    speakers_only: bool = False,
    identity_review: bool = False,
    pack_out_dir: Path | None = None,
    force: bool = False,
    from_stage: str | None = None,
    to_stage: str | None = None,
    scenes: list[str] | None = None,
    chapter_ids: list[str] | None = None,
    selected_chapters: list[str] | None = None,
    use_full_source: bool = False,
    expected_source_sha256: str | None = None,
    replay_semantics: bool = False,
    auto_exploration: bool = False,
    library_dirs: list[Path] | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    prepare_story_brief: Callable[[SourceDocument, EntityTable], str | None] | None = None,
    source_artifact: SourceArtifact | None = None,
) -> tuple[StoryPackage | None, ValidationReport | None]:
    """在工程目录上按顺序运行 S0 → S9，支持确定性阶段缓存、人工补丁叠加与局部重跑。"""
    options = BuildOptions(
        speakers_only=speakers_only,
        identity_review=identity_review,
        force=force,
        from_stage=from_stage,
        to_stage=to_stage,
        scenes=scenes,
        chapter_ids=chapter_ids,
        selected_chapters=selected_chapters,
        use_full_source=use_full_source,
        expected_source_sha256=expected_source_sha256,
        replay_semantics=replay_semantics,
        auto_exploration=auto_exploration,
        library_dirs=library_dirs,
    )
    build = prepare_build(ws, options, llm, pack_out_dir, on_progress, prepare_story_brief)
    source = prepare_source(build, source_artifact)
    if build.to_idx < 1:
        build.cache.save()
        return None, None
    raw = extract_cast(build, source, extract_entities)
    if build.to_idx < 2:
        build.cache.save()
        return None, None
    entities, known_names = merge_cast(build, source, raw, merge_entities)
    if build.to_idx < 3:
        build.persist_overrides()
        build.save_issues()
        build.cache.save()
        return None, None
    selection = build_scenes(build, source, entities, plan_scenes)
    if build.to_idx < 4:
        build.persist_overrides()
        build.cache.save()
        return None, None
    replay = SceneReplay.capture(build, source, selection)
    annotations = build_annotations(build, source, selection, raw, known_names, annotate_segments)
    if build.to_idx < 5:
        build.persist_overrides()
        build.save_issues()
        build.cache.save()
        return None, None
    exploration = (
        build_exploration(build, source, selection, annotations) if build.to_idx >= 7 else None
    )
    staged = build_staging(build, source, selection, annotations)
    if build.to_idx < 6:
        build.persist_overrides()
        build.cache.save()
        return None, None
    direction = build_direction(build, source, selection, annotations, staged, direct_scenes)
    build.persist_overrides()
    build.save_issues()
    if build.to_idx < 7:
        build.cache.save()
        return None, None
    package, path = assemble(
        build, source, selection, annotations, staged, direction, exploration, replay
    )
    generation = record_run(build, source, selection, annotations, package, path)
    if build.to_idx < 8:
        return package, None
    return validate_build(build, source, package, path, generation, validate_package)


def apply_workspace_assets(
    ws: Workspace, *, scope: str, target: str, on_progress: Callable, rematch: bool = False
) -> ValidationReport:
    pack = ws.default_pack_dir
    if not (pack / "manifest.json").is_file():
        raise ValueError("请先生成章节或沿用已有试玩，再应用素材")
    if target and scope in ("all", "exploration_map"):
        raise ValueError("请选择对应的素材类别")
    if rematch and (scope not in ("portrait", "background", "music") or target):
        raise ValueError("请按人物立绘、场景背景或配乐音效整页匹配")
    tracker = _StageMetricsTracker("s7_assets", None, on_progress=on_progress)
    pkg = load_package(pack)
    old_files = {a.file for a in pkg.assets}
    if not all(is_safe_relative_posix_path(name) for name in old_files):
        raise ValueError("故事包中存在无效的素材路径")
    cache = _load_stage_cache(ws.artifacts_dir)
    before = cache.get("s7_assets")
    with tempfile.TemporaryDirectory(prefix=".n2s-assets-", dir=ws.root.parent) as temp:
        staged = Path(temp)
        counts = stage_assets(ws, pkg, staged, scope, target, cache, rematch=rematch)
        tracker.finish(stage_cached=False)
        tracker = _StageMetricsTracker("s9_validate", None, on_progress=on_progress)
        report = validate_package(
            pkg, strict=True, vocab=load_vocab(extra_vocab=ws.extra_vocab), staged_assets=staged
        )
        if report.ok:
            paths: list[tuple[Path | None, Path]] = []
            files = {a.file for a in pkg.assets}
            root = pack.resolve()
            for source in staged.rglob("*"):
                if not source.is_file():
                    continue
                dest = pack / source.relative_to(staged)
                if not dest.resolve().is_relative_to(root) or dest.is_dir():
                    raise ValueError(f"素材写入路径不合法：{dest.name}")
                if not dest.is_file() or not filecmp.cmp(source, dest, shallow=False):
                    paths.append((source, dest))
            for name in old_files - files:
                path = pack / name
                if (
                    name.startswith("assets/")
                    and path.is_file()
                    and path.resolve().is_relative_to(root)
                ):
                    paths.append((None, path))
            if cache.get("s7_assets") != before:
                atomic_write_json(staged / ".stage_cache.json", cache)
                paths.append((staged / ".stage_cache.json", ws.artifacts_dir / ".stage_cache.json"))
            on_progress({"status": "checkpoint", "generation": counts})
            _commit_build(staged, paths)
        tracker.finish(stage_cached=False)
        return report


def build_chapter_selection(
    ws: Workspace,
    chapter_ids: list[str],
    *,
    expected_source_sha256: str,
    use_full_source: bool = False,
    preview_seed: list[str] | None = None,
    reuse_preview_only: bool = False,
    llm: LLMClient | None = None,
    speakers_only: bool = False,
    identity_review: bool = False,
    force: bool = False,
    auto_exploration: bool = False,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    prepare_story_brief: Callable[[SourceDocument, EntityTable], str | None] | None = None,
) -> tuple[StoryPackage | None, ValidationReport | None]:
    """Compile selected chapters into the project package, committing only a validated build."""
    committed = ws.chapter_selection()
    use_full_source = use_full_source or bool(committed.get("use_full_source"))
    if use_full_source or ws.source_file.with_name(f".full_{ws.source_file.name}").exists():
        sync_full_source(ws)
    source, source_key = _source_input(ws, use_full_source=use_full_source)
    active_digest = (
        hashlib.sha256(ws.source_file.read_bytes()).digest() if use_full_source else None
    )
    saved_cache = _load_stage_cache(ws.artifacts_dir)
    has_package = (ws.default_pack_dir / "manifest.json").is_file()
    completed = set(committed.get("chapter_ids", []))
    history = committed or saved_cache.get("s0_ingest", {}).get("built_chapters", {})
    if has_package:
        history = _chapter_history(ws.artifacts_dir, history, saved_cache.get("s0_ingest", {}))
    source_changed = bool(history and history.get("source_key") != source_key)
    if source_changed:
        current = ingest(source, _make_ingest_config(ws))
        if current.normalized_sha256 != expected_source_sha256:
            raise ValueError("原文已变更，请重新选择要生成的章节")
    existing_scenes: list[str] | None = None
    package = None
    if has_package and not committed:
        package = load_package(ws.default_pack_dir)
        same_source = any(
            source.normalized_sha256 == expected_source_sha256 for source in package.sources.sources
        )
        if same_source or (source_changed and history.get("chapter_hashes")):
            completed = {chapter.id for chapter in package.chapters}
        if not set(chapter_ids) <= completed and not (source_changed and completed):
            raise ValueError("已有正式包使用不同的原文范围，请先保留该版本再用完整原文建立选章工程")
        if force:
            existing_scenes = [
                package.scenes[scene_id].source_span.from_
                for chapter in package.chapters
                if chapter.id in chapter_ids
                for scene_id in chapter.scene_ids
            ]

    pending = set(chapter_ids) - completed
    enable_identity_review = (
        has_package
        and not pending
        and not source_changed
        and not force
        and llm is not None
        and speakers_only
        and identity_review
        and not saved_cache.get("s2_merge", {}).get("identity_review")
    )
    refresh_entrances = (
        has_package
        and not pending
        and not source_changed
        and not force
        and (ws.artifacts_dir / "40_annotations.raw.json").is_file()
        and saved_cache.get("s4_annotate", {}).get("revision") != ANNOTATION_REVISION
    )
    refresh_memory = (
        has_package
        and not pending
        and not source_changed
        and not force
        and (ws.artifacts_dir / "40_annotations.raw.json").is_file()
        and SpeakerMemory.read(ws.artifacts_dir / "41_speaker_memory.json") is None
    )
    refresh_staging = (
        has_package
        and not pending
        and not source_changed
        and not force
        and (ws.artifacts_dir / "50_staging.json").is_file()
        and saved_cache.get("s5_staging", {}).get("revision") != STAGING_REVISION
    )
    refresh_direction = (
        has_package
        and not pending
        and not source_changed
        and not force
        and (ws.artifacts_dir / "60_direction.raw.json").is_file()
        and saved_cache.get("s6_direction", {}).get("revision") != SCENE_DIRECTION_REVISION
    )
    if (
        has_package
        and not pending
        and not source_changed
        and (not force or existing_scenes == [])
        and not refresh_direction
        and not refresh_staging
        and not refresh_entrances
        and not refresh_memory
        and not enable_identity_review
        and (
            not history.get("override_files_key")
            or history["override_files_key"] == _override_files_key(ws)
        )
    ):
        package = package or load_package(ws.default_pack_dir)
        return package, validate_package(
            package, strict=True, vocab=load_vocab(extra_vocab=ws.extra_vocab)
        )

    with tempfile.TemporaryDirectory(prefix=".n2s-chapters-", dir=ws.root.parent) as temp:
        staged = replace(ws, scratch=Path(temp))
        staged.artifacts_dir.mkdir()
        for source in ws.artifacts_dir.glob("*.json"):
            shutil.copy2(source, staged.artifacts_dir / source.name)
        if source_changed and not committed and has_package:
            atomic_write_json(
                staged.artifacts_dir / CHAPTER_SELECTION_FILE,
                {
                    **history,
                    "chapter_ids": sorted(completed),
                    "use_full_source": use_full_source,
                },
            )
        if ws.runs_dir.is_dir():
            shutil.copytree(ws.runs_dir, staged.runs_dir)
        if has_package:
            # A scratch build always compiles every scene, but resolution still needs pinned assets.
            previous = ws.default_pack_dir
            scene_dir = previous / "story" / "scenes"

            def skip_scenes(directory: str, names: list[str]) -> list[str]:
                if Path(directory) != scene_dir:
                    return []
                return [name for name in names if name.endswith(".json")]

            shutil.copytree(previous, staged.default_pack_dir, ignore=skip_scenes)
        seeded = False
        if preview_seed and not force and not committed and not has_package:
            preview_artifacts = ws.chapter_preview_artifacts(preview_seed)
            preview_key = _load_stage_cache(preview_artifacts).get("s0_ingest", {}).get("raw_key")
            if preview_key == source_key and all(
                (preview_artifacts / name).is_file() for name in RAW_ARTIFACTS
            ):
                for source in preview_artifacts.glob("*.json"):
                    shutil.copy2(source, staged.artifacts_dir / source.name)
                atomic_write_json(
                    staged.artifacts_dir / CHAPTER_SELECTION_FILE,
                    {
                        "chapter_ids": preview_seed,
                        "source_key": source_key,
                        "use_full_source": use_full_source,
                    },
                )
                seeded = True
        if reuse_preview_only and (not seeded or set(preview_seed or []) != set(chapter_ids)):
            raise ValueError("原有试玩已变更，请重新打开素材页或前往章节生成")
        original_overrides = ws.overrides_path.read_bytes() if ws.overrides_path.is_file() else None
        original_edits = _override_files_key(ws)
        authored_path = exploration_plan_path(ws.root)
        map_path = map_hierarchy_path(ws.root)
        original_map = map_path.read_bytes() if map_path.is_file() else None
        original_exploration = authored_path.read_bytes() if authored_path.is_file() else None
        if original_overrides is not None:
            staged.overrides_path.write_bytes(original_overrides)
        package, report = build_workspace(
            staged,
            llm=llm,
            speakers_only=speakers_only,
            identity_review=identity_review,
            force=force and existing_scenes is None,
            from_stage="s2_merge"
            if enable_identity_review
            else "s4_annotate"
            if refresh_entrances or existing_scenes is not None
            else "s6_direction"
            if refresh_direction and not (refresh_memory or refresh_staging)
            else None,
            scenes=existing_scenes,
            selected_chapters=chapter_ids
            if (committed or not has_package or source_changed)
            else None,
            use_full_source=use_full_source,
            expected_source_sha256=expected_source_sha256,
            replay_semantics=(
                (refresh_direction or refresh_memory or refresh_staging)
                and not refresh_entrances
                and not enable_identity_review
            )
            or (seeded and set(preview_seed or []) == set(chapter_ids)),
            auto_exploration=auto_exploration,
            on_progress=on_progress,
            prepare_story_brief=prepare_story_brief,
        )
        if package is None or report is None or not report.ok:
            return package, report
        _, current_source_key = _source_input(
            load_workspace(ws.root), use_full_source=use_full_source
        )
        if current_source_key != source_key or (
            use_full_source
            and hashlib.sha256(ws.source_file.read_bytes()).digest() != active_digest
        ):
            raise ValueError("生成期间原文或分章设置已变更，请重新选择章节")
        current_overrides = ws.overrides_path.read_bytes() if ws.overrides_path.is_file() else None
        if current_overrides != original_overrides or _override_files_key(ws) != original_edits:
            raise ValueError("生成期间人物或演出修正有变动，请重新提交选章任务")
        current_exploration = authored_path.read_bytes() if authored_path.is_file() else None
        if current_exploration != original_exploration:
            raise ValueError("生成期间探索入口有变动，请重新提交选章任务")
        paths = [
            (file, ws.artifacts_dir / file.name) for file in staged.artifacts_dir.glob("*.json")
        ]
        if staged.overrides_path.is_file():
            paths.append((staged.overrides_path, ws.overrides_path))
        if (map_path.read_bytes() if map_path.is_file() else None) != original_map:
            raise ValueError("生成期间地图归属有变动，请重新提交选章任务")
        staged_map = map_hierarchy_path(Path(temp))
        if staged_map.is_file():
            paths.append((staged_map, map_path))
        paths.extend(
            ((staged.runs_dir, ws.runs_dir), (staged.default_pack_dir, ws.default_pack_dir))
        )
        _commit_build(Path(temp), paths)
        package.root = ws.default_pack_dir
        return package, report


def _commit_build(scratch: Path, paths: Iterable[tuple[Path | None, Path]]) -> None:
    """Move the validated outputs into place and restore the previous build on failure."""
    backups = scratch / "previous"
    backups.mkdir()
    moved: list[tuple[Path | None, Path, Path, bool]] = []
    try:
        for index, (source, target) in enumerate(paths):
            target.parent.mkdir(parents=True, exist_ok=True)
            backup = backups / str(index)
            if target.exists():
                rename_with_retry(target, backup, replace=True)
            moved.append((source, target, backup, False))
            if source is not None:
                rename_with_retry(source, target, replace=True)
                moved[-1] = (source, target, backup, True)
    except OSError:
        for source, target, backup, installed in reversed(moved):
            if installed and source is not None:
                rename_with_retry(target, source, replace=True)
            if backup.exists():
                rename_with_retry(backup, target, replace=True)
        raise


def import_novel(
    source: Path,
    out_dir: Path | None = None,
    *,
    llm: LLMClient | None = None,
    title: str | None = None,
    license_spdx: str = "LicenseRef-Private",
    encoding: str = "auto",
    library_dirs: list[Path] | None = None,
    adaptation_mode: AdaptationMode = "stage_condensed",
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[Path, StoryPackage, ValidationReport]:
    """一键将小说导入为通过验证的故事包。

    若 ``out_dir`` 以 ``.n2s`` 结尾，作为工程目录，
    故事包输出在 ``<out_dir>/build/<stem>.storypack``；
    否则 ``out_dir`` 直接作为最终故事包输出目录，工程中间目录放在同级 ``.<name>.n2s``。
    """
    work_title = title or source.stem
    if out_dir is None:
        ws_dir = Path(f"{source.stem}.n2s")
        pack_dir = ws_dir / "build" / f"{source.stem}.storypack"
    elif out_dir.name.endswith(".n2s"):
        ws_dir = out_dir
        pack_dir = ws_dir / "build" / f"{source.stem}.storypack"
    else:
        ws_dir = out_dir.parent / f".{out_dir.name}.n2s"
        pack_dir = out_dir

    ws = init_workspace(
        source,
        ws_dir,
        title=work_title,
        license_spdx=license_spdx,
        encoding=encoding,
        library_dirs=library_dirs,
        adaptation_mode=adaptation_mode,
    )
    pkg, report = build_workspace(
        ws,
        llm=llm,
        pack_out_dir=pack_dir,
        force=True,
        library_dirs=library_dirs,
        on_progress=on_progress,
    )
    assert pkg is not None and report is not None
    return pack_dir, pkg, report
