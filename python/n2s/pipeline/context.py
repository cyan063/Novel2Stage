"""Inputs and services shared by a single build."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from n2s.core.exploration_map import MapHierarchy
from n2s.core.io import atomic_write_json
from n2s.core.models import (
    OverridesFile,
    StageRunRecord,
)
from n2s.core.models_internal import (
    EntityTable,
    Issue,
    SourceDocument,
)
from n2s.core.story_brief import STORY_BRIEF_MAX_CHARS
from n2s.core.style_guide import load_workspace_style, style_fingerprint
from n2s.core.vocab import Vocab, load_vocab
from n2s.llm import LLMClient
from n2s.llm.cache import CacheMode
from n2s.llm.prompts import set_active_style_guide, set_prompts_overlay_dir
from n2s.pipeline.cache import StageCache, _load_stage_cache, _override_files_key
from n2s.pipeline.metrics import build_progress
from n2s.pipeline.workspace import Workspace

STAGE_ORDER: tuple[str, ...] = (
    "s0_ingest",
    "s1_entities",
    "s2_merge",
    "s3_scenes",
    "s4_annotate",
    "s5_staging",
    "s6_direction",
    "s8_assemble",
    "s9_validate",
)

STAGE_ALIASES: dict[str, int] = {
    "s0": 0,
    "s0_ingest": 0,
    "00_source": 0,
    "s1": 1,
    "s1_entities": 1,
    "10_entities_raw": 1,
    "s2": 2,
    "s2_merge": 2,
    "20_entities": 2,
    "s3": 3,
    "s3_scenes": 3,
    "30_scenes": 3,
    "s4": 4,
    "s4_annotate": 4,
    "40_annotations": 4,
    "s5": 5,
    "s5_staging": 5,
    "50_staging": 5,
    "s6": 6,
    "s6_direction": 6,
    "60_direction": 6,
    "s7": 7,
    "s7_assets": 7,
    "s8": 7,
    "s8_assemble": 7,
    "s9": 8,
    "s9_validate": 8,
}


def resolve_stage_index(stage_name: str | None, *, default: int) -> int:
    """将用户输入的阶段名（如 ``s4``、``s4_annotate``、``40_annotations``）解析为阶段序号。"""
    if stage_name is None:
        return default
    key = stage_name.strip().lower()
    if key not in STAGE_ALIASES:
        valid = ", ".join(STAGE_ORDER)
        raise ValueError(f"Unknown stage {stage_name!r}; expected one of: {valid}")
    return STAGE_ALIASES[key]


@dataclass(frozen=True)
class BuildOptions:
    force: bool
    from_stage: str | None
    to_stage: str | None
    scenes: list[str] | None
    chapter_ids: list[str] | None
    selected_chapters: list[str] | None
    use_full_source: bool
    expected_source_sha256: str | None
    replay_semantics: bool
    auto_exploration: bool
    library_dirs: list[Path] | None
    speakers_only: bool = False
    identity_review: bool = False


@dataclass
class BuildSettings:
    st_cfg: dict[str, dict[str, Any]]
    work_tier: str
    story_brief: str
    style_s3: str
    style_s4: str
    style_s6: str
    tier_defaults: dict[str, int]
    visual_style: str = ""
    music_tags: tuple[str, ...] = ()
    fx_genre: str = ""

    @property
    def library_style(self) -> tuple[str, ...]:
        return (self.visual_style, self.fx_genre, *self.music_tags)


def read_settings(ws: Workspace, *, activate_prompts: bool = True) -> BuildSettings:
    style_guide = load_workspace_style(ws.root)
    if activate_prompts:
        prompts_overlay = ws.root / "prompts"
        set_prompts_overlay_dir(prompts_overlay if prompts_overlay.is_dir() else None)
        set_active_style_guide(style_guide)
    style_s3 = style_fingerprint(style_guide, "s3_scenes")
    style_s4 = style_fingerprint(style_guide, "s4_annotate")
    style_s6 = style_fingerprint(style_guide, "s6_direction")
    st_cfg = ws.stages_config or {}
    work_tier = "balanced"
    story_brief = ""
    visual_style = ""
    fx_genre = ""
    music_preference = ""
    preset = ""
    style = style_guide.style_id if style_guide else ""
    work_file = ws.root / "work.json"
    if work_file.is_file():
        try:
            work_data = json.loads(work_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            work_data = None
        if isinstance(work_data, dict):
            plan = work_data.get("asset_plan")
            preset = str(work_data.get("genre_preset") or "")
            if isinstance(plan, dict):
                style = style or str(plan.get("style") or "")
                fx_genre = str(plan.get("fx_genre") or "")
                music_preference = str(plan.get("music_preference") or "")[:120]
                visual_style = str(plan.get("visual_style") or "")[:1200]
            work_tier = str(work_data.get("quality_tier") or "balanced")
            saved_brief = work_data.get("story_brief")
            if isinstance(saved_brief, str):
                story_brief = saved_brief.strip()[:STORY_BRIEF_MAX_CHARS]
    music_tags = tuple(filter(None, (preset, style)))
    if (style or preset) in ("wuxia_cold", "preset_wuxia"):
        music_tags += ("古风", "武侠")
    elif (style or preset) in ("classic_narrative", "preset_literary"):
        music_tags += ("文学",)
    preferred = tuple(filter(None, re.split(r"[,，、\s]+", music_preference)))
    if preferred:
        music_tags = preferred
    tier_defaults = {
        "fast": {"s1_chunk": 6000, "s4_win": 16, "s6_fx": 2},
        "balanced": {"s1_chunk": 4000, "s4_win": 6, "s6_fx": 4},
        "fine": {"s1_chunk": 2500, "s4_win": 6, "s6_fx": 6},
    }.get(work_tier, {"s1_chunk": 4000, "s4_win": 6, "s6_fx": 4})
    return BuildSettings(
        music_tags=music_tags,
        fx_genre=fx_genre,
        visual_style=visual_style,
        st_cfg=st_cfg,
        work_tier=work_tier,
        story_brief=story_brief,
        style_s3=style_s3,
        style_s4=style_s4,
        style_s6=style_s6,
        tier_defaults=tier_defaults,
    )


@dataclass
class BuildContext:
    ws: Workspace
    options: BuildOptions
    llm: LLMClient | None
    art: Path
    runs_dir: Path
    pack_out_dir: Path | None
    to_idx: int
    cache: StageCache
    settings: BuildSettings
    overrides: OverridesFile
    original_overrides_key: str
    base_entry_ids: set[str]
    ws_vocab: Vocab
    on_progress: Callable | None
    build_counts: dict
    initial_metrics: dict
    llm_fp: str
    prepare_story_brief: Callable[[SourceDocument, EntityTable], str | None] | None
    all_issues: list[Issue]
    stage_records: list[StageRunRecord]
    run_started_iso: str
    map_proposal: MapHierarchy | None = None
    recompiled_scene: str | None = None

    @property
    def preview(self) -> bool:
        return self.options.chapter_ids is not None

    @property
    def general_llm(self) -> LLMClient | None:
        """When requested, reserve remote calls for quotation type and identity."""
        return None if self.options.speakers_only else self.llm

    def persist_overrides(self) -> None:
        if not self.preview:
            if _override_files_key(self.ws) != self.original_overrides_key:
                raise ValueError("生成期间人物或演出修正有变动。已保留新修改，请重新生成。")
            atomic_write_json(
                self.ws.overrides_path,
                OverridesFile(
                    overrides_version=self.overrides.overrides_version,
                    entries=[e for e in self.overrides.entries if e.id in self.base_entry_ids],
                ),
            )

    def save_issues(self) -> None:
        atomic_write_json(
            self.art / "issues.json",
            {"issues": [i.model_dump(mode="json") for i in self.all_issues]},
        )


def load_build_overrides(ws: Workspace):
    base_overrides = (
        OverridesFile.model_validate_json(ws.overrides_path.read_text(encoding="utf-8"))
        if ws.overrides_path.is_file()
        else OverridesFile()
    )
    mod_entries = []
    overrides_d = ws.root / "overrides.d"
    if overrides_d.is_dir():
        for patch_file in sorted(overrides_d.glob("*.json")):
            try:
                patch_obj = OverridesFile.model_validate_json(
                    patch_file.read_text(encoding="utf-8")
                )
                mod_entries.extend(patch_obj.entries)
            except Exception:
                continue
    overrides = OverridesFile(
        overrides_version=base_overrides.overrides_version,
        entries=[*base_overrides.entries, *mod_entries],
    )
    base_entry_ids = {e.id for e in base_overrides.entries}
    return overrides, base_entry_ids


def prepare_build(
    ws: Workspace,
    options: BuildOptions,
    llm: LLMClient | None,
    pack_out_dir: Path | None,
    on_progress: Callable | None,
    prepare_story_brief: Callable | None,
) -> BuildContext:
    chapter_ids = options.chapter_ids
    art = ws.artifacts_dir
    runs_dir = ws.runs_dir
    if chapter_ids is not None:
        if pack_out_dir is not None:
            raise ValueError("Chapter previews use their own output directory")
        pack_out_dir = ws.chapter_preview_dir(chapter_ids)
        art = ws.chapter_preview_artifacts(chapter_ids)
        runs_dir = art / "runs"
    art.mkdir(parents=True, exist_ok=True)
    runs_dir.mkdir(parents=True, exist_ok=True)
    on_progress, build_counts, initial_metrics = build_progress(ws, runs_dir, llm, on_progress)
    from_idx = resolve_stage_index(options.from_stage, default=0)
    to_idx = resolve_stage_index(options.to_stage, default=len(STAGE_ORDER) - 1)
    if from_idx > to_idx:
        raise ValueError(f"--from ({options.from_stage}) cannot be after --to ({options.to_stage})")

    explicit_from = options.from_stage is not None
    explicit_scenes = bool(options.scenes)
    original_overrides_key = _override_files_key(ws)
    overrides, base_entry_ids = load_build_overrides(ws)
    ws_vocab = load_vocab(extra_vocab=ws.extra_vocab or (ws.root / "vocab.json"))
    settings = read_settings(ws)
    cache = StageCache(
        art,
        _load_stage_cache(art),
        from_idx,
        explicit_from,
        options.force,
        explicit_scenes,
        options.replay_semantics,
        # A chapter transaction may be quoted only for new chapters.
        retry_failed=bool(
            isinstance(llm, LLMClient)
            and llm.mode != "replay"
            and llm.cache is not None
            and llm.cache.mode == CacheMode.READ_WRITE
            and ws.scratch is None
            and not (options.selected_chapters or options.replay_semantics or explicit_scenes)
        ),
    )
    llm_fp = f"{llm.endpoint.model}:{llm.mode}" if llm is not None else "offline"
    if isinstance(llm, LLMClient):
        ep = llm.endpoint
        llm_fp += f":{ep.host}:{ep.effective_provider}:{ep.reasoning_profile}"
    if llm is not None and options.speakers_only:
        llm_fp += ":speakers-only"
        if options.identity_review:
            llm_fp += ":identity-review"
    all_issues: list[Issue] = []
    stage_records: list[StageRunRecord] = []
    run_started_iso = datetime.now(UTC).isoformat()
    return BuildContext(
        ws=ws,
        options=options,
        llm=llm,
        art=art,
        runs_dir=runs_dir,
        pack_out_dir=pack_out_dir,
        to_idx=to_idx,
        cache=cache,
        settings=settings,
        overrides=overrides,
        original_overrides_key=original_overrides_key,
        base_entry_ids=base_entry_ids,
        ws_vocab=ws_vocab,
        on_progress=on_progress,
        build_counts=build_counts,
        initial_metrics=initial_metrics,
        llm_fp=llm_fp,
        prepare_story_brief=prepare_story_brief,
        all_issues=all_issues,
        stage_records=stage_records,
        run_started_iso=run_started_iso,
    )
