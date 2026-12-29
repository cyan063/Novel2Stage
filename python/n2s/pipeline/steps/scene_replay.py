"""Limit a Studio correction to one published scene only while its dependencies are local."""

import json
from dataclasses import dataclass

from n2s.core.ids import anchored_scene_id, scene_id
from n2s.core.loader import PackageLoadError, load_package
from n2s.core.models import StoryPackage
from n2s.core.models_internal import (
    SceneAnnotationsDocument,
    SceneDirectionDocument,
    StagedScenesDocument,
)
from n2s.pipeline.cache import _file_sha256
from n2s.pipeline.context import BuildContext
from n2s.pipeline.source import SourceScope
from n2s.pipeline.steps.assets import portrait_snapshot
from n2s.pipeline.steps.scenes import SceneSelection
from n2s.stages.det.assembly_source import index_source


@dataclass
class SceneReplay:
    key: str
    annotations: SceneAnnotationsDocument
    staging: StagedScenesDocument
    direction: SceneDirectionDocument
    ledger_key: str

    @classmethod
    def capture(
        cls, build: BuildContext, source: SourceScope, selection: SceneSelection
    ) -> "SceneReplay | None":
        keys = selection.only_scene_keys
        if not (
            build.options.replay_semantics
            and build.options.scenes
            and keys
            and len(keys) == 1
            and build.options.from_stage in ("s4_annotate", "s6_direction")
            and build.options.to_stage is None
            and build.pack_out_dir is None
            and not (
                build.options.force or build.llm or source.pending_chapters or build.ws.scratch
            )
        ):
            return None
        if (build.ws.root / "outfits.json").is_file():
            return None
        if build.cache.state.get("s7_assets") != portrait_snapshot(build.ws.root):
            return None
        art = build.art
        try:
            # A full build owns warnings about assets and unbound cues outside the edited scene.
            issues = json.loads((art / "issues.json").read_bytes())["issues"]
            if any(i["code"].startswith(("S7_", "S8_", "RESOLVER_", "LIBRARY_")) for i in issues):
                return None
            return cls(
                next(iter(keys)),
                SceneAnnotationsDocument.model_validate_json(
                    (art / "40_annotations.json").read_bytes()
                ),
                StagedScenesDocument.model_validate_json((art / "50_staging.json").read_bytes()),
                SceneDirectionDocument.model_validate_json(
                    (art / "60_direction.json").read_bytes()
                ),
                _file_sha256(art / "story_ledger.json"),
            )
        except (OSError, ValueError, KeyError):
            return None

    def reusable_package(
        self,
        build: BuildContext,
        source: SourceScope,
        selection: SceneSelection,
        annotations: SceneAnnotationsDocument,
        staging: StagedScenesDocument,
        direction: SceneDirectionDocument,
    ) -> tuple[str, StoryPackage] | None:
        if self.ledger_key != _file_sha256(build.art / "story_ledger.json"):
            return None
        segments = selection.only_seg_ids or set()
        if [a for a in self.annotations.annotations if a.segment_id not in segments] != [
            a for a in annotations.annotations if a.segment_id not in segments
        ]:
            return None
        if [s for s in self.staging.scenes if s.scene_key != self.key] != [
            s for s in staging.scenes if s.scene_key != self.key
        ]:
            return None
        # A beat can change pagination but cannot change music rotation or shared assets.
        if self.direction.asset_overrides != direction.asset_overrides or len(
            self.direction.scenes
        ) != len(direction.scenes):
            return None
        for old, new in zip(self.direction.scenes, direction.scenes, strict=True):
            if old.scene_key == self.key:
                old = old.model_copy(update={"beats": new.beats})
            if old != new:
                return None
        before = index_source(source.doc, selection.entities, self.annotations)
        after = index_source(source.doc, selection.entities, annotations)
        if before.title_names != after.title_names:
            return None
        try:
            package = load_package(build.ws.default_pack_dir)
        except (OSError, PackageLoadError):
            return None
        if (
            not package.sources.sources
            or package.sources.sources[0].normalized_sha256 != source.doc.normalized_sha256
            or package.manifest.extensions.get("n2s.adaptation_mode") != build.ws.adaptation_mode
            or package.manifest.files.scenes.rstrip("/") != "story/scenes"
        ):
            return None
        for i, plan in enumerate(selection.scene_plans.scenes, 1):
            if plan.scene_key == self.key:
                sid = anchored_scene_id(plan.start_paragraph) if source.cumulative else scene_id(i)
                return (sid, package) if sid in package.scenes else None
        return None
