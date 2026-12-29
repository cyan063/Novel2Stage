"""Chapter operations for Studio."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache
from itertools import pairwise
from typing import Any

from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package
from n2s.core.models import ChaptersFile, StoryPackage
from n2s.core.models_internal import EntityTable, ScenePlanDocument, SourceDocument
from n2s.ingest import IngestError, ingest
from n2s.llm import (
    BudgetExceeded,
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
)
from n2s.pipeline.runner import (
    Workspace,
    apply_workspace_assets,
    build_chapter_selection,
    build_workspace,
    load_workspace,
)
from n2s.pipeline.workspace import _make_ingest_config, init_quick_trial
from n2s.review.service import ReviewService
from n2s.studio.assets_view import visual_gaps
from n2s.studio.budget import estimate_cost
from n2s.studio.jobs import JOB_STAGE_RANGES
from n2s.studio.models import (
    JobRecord,
    JobSubmitRequest,
)
from n2s.studio.operations.connections import ConnectionService
from n2s.studio.operations.preview_files import _chapter_previews, _reusable_preview_chapters
from n2s.studio.operations.project_files import _project_phase, _sync_toml_adaptation_mode
from n2s.studio.operations.projects import ProjectService
from n2s.studio.operations.publish_status import _publish_status
from n2s.studio.operations.runtime import StudioRuntime
from n2s.studio.progress import _friendly_error
from n2s.studio.story_brief import SOURCE_SAMPLE_LIMIT, draft_story_brief
from n2s.studio.work import WorkConfig, load_work, patch_work, save_work
from n2s.studio.workshop import (
    chapter_rows,
    inbox_view,
    overview_next_step,
)


def _text_receipt(client: LLMClient | None, on_progress: Callable) -> bool:
    if not isinstance(client, LLMClient):
        return False
    # The last range's progress omits earlier, non-contiguous chapter selections.
    totals = client.metrics()
    if not totals["requests"] and not totals["cache_hits"]:
        return False
    if totals["requests"] == totals["failed_requests"]:
        totals["estimated_cost_cny"] = None
    incomplete = bool(
        totals["requests"] and (totals["estimated_cost_cny"] is None or totals["failed_requests"])
    )
    on_progress({"status": "text_receipt", "generation": totals, "cost_cny": client.spent_cny})
    return incomplete


@dataclass
class ChapterService:
    state: StudioRuntime
    connections: ConnectionService
    projects: ProjectService
    build_project_inbox: Callable
    review_issues: Callable
    scene_chapters: Callable
    get_assets: Callable

    def _request_brief(
        self,
        ws: Workspace,
        document: SourceDocument,
        entities: EntityTable,
        llm: LLMClient | None,
        on_progress: Callable,
        *,
        include_unselected: bool = False,
    ) -> tuple[str, str]:
        if llm is None:
            raise ValueError("请在连接中心配置文本模型")
        if include_unselected:
            index = self.projects._chapter_index(ws)
            if document.normalized_sha256 != index["full_source_sha256"]:
                source = ws.source_file
                if index["uses_full_backup"]:
                    source = self.projects._ensure_full_source_backup(ws.root, source)
                document = ingest(source, _make_ingest_config(ws))
                if document.normalized_sha256 != index["full_source_sha256"]:
                    raise ValueError("原文已变更，请重新提炼作品简介")
        if not document.text.strip():
            raise ValueError("请先导入小说原文")
        if load_work(ws.root).privacy.local_only and llm.endpoint.locality == "remote":
            raise PrivacyBlocked("本作品已锁定仅本地，不能使用远程服务")
        on_progress({"stage": "提炼作品简介", "status": "running"})
        draft, suggestion = draft_story_brief(document, entities, llm, title=ws.title)
        if not draft:
            raise LLMOutputInvalid("模型未返回作品简介，请重试", after_attempts=1)
        return draft, suggestion

    def _brief_callback(
        self,
        ws: Workspace,
        llm: LLMClient | None,
        on_progress: Callable,
    ) -> Callable[[SourceDocument, EntityTable], str | None] | None:
        if (
            llm is None
            or self.state._settings.demo_mode
            or load_work(ws.root).story_brief is not None
        ):
            return None

        def prepare_brief(document: SourceDocument, entities: EntityTable) -> str | None:
            work = load_work(ws.root)
            if work.story_brief is not None or not document.text.strip():
                return work.story_brief
            spent = llm.spent_cny
            try:
                draft, suggestion = self._request_brief(ws, document, entities, llm, on_progress)
            except (
                BudgetExceeded,
                ContextOverflow,
                LLMOutputInvalid,
                LLMTransportError,
                PrivacyBlocked,
                IngestError,
            ):
                draft, suggestion = "", ""
            with self.state._work_update_lock:
                current = load_work(ws.root)
                if draft and current.story_brief is None:
                    patch: dict[str, Any] = {"story_brief": draft}
                    if suggestion:
                        patch["asset_plan"] = {"suggested_visual_style": suggestion}
                    current = patch_work(ws.root, patch)
            on_progress(
                {
                    "stage": "提炼作品简介",
                    "status": "completed",
                    "cost_cny": llm.spent_cny - spent,
                    "log": "已生成作品简介初稿，可在概览编辑"
                    if draft and current.story_brief == draft
                    else "作品简介可在概览填写或编辑",
                }
            )
            return current.story_brief

        return prepare_brief

    def submit_job(self, project_id: str, req: JobSubmitRequest) -> JobRecord:
        ws_dir = self.projects._project_dir(project_id)
        if req.kind == "rebuild_assets":

            def apply_assets(on_progress: Callable) -> dict[str, Any]:
                ws = self.projects.workspace_for_build(ws_dir)
                report = apply_workspace_assets(
                    ws,
                    scope=req.asset_scope,
                    target=req.asset_target,
                    rematch=req.rematch,
                    on_progress=on_progress,
                )
                return {
                    "project_id": project_id,
                    "pack_dir": str(ws.default_pack_dir),
                    "validation_ok": report.ok,
                    "validation_issues": len(report.issues),
                }

            return self.state.jobs.submit(project_id, req.kind, apply_assets)

        if req.kind == "run_tool":
            if not req.tool_id:
                raise ValueError("tool_id is required when kind='run_tool'")
            runner_fn = self.state.plugins_registry.load_studio_tool_runner(req.tool_id)
            params_copy = dict(req.tool_params)

            def _tool_task(on_progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
                on_progress({"stage": f"扩展工具: {req.tool_id}", "progress": 0.1})
                out = runner_fn(ws_dir, params_copy, on_progress)
                summary = self.projects.summarize_project(ws_dir)
                summary["tool_result"] = out
                return summary

            return self.state.jobs.submit(project_id, req.kind, _tool_task)

        if req.kind == "draft_story_brief" and (req.offline or self.state._settings.demo_mode):
            raise ValueError("生成简介需要文本模型，请在连接中心配置或手动填写简介")
        if not req.offline:
            work = load_work(ws_dir)
            self.connections.preflight(
                project_id,
                "text",
                0.0,
                local_only=work.privacy.local_only,
                work_budget=work.budget.limit,
            )

        def _task(on_progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
            ws = self.projects.workspace_for_build(ws_dir)
            llm_client = self.connections.make_llm_client(
                ws.cache_dir, offline=req.offline, project_id=project_id
            )

            spent_before = llm_client.spent_cny if llm_client is not None else 0.0
            try:
                if req.kind == "draft_story_brief":
                    review = ReviewService(ws, auto_init=False)
                    _, entities = review._load_entities_pair()
                    draft, suggestion = self._request_brief(
                        ws,
                        review._load_source_doc(),
                        entities,
                        llm_client,
                        on_progress,
                        include_unselected=True,
                    )
                    on_progress(
                        {
                            "stage": "提炼作品简介",
                            "status": "completed",
                            "cost_cny": llm_client.spent_cny - spent_before,
                        }
                    )
                    return {"story_brief": draft, "suggested_visual_style": suggestion}

                from_st, to_st = JOB_STAGE_RANGES[req.kind]
                scene_rebuild = req.kind == "build_story" and bool(req.scenes)
                if scene_rebuild:
                    from_st = "s4_annotate"
                _pkg, report = build_workspace(
                    ws,
                    llm=llm_client,
                    force=req.force and not scene_rebuild,
                    from_stage=from_st,
                    to_stage=to_st,
                    scenes=req.scenes,
                    auto_exploration=(
                        req.kind in {"build_story", "full_build"}
                        and not scene_rebuild
                        and load_work(ws_dir).auto_exploration
                    ),
                    on_progress=on_progress,
                    prepare_story_brief=(
                        self._brief_callback(ws, llm_client, on_progress)
                        if not req.offline
                        and req.kind == "full_build"
                        and not ws.chapter_selection()
                        else None
                    ),
                )
            finally:
                if llm_client is not None:
                    try:
                        _text_receipt(llm_client, on_progress)
                        self.connections.record_spend(
                            project_id, llm_client.spent_cny - spent_before
                        )
                    finally:
                        llm_client.close()
            summary = self.projects.summarize_project(ws_dir)
            if report is not None:
                summary["validation_ok"] = report.ok
                summary["validation_issues"] = len(report.issues)
            return summary

        return self.state.jobs.submit(project_id, req.kind, _task)

    def get_work(self, project_id: str) -> dict[str, Any]:
        return load_work(self.projects._project_dir(project_id)).model_dump(mode="json")

    def update_work(self, project_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("work patch must be an object")
        ws_dir = self.projects._project_dir(project_id)
        mode_changed = False
        with self.state._work_update_lock:
            if "adaptation_mode" in patch:
                mode_changed = _sync_toml_adaptation_mode(ws_dir, str(patch["adaptation_mode"]))
            updated = patch_work(ws_dir, patch).model_dump(mode="json")
        if mode_changed and self.state.jobs.active_job_for_project(project_id) is None:
            ws_reloaded = self.projects.workspace_for_build(ws_dir)
            if (ws_reloaded.default_pack_dir / "manifest.json").is_file():
                build_workspace(
                    ws_reloaded,
                    from_stage="s8_assemble",
                    to_stage="s9_validate",
                )
        return updated

    @staticmethod
    def _preview_checks(review: ReviewService) -> tuple[dict[str, int], dict[str, list[str]]]:
        plans = ScenePlanDocument.model_validate_json(
            (review.artifacts_dir / "30_scenes.json").read_text(encoding="utf-8")
        )
        chapter_by_scene = {scene.scene_key: scene.chapter_id for scene in plans.scenes}
        review_counts: dict[str, int] = {}
        identity_issues: dict[str, list[str]] = {}
        for issue in review.get_issues():
            if issue["category"] not in ("annotation", "scene", "entity_merge"):
                continue
            chapter_id = chapter_by_scene.get(issue.get("scene_key"))
            if chapter_id is not None:
                review_counts[chapter_id] = review_counts.get(chapter_id, 0) + 1
                if issue.get("candidate_b_id"):
                    identity_issues.setdefault(chapter_id, []).append(issue["id"])
        return review_counts, identity_issues

    def _refresh_chapter_preview(
        self,
        review: ReviewService,
        source_view: dict[str, Any],
        *,
        new_package: StoryPackage | None = None,
    ) -> None:
        chapter_ids = review.chapter_ids
        if chapter_ids is None:
            return
        ws = review.ws
        source_key = source_view["full_source_key"]
        previews = _chapter_previews(ws.root, source_key)
        review_counts, identity_issues = self._preview_checks(review)
        package = new_package if new_package is not None else load_package(review.pack_dir)
        notice = ""
        if chapter_ids[0] != source_view["full_chapters"][0]["id"]:
            notice = "试玩范围从独立舞台开始，未沿用此前章节的在场与回忆状态。"
        for chapter in package.chapters:
            existing = previews.get(chapter.id, {})
            if not chapter.scene_ids:
                continue
            if new_package is None and existing.get("chapter_ids") != chapter_ids:
                continue
            previews[chapter.id] = {
                "chapter_ids": chapter_ids,
                "scene_id": chapter.scene_ids[0],
                "review_count": review_counts.get(chapter.id, 0),
                "identity_issue_ids": identity_issues.get(chapter.id, []),
                "notice": notice,
            }
        atomic_write_json(
            ws.artifacts_dir / "previews" / "index.json",
            {"source_key": source_key, "chapters": previews},
        )

    def get_chapters(self, project_id: str) -> dict[str, Any]:
        return self._chapter_overview(project_id, include_visual_gaps=True)["chapters"]

    def get_workshop_overview(self, project_id: str) -> dict[str, Any]:
        """Gather the overview without repeating source and review work or loading assets."""
        overview = self._chapter_overview(project_id, include_visual_gaps=False)
        chapters = overview["chapters"]
        overview["chapters"] = {
            "total": chapters["total"],
            "done": chapters["done"],
            "next_step": chapters["next_step"],
            "has_preview": any("preview_review_count" in row for row in chapters["chapters"]),
        }
        return overview

    def _chapter_overview(self, project_id: str, *, include_visual_gaps: bool) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        ws = load_workspace(ws_dir)
        work = load_work(ws_dir)
        src = self.projects._chapter_index(ws)
        phase = _project_phase(ws)
        playable = phase == "story_ready"
        issues = self.review_issues(ws_dir)
        previews = _chapter_previews(ws_dir, src["full_source_key"])
        warn: set[str] = set()
        play_targets: dict[str, dict[str, Any]] = {}
        if playable:
            chapters_file = ws.default_pack_dir / "story" / "chapters.json"
            if chapters_file.is_file():
                chapters = ChaptersFile.model_validate_json(
                    chapters_file.read_text(encoding="utf-8")
                )
                play_targets.update(
                    (
                        chapter.id,
                        {"pack_dir": str(ws.default_pack_dir), "scene_id": chapter.scene_ids[0]},
                    )
                    for chapter in chapters.chapters
                    if chapter.scene_ids
                )
        project_chapters = set(play_targets)
        cumulative = bool(ws.chapter_selection())
        chapter_numbers = {chapter["id"]: chapter["index"] + 1 for chapter in src["full_chapters"]}
        selected_numbers = sorted(
            chapter_numbers[cid] for cid in project_chapters if cid in chapter_numbers
        )
        skipped = []
        if cumulative:
            for left, right in pairwise(selected_numbers):
                if right > left + 1:
                    skipped.append({"first": left + 1, "last": right - 1})

        @cache
        def legacy_identities(scope: tuple[str, ...]) -> dict[str, list[str]]:
            # Recover the missing identities once per old preview, without changing its files.
            try:
                review = ReviewService(ws, auto_init=False, chapter_ids=list(scope))
                return self._preview_checks(review)[1]
            except (OSError, ValueError):
                return {}

        dismissed = set(work.inbox_dismissed)
        for chapter_id, target in previews.items():
            if cumulative and chapter_id in project_chapters:
                continue
            chapter_ids = target.get("chapter_ids")
            if isinstance(chapter_ids, list) and chapter_ids:
                directory = ws.chapter_preview_dir(chapter_ids)
                if (directory / "manifest.json").is_file():
                    review_count = int(target.get("review_count", 0))
                    # Preview-only scene and annotation checks are not inbox items.
                    identities = target.get("identity_issue_ids")
                    if identities is None and dismissed and review_count:
                        identities = legacy_identities(tuple(chapter_ids)).get(chapter_id)
                    resolved = len(dismissed.intersection(identities or ()))
                    review_count = max(0, review_count - resolved)
                    if review_count:
                        warn.add(chapter_id)
                    play_targets[chapter_id] = {
                        "pack_dir": str(directory),
                        "scene_id": str(target.get("scene_id", "")),
                        "preview_end_chapter": chapter_numbers.get(chapter_ids[-1], 0),
                        "preview_notice": str(target.get("notice", "")),
                        "preview_review_count": review_count,
                    }
        generated = set(play_targets)
        inbox = self.build_project_inbox(project_id, ws, work, phase, issues, previews)
        scene_chapter = self.scene_chapters(ws_dir)
        for group in inbox["items"]:
            for item in group.get("members", (group,)):
                if cid := scene_chapter.get(item["ref"].get("scene_key")):
                    warn.add(cid)
        price = float(self.state._settings.unit_prices.get("text", 2.0))
        rows = chapter_rows(
            src.get("full_chapters", []),
            work,
            generated_chapter_ids=generated,
            needs_review_chapter_ids=warn,
            price_per_million_chars=price,
        )
        for row in rows:
            row.update(play_targets.get(row["id"], {}))
            row["in_project"] = row["id"] in project_chapters
        done = sum(1 for r in rows if r["state"] in ("done", "warn"))
        total_chars = sum(int(r.get("char_count", 0)) for r in rows)
        total_quotes = sum(int(r.get("quote_count", 0)) for r in rows)
        model_info = {
            "model": self.state._settings.model,
            "base_url": self.state._settings.base_url,
            "locality": self.state._settings.locality,
            "allow_remote": self.state._settings.allow_remote,
            "demo_mode": self.state._settings.demo_mode,
            "api_key_configured": self.connections._is_api_key_configured(),
            "unit_price_per_million": price,
        }
        chapter_data = {
            "project_id": project_id,
            "chapters": rows,
            "total": len(rows),
            "done": done,
            "total_chars": total_chars,
            "brief_chars": min(src["full_char_count"], SOURCE_SAMPLE_LIMIT)
            if work.story_brief is None and not self.state._settings.demo_mode
            else 0,
            "total_quotes": total_quotes,
            "unit_price": price,
            "model_info": model_info,
            "currency": "CNY",
            "price_note": "按手填单价估算",
            "next_step": overview_next_step(phase, inbox["count"], len(rows), done),
            "project_chapter_count": len(project_chapters),
            "auto_exploration": work.auto_exploration,
            "skipped_ranges": skipped,
            "visual_gaps": (
                self.get_assets(project_id)["visual_gaps"]
                if include_visual_gaps and cumulative
                else {}
            ),
        }
        return {
            "project_id": project_id,
            "chapters": chapter_data,
            "inbox": inbox_view(inbox),
            "work": work.model_dump(
                mode="json",
                include={
                    "story_brief",
                    "auto_exploration",
                    "genre_preset",
                    "privacy",
                    "quality_tier",
                    "asset_plan",
                },
            ),
            "publish": _publish_status(project_id, playable, chapter_data, inbox["count"]),
        }

    def estimate_chapters(
        self,
        project_id: str,
        chapter_indices: list[int],
        *,
        cumulative: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """按所选章节字数与手填单价预估花费；不触发任何生成。"""
        ch_resp = self.get_chapters(project_id)
        chapters = ch_resp["chapters"]
        indices = set(chapter_indices)
        picked = [
            c
            for c in chapters
            if c["index"] in indices and (force or not cumulative or not c["in_project"])
        ]
        chars = sum(int(c["char_count"]) for c in picked)
        quotes = sum(int(c.get("quote_count", 0)) for c in picked)
        # A chapter view retains the full text for source offsets. Never sample it for a subset.
        brief_chars = ch_resp["brief_chars"] if picked and len(picked) == len(chapters) else 0
        est = estimate_cost("text", chars + brief_chars, self.state._settings.unit_prices)
        return {
            "project_id": project_id,
            "chapter_indices": [c["index"] for c in picked],
            "char_count": chars,
            "brief_chars": brief_chars,
            "quote_count": quotes,
            "model_info": ch_resp["model_info"],
            "estimate": est.to_dict(),
        }

    def _quick_trial(self, project_id: str, start: int, offline: bool) -> JobRecord:
        ws_dir = self.projects._project_dir(project_id)
        offline = offline or self.state._settings.demo_mode

        def _task(on_progress: Callable) -> dict[str, Any]:
            trial = init_quick_trial(
                load_workspace(ws_dir), start, parent=self.state.trial_parent()
            )
            size = len(trial.source_file.read_text(encoding="utf-8"))
            work = load_work(ws_dir)
            if not offline:
                est = estimate_cost("text", size, self.state._settings.unit_prices)
                self.connections.preflight(
                    project_id,
                    "text",
                    est.amount,
                    local_only=work.privacy.local_only,
                    work_budget=work.budget.limit,
                )
            save_work(
                trial.root,
                WorkConfig(quality_tier=work.quality_tier, adaptation_mode=trial.adaptation_mode),
            )
            client = self.connections.make_llm_client(
                trial.cache_dir, offline=offline, project_id=project_id
            )
            try:
                pkg, report = build_workspace(trial, llm=client, on_progress=on_progress)
            finally:
                if client is not None:
                    try:
                        _text_receipt(client, on_progress)
                        self.connections.record_spend(project_id, client.spent_cny)
                    finally:
                        client.close()
            if pkg is None or report is None or not report.ok:
                raise ValueError("快速试玩未通过故事包校验")
            return {
                "quick_trial": True,
                "char_count": size,
                "pack_dir": str(trial.default_pack_dir),
                "entry_scene": pkg.manifest.entry_scene,
                "validation_ok": True,
            }

        return self.state.jobs.submit(project_id, "full_build", _task)

    def generate_chapters(
        self,
        project_id: str,
        chapter_indices: list[int],
        *,
        offline: bool = False,
        force: bool = False,
        cumulative: bool = False,
        reuse_preview_only: bool = False,
        quick_trial: bool = False,
    ) -> JobRecord:
        """按完整原文坐标生成选章作品，亦支持独立试玩。"""
        if self.state.jobs.active_job_for_project(project_id) is not None:
            raise ValueError("当前作品正在后台生成中，请等待任务完成后再选择章节")
        if quick_trial:
            if not chapter_indices or cumulative or reuse_preview_only or force:
                raise ValueError("快速试玩需选择起始章，不能同时改动正式作品")
            return self._quick_trial(project_id, min(chapter_indices), offline)
        ws_dir = self.projects._project_dir(project_id)
        src = self.projects._chapter_index(load_workspace(ws_dir))
        total = len(src.get("full_chapters", []))
        chosen = sorted({int(i) for i in chapter_indices if 0 <= int(i) < total})
        if not chosen:
            raise ValueError("请至少选择一个有效章节")
        if reuse_preview_only:
            if force or not cumulative:
                raise ValueError("沿用已有试玩需要以纳入作品模式提交")
            offline = True
        include_brief = False
        if not offline:
            quote = self.estimate_chapters(project_id, chosen, cumulative=cumulative, force=force)
            include_brief = bool(quote["brief_chars"])
            est = quote["estimate"]
            work = load_work(ws_dir)
            self.connections.preflight(
                project_id,
                "text",
                float(est["amount"]),
                local_only=work.privacy.local_only,
                work_budget=work.budget.limit,
            )
        ids = [src["full_chapters"][i]["id"] for i in chosen]
        preview_seed: list[str] = []
        if cumulative and not force:
            previews = _chapter_previews(ws_dir, src["full_source_key"])
            preview_seed = _reusable_preview_chapters(load_workspace(ws_dir), previews, set(ids))
        if reuse_preview_only and preview_seed != ids:
            raise ValueError("原有试玩已变更，请重新打开素材页或前往章节生成")
        chapter_ranges: list[list[str]] = []
        previous_index: int | None = None
        for index, chapter_id in zip(chosen, ids, strict=True):
            if previous_index is None or index != previous_index + 1:
                chapter_ranges.append([])
            chapter_ranges[-1].append(chapter_id)
            previous_index = index
        with self.state._work_update_lock:
            work = load_work(ws_dir)
            for cid in ids:
                work.set_chapter_state(cid, "queued")
            save_work(ws_dir, work)
        auto_exploration = work.auto_exploration

        def _task(on_progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
            completed: set[str] = set()
            previous_assets: set[str] = set()
            previous_backgrounds: set[str] = set()
            error = ""
            llm_client = None
            try:
                ws = self.projects.workspace_for_build(ws_dir)
                if src["uses_full_backup"] and not cumulative:
                    ws = replace(
                        ws,
                        source_file=self.projects._ensure_full_source_backup(
                            ws_dir, ws.source_file
                        ),
                    )
                llm_client = self.connections.make_llm_client(
                    ws.cache_dir, offline=offline, project_id=project_id
                )
                prepare_brief = (
                    self._brief_callback(ws, llm_client, on_progress) if include_brief else None
                )
                if cumulative:
                    assets_before = self.get_assets(project_id)
                    previous_assets = {row["id"] for row in assets_before["items"]}
                    previous_backgrounds = {
                        row["location"] for row in assets_before["visual_gaps"]["backgrounds"]
                    }
                    pkg, report = build_chapter_selection(
                        ws,
                        ids,
                        llm=llm_client,
                        force=force,
                        use_full_source=src["uses_full_backup"],
                        preview_seed=preview_seed,
                        reuse_preview_only=reuse_preview_only,
                        prepare_story_brief=prepare_brief,
                        auto_exploration=auto_exploration,
                        expected_source_sha256=src["full_source_sha256"],
                        on_progress=on_progress,
                    )
                    if pkg is None or report is None or not report.ok:
                        details = (
                            next(
                                (
                                    issue.message
                                    for issue in report.issues
                                    if issue.level == "error"
                                ),
                                "",
                            )
                            if report
                            else ""
                        )
                        raise ValueError(f"选章作品未通过故事包校验 {details}".strip())
                    completed.update(ids)
                for index, chapter_ids in enumerate([] if cumulative else chapter_ranges):
                    pkg, report = build_workspace(
                        ws,
                        llm=llm_client,
                        force=force,
                        chapter_ids=chapter_ids,
                        prepare_story_brief=prepare_brief if index == 0 else None,
                        auto_exploration=auto_exploration,
                        expected_source_sha256=src["full_source_sha256"],
                        on_progress=lambda event, i=index: on_progress(
                            {**event, "range_index": i, "range_count": len(chapter_ranges)}
                        ),
                    )
                    if pkg is None or report is None or not report.ok:
                        raise ValueError(f"章节未通过故事包校验：{', '.join(chapter_ids)}")
                    review = ReviewService(
                        ws, token=self.state.token, auto_init=False, chapter_ids=chapter_ids
                    )
                    self._refresh_chapter_preview(review, src, new_package=pkg)
                    completed.update(chapter_ids)
            except Exception as exc:
                error = _friendly_error(str(exc))
                raise
            finally:
                spent = llm_client.spent_cny if llm_client is not None else 0.0
                incomplete = _text_receipt(llm_client, on_progress)
                share = spent / len(ids)
                with self.state._work_update_lock:
                    work = load_work(ws_dir)
                    for cid in ids:
                        if cid in completed:
                            work.set_chapter_state(cid, "done", cost=work.chapter(cid).cost + share)
                        else:
                            work.set_chapter_state(cid, "failed", error=error or "任务未完成")
                        work.chapter(cid).cost_incomplete |= incomplete
                    save_work(ws_dir, work)
                if llm_client is not None:
                    try:
                        self.connections.record_spend(project_id, spent)
                    finally:
                        llm_client.close()
            summary = self.projects.summarize_project(ws_dir)
            summary["validation_ok"] = True
            if cumulative:
                assets = self.get_assets(project_id)
                summary["visual_gaps"] = assets["visual_gaps"]
                summary["new_visual_gaps"] = visual_gaps(
                    [row for row in assets["items"] if row["id"] not in previous_assets]
                )
                summary["new_visual_gaps"]["backgrounds"] = [
                    gap
                    for gap in summary["new_visual_gaps"]["backgrounds"]
                    if gap["location"] not in previous_backgrounds
                ]
            return summary

        return self.state.jobs.submit(project_id, "full_build", _task)
