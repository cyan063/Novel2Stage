"""Review operations for Studio."""

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package
from n2s.core.models_internal import ScenePlanDocument
from n2s.core.simulator import simulate_package
from n2s.pipeline.outfits import Outfits, Wardrobe
from n2s.pipeline.runner import (
    Workspace,
    load_workspace,
)
from n2s.pipeline.source import SourceArtifact
from n2s.review.service import ReviewService
from n2s.studio.operations.chapters import ChapterService
from n2s.studio.operations.preview_files import _chapter_previews, _read_preview_override_index
from n2s.studio.operations.project_files import _project_phase
from n2s.studio.operations.projects import ProjectService
from n2s.studio.operations.publish_status import _publish_status
from n2s.studio.operations.runtime import StudioRuntime
from n2s.studio.work import WorkConfig, load_work, save_work
from n2s.studio.workshop import (
    INBOX_TYPE_CHARACTER,
    InboxProvider,
    build_inbox,
    group_inbox,
    inbox_view,
    split_issues,
)


@dataclass
class ReviewOperations:
    state: StudioRuntime
    projects: ProjectService
    chapters: ChapterService

    def register_inbox_provider(self, owner: str, provider: InboxProvider) -> bool:
        """登记扩展收件箱来源；owner 为命名空间，同名覆盖自己的旧登记，不影响内置条目。"""
        if not owner or ":" in owner or " " in owner:
            return False
        self.state.inbox_providers[owner] = provider
        return True

    def _review_issues(self, ws_dir: Path) -> list[dict[str, Any]]:
        """读取管线问题；中间产物缺失或损坏时返回空列表，保证工坊在任何阶段都能打开。"""
        if not (ws_dir / "artifacts" / "00_source.json").is_file():
            return []
        try:
            return ReviewService(ws_dir, token=self.state.token, auto_init=False).get_issues()
        except Exception:
            return []

    def _preview_identity_issues(
        self, ws: Workspace, previews: dict[str, dict[str, Any]]
    ) -> list[dict[str, Any]]:
        scopes = {
            tuple(record["chapter_ids"])
            for record in previews.values()
            if isinstance(record.get("chapter_ids"), list) and record["chapter_ids"]
        }
        issues: dict[str, dict[str, Any]] = {}
        for scope in sorted(scopes):
            review = ReviewService(
                ws, token=self.state.token, auto_init=False, chapter_ids=list(scope)
            )
            if not (review.pack_dir / "manifest.json").is_file():
                continue
            try:
                pending = review.get_pending_identity_links()
            except (OSError, ValueError):
                continue
            for issue in pending:
                issues.setdefault(issue["id"], issue)
        return list(issues.values())

    def get_inbox(self, project_id: str) -> dict[str, Any]:
        return inbox_view(self._load_inbox(project_id))

    def _load_inbox(self, project_id: str) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        ws = load_workspace(ws_dir)
        work = load_work(ws_dir)
        previews = {}
        if (ws.artifacts_dir / "previews" / "index.json").is_file():
            previews = _chapter_previews(
                ws_dir, self.projects._chapter_index(ws)["full_source_key"]
            )
        return self._build_project_inbox(
            project_id, ws, work, _project_phase(ws), self._review_issues(ws_dir), previews
        )

    def _build_project_inbox(
        self,
        project_id: str,
        ws: Workspace,
        work: WorkConfig,
        phase: str,
        issues: list[dict[str, Any]],
        previews: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        canonical_ids = {issue["id"] for issue in issues}
        all_issues = issues + [
            issue
            for issue in self._preview_identity_issues(ws, previews)
            if issue["id"] not in canonical_ids
        ]
        items = build_inbox(
            all_issues,
            work,
            providers=self.state.inbox_providers,
            context={"project_id": project_id, "phase": phase},
        )
        diagnostics = split_issues(all_issues)[1]
        return {
            "project_id": project_id,
            "count": len(items),
            "items": group_inbox(items),
            "diagnostic_count": len(diagnostics),
        }

    def get_publish_checks(self, project_id: str) -> dict[str, Any]:
        ws = load_workspace(self.projects._project_dir(project_id))
        if _project_phase(ws) != "story_ready":
            return _publish_status(project_id, False, {}, 0)
        return self.chapters.get_workshop_overview(project_id)["publish"]

    def get_diagnostics(self, project_id: str) -> dict[str, Any]:
        """开发者层：管线回退/重试日志，不进作者收件箱，也不计入待确认数量。"""
        ws_dir = self.projects._project_dir(project_id)
        _, diagnostics = split_issues(self._review_issues(ws_dir))
        return {"project_id": project_id, "count": len(diagnostics), "items": diagnostics[:200]}

    def resolve_inbox_item(self, project_id: str, item_id: str, action: str) -> dict[str, Any]:
        """处理收件箱条目。``merge`` 落为 ``merge_characters`` 补丁；其余动作只记录为已处理。"""
        ws_dir = self.projects._project_dir(project_id)
        inbox = self._load_inbox(project_id)
        item = next((i for i in inbox["items"] if i["id"] == item_id), None)
        if item is None:
            for it in inbox["items"]:
                item = next((m for m in it.get("members", []) if m["id"] == item_id), None)
                if item is not None:
                    break
        if item is None:
            raise KeyError(f"Inbox item not found: {item_id!r}")
        allowed = {a["id"] for a in item.get("actions", [])}
        if action not in allowed:
            raise ValueError(f"Action {action!r} is not available for this item")
        applied: dict[str, Any] = {}
        if item["type"] == INBOX_TYPE_CHARACTER and action == "merge":
            ref = item.get("ref", {})
            names = [n for n in str(ref.get("candidate_b", "")).split("、") if n]
            target = str(ref.get("candidate_a", ""))
            scope = ref.get("preview_chapter_ids")
            preview_review = None
            if isinstance(scope, list) and scope:
                if self.state.jobs.active_job_for_project(project_id) is not None:
                    raise ValueError("当前作品正在后台生成中，请等待任务完成后再执行修改")
                ws = load_workspace(ws_dir)
                source_view = self.projects._chapter_index(ws)
                if source_view["uses_full_backup"]:
                    ws = replace(
                        ws,
                        source_file=self.projects._ensure_full_source_backup(
                            ws_dir, ws.source_file
                        ),
                    )
                preview_review = ReviewService(
                    ws, token=self.state.token, auto_init=False, chapter_ids=scope
                )
                characters = preview_review.get_entities()["effective"]["characters"]
            else:
                characters = (
                    self.get_project_entities(project_id).get("effective", {}).get("characters", [])
                )
            source_id = str(ref.get("candidate_b_id") or "")
            if source_id:
                sources = (
                    [source_id]
                    if source_id != target and any(c["id"] == source_id for c in characters)
                    else []
                )
            else:
                by_name = {c["name"]: c["id"] for c in characters}
                sources = [by_name[n] for n in names if n in by_name and by_name[n] != target]
            if sources and any(c["id"] == target for c in characters):
                payload = {"op": "merge_characters", "target": target, "sources": sources}
                if preview_review is None:
                    applied = self.add_project_override(project_id, payload)
                else:
                    applied = preview_review.add_override(payload, auto_rebuild=False)
                    index_path = ws_dir / "artifacts" / "previews" / "identity-overrides.json"
                    index = _read_preview_override_index(index_path)
                    index[applied["override"]["id"]] = {
                        "chapter_ids": scope,
                        "item_id": item_id,
                        "source_key": source_view["full_source_key"],
                    }
                    atomic_write_json(index_path, index)
                    applied["rebuild"] = preview_review.rebuild(replay_semantics=True)
                    if applied["rebuild"]["ok"]:
                        self.chapters._refresh_chapter_preview(preview_review, source_view)
        with self.state._work_update_lock:
            work = load_work(ws_dir)
            work.inbox_dismissed = list(
                dict.fromkeys([*work.inbox_dismissed, *item.get("member_ids", []), item_id])
            )
            save_work(ws_dir, work)
        return {"item_id": item_id, "action": action, "applied": bool(applied), "result": applied}

    def _scene_chapters(self, ws_dir: Path) -> dict[str, str]:
        path = ws_dir / "artifacts" / "30_scenes.json"
        if not path.is_file():
            return {}
        try:
            doc = ScenePlanDocument.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return {sc.scene_key: sc.chapter_id for sc in doc.scenes}

    def _make_review_service(self, project_id: str) -> ReviewService:
        ws_dir = self.projects._project_dir(project_id)
        return ReviewService(ws_dir, token=self.state.token, auto_init=False)

    def get_project_entities(self, project_id: str) -> dict[str, Any]:
        return self._entity_view(self._make_review_service(project_id))

    def get_workshop_entities(self, project_id: str, preview: str = "") -> dict[str, Any]:
        """工坊角色页可查看每个独立试玩范围。全书实体表仍是项目配置的来源。"""
        ws_dir = self.projects._project_dir(project_id)
        ws = load_workspace(ws_dir)
        has_project_entities = (ws.artifacts_dir / "20_entities.json").is_file()
        scopes: dict[str, tuple[str, ...]] = {}
        options: list[dict[str, str]] = []
        if (ws.artifacts_dir / "previews" / "index.json").is_file():
            source = self.projects._chapter_index(load_workspace(ws_dir))
            positions = {row["id"]: int(row["index"]) + 1 for row in source["full_chapters"]}
            chapter_scopes = {
                tuple(record["chapter_ids"])
                for record in _chapter_previews(ws_dir, source["full_source_key"]).values()
                if isinstance(record, dict)
                and isinstance(record.get("chapter_ids"), list)
                and record["chapter_ids"]
                and all(isinstance(cid, str) and cid in positions for cid in record["chapter_ids"])
            }
            for scope in sorted(chapter_scopes, key=lambda ids: tuple(positions[c] for c in ids)):
                ids = list(scope)
                artifacts = ws.chapter_preview_artifacts(ids)
                if (
                    not (artifacts / "20_entities.json").is_file()
                    or not (ws.chapter_preview_dir(ids) / "manifest.json").is_file()
                ):
                    continue
                first, last = positions[scope[0]], positions[scope[-1]]
                span = str(first) if first == last else f"{first}–{last}"
                scopes[artifacts.name] = scope
                options.append({"id": artifacts.name, "label": f"第 {span} 章试玩"})
        selected = preview if preview in scopes else ""
        if not selected and not has_project_entities and scopes:
            selected = next(iter(scopes))
        review = ReviewService(
            ws,
            token=self.state.token,
            auto_init=False,
            chapter_ids=list(scopes[selected]) if selected else None,
        )
        result = self._entity_view(review)
        if not selected:
            book = Outfits.read(ws.root)
            result["outfit_names"] = {}
            for char in result["effective"]["characters"]:
                wardrobe = book.root.get(char["id"], Wardrobe())
                result["outfit_names"][char["id"]] = [
                    wardrobe.label(vid)
                    for vid in dict.fromkeys(
                        ["default", *char.get("variants", []), *wardrobe.labels]
                    )
                    if vid not in wardrobe.removed
                ]
        result["has_project_entities"] = has_project_entities
        result["project_chapter_count"] = len(ws.chapter_selection().get("chapter_ids", []))
        result["preview_scopes"] = options
        result["preview_scope"] = selected
        return result

    @staticmethod
    def _entity_view(rsvc: ReviewService) -> dict[str, Any]:
        try:
            base = rsvc.get_entities()
        except Exception:
            base = {
                "effective": {"characters": [], "locations": [], "merge_decisions": []},
                "ai_raw": {"characters": [], "locations": [], "merge_decisions": []},
                "overrides": [],
            }
        base["ready"] = (rsvc.artifacts_dir / "20_entities.json").is_file()
        evidence: dict[str, list[dict[str, str]]] = {}
        counts: dict[str, int] = {}
        eff_chars = base.get("effective", {}).get("characters", [])
        if eff_chars:
            try:
                doc = rsvc._load_source_doc()
            except (OSError, ValueError):
                doc = None
            segments = doc.segments if doc is not None else []
            scope = rsvc.chapter_ids or rsvc.ws.chapter_selection().get("chapter_ids")
            if doc is not None and scope:
                chapters = set(scope)
                paragraphs = {p.id for p in doc.paragraphs if p.chapter_id in chapters}
                segments = [s for s in segments if s.paragraph_id in paragraphs]
            for ch in eff_chars:
                cid = str(ch.get("id", ""))
                if not cid or cid in ("char_unknown", "char_crowd"):
                    continue
                terms = [str(ch.get("display_name", ""))] + [str(a) for a in ch.get("aliases", [])]
                clean_terms = [t.strip() for t in terms if t and len(t.strip()) >= 1]
                samples: list[dict[str, str]] = []
                hit_cnt = 0
                for seg in segments:
                    if any(t in seg.text for t in clean_terms):
                        hit_cnt += 1
                        if len(samples) < 5:
                            samples.append(
                                {
                                    "segment_id": seg.id,
                                    "kind": seg.kind,
                                    "text": seg.text[:140],
                                }
                            )
                evidence[cid] = samples
                counts[cid] = hit_cnt
        base["evidence_samples"] = evidence
        base["mention_counts"] = counts
        return base

    def get_project_scenes_overview(self, project_id: str) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        rsvc = ReviewService(ws_dir, token=self.state.token, auto_init=False)
        res = rsvc.list_scenes()
        res["characters"] = [
            {"id": c["id"], "display_name": c["display_name"], "is_narrator": c["is_narrator"]}
            for c in rsvc.get_entities()["effective"]["characters"]
        ]
        res["vocab"] = {
            "expressions": sorted(rsvc.vocab.expressions),
            "actions": sorted(rsvc.vocab.actions),
            "music_tags": sorted(rsvc.vocab.music_tags),
            "time_of_day": sorted(rsvc.vocab.time_of_day),
            "weather": sorted(rsvc.vocab.weather),
            "timelines": sorted(rsvc.vocab.timelines),
        }
        pack_manifest = rsvc.ws.default_pack_dir / "manifest.json"
        res["playable"] = pack_manifest.is_file()
        if res["playable"]:
            try:
                pkg = load_package(rsvc.ws.default_pack_dir)
                for row in res["scenes"]:
                    scene = pkg.scenes.get(row["scene_id"])
                    if scene:
                        row["character_variants"] = scene.character_variants
                sim = simulate_package(pkg)
                res["dag_diagnostics"] = {
                    "ok": len(sim.dead_ends) == 0 and len(sim.unreachable_scenes) == 0,
                    "terminal_paths_count": sim.terminal_paths_count,
                    "dead_ends_count": len(sim.dead_ends),
                    "unreachable_scenes": sim.unreachable_scenes,
                }
            except Exception:
                res["dag_diagnostics"] = None
        else:
            res["dag_diagnostics"] = None
        return res

    def get_project_scene_snapshot(
        self,
        project_id: str,
        scene_id: str,
        *,
        segment_id: str | None = None,
        block_id: str | None = None,
    ) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        rsvc = ReviewService(ws_dir, token=self.state.token, auto_init=False)
        snap = rsvc.get_stage_snapshot(
            scene_id, block_id=block_id, segment_id=segment_id, cross_scene=False
        )
        try:
            pkg = rsvc.load_story_package()
            name_by_id = {c.id: c.display_name for c in pkg.characters}
            book = Outfits.read(ws_dir)
            for item in snap.get("stage", {}).get("on_stage", []):
                cid = str(item.get("character_id", ""))
                vid = item.get("variant") or pkg.scenes[scene_id].character_variants.get(
                    cid, "default"
                )
                item.update(variant=vid, variant_label=book.root.get(cid, Wardrobe()).label(vid))
                if not item.get("display_name"):
                    item["display_name"] = name_by_id.get(cid, cid)
        except Exception:
            pass
        return snap

    def get_project_overrides(self, project_id: str) -> dict[str, Any]:
        return self._make_review_service(project_id).get_overrides()

    def add_project_override(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self.state.jobs.active_job_for_project(project_id) is not None:
            raise ValueError("当前作品正在后台生成中，请等待任务完成后再执行修改")
        ws_dir = self.projects._project_dir(project_id)
        source = SourceArtifact()
        svc = ReviewService(ws_dir, token=self.state.token, auto_init=False, source_artifact=source)
        has_full_pack = (svc.ws.default_pack_dir / "manifest.json").is_file()
        res = svc.add_override(payload, auto_rebuild=has_full_pack)
        if not has_full_pack:
            res["rebuild"] = svc.rebuild(to_stage="s2_merge")
        res["project"] = self.projects.summarize_project(ws_dir, source_artifact=source)
        return res

    def delete_project_override(self, project_id: str, override_id: str) -> dict[str, Any]:
        if self.state.jobs.active_job_for_project(project_id) is not None:
            raise ValueError("当前作品正在后台生成中，请等待任务完成后再撤销修改")
        ws_dir = self.projects._project_dir(project_id)
        svc = ReviewService(ws_dir, token=self.state.token, auto_init=False)
        index_path = ws_dir / "artifacts" / "previews" / "identity-overrides.json"
        index = _read_preview_override_index(index_path)
        origin = index.pop(override_id, None)
        has_full_pack = (svc.ws.default_pack_dir / "manifest.json").is_file()
        res = svc.delete_override(override_id, auto_rebuild=has_full_pack and origin is None)
        if origin is not None:
            source = self.projects._chapter_index(load_workspace(ws_dir))
            scope = origin["chapter_ids"]
            previews = _chapter_previews(ws_dir, source["full_source_key"])
            if origin["source_key"] == source["full_source_key"] and any(
                record.get("chapter_ids") == scope for record in previews.values()
            ):
                ws = svc.ws
                if source["uses_full_backup"]:
                    ws = replace(
                        ws,
                        source_file=self.projects._ensure_full_source_backup(
                            ws_dir, ws.source_file
                        ),
                    )
                review = ReviewService(
                    ws, token=self.state.token, auto_init=False, chapter_ids=scope
                )
                res["rebuild"] = review.rebuild(replay_semantics=True)
                if res["rebuild"]["ok"]:
                    self.chapters._refresh_chapter_preview(review, source)
            work = load_work(ws_dir)
            work.restore(origin["item_id"])
            save_work(ws_dir, work)
            atomic_write_json(index_path, index)
            res["project"] = self.projects.summarize_project(ws_dir)
            return res
        if not has_full_pack:
            res["rebuild"] = svc.rebuild(to_stage="s2_merge")
        res["project"] = self.projects.summarize_project(ws_dir)
        return res
