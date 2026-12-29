"""M4 审核与编辑闭环核心业务层（设计文档 6.10、7.2 节）。

所有人工修改一律转换为 ``overrides.json`` 中的 ``OverrideEntry``，不直接覆盖原始 AI 产物。
修改后根据操作类型自动计算最小重跑阶段（``s2_merge`` / ``s3_scenes`` / ``s4_annotate`` /
``s6_direction``），秒级完成确定性补丁叠加与故事包增量重建。
"""

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from n2s.core.exploration_map import (
    ExplorationPlan,
    effective_exploration,
    load_automatic_exploration,
    load_exploration_plan,
    visit_link_errors,
)
from n2s.core.ids import anchored_scene_id, scene_id, sha1_text
from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package
from n2s.core.models import (
    GenerationRun,
    OverrideAnchor,
    OverrideEntry,
    OverridesFile,
    StoryPackage,
)
from n2s.core.models_internal import (
    EntityTable,
    Issue,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    SourceDocument,
    performance_sentences,
)
from n2s.core.replay import StoryEventReplayer
from n2s.core.validation.effects import effect_param_error
from n2s.core.vocab import load_vocab
from n2s.llm import LLMClient
from n2s.pipeline.cache import _load_stage_cache, _override_files_key
from n2s.pipeline.exploration import exploration_candidates
from n2s.pipeline.overrides import (
    ANNOTATION_OPS,
    DIRECTION_OPS,
    ENTITY_OPS,
    LOCAL_EDITS,
    SCENE_OPS,
    merge_reveal_segment,
)
from n2s.pipeline.runner import Workspace, build_workspace, load_workspace
from n2s.pipeline.source import SourceArtifact

LOW_CONFIDENCE_THRESHOLD = 0.80


class AnchorConflictError(ValueError):
    """当新增 override 的目标锚点或实体不存在时抛出，对应 HTTP 409 Conflict。"""


class OverrideNotFoundError(KeyError):
    """当撤销的 override ID 不存在时抛出，对应 HTTP 404 Not Found。"""


def _stage_for_op(op: str) -> tuple[str, bool]:
    """返回某项操作最小需重跑的起始阶段名称，以及结构性修改是否建议调用 LLM。"""
    if op in ENTITY_OPS:
        return "s2_merge", False
    if op in SCENE_OPS:
        requires_llm = op in ("split_scene", "merge_scene_with_next")
        return "s3_scenes", requires_llm
    if op in ANNOTATION_OPS:
        return "s4_annotate", False
    if op in DIRECTION_OPS:
        return "s6_direction", False
    return "s4_annotate", False


class ReviewService:
    """管理单个 ``Workspace`` 的审核查询、补丁读写与增量重建。"""

    def __init__(
        self,
        workspace_or_dir: Workspace | Path,
        *,
        token: str | None = None,
        llm: LLMClient | None = None,
        auto_init: bool = True,
        chapter_ids: list[str] | None = None,
        source_artifact: SourceArtifact | None = None,
    ) -> None:
        if isinstance(workspace_or_dir, Workspace):
            self.ws = workspace_or_dir
        else:
            self.ws = load_workspace(Path(workspace_or_dir))
        self.chapter_ids = chapter_ids
        self._source_artifact = source_artifact
        self._anchored_addresses = chapter_ids is None and bool(self.ws.chapter_selection())
        self.artifacts_dir = (
            self.ws.chapter_preview_artifacts(chapter_ids)
            if chapter_ids is not None
            else self.ws.artifacts_dir
        )
        self.pack_dir = (
            self.ws.chapter_preview_dir(chapter_ids)
            if chapter_ids is not None
            else self.ws.default_pack_dir
        )
        self.runs_dir = self.artifacts_dir / "runs" if chapter_ids is not None else self.ws.runs_dir
        self.token = token or secrets.token_urlsafe(18)
        self.llm = llm
        self.vocab = load_vocab(extra_vocab=self.ws.extra_vocab or (self.ws.root / "vocab.json"))
        if auto_init:
            self._ensure_initialized()

    def _scene_address(self, index: int, plan: ScenePlan) -> str:
        if self._anchored_addresses:
            return anchored_scene_id(plan.start_paragraph)
        return scene_id(index)

    def _ensure_initialized(self) -> None:
        """若工作区尚未构建过，自动运行一次构建以生成基础产物。"""
        if self.chapter_ids is not None:
            if not self.pack_dir.exists():
                build_workspace(self.ws, llm=self.llm, chapter_ids=self.chapter_ids)
        elif not (self.artifacts_dir / "00_source.json").is_file() or not self.pack_dir.exists():
            build_workspace(self.ws, llm=self.llm)

    def _load_source_doc(self) -> SourceDocument:
        path = self.artifacts_dir / "00_source.json"
        if self.chapter_ids is not None:
            cache_path = self.artifacts_dir / ".stage_cache.json"
            stage_cache = json.loads(cache_path.read_text(encoding="utf-8"))
            source_key = stage_cache.get("s0_ingest", {}).get("raw_key", "")
            if len(source_key) != 64 or any(c not in "0123456789abcdef" for c in source_key):
                raise ValueError("Missing or invalid chapter preview source reference")
            path = self.artifacts_dir.parent / "source" / f"{source_key}.json"
        if self._source_artifact is not None:
            return self._source_artifact.read(path)
        return SourceDocument.model_validate_json(path.read_bytes())

    def _load_entities_pair(self) -> tuple[EntityTable, EntityTable]:
        art = self.artifacts_dir
        eff_path = art / "20_entities.json"
        raw_path = art / "20_entities.raw.json"
        eff = (
            EntityTable.model_validate_json(eff_path.read_text(encoding="utf-8"))
            if eff_path.is_file()
            else EntityTable()
        )
        raw = (
            EntityTable.model_validate_json(raw_path.read_text(encoding="utf-8"))
            if raw_path.is_file()
            else eff.model_copy(deep=True)
        )
        return raw, eff

    def _load_scenes_pair(self) -> tuple[ScenePlanDocument, ScenePlanDocument]:
        art = self.artifacts_dir
        eff_path = art / "30_scenes.json"
        raw_path = art / "30_scenes.raw.json"
        eff = (
            ScenePlanDocument.model_validate_json(eff_path.read_text(encoding="utf-8"))
            if eff_path.is_file()
            else ScenePlanDocument()
        )
        raw = (
            ScenePlanDocument.model_validate_json(raw_path.read_text(encoding="utf-8"))
            if raw_path.is_file()
            else eff.model_copy(deep=True)
        )
        return raw, eff

    def _load_annotations_pair(
        self,
    ) -> tuple[SceneAnnotationsDocument, SceneAnnotationsDocument]:
        art = self.artifacts_dir
        eff_path = art / "40_annotations.json"
        raw_path = art / "40_annotations.raw.json"
        eff = (
            SceneAnnotationsDocument.model_validate_json(eff_path.read_text(encoding="utf-8"))
            if eff_path.is_file()
            else SceneAnnotationsDocument()
        )
        raw = (
            SceneAnnotationsDocument.model_validate_json(raw_path.read_text(encoding="utf-8"))
            if raw_path.is_file()
            else eff.model_copy(deep=True)
        )
        return raw, eff

    def _load_direction_pair(
        self,
    ) -> tuple[SceneDirectionDocument, SceneDirectionDocument]:
        art = self.artifacts_dir
        eff_path = art / "60_direction.json"
        raw_path = art / "60_direction.raw.json"
        if eff_path.is_file():
            eff = SceneDirectionDocument.model_validate_json(eff_path.read_text(encoding="utf-8"))
        else:
            eff = SceneDirectionDocument()
        raw = (
            SceneDirectionDocument.model_validate_json(raw_path.read_text(encoding="utf-8"))
            if raw_path.is_file()
            else eff.model_copy(deep=True)
        )
        return raw, eff

    def _load_overrides(self) -> OverridesFile:
        if self.ws.overrides_path.is_file():
            return OverridesFile.model_validate_json(
                self.ws.overrides_path.read_text(encoding="utf-8")
            )
        return OverridesFile()

    def _load_pipeline_issues(self) -> list[Issue]:
        issues_path = self.artifacts_dir / "issues.json"
        if not issues_path.is_file():
            return []
        data = json.loads(issues_path.read_text(encoding="utf-8"))
        return [Issue.model_validate(item) for item in data.get("issues", [])]

    def load_story_package(self) -> StoryPackage:
        return load_package(self.pack_dir)

    def get_project_summary(self) -> dict[str, Any]:
        doc = self._load_source_doc()
        _, entities = self._load_entities_pair()
        scenes_doc = (
            self._load_scenes_pair()[1]
            if (self.artifacts_dir / "30_scenes.json").is_file()
            else ScenePlanDocument()
        )
        overrides = self._load_overrides()
        issues = self.get_issues()

        run_files = sorted(self.runs_dir.glob("run_*.json"))
        latest_run: dict[str, Any] | None = None
        if run_files:
            try:
                run_obj = GenerationRun.model_validate_json(
                    run_files[-1].read_text(encoding="utf-8")
                )
                latest_run = run_obj.model_dump(mode="json")
            except Exception:
                latest_run = None

        return {
            "title": self.ws.title,
            "workspace_root": str(self.ws.root.resolve()),
            "pack_dir": str(self.pack_dir.resolve()),
            "source_file": self.ws.source_file.name,
            "stats": {
                "char_count": doc.char_count,
                "chapter_count": len(doc.chapters),
                "paragraph_count": len(doc.paragraphs),
                "segment_count": len(doc.segments),
                "character_count": len(entities.characters),
                "location_count": len(entities.locations),
                "scene_count": len(scenes_doc.scenes),
                "override_count": len(overrides.entries),
                "orphaned_override_count": sum(1 for e in overrides.entries if e.orphaned),
                "issue_count": len(issues),
            },
            "vocab": {
                "expressions": sorted(self.vocab.expressions),
                "actions": sorted(self.vocab.actions),
                "deliveries": sorted(self.vocab.deliveries),
                "timelines": sorted(self.vocab.timelines),
                "moods": sorted(self.vocab.moods),
                "time_of_day": sorted(self.vocab.time_of_day),
                "weather": sorted(self.vocab.weather),
                "music_tags": sorted(self.vocab.music_tags),
                "sfx_tags": sorted(self.vocab.sfx_tags),
                "effects": {
                    name: spec.model_dump(mode="json")
                    for name, spec in sorted(self.vocab.effects.items())
                },
            },
            "latest_run": latest_run,
        }

    def get_source(
        self,
        *,
        from_paragraph: str | None = None,
        to_paragraph: str | None = None,
    ) -> dict[str, Any]:
        doc = self._load_source_doc()
        para_idx_map = {p.id: idx for idx, p in enumerate(doc.paragraphs)}
        start_i = para_idx_map.get(from_paragraph, 0) if from_paragraph else 0
        end_i = (
            para_idx_map.get(to_paragraph, len(doc.paragraphs) - 1)
            if to_paragraph
            else len(doc.paragraphs) - 1
        )
        if start_i > end_i:
            start_i, end_i = end_i, start_i

        selected_paras = doc.paragraphs[start_i : end_i + 1]
        selected_pids = {p.id for p in selected_paras}
        segs_by_pid: dict[str, list[dict[str, Any]]] = {p.id: [] for p in selected_paras}
        for seg in doc.segments:
            if seg.paragraph_id in selected_pids:
                segs_by_pid[seg.paragraph_id].append(
                    {
                        "id": seg.id,
                        "paragraph_id": seg.paragraph_id,
                        "kind": seg.kind,
                        "text": seg.text,
                        "char_start": seg.char_start,
                        "char_end": seg.char_end,
                        "text_sha1": sha1_text(seg.text),
                    }
                )

        return {
            "source_name": doc.source_name,
            "normalized_sha256": doc.normalized_sha256,
            "paragraphs": [
                {
                    "id": p.id,
                    "chapter_id": p.chapter_id,
                    "index": start_i + offset,
                    "text": p.text,
                    "char_start": p.char_start,
                    "char_end": p.char_end,
                    "text_sha1": sha1_text(p.text),
                    "segments": segs_by_pid.get(p.id, []),
                }
                for offset, p in enumerate(selected_paras)
            ],
        }

    def get_entities(self) -> dict[str, Any]:
        raw, eff = self._load_entities_pair()
        overrides = self._load_overrides()
        entity_overrides = [
            e.model_dump(mode="json") for e in overrides.entries if e.op in ENTITY_OPS
        ]
        return {
            "effective": eff.model_dump(mode="json"),
            "ai_raw": raw.model_dump(mode="json"),
            "overrides": entity_overrides,
        }

    def _resolve_scene_plan(
        self, scene_key_or_id: str, scenes_doc: ScenePlanDocument
    ) -> tuple[int, str, ScenePlan]:
        for idx, sc in enumerate(scenes_doc.scenes, start=1):
            sid = self._scene_address(idx, sc)
            if scene_key_or_id in (sc.scene_key, sid, sc.start_paragraph):
                return idx, sid, sc
        raise KeyError(f"Scene not found: {scene_key_or_id}")

    def validate_exploration_edit(
        self, before: ExplorationPlan, after: ExplorationPlan, anchor: str
    ) -> None:
        automatic = load_automatic_exploration(self.artifacts_dir)
        order = {segment.id: i for i, segment in enumerate(self._load_source_doc().segments)}
        _, entities = self._load_entities_pair()
        windows = effective_exploration(after, automatic).windows
        errors = visit_link_errors(windows, order, entities.id_redirects)
        if not errors:
            return
        original = visit_link_errors(
            effective_exploration(before, automatic).windows, order, entities.id_redirects
        )
        for window in windows:
            for visit in window.visits:
                key = visit.option_id(window.after_segment_id, entities.id_redirects)
                if key in errors and (
                    window.after_segment_id == anchor or errors[key] != original.get(key)
                ):
                    raise ValueError(f"「{visit.label or key}」{errors[key]}。请调整前置拜访。")

    def list_scenes(self) -> dict[str, Any]:
        doc = self._load_source_doc()
        raw_scenes, eff_scenes = self._load_scenes_pair()
        _, eff_anns = self._load_annotations_pair()

        para_idx_map = {p.id: i for i, p in enumerate(doc.paragraphs)}
        ann_by_seg = {a.segment_id: a for a in eff_anns.annotations}
        raw_by_key = {s.scene_key: s for s in raw_scenes.scenes}
        map_candidates: dict[str, list[dict[str, Any]]] = {}
        authored = load_exploration_plan(self.ws.root)
        automatic = load_automatic_exploration(self.artifacts_dir)
        saved_windows = {
            window.after_segment_id: window
            for window in effective_exploration(authored, automatic).windows
        }
        candidates = exploration_candidates(eff_scenes, doc)
        if candidates:
            _, entities = self._load_entities_pair()
            segment_order = {segment.id: i for i, segment in enumerate(doc.segments)}
            named_cast = [
                char
                for char in entities.characters
                if not char.is_narrator and char.id not in {"char_unknown", "char_crowd"}
            ]
        for candidate in candidates:
            anchor = candidate["after_segment_id"]
            candidate["character_ids"] = [
                char.id
                for char in named_cast
                if not char.first_named_segment_id
                or (
                    segment_order.get(char.first_named_segment_id, len(segment_order))
                    <= segment_order[anchor]
                )
            ]
            saved = saved_windows.get(anchor)
            if saved and saved.anchor_sha256 == candidate["anchor_sha256"]:
                candidate["visits"] = [
                    {
                        **visit.model_dump(mode="json", exclude_none=True),
                        "id": visit.option_id(anchor, entities.id_redirects),
                    }
                    for visit in saved.visits
                ]
                candidate["automatic"] = anchor in automatic.entries and not any(
                    window.after_segment_id == anchor for window in authored.windows
                )
            map_candidates.setdefault(candidate["before_scene_key"], []).append(candidate)

        items: list[dict[str, Any]] = []
        for idx, sc in enumerate(eff_scenes.scenes, start=1):
            sid = self._scene_address(idx, sc)
            s_i = para_idx_map.get(sc.start_paragraph, 0)
            e_i = para_idx_map.get(sc.end_paragraph, len(doc.paragraphs) - 1)
            pids = {p.id for p in doc.paragraphs[s_i : e_i + 1]}
            sc_segs = [seg for seg in doc.segments if seg.paragraph_id in pids]
            low_conf_count = 0
            for seg in sc_segs:
                ann = ann_by_seg.get(seg.id)
                if ann and (ann.needs_review or ann.confidence < LOW_CONFIDENCE_THRESHOLD):
                    low_conf_count += 1
            raw_sc = raw_by_key.get(sc.scene_key)
            items.append(
                {
                    "scene_id": sid,
                    "scene_key": sc.scene_key,
                    "chapter_id": sc.chapter_id,
                    "start_paragraph": sc.start_paragraph,
                    "end_paragraph": sc.end_paragraph,
                    "title": sc.title,
                    "location_id": sc.location_id,
                    "timeline": sc.timeline,
                    "time_of_day": sc.time_of_day,
                    "weather": sc.weather,
                    "mood": sc.mood,
                    "characters_present": sc.characters_present,
                    "character_variants": sc.character_variants,
                    "needs_review": sc.needs_review,
                    "segment_count": len(sc_segs),
                    "low_confidence_count": low_conf_count,
                    "exploration_candidates": map_candidates.get(sc.scene_key, []),
                    "ai_value": raw_sc.model_dump(mode="json") if raw_sc else None,
                }
            )
        return {
            "scenes": items,
            "chapters": [
                {"id": chapter.id, "index": index, "title": chapter.title}
                for index, chapter in enumerate(doc.chapters)
            ],
        }

    def get_stage_snapshot(
        self,
        scene_key_or_id: str,
        *,
        block_id: str | None = None,
        segment_id: str | None = None,
        cross_scene: bool = False,
        choice_decisions: dict[str, str | int] | None = None,
    ) -> dict[str, Any]:
        """重放并获取指定场景在目标 ``block_id`` 或 ``segment_id`` 处的 7 槽位舞台与变量快照。"""
        _, eff_scenes = self._load_scenes_pair()
        _, sid, _ = self._resolve_scene_plan(scene_key_or_id, eff_scenes)
        pkg = self.load_story_package()
        pkg_scene = pkg.scenes.get(sid)
        if pkg_scene is None:
            raise KeyError(f"Scene {sid} not found in built StoryPackage")

        resolved_block_id = block_id
        if resolved_block_id is None and segment_id is not None:
            for blk in pkg_scene.blocks:
                refs = getattr(blk, "source_refs", None) or []
                if any(r.segment == segment_id for r in refs):
                    resolved_block_id = blk.id
                    break

        replayer = StoryEventReplayer(pkg, vocab=self.vocab)
        res = replayer.replay_to_block(
            sid,
            resolved_block_id,
            cross_scene=cross_scene,
            choice_decisions=choice_decisions,
        )
        snapshot = res.to_dict()
        names = {c.id: c.display_name for c in pkg.characters}
        for actor in snapshot["stage"]["on_stage"]:
            if not actor["anonymous"]:
                continue
            # The storyboard fills empty fields from the unmasked cast and scene.
            actor["variant"] = "default"
            if actor["display_name"] in (None, "", names.get(actor["character_id"])):
                actor["display_name"] = "？？？"
        return snapshot

    def get_scene_detail(self, scene_key_or_id: str) -> dict[str, Any]:
        doc = self._load_source_doc()
        raw_scenes, eff_scenes = self._load_scenes_pair()
        raw_anns, eff_anns = self._load_annotations_pair()
        raw_dirs, eff_dirs = self._load_direction_pair()
        overrides = self._load_overrides()
        pkg = self.load_story_package()

        idx, sid, sc = self._resolve_scene_plan(scene_key_or_id, eff_scenes)
        raw_sc = next((s for s in raw_scenes.scenes if s.scene_key == sc.scene_key), None)

        para_idx_map = {p.id: i for i, p in enumerate(doc.paragraphs)}
        s_i = para_idx_map.get(sc.start_paragraph, 0)
        e_i = para_idx_map.get(sc.end_paragraph, len(doc.paragraphs) - 1)
        scene_paras = doc.paragraphs[s_i : e_i + 1]
        scene_pids = {p.id for p in scene_paras}

        raw_ann_map: dict[str, SegmentAnnotation] = {a.segment_id: a for a in raw_anns.annotations}
        eff_ann_map: dict[str, SegmentAnnotation] = {a.segment_id: a for a in eff_anns.annotations}

        pkg_scene = pkg.scenes.get(sid)
        seg_to_blocks: dict[str, list[str]] = {}
        first_dialogue_block_id: str | None = None
        if pkg_scene is not None:
            for blk in pkg_scene.blocks:
                source_refs = getattr(blk, "source_refs", None) or []
                for ref in source_refs:
                    seg_to_blocks.setdefault(ref.segment, []).append(blk.id)
                if first_dialogue_block_id is None and blk.type in (
                    "dialogue",
                    "thought",
                    "narration",
                ):
                    first_dialogue_block_id = blk.id

        ovr_by_seg: dict[str, list[dict[str, Any]]] = {}
        for entry in overrides.entries:
            if entry.anchor and entry.anchor.segment:
                ovr_by_seg.setdefault(entry.anchor.segment, []).append(
                    entry.model_dump(mode="json")
                )

        eff_dir = next(
            (d for d in eff_dirs.scenes if d.scene_key == sc.scene_key),
            SceneDirection(scene_key=sc.scene_key),
        )
        raw_dir = next(
            (d for d in raw_dirs.scenes if d.scene_key == sc.scene_key),
            SceneDirection(scene_key=sc.scene_key),
        )

        beats_by_seg: dict[str, list[dict[str, Any]]] = {}
        for beat in eff_dir.beats:
            beats_by_seg.setdefault(beat.at_segment, []).append(beat.model_dump(mode="json"))

        music_by_seg: dict[str, list[dict[str, Any]]] = {}
        for cue in eff_dir.music_cues:
            music_by_seg.setdefault(cue.at_segment, []).append(cue.model_dump(mode="json"))

        effects_by_seg: dict[str, list[dict[str, Any]]] = {}
        for eff_item in eff_dir.effects:
            if eff_item.at_segment:
                effects_by_seg.setdefault(eff_item.at_segment, []).append(
                    eff_item.model_dump(mode="json")
                )

        choices_by_seg: dict[str, list[dict[str, Any]]] = {}
        for choice_item in eff_dir.choices:
            if choice_item.at_segment:
                choices_by_seg.setdefault(choice_item.at_segment, []).append(
                    choice_item.model_dump(mode="json")
                )

        segments_payload: list[dict[str, Any]] = []
        for seg in doc.segments:
            if seg.paragraph_id not in scene_pids:
                continue
            raw_a = raw_ann_map.get(seg.id) or SegmentAnnotation(segment_id=seg.id)
            eff_a = eff_ann_map.get(seg.id) or SegmentAnnotation(segment_id=seg.id)
            block_ids = seg_to_blocks.get(seg.id, [])
            is_overridden = bool(ovr_by_seg.get(seg.id)) or (
                raw_a.model_dump(mode="json") != eff_a.model_dump(mode="json")
            )
            segments_payload.append(
                {
                    "segment_id": seg.id,
                    "paragraph_id": seg.paragraph_id,
                    "kind": seg.kind,
                    "text": seg.text,
                    "sentences": [s.text for s in performance_sentences(seg, eff_a)],
                    "char_start": seg.char_start,
                    "char_end": seg.char_end,
                    "text_sha1": sha1_text(seg.text),
                    "ai_value": raw_a.model_dump(mode="json"),
                    "effective_value": eff_a.model_dump(mode="json"),
                    "is_overridden": is_overridden,
                    "overrides": ovr_by_seg.get(seg.id, []),
                    "effects": effects_by_seg.get(seg.id, []),
                    "music_cues": music_by_seg.get(seg.id, []),
                    "beats": beats_by_seg.get(seg.id, []),
                    "cg_turns": next(
                        (c.turns for c in eff_dir.event_cgs if c.at_segment == seg.id), 0
                    ),
                    "choices": choices_by_seg.get(seg.id, []),
                    "block_ids": block_ids,
                    "primary_block_id": block_ids[0] if block_ids else first_dialogue_block_id,
                }
            )

        return {
            "scene_id": sid,
            "scene_key": sc.scene_key,
            "index": idx,
            "effective_value": sc.model_dump(mode="json"),
            "ai_value": raw_sc.model_dump(mode="json") if raw_sc else None,
            "paragraphs": [
                {
                    "id": p.id,
                    "chapter_id": p.chapter_id,
                    "index": s_i + offset,
                    "text": p.text,
                    "char_start": p.char_start,
                    "char_end": p.char_end,
                    "text_sha1": sha1_text(p.text),
                    "can_split": p.id != sc.start_paragraph,
                }
                for offset, p in enumerate(scene_paras)
            ],
            "segments": segments_payload,
            "direction": {
                "effective_value": eff_dir.model_dump(mode="json"),
                "ai_value": raw_dir.model_dump(mode="json"),
            },
            "story_blocks": (
                [b.model_dump(mode="json", by_alias=True) for b in pkg_scene.blocks]
                if pkg_scene is not None
                else []
            ),
        }

    def get_issues(self, *, sort: str = "severity") -> list[dict[str, Any]]:
        _, entities = self._load_entities_pair()
        _, scenes_doc = self._load_scenes_pair()
        _, anns_doc = self._load_annotations_pair()
        pipeline_issues = self._load_pipeline_issues()
        if not (
            pipeline_issues or entities.merge_decisions or scenes_doc.scenes or anns_doc.annotations
        ):
            return []

        doc = self._load_source_doc()
        para_idx_map = {p.id: i for i, p in enumerate(doc.paragraphs)}
        seg_by_id = {s.id: s for s in doc.segments}

        para_to_scene: dict[str, tuple[str, str]] = {}
        for idx, sc in enumerate(scenes_doc.scenes, start=1):
            sid = self._scene_address(idx, sc)
            s_i = para_idx_map.get(sc.start_paragraph, 0)
            e_i = para_idx_map.get(sc.end_paragraph, len(doc.paragraphs) - 1)
            for p in doc.paragraphs[s_i : e_i + 1]:
                para_to_scene[p.id] = (sid, sc.scene_key)

        items: list[dict[str, Any]] = []

        turns = {a.segment_id: a for a in anns_doc.annotations}
        speaker_codes = {
            "S4_SPEAKER_MISSING",
            "S4_SPEAKER_CONFLICT",
            "S4_QUOTE_ROLE_UNCERTAIN",
            "S4_THINKER_UNRESOLVED",
        }
        reasons = {}
        for idx, iss in enumerate(pipeline_issues):
            loc = iss.location or ""
            seg_id = loc if loc in seg_by_id else None
            turn = turns.get(seg_id) if seg_id else None
            if turn and iss.code in speaker_codes:
                if turn.speaker_basis == "override" or (
                    turn.evidence == "override" and turn.block_type in ("narration", "title")
                ):
                    continue
                if turn.block_type in ("dialogue", "thought"):
                    # 缺少说话人由下方的生效标注生成，避免同一句需要确认两次。
                    if (
                        iss.code == "S4_SPEAKER_MISSING"
                        and seg_by_id[turn.segment_id].kind == "quote"
                        and turn.speaker in (None, "", "char_unknown")
                    ):
                        continue
                    if turn.needs_review:
                        reasons[turn.segment_id] = iss
                        continue
            pid = seg_id.split(".", 1)[0] if seg_id else (loc if loc in para_to_scene else None)
            sc_pair = para_to_scene.get(pid) if pid else None
            items.append(
                {
                    "id": f"iss_pipe_{idx:04d}",
                    "category": "pipeline",
                    "level": iss.level,
                    "code": iss.code,
                    "message": iss.message,
                    "confidence": 0.0 if iss.level == "error" else 0.4,
                    "scene_id": sc_pair[0] if sc_pair else None,
                    "scene_key": sc_pair[1] if sc_pair else None,
                    "paragraph_id": pid,
                    "segment_id": seg_id,
                }
            )

        items.extend(self._entity_merge_issues(entities, para_to_scene, doc, anns_doc))

        for idx, sc in enumerate(scenes_doc.scenes, start=1):
            if sc.needs_review:
                sid = self._scene_address(idx, sc)
                items.append(
                    {
                        "id": f"iss_scene_{idx:04d}",
                        "category": "scene",
                        "level": "warning",
                        "code": "S3_SCENE_NEEDS_REVIEW",
                        "message": f"场景 {sid}（{sc.title}）切分或元数据置信度较低，建议人工复核",
                        "confidence": 0.55,
                        "scene_id": sid,
                        "scene_key": sc.scene_key,
                        "paragraph_id": sc.start_paragraph,
                        "segment_id": None,
                    }
                )

        for ann in anns_doc.annotations:
            seg = seg_by_id.get(ann.segment_id)
            if seg is None:
                continue
            if ann.block_type not in ("dialogue", "thought"):
                continue
            is_quote = seg.kind == "quote"
            missing_speaker = is_quote and (not ann.speaker or ann.speaker == "char_unknown")
            if ann.needs_review or ann.confidence < LOW_CONFIDENCE_THRESHOLD or missing_speaker:
                pid = seg.paragraph_id
                sc_pair = para_to_scene.get(pid)
                snippet = seg.text[:24] + ("…" if len(seg.text) > 24 else "")
                reason = (
                    "缺少说话人"
                    if missing_speaker
                    else f"说话人/类型标注置信度较低 ({ann.confidence:.2f})"
                )
                code = "S4_MISSING_SPEAKER" if missing_speaker else "S4_LOW_CONFIDENCE"
                message = f"{reason}：{snippet}"
                if issue := reasons.get(ann.segment_id):
                    code, message = issue.code, f"{issue.message}「{snippet}」"
                items.append(
                    {
                        "id": f"iss_seg_{ann.segment_id}",
                        "category": "annotation",
                        "level": "error" if missing_speaker else "warning",
                        "code": code,
                        "message": message,
                        "confidence": ann.confidence,
                        "scene_id": sc_pair[0] if sc_pair else None,
                        "scene_key": sc_pair[1] if sc_pair else None,
                        "paragraph_id": pid,
                        "segment_id": ann.segment_id,
                    }
                )

        level_rank = {"error": 0, "warning": 1, "info": 2}
        if sort == "confidence":
            items.sort(
                key=lambda x: (float(x.get("confidence", 1.0)), level_rank.get(x["level"], 9))
            )
        else:
            items.sort(
                key=lambda x: (
                    level_rank.get(x["level"], 9),
                    float(x.get("confidence", 1.0)),
                    str(x.get("segment_id") or x.get("id")),
                )
            )
        return items

    def _entity_merge_issues(
        self,
        entities: EntityTable,
        para_to_scene: dict[str, tuple[str, str]],
        doc: SourceDocument,
        annotations: SceneAnnotationsDocument,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        current_character_ids = {character.id for character in entities.characters}
        turns: dict[str, list[str]] = {}
        for ann in annotations.annotations:
            if ann.speaker and ann.block_type in ("dialogue", "thought"):
                turns.setdefault(ann.speaker, []).append(ann.segment_id)
        text = {s.id: s.text for s in doc.segments}
        for idx, md in enumerate(entities.merge_decisions):
            if md.candidate_id and (
                md.candidate_id not in current_character_ids
                or md.canonical_id not in current_character_ids
            ):
                continue
            if not md.needs_review and md.confidence >= LOW_CONFIDENCE_THRESHOLD:
                continue
            other_names = [n for n in md.merged_names if n != md.canonical_name]
            candidate_b = "、".join(other_names) if other_names else md.canonical_name
            affected = []
            examples = []
            if md.candidate_id:
                for cid in (md.canonical_id, md.candidate_id):
                    if lines := turns.get(cid):
                        affected.extend(lines)
                        if excerpt := text.get(lines[0]):
                            examples.append(f"「{excerpt[:36]}{'…' if len(excerpt) > 36 else ''}」")
            impact = f"\n关联 {len(affected)} 句台词或心声 {' '.join(examples)}" if affected else ""
            pid = next(iter(md.evidence_paragraphs), None)
            sc_pair = para_to_scene.get(pid) if pid else None
            key = (
                sha1_text("|".join(sorted([md.canonical_id, md.candidate_id])))[:12]
                if md.candidate_id
                else f"{idx:04d}"
            )
            items.append(
                {
                    "id": f"iss_entity_{key}",
                    "category": "entity_merge",
                    "level": "warning",
                    "code": "S2_MERGE_NEEDS_REVIEW",
                    "message": (
                        f"疑似同人待确认：{md.canonical_name} 与 {candidate_b}"
                        f"（{md.reason}）{impact}"
                    ),
                    "confidence": md.confidence,
                    "candidate_a": md.canonical_id,
                    "candidate_b": candidate_b,
                    "candidate_b_id": md.candidate_id,
                    "affected_segments": affected,
                    "evidence_paragraphs": md.evidence_paragraphs,
                    "evidence_preview": md.evidence_excerpt,
                    "preview_chapter_ids": self.chapter_ids,
                    "scene_id": sc_pair[0] if sc_pair else None,
                    "scene_key": sc_pair[1] if sc_pair else None,
                    "paragraph_id": pid,
                    "segment_id": None,
                }
            )
        return items

    def get_pending_identity_links(self) -> list[dict[str, Any]]:
        _, entities = self._load_entities_pair()
        _, annotations = self._load_annotations_pair()
        return [
            issue
            for issue in self._entity_merge_issues(
                entities, {}, self._load_source_doc(), annotations
            )
            if issue["candidate_b_id"]
        ]

    def get_overrides(self) -> dict[str, Any]:
        ovr = self._load_overrides()
        return ovr.model_dump(mode="json")

    def _affected_scenes(
        self, entry: OverrideEntry, doc: SourceDocument | None = None
    ) -> list[str]:
        anchor = entry.anchor
        if (
            not anchor
            or entry.op in ENTITY_OPS
            or not (self.artifacts_dir / "30_scenes.json").is_file()
        ):
            return []
        doc = doc or self._load_source_doc()
        pid = anchor.scene_start or anchor.paragraph
        if entry.op == "split_scene":
            pid = anchor.paragraph
        elif entry.op not in SCENE_OPS and anchor.segment:
            pid = next((s.paragraph_id for s in doc.segments if s.id == anchor.segment), None)
        positions = {p.id: i for i, p in enumerate(doc.paragraphs)}
        if pid not in positions:
            return []
        return [
            sc.scene_key
            for sc in self._load_scenes_pair()[1].scenes
            if positions.get(sc.start_paragraph, len(positions))
            <= positions[pid]
            <= positions.get(sc.end_paragraph, -1)
        ]

    def _validate_and_enrich_override(
        self, payload: dict[str, Any], existing: OverridesFile
    ) -> tuple[OverrideEntry, list[str]]:
        doc = self._load_source_doc()
        _, entities = self._load_entities_pair()
        seg_by_id = {s.id: s for s in doc.segments}
        para_by_id = {p.id: p for p in doc.paragraphs}
        char_ids = {c.id for c in entities.characters} | set(entities.id_redirects.keys())

        op = str(payload.get("op") or "").strip()
        if not op:
            raise ValueError("Missing required field: op")

        existing_ids = {e.id for e in existing.entries}
        entry_id = str(payload.get("id") or "").strip()
        if not entry_id or entry_id in existing_ids:
            seq = len(existing.entries) + 1
            while f"ovr_{seq:04d}" in existing_ids:
                seq += 1
            entry_id = f"ovr_{seq:04d}"

        raw_anchor = payload.get("anchor")
        anchor: OverrideAnchor | None = (
            OverrideAnchor.model_validate(raw_anchor) if isinstance(raw_anchor, dict) else None
        )

        if op in ENTITY_OPS:
            if op != "add_character":
                target = str(payload.get("target") or "").strip()
                if not target or target not in char_ids:
                    raise AnchorConflictError(f"Target character {target!r} does not exist")
                if op == "merge_characters":
                    sources = payload.get("sources") or []
                    if not sources:
                        raise AnchorConflictError("merge_characters requires non-empty sources")
                    for src_id in sources:
                        if src_id not in char_ids:
                            raise AnchorConflictError(f"Source character {src_id!r} does not exist")
                    if anchor is None and (
                        reveal := merge_reveal_segment(doc, entities, target, sources)
                    ):
                        anchor = OverrideAnchor(segment=reveal.id)
                    if anchor is not None and anchor.segment:
                        seg = seg_by_id.get(anchor.segment)
                        if seg is None:
                            raise AnchorConflictError("Identity reveal anchor does not exist")
                        anchor.text = anchor.text or seg.text
                        anchor.text_sha1 = anchor.text_sha1 or sha1_text(seg.text)

        elif op in SCENE_OPS:
            if anchor is None:
                raise AnchorConflictError(f"{op} requires an anchor")
            pid = (
                anchor.paragraph
                if op == "split_scene"
                else (anchor.scene_start or anchor.paragraph)
            )
            if not pid or pid not in para_by_id:
                raise AnchorConflictError(f"Paragraph anchor {pid!r} does not exist in source")
            para = para_by_id[pid]
            anchor.text = anchor.text or para.text
            anchor.text_sha1 = anchor.text_sha1 or sha1_text(para.text)
            if op == "split_scene":
                anchor.paragraph = pid
            else:
                anchor.scene_start = pid

        elif op in ANNOTATION_OPS:
            if anchor is None or not anchor.segment:
                raise AnchorConflictError(f"{op} requires anchor.segment")
            seg = seg_by_id.get(anchor.segment)
            if seg is None:
                raise AnchorConflictError(f"Segment anchor {anchor.segment!r} does not exist")
            anchor.text = anchor.text or seg.text
            anchor.text_sha1 = anchor.text_sha1 or sha1_text(seg.text)

        elif op in DIRECTION_OPS:
            if op == "add_effect":
                value = payload.get("value")
                data = value if isinstance(value, dict) else {}
                name = data.get("effect") or (anchor.effect if anchor else None) or value
                if not isinstance(name, str) or name not in self.vocab.effects:
                    raise ValueError("请选择有效的特效")
                spec = self.vocab.effects[name]
                action = data.get("action", "trigger")
                allowed = ("trigger",) if spec.kind == "instant" else ("start", "stop")
                if action not in allowed:
                    raise ValueError("特效与触发方式不匹配")
                segment = data.get("at_segment") or (anchor.segment if anchor else None)
                if segment is not None or spec.kind == "instant":
                    if not isinstance(segment, str) or segment not in seg_by_id:
                        raise ValueError("特效需要有效的原文片段")
                params = data.get("params", {})
                if not isinstance(params, dict):
                    raise ValueError("特效参数必须是对象")
                for key, param in params.items():
                    error = effect_param_error(name, spec, key, param, char_ids)
                    if error:
                        raise ValueError(error[1])
            if op == "set_event_cg":
                if not anchor or anchor.segment not in seg_by_id:
                    raise AnchorConflictError("请选择 CG 起始片段")
                value = payload.get("value")
                turns = value.get("turns") if isinstance(value, dict) else None
                if type(turns) is not int or not 0 <= turns <= 6:
                    raise ValueError("CG 持续对白数必须为 1～6，移除填 0")
            if op in ("set_music_cue", "set_scene_beat"):
                if anchor is None or anchor.segment not in seg_by_id:
                    raise AnchorConflictError("演出位置需要有效的原文片段")
                seg = seg_by_id[anchor.segment]
                value = payload.get("value")
                if not isinstance(value, dict):
                    raise ValueError("演出位置缺少编辑内容")
                sentence = value.get("at_sentence", 0)
                annotations = self._load_annotations_pair()[1].annotations
                line = next((a for a in annotations if a.segment_id == seg.id), None)
                sentences = performance_sentences(seg, line)
                if "at_char" in value:
                    start = value["at_char"]
                    if type(start) is not int or not seg.char_start <= start < seg.char_end:
                        raise AnchorConflictError("原文位置已变化，请重新打开当前场次")
                    index = next(
                        (i for i, s in enumerate(sentences) if s.char_start <= start < s.char_end),
                        0 if not sentences else -1,
                    )
                    if (
                        index < 0
                        or type(sentence) is not int
                        or ("at_sentence" in value and sentence != index)
                    ):
                        raise AnchorConflictError("原文位置与句子不一致")
                    value = dict(value)
                    del value["at_char"]
                    value["at_sentence"] = sentence = index
                    payload = {**payload, "value": value}
                line_count = max(1, len(sentences))
                if type(sentence) is not int or not 0 <= sentence < line_count:
                    raise ValueError("演出位置的句子编号无效")
            if op == "set_scene_beat":
                pause = value.get("pause_sec")
                if pause is not None and (
                    value.get("kind") != "accent"
                    or type(pause) not in (int, float)
                    or not 0.4 <= pause <= 1.0
                ):
                    raise ValueError("重音停顿需要在 0.4 至 1 秒之间")
                if value.get("kind") not in ("auto", "normal", "accent", "listener", "center"):
                    raise ValueError("请选择有效的演出方式")
                if value["kind"] == "center" and (
                    seg.kind != "narration" or (line and line.block_type != "narration")
                ):
                    raise ValueError("全屏旁白只能用于正文旁白")
                if value["kind"] == "listener":
                    if not (
                        sentence == 0
                        and line
                        and line.block_type == "dialogue"
                        and line.target
                        and line.target != line.speaker
                    ):
                        raise ValueError("受话人镜头需要有明确交谈对象的对白")
            elif op == "set_music_cue":
                action = value.get("action")
                if action not in ("play", "stop", "keep"):
                    raise ValueError("BGM 换曲点只能播放、停止或沿用")
                if action == "play":
                    tag = value.get("tag")
                    if not isinstance(tag, str) or tag not in self.vocab.music_tags:
                        raise ValueError("请选择有效的配乐标签")
            if op != "set_asset" or anchor is not None:
                if anchor is None:
                    raise AnchorConflictError(f"{op} requires an anchor")
                if anchor.segment:
                    seg = seg_by_id.get(anchor.segment)
                    if seg is None:
                        raise AnchorConflictError(
                            f"Segment anchor {anchor.segment!r} does not exist"
                        )
                    anchor.text = anchor.text or seg.text
                    anchor.text_sha1 = anchor.text_sha1 or sha1_text(seg.text)
                else:
                    pid = anchor.scene_start or anchor.paragraph
                    if not pid or pid not in para_by_id:
                        raise AnchorConflictError(f"Scene/paragraph anchor {pid!r} does not exist")
                    para = para_by_id[pid]
                    anchor.text = anchor.text or para.text
                    anchor.text_sha1 = anchor.text_sha1 or sha1_text(para.text)

        created_at = str(payload.get("created_at") or datetime.now(UTC).isoformat())
        entry = OverrideEntry(
            id=entry_id,
            op=op,  # type: ignore[arg-type]
            anchor=anchor,
            target=payload.get("target"),
            sources=payload.get("sources"),
            field=payload.get("field"),
            value=payload.get("value"),
            note=payload.get("note"),
            created_at=created_at,
            orphaned=False,
        )
        return entry, self._affected_scenes(entry, doc)

    def _save_change(
        self, overrides: OverridesFile, entry: OverrideEntry, scenes: list[str], auto_rebuild: bool
    ) -> dict[str, Any] | None:
        replay = entry.op in ANNOTATION_OPS or entry.op in DIRECTION_OPS
        current = False
        if auto_rebuild and replay:
            saved = (
                _load_stage_cache(self.artifacts_dir).get("s0_ingest", {}).get("built_chapters", {})
            )
            current = saved.get("override_files_key") == _override_files_key(self.ws)
        atomic_write_json(self.ws.overrides_path, overrides)
        if not auto_rebuild:
            return None
        # An unpublished edit may precede this one at any stage.
        return self.rebuild(
            from_stage="s2_merge" if replay and not current else _stage_for_op(entry.op)[0],
            scenes=scenes if current and entry.op in LOCAL_EDITS and len(scenes) == 1 else None,
            replay_semantics=replay,
        )

    def add_override(
        self,
        payload: dict[str, Any],
        *,
        auto_rebuild: bool = True,
    ) -> dict[str, Any]:
        overrides = self._load_overrides()
        entry, affected_scenes = self._validate_and_enrich_override(payload, overrides)
        overrides.entries.append(entry)
        from_stage, requires_llm = _stage_for_op(entry.op)

        return {
            "override": entry.model_dump(mode="json"),
            "affected_from_stage": from_stage,
            "affected_scenes": affected_scenes,
            "requires_llm": requires_llm,
            "rebuild": self._save_change(overrides, entry, affected_scenes, auto_rebuild),
        }

    def delete_override(
        self,
        override_id: str,
        *,
        auto_rebuild: bool = True,
    ) -> dict[str, Any]:
        overrides = self._load_overrides()
        target_entry = next((e for e in overrides.entries if e.id == override_id), None)
        if target_entry is None:
            raise OverrideNotFoundError(f"Override not found: {override_id}")

        overrides.entries = [e for e in overrides.entries if e.id != override_id]
        affected_scenes = self._affected_scenes(target_entry)
        from_stage, _ = _stage_for_op(target_entry.op)

        return {
            "deleted_id": override_id,
            "deleted_op": target_entry.op,
            "affected_from_stage": from_stage,
            "affected_scenes": affected_scenes,
            "rebuild": self._save_change(overrides, target_entry, affected_scenes, auto_rebuild),
        }

    def rebuild(
        self,
        *,
        from_stage: str | None = None,
        to_stage: str | None = None,
        scenes: list[str] | None = None,
        replay_semantics: bool = False,
    ) -> dict[str, Any]:
        _pkg, report = build_workspace(
            self.ws,
            llm=self.llm,
            from_stage=from_stage or "s2_merge",
            to_stage=to_stage,
            scenes=scenes,
            chapter_ids=self.chapter_ids,
            expected_source_sha256=(
                self._load_source_doc().normalized_sha256 if self.chapter_ids is not None else None
            ),
            replay_semantics=replay_semantics or self._anchored_addresses,
            source_artifact=self._source_artifact,
        )
        run_files = sorted(self.runs_dir.glob("run_*.json"))
        latest_run: GenerationRun | None = None
        if run_files:
            try:
                latest_run = GenerationRun.model_validate_json(
                    run_files[-1].read_text(encoding="utf-8")
                )
            except Exception:
                latest_run = None

        return {
            "run_id": latest_run.run_id if latest_run else "run_cached",
            "ok": report.ok if report else True,
            "from_stage": from_stage or "s2_merge",
            "scenes": scenes,
            "run": latest_run.model_dump(mode="json") if latest_run else None,
            "validation_issues": (
                [i.model_dump(mode="json") for i in report.issues] if report else []
            ),
        }

    def get_run(self, run_id: str) -> dict[str, Any]:
        run_path = self.runs_dir / f"{run_id}.json"
        if not run_path.is_file():
            raise KeyError(f"Run not found: {run_id}")
        run_obj = GenerationRun.model_validate_json(run_path.read_text(encoding="utf-8"))
        return {
            "status": "completed" if run_obj.finished_at else "running",
            "run": run_obj.model_dump(mode="json"),
        }

    def trigger_play(self, *, scene_id_arg: str | None = None) -> dict[str, Any]:
        pkg = self.load_story_package()
        target_scene = scene_id_arg or pkg.manifest.entry_scene
        if target_scene not in pkg.scenes:
            raise KeyError(f"Scene not found in package: {target_scene}")
        return {
            "ok": True,
            "scene_id": target_scene,
            "pack_dir": str(self.pack_dir.resolve()),
            "player_url": f"/player?scene={target_scene}",
        }
