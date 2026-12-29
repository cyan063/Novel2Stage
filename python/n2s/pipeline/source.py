"""Load the source and identify reusable chapters and original paragraph positions."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from n2s.core.ids import sha256_text
from n2s.core.io import atomic_write_json, atomic_write_text, dump_canonical_json
from n2s.core.models import GenerationRun
from n2s.core.models_internal import (
    Issue,
    SourceDocument,
)
from n2s.ingest import ingest
from n2s.ingest.config import IngestConfig
from n2s.ingest.cues import extract_attribution_cues
from n2s.pipeline.cache import (
    ANNOTATION_REVISION,
    RAW_ARTIFACTS,
    REQUEST_FAILURES,
    SCENE_DIRECTION_REVISION,
    _chapter_history,
    _override_files_key,
    _overrides_hash,
)
from n2s.pipeline.chapter_cache import ChapterReuse, chapter_snapshot
from n2s.pipeline.context import BuildContext
from n2s.pipeline.metrics import _StageMetricsTracker
from n2s.pipeline.overrides import (
    ANNOTATION_OPS,
    DIRECTION_OPS,
    ENTITY_OPS,
    LOCAL_EDITS,
    SCENE_OPS,
)
from n2s.pipeline.selection import _chapter_source_view
from n2s.pipeline.workspace import _make_ingest_config, _source_input, sync_full_source


@dataclass
class SourceArtifact:
    """Share a verified S0 only within one edit and recheck the file at each boundary."""

    sha256: str | None = None
    _doc: SourceDocument | None = None

    def read(self, path: Path) -> SourceDocument:
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if self._doc is None or self.sha256 != digest:
            self._doc = SourceDocument.model_validate_json(data)
            self.sha256 = digest
        return self._doc

    def invalidate(self) -> None:
        self._doc = None
        self.sha256 = None

    def save(self, path: Path, doc: SourceDocument, *, unchanged: str | None = None) -> None:
        if (
            unchanged
            and path.is_file()
            and hashlib.sha256(path.read_bytes()).hexdigest() == unchanged
        ):
            self.sha256 = unchanged
        else:
            text = dump_canonical_json(doc)
            atomic_write_text(path, text)
            self.sha256 = sha256_text(text)
        self._doc = doc


@dataclass
class SourceScope:
    doc: SourceDocument
    stage_doc: SourceDocument
    pending_doc: SourceDocument
    included_chapters: set[str]
    pending_chapters: set[str]
    previous_chapters: set[str]
    cumulative: bool
    incremental: bool
    stage_reuse: dict[str, ChapterReuse]
    reuse: ChapterReuse
    scope_key: str
    replay_key: str
    segmentation_key: str
    s0_raw_key: str
    snapshot: dict
    use_full_source: bool
    s0_path: Path
    ing_cfg: IngestConfig
    source_file: Path
    need_s0: bool
    artifact: SourceArtifact
    previous_cast_key: str | None
    previous_cues: dict[str, list[str]] | None = None

    def checkpoint(
        self, build: BuildContext, stage_name: str, refreshed: bool, targets: set[str] | None = None
    ) -> None:
        # Store only failure codes and anchors. Unchanged windows use the validated request cache.
        ingest_state = build.cache.state["s0_ingest"]
        failures = ingest_state.get("failed_windows", {})
        for code, location in failures.get(stage_name, []):
            if refreshed:
                if self.pending_chapters:
                    location = self.stage_reuse.get(stage_name, self.reuse).segment(location)
                    if not location:
                        continue
                elif targets is None:
                    continue
                if targets is not None and location in targets:
                    continue
            build.all_issues.append(
                Issue(
                    level="warning",
                    code=code,
                    location=location,
                    message=f"{stage_name} 上次请求失败，仍沿用降级结果。可重新生成该章。",
                )
            )
        pending = [
            (i.code, i.location) for i in build.all_issues if i.code in REQUEST_FAILURES[stage_name]
        ]
        if pending:
            ingest_state.setdefault("failed_windows", {})[stage_name] = pending
            if build.on_progress:
                anchors = {where.partition(".")[0] for _, where in pending if where}
                titles = [
                    ch.title or ch.id
                    for ch in self.stage_doc.chapters
                    if not anchors.isdisjoint(ch.paragraph_ids)
                ]
                affected = "、".join(titles[:5]) or pending[0][1]
                if len(titles) > 5:
                    affected += f" 等 {len(titles)} 章"
                summary = f"⚠ {stage_name} 有 {len(pending)} 处降级。可重新生成（{affected}）。"
                build.on_progress({"stage": stage_name, "status": "warning", "log": summary})
        else:
            failures.pop(stage_name, None)
        if refreshed and not build.preview and stage_name != "s2_merge":
            ingest_state.setdefault("partial_chapters", {})[stage_name] = {
                field: {c.id: values[c.id] for c in self.stage_doc.chapters}
                for field, values in self.snapshot.items()
            }
            build.cache.save()


_CUE_REVISION = "13"


def prepare_source(build: BuildContext, artifact: SourceArtifact | None = None) -> SourceScope:
    selection = {} if build.preview else build.ws.chapter_selection()
    previous_chapters = set(selection.get("chapter_ids", []))
    included_chapters = previous_chapters | set(build.options.selected_chapters or [])
    cumulative = bool(included_chapters)
    pending_chapters = set(build.options.selected_chapters or []) - previous_chapters
    if build.options.force and build.options.selected_chapters is not None:
        pending_chapters = set(build.options.selected_chapters)
    s0_path = build.art / "00_source.json"
    ing_cfg = _make_ingest_config(build.ws)
    use_full_source = bool(
        cumulative and (build.options.use_full_source or selection.get("use_full_source"))
    )
    if (
        build.ws.scratch is None
        and not build.preview
        and build.ws.source_file.with_name(f".full_{build.ws.source_file.name}").exists()
    ):
        sync_full_source(build.ws)
    s0_state = build.cache.state.setdefault("s0_ingest", {})
    reuse_source = (
        build.options.replay_semantics or build.cache.from_idx > 0
    ) and s0_path.is_file()
    source_file, s0_raw_key = _source_input(
        build.ws,
        use_full_source=use_full_source,
        replay_key=s0_state.get("raw_key") if reuse_source and not build.preview else None,
    )
    same_source = s0_state.get("raw_key") == s0_raw_key
    saved_source = selection or s0_state.get("built_chapters", {})
    if build.options.replay_semantics and (
        s0_state.get("raw_key", s0_raw_key) != s0_raw_key
        or saved_source.get("source_key", s0_raw_key) != s0_raw_key
    ):
        raise ValueError("原文或切分设置已变更，不能重放旧标注，请先按当前原文重新构建")
    # A freshly imported S0 with no published chapters is its own history.
    if not build.preview and (saved_source or not same_source):
        saved_source = _chapter_history(build.art, saved_source, s0_state)
    s0_trk = _StageMetricsTracker("s0_ingest", None, on_progress=build.on_progress)
    if build.preview:
        # Share immutable deterministic ingest across chapter builds without replacing release cues.
        s0_path = build.art.parent / "source" / f"{s0_raw_key}.json"
        need_s0 = not s0_path.is_file()
    else:
        need_s0, _ = build.cache.decide(0, "s0_ingest", s0_raw_key, s0_raw_key, s0_path)
    if not same_source and not build.preview:
        need_s0 = True
    artifact = artifact or SourceArtifact()
    if not need_s0:
        doc = artifact.read(s0_path)
        q_cnt = sum(1 for s in doc.segments if s.kind == "quote")
        build.stage_records.append(
            s0_trk.finish(
                stage_cached=True,
                detail=f"{len(doc.chapters)} 章 · {doc.char_count} 字 · {q_cnt} 句对白",
            )
        )
    else:
        doc = ingest(source_file, ing_cfg)
        q_cnt = sum(1 for s in doc.segments if s.kind == "quote")
        build.stage_records.append(
            s0_trk.finish(
                stage_cached=False,
                detail=f"{len(doc.chapters)} 章 · {doc.char_count} 字 · {q_cnt} 句对白",
            )
        )
    if (
        build.options.expected_source_sha256 is not None
        and doc.normalized_sha256 != build.options.expected_source_sha256
    ):
        raise ValueError("原文已变更，请重新选择要生成的章节")
    snapshot = chapter_snapshot(doc)
    if saved_source.get("source_key") == s0_raw_key and not saved_source.get("chapter_hashes"):
        saved_source = {**snapshot, **saved_source}
    segmentation_key = sha256_text(
        dump_canonical_json(
            {
                "chapters": ing_cfg.chapters.model_dump(exclude_none=True),
                "quotes": ing_cfg.quotes.model_dump(),
                "sentence_max_chars": ing_cfg.sentence_max_chars,
                "segmenter": doc.segmenter_version,
            }
        )
    )
    changed_source = bool(saved_source and saved_source.get("source_key") != s0_raw_key)
    same_model = saved_source.get("llm") == build.llm_fp
    if (
        not cumulative
        and changed_source
        and saved_source.get("legacy_text_sha256") not in (None, doc.normalized_sha256)
    ):
        # Releases before per-chapter hashes still retain the source and the model
        # that built the published annotations. Only reuse a matching completed run.
        runs = sorted(build.runs_dir.glob("run_*.json"), reverse=True)
        expected_model = build.llm.endpoint.model if build.llm else "deterministic"
        if runs and (build.art / "60_direction.raw.json").is_file():
            last_run = GenerationRun.model_validate_json(runs[0].read_bytes())
            same_model = any(
                s.stage == "s4_annotate" and s.model == expected_model for s in last_run.stages
            )
    full_delta = bool(
        not cumulative
        and not build.preview
        and not build.options.force
        and not build.cache.explicit_from
        and changed_source
        and saved_source.get("source_key")
        and same_model
    )
    if full_delta:
        previous_chapters = set(saved_source["chapter_hashes"])
        included_chapters = set(snapshot["chapter_hashes"])
        pending_chapters = included_chapters - previous_chapters
    reuse = ChapterReuse()
    if previous_chapters:
        reuse = ChapterReuse.compare(saved_source, snapshot, previous_chapters - pending_chapters)
        pending_chapters |= previous_chapters - reuse.kept
        if (
            saved_source.get("segmentation_key", segmentation_key) != segmentation_key
            or saved_source.get("legacy_segmenter", doc.segmenter_version) != doc.segmenter_version
        ):
            pending_chapters |= previous_chapters
            reuse = ChapterReuse()
    # A CLI build stopped with --to can have different paragraph numbering at
    # each stage. Relocate against the document that actually produced that raw file.
    partial = s0_state.get("partial_chapters", {})
    stage_reuse: dict[str, ChapterReuse] = {}
    for stage_name, previous_snapshot in partial.items():
        kept = reuse.kept.intersection(previous_snapshot["chapter_hashes"])
        stage_reuse[stage_name] = ChapterReuse.compare(previous_snapshot, snapshot, kept)
        pending_chapters |= reuse.kept - stage_reuse[stage_name].kept
    if partial and pending_chapters:
        remaining = reuse.kept - pending_chapters
        reuse = ChapterReuse.compare(saved_source, snapshot, remaining)
        stage_reuse = {
            name: ChapterReuse.compare(prior, snapshot, remaining)
            for name, prior in partial.items()
        }
    # A local replay inherits the model that produced its raw inputs.
    if (
        build.options.replay_semantics
        and build.llm is None
        and saved_source.get("llm")
        and not (changed_source or pending_chapters or partial or build.options.force)
        and all((build.art / name).is_file() for name in RAW_ARTIFACTS)
    ):
        build.llm_fp = saved_source["llm"]
    if (
        build.options.force
        and pending_chapters & previous_chapters
        and saved_source.get("segmentation_key", segmentation_key) == segmentation_key
    ):
        # Forced scenes are re-directed, but their verified anchors still own gallery IDs.
        prior = partial.get("s6_direction", saved_source)
        stage_reuse["s6_direction"] = ChapterReuse.compare(
            prior, snapshot, previous_chapters.intersection(prior.get("chapter_hashes", {}))
        )
    incremental = cumulative or full_delta
    if not build.preview and not need_s0 and s0_state.get("cue_revision") != _CUE_REVISION:
        extract_attribution_cues(doc.segments, ing_cfg.cues)
        need_s0 = True
    if need_s0:
        artifact.invalidate()
        atomic_write_json(s0_path, doc)
    stamp = s0_state.get("cast_cues")
    previous_cast_key = None
    if (
        cumulative
        and not build.preview
        and not need_s0
        and isinstance(stamp, dict)
        and stamp.get("sha256") == artifact.sha256
        and stamp.get("chapters") == sorted(previous_chapters)
    ):
        previous_cast_key = stamp.get("cast")
    s0_state.update(raw_key=s0_raw_key, effective_key=s0_raw_key, cue_revision=_CUE_REVISION)
    build.all_issues.extend(doc.issues)
    stage_doc = doc
    if build.options.chapter_ids is not None:
        stage_doc = _chapter_source_view(doc, build.options.chapter_ids)
    elif cumulative:
        stage_doc = _chapter_source_view(doc, sorted(included_chapters), consecutive=False)
    pending_doc = (
        _chapter_source_view(doc, sorted(pending_chapters), consecutive=False)
        if pending_chapters
        else stage_doc
    )
    build.build_counts.update(
        chapters=len(stage_doc.chapters),
        completed_chapters=len(stage_doc.chapters) - len(pending_doc.chapters),
    )
    scope_key = sha256_text(
        dump_canonical_json({c.id: snapshot["chapter_hashes"][c.id] for c in stage_doc.chapters})
    )
    # Local corrections can be projected onto the existing raw outputs.
    other_ops = (
        (ENTITY_OPS | ANNOTATION_OPS | SCENE_OPS | DIRECTION_OPS)
        - LOCAL_EDITS
        - {"merge_characters", "rename_character"}
    )
    replay_key = sha256_text(
        dump_canonical_json(
            [
                scope_key,
                build.llm_fp,
                build.settings.st_cfg,
                build.settings.work_tier,
                build.settings.story_brief,
                build.settings.style_s3,
                build.settings.style_s4,
                build.settings.style_s6,
                build.settings.fx_genre,
                ANNOTATION_REVISION,
                SCENE_DIRECTION_REVISION,
                _overrides_hash(build.overrides, other_ops),
            ]
        )
    )
    build.cache.reuse_identity_edits = bool(
        not (build.options.force or build.preview or pending_chapters)
        and (
            build.options.replay_semantics
            or not (build.cache.explicit_from or build.cache.explicit_scenes)
        )
        and build.prepare_story_brief is None
        and saved_source.get("source_key") == s0_raw_key
        and saved_source.get("replay_key") == replay_key
        and saved_source.get("override_files_key") != _override_files_key(build.ws)
    )
    if build.preview and stage_doc.chapters[0].id != doc.chapters[0].id:
        build.all_issues.append(
            Issue(
                level="info",
                code="PREVIEW_CHAPTER_BOUNDARY",
                message="章节从独立舞台开始，尚未继承所选范围之前的在场和回忆状态。",
                location=stage_doc.chapters[0].id,
            )
        )
    return SourceScope(
        doc=doc,
        stage_doc=stage_doc,
        pending_doc=pending_doc,
        included_chapters=included_chapters,
        pending_chapters=pending_chapters,
        previous_chapters=previous_chapters,
        cumulative=cumulative,
        incremental=incremental,
        stage_reuse=stage_reuse,
        reuse=reuse,
        scope_key=scope_key,
        replay_key=replay_key,
        segmentation_key=segmentation_key,
        s0_raw_key=s0_raw_key,
        snapshot=snapshot,
        use_full_source=use_full_source,
        s0_path=s0_path,
        ing_cfg=ing_cfg,
        source_file=source_file,
        need_s0=need_s0,
        artifact=artifact,
        previous_cast_key=previous_cast_key,
    )
