"""Assemble compiled scenes, resolved assets, and provenance into a story package."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from n2s.core.exploration_map import ExplorationPlan
from n2s.core.ids import anchored_scene_id, audio_variant, scene_id
from n2s.core.loader import save_package
from n2s.core.models import (
    AuthorCredit,
    ChapterSpec,
    CharacterSpec,
    CommandBlock,
    GenerationRun,
    GenerationRunsFile,
    LocationSpec,
    Manifest,
    Scene,
    SourceEntry,
    SourceLicenseInfo,
    SourcesFile,
    StoryPackage,
)
from n2s.core.models_internal import (
    EntityTable,
    Issue,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlanDocument,
    Segment,
    SourceDocument,
    StagedScenePlan,
    StagedScenesDocument,
)
from n2s.core.stage_adaptation import (
    AdaptationMode,
    normalize_adaptation_mode,
)
from n2s.core.vocab import load_vocab
from n2s.resolvers.local_library import AssetMatchContext, ResolverChain
from n2s.stages.ai.direction_music import score_reprises
from n2s.stages.ai.s6_direction import direct_scenes
from n2s.stages.det.assembly_assets import AssemblyAssets
from n2s.stages.det.assembly_source import (
    SceneOptions,
    index_source,
)
from n2s.stages.det.compile_scene import compile_scene
from n2s.stages.det.exploration import attach_exploration
from n2s.stages.det.reading import anchor_verbatim, available_backgrounds, bind_briefs
from n2s.stages.det.s5_staging import stage_all_scenes
from n2s.stages.det.scene_writer import SceneWriter
from n2s.stages.det.story_ledger import StoryLedger
from n2s.stages.identity import cast_for_scene


class FullAssemblyRequired(Exception):
    """The edit needs new shared resources or a different scene layout."""


def _check_assets(package: StoryPackage, assets: AssemblyAssets, scene: Scene) -> None:
    def cues(s: Scene) -> list[str]:
        return [b.asset for b in s.blocks if isinstance(b, CommandBlock) and b.asset]

    if cues(scene) != cues(package.scenes[scene.id]):
        raise FullAssemblyRequired
    available = {entry.id: entry for entry in package.assets}
    for aid, (request, _) in assets.requests.items():
        if aid not in available or available[aid].kind != request.kind:
            raise FullAssemblyRequired
    for person in package.characters:
        if any(person.asset_ids.get(k) != v for k, v in assets.portraits[person.id].items()):
            raise FullAssemblyRequired


def _reprise_items(direction, callbacks, earlier, overrides, segments):
    for row in callbacks:
        if row["scene"] not in earlier:
            continue
        previous = earlier[row["scene"]]
        for item in direction.item_popups:
            if f"item.{item.item_id}" in overrides or len(item.label) < 3:
                continue
            for old in previous.item_popups:
                if (
                    item.label == old.label
                    and item.label in row["excerpt"]
                    and any(s.id == item.at_segment and item.label in s.text for s in segments)
                ):
                    item.item_id = old.item_id
                    item.prompt_hint = old.prompt_hint
                    break
    return direction


def assemble_package(
    document: SourceDocument,
    entities: EntityTable,
    scene_plans: ScenePlanDocument,
    annotations_doc: SceneAnnotationsDocument,
    out_dir: Path,
    *,
    chapter_ids: set[str] | None = None,
    cumulative: bool = False,
    staged_doc: StagedScenesDocument | None = None,
    direction_doc: SceneDirectionDocument | None = None,
    runs_file: GenerationRunsFile | None = None,
    title: str | None = None,
    license_spdx: str = "LicenseRef-Private",
    sentence_max_chars: int = 120,
    library_dirs: Sequence[Path | str] = (),
    resolver_chain: Sequence[str] = ("local_library", "placeholder"),
    min_score: float = 0.5,
    pin: bool = True,
    bundled_music: bool = False,
    music_tags: tuple[str, ...] = (),
    library_style: tuple[str, ...] = (),
    adaptation_mode: AdaptationMode = "faithful",
    issues: list[Issue] | None = None,
    exploration: ExplorationPlan | None = None,
    ledger: StoryLedger | None = None,
    replay: tuple[str, StoryPackage] | None = None,
) -> StoryPackage:
    """将各阶段中间产物组装并写出为完整的 ``StoryPackage``。"""
    effective_adaptation = normalize_adaptation_mode(adaptation_mode)
    pack_title = title or Path(document.source_name).stem or "未命名作品"
    now_iso = datetime.now(UTC).isoformat()

    effective_staged = staged_doc or stage_all_scenes(
        document,
        entities,
        scene_plans,
        annotations_doc,
        cast_history=ledger.traits if ledger else None,
        relations=ledger.relations if ledger else None,
    )
    effective_direction = direction_doc or direct_scenes(
        document,
        entities,
        scene_plans,
        annotations_doc,
        work_title=pack_title,
        staging=effective_staged,
    )

    staged_by_key: dict[str, StagedScenePlan] = {s.scene_key: s for s in effective_staged.scenes}
    dir_by_key: dict[str, SceneDirection] = {d.scene_key: d for d in effective_direction.scenes}
    asset_overrides = dict(effective_direction.asset_overrides)
    vocab = load_vocab()
    story = index_source(document, entities, annotations_doc)
    chain = ResolverChain(
        chain=resolver_chain,
        library_dirs=library_dirs,
        min_score=min_score,
        pin=pin,
        bundled_music=bundled_music,
        context=AssetMatchContext.from_entities(entities, style=library_style),
    )
    assets = AssemblyAssets(story.char_by_id, asset_overrides, chain, music_tags)
    used_block_ids: set[str] = set()
    scenes: dict[str, Scene] = {}
    chap_scenes: dict[str, list[str]] = {c.id: [] for c in document.chapters}

    indexed_plans = [
        (idx, plan)
        for idx, plan in enumerate(scene_plans.scenes, start=1)
        if chapter_ids is None or plan.chapter_id in chapter_ids
    ]
    has_full_scene_prefix = bool(
        scene_plans.scenes
        and document.paragraphs
        and scene_plans.scenes[0].start_paragraph == document.paragraphs[0].id
    )
    addresses = [
        anchored_scene_id(plan.start_paragraph) if cumulative else scene_id(idx)
        for idx, plan in indexed_plans
    ]
    target, published = replay or ("", None)
    if published and (
        target not in addresses
        or set(addresses) != published.scenes.keys()
        or {c.id for c in published.characters} != story.char_by_id.keys()
    ):
        raise FullAssemblyRequired
    selected_scene_ids = set(addresses) if cumulative or has_full_scene_prefix else set()
    prev_timeline = "present"
    options = SceneOptions(
        effective_adaptation,
        sentence_max_chars,
        chapter_ids,
        selected_scene_ids,
        cumulative,
        issues,
        vocab,
    )
    earlier = {}
    tracks = {}
    sources = (
        ledger.music_sources if ledger and len(indexed_plans) == len(scene_plans.scenes) else None
    )
    if sources is None:
        sources = score_reprises(
            document,
            entities,
            [p for _, p in indexed_plans],
            annotations_doc,
            effective_direction,
            ledger,
        )
    brief_scenes = {}
    for selected_idx, (sc_idx, plan) in enumerate(indexed_plans):
        sc_id = addresses[selected_idx]
        chap_scenes.setdefault(plan.chapter_id, []).append(sc_id)

        start_i = story.para_index.get(plan.start_paragraph, 0)
        end_i = story.para_index.get(plan.end_paragraph, len(document.paragraphs) - 1)
        scene_segments: list[Segment] = [
            segment
            for paragraph in document.paragraphs[start_i : end_i + 1]
            for segment in story.segments_by_para.get(paragraph.id, ())
        ]

        sc_dir = dir_by_key.get(plan.scene_key) or SceneDirection(scene_key=plan.scene_key)
        callbacks = ledger.callbacks.get(plan.scene_key, []) if ledger else []
        origin = sources.get(plan.scene_key)
        if origin and tracks.get(origin):
            sc_dir = sc_dir.model_copy(update={"music_asset": tracks[origin]})
        if callbacks:
            sc_dir = _reprise_items(
                sc_dir.model_copy(deep=True), callbacks, earlier, asset_overrides, scene_segments
            )
        if published:
            scene = published.scenes[sc_id]
            if (
                scene.type != "linear"
                or scene.source_span.from_ != plan.start_paragraph
                or scene.source_span.to != plan.end_paragraph
            ):
                raise FullAssemblyRequired
        if published and sc_id != target:
            scenes[sc_id] = scene
            # Suffixes and sound variations depend on the earlier scenes in reading order.
            for block in scene.blocks:
                used_block_ids.add(block.id)
                if isinstance(block, CommandBlock) and block.command == "sfx" and block.asset:
                    base, _ = audio_variant(block.asset)
                    assets.sfx_played[base] = assets.sfx_played.get(base, 0) + 1
        else:
            if ledger:
                cast = cast_for_scene(entities, ledger.traits.get(plan.scene_key, {}))
                story.char_by_id = {c.id: c for c in cast.characters}
            sc_staged = staged_by_key.get(plan.scene_key) or StagedScenePlan(
                scene_key=plan.scene_key
            )
            if sc_dir.event_cgs:
                sc_dir = sc_dir.model_copy(
                    update={
                        "event_cgs": story.public_cgs(
                            plan, sc_dir.event_cgs, sc_staged, scene_segments
                        )
                    }
                )
            writer = SceneWriter(
                story, assets, options, used_block_ids, plan, sc_dir, sc_staged, scene_segments
            )
            next_scene_id = (
                addresses[selected_idx + 1] if selected_idx + 1 < len(addresses) else None
            )
            scenes[sc_id] = compile_scene(writer, sc_id, sc_idx, prev_timeline, next_scene_id)
            if sc_dir.briefs:
                brief_scenes[sc_id] = sc_dir
            if scene_segments:
                cursor = scene_segments[0].char_start
                if selected_idx and start_i:
                    cursor = document.paragraphs[start_i - 1].char_end
                anchor_verbatim(scenes[sc_id].blocks, document.text, cursor)
        tracks[plan.scene_key] = next(
            (b.asset for b in scenes[sc_id].blocks if getattr(b, "command", "") == "music"),
            None,
        )
        if ledger:
            earlier[plan.scene_key] = sc_dir
        prev_timeline = plan.timeline
    if published:
        _check_assets(published, assets, scenes[target])
        resolved_assets = published.assets
    else:
        assets.complete_cast(entities, chapter_ids, cumulative)
        resolved_assets, resolved_licenses = assets.resolve(out_dir, issues=issues)
    backgrounds = available_backgrounds(resolved_assets)
    for sc_id, direction in brief_scenes.items():
        bind_briefs(scenes[sc_id].blocks, direction, story, backgrounds)
    if published:
        return published.model_copy(update={"scenes": scenes})
    characters_out = [
        CharacterSpec(
            id=c.id,
            display_name=c.display_name,
            aliases=c.aliases,
            description=c.description,
            persona=c.persona,
            catchphrases=c.catchphrases,
            habits=c.habits,
            group=c.group,
            height_cm=c.height_cm,
            style_tags=c.style_tags,
            appearance_anchors=c.appearance_anchors,
            variant_prompts=c.variant_prompts,
            default_expression=c.default_expression,
            expressions=c.expressions,
            variants=c.variants,
            first_named_segment_id=c.first_named_segment_id,
            default_anonymous_label=c.default_anonymous_label,
            name_color=c.name_color,
            is_narrator=c.is_narrator,
            asset_ids=assets.portraits.get(c.id, {}),
            extensions={
                "n2s.profiles": ledger.profiles.get(c.id, []),
                "n2s.profile_complete_at": document.segments[-1].id,
            }
            if ledger
            and document.segments
            and (
                c.aliases
                or c.persona
                or c.description
                or c.group
                or c.habits
                or c.catchphrases
                or c.style_tags
            )
            else {},
        )
        for c in entities.characters
    ]
    locations_out = [
        LocationSpec(
            id=loc.id,
            display_name=loc.display_name,
            description=loc.description,
            tags=loc.tags,
            extensions={
                "map": {
                    "regions": loc.regions,
                    "landmark": loc.landmark,
                    "aliases": loc.aliases,
                }
            }
            if loc.regions or loc.landmark or loc.aliases
            else {},
        )
        for loc in entities.locations
    ]
    chapters_out = [
        ChapterSpec(
            id=chap.id,
            title=chap.title,
            order=idx,
            scene_ids=chap_scenes.get(chap.id, []),
        )
        for idx, chap in enumerate(document.chapters, start=1)
        if chapter_ids is None or chap.id in chapter_ids
    ]

    if exploration is not None:
        attach_exploration(
            exploration,
            scenes,
            {segment.id: segment for segment in document.segments},
            entities,
            issues,
        )

    pkg_runs = runs_file or GenerationRunsFile(
        runs=[
            GenerationRun(
                run_id=f"run_{document.normalized_sha256[:8]}",
                started_at=now_iso,
                finished_at=now_iso,
            )
        ]
    )

    package_key = document.normalized_sha256
    if cumulative:
        package_key = f"{package_key}:chapter-selection"
    elif chapter_ids is not None:
        package_key = f"{package_key}:preview:{','.join(chap.id for chap in chapters_out)}"

    pkg = StoryPackage(
        manifest=Manifest(
            package_id=f"urn:n2s:{uuid.uuid5(uuid.NAMESPACE_OID, package_key)}",
            title=pack_title,
            authors=[AuthorCredit(name="原作者", role="original_author")],
            adapters=[AuthorCredit(name="n2s", role="adapter")],
            source_license=SourceLicenseInfo(spdx=license_spdx),
            entry_scene=next(iter(scenes), "sc_0001"),
            created_at=now_iso,
            extensions={"n2s.adaptation_mode": effective_adaptation},
        ),
        characters=characters_out,
        locations=locations_out,
        chapters=chapters_out,
        scenes=scenes,
        assets=resolved_assets,
        sources=SourcesFile(
            sources=[
                SourceEntry(
                    source_id="src_0001",
                    title=pack_title,
                    origin=document.source_name,
                    license=SourceLicenseInfo(spdx=license_spdx),
                    raw_sha256=document.normalized_sha256,
                    normalized_sha256=document.normalized_sha256,
                    normalizer_version=document.normalizer_version,
                    char_count=len(document.text),
                    paragraph_count=len(document.paragraphs),
                    embedded_path="provenance/normalized.txt",
                )
            ]
        ),
        runs=pkg_runs,
        licenses=resolved_licenses,
        embedded_sources={"src_0001": document.text},
        root=out_dir,
    )
    save_package(pkg, out_dir)
    return pkg
