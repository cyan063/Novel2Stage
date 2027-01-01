"""Studio service entry point."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from n2s.core.exploration_map import ROOT_AREA
from n2s.llm import LLMClient
from n2s.pipeline.runner import Workspace
from n2s.studio.assets_view import ChapterArt
from n2s.studio.image_gen import ImageBackend
from n2s.studio.models import (
    ExportStandaloneRequest,
    ImportProjectRequest,
    JobRecord,
    JobSubmitRequest,
    ReingestRequest,
    StudioSettings,
)
from n2s.studio.operations.backgrounds import BackgroundService
from n2s.studio.operations.catalog import LibraryService
from n2s.studio.operations.chapters import ChapterService
from n2s.studio.operations.connections import ConnectionService
from n2s.studio.operations.connections import (
    infer_reference_model_price as infer_reference_model_price,
)
from n2s.studio.operations.maps import ExplorationService
from n2s.studio.operations.portraits import PortraitService
from n2s.studio.operations.projects import ProjectService
from n2s.studio.operations.reviews import ReviewOperations
from n2s.studio.operations.runtime import StudioRuntime
from n2s.studio.work import WorkConfig
from n2s.studio.workshop import InboxProvider


class StudioService(StudioRuntime):
    """Studio API used by the HTTP server and local authorship tools."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        settings_path: Path | None = None,
        plugins_dir: Path | None = None,
        token: str | None = None,
        llm_factory: Callable[[StudioSettings, Path | None, bool], LLMClient] | None = None,
    ) -> None:
        super().__init__(
            workspace_root,
            settings_path=settings_path,
            plugins_dir=plugins_dir,
            token=token,
            llm_factory=llm_factory,
        )
        self.connections = ConnectionService(self)
        self.projects = ProjectService(self, apply_preset=self.apply_preset)
        self.chapters = ChapterService(
            self,
            self.connections,
            self.projects,
            build_project_inbox=self._build_project_inbox,
            review_issues=self._review_issues,
            scene_chapters=self._scene_chapters,
            get_assets=self.get_assets,
        )
        self.reviews = ReviewOperations(self, self.projects, self.chapters)
        self.portraits = PortraitService(self, self.connections, self.projects, self.reviews)
        self.catalog = LibraryService(self, self.projects, self.portraits)
        self.backgrounds = BackgroundService(
            self, self.connections, self.projects, self.portraits, self.catalog
        )
        self.maps = ExplorationService(
            self, self.connections, self.projects, self.reviews, self.catalog, self.backgrounds
        )

    def get_settings(self) -> dict[str, Any]:
        return self.connections.get_settings()

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        return self.connections.update_settings(patch)

    def backend_catalog(self) -> dict[str, Any]:
        return self.connections.backend_catalog()

    def get_budget_status(self, project_id: str | None = None) -> dict[str, Any]:
        return self.connections.get_budget_status(project_id)

    def estimate_job(
        self, capability: str, units: float, *, cached_units: float = 0.0
    ) -> dict[str, Any]:
        return self.connections.estimate_job(capability, units, cached_units=cached_units)

    def preflight(
        self,
        project_id: str,
        capability: str,
        projected_amount: float | None,
        *,
        local_only: bool = False,
        work_budget: float | None = None,
        backend_id: str | None = None,
    ) -> dict[str, Any]:
        return self.connections.preflight(
            project_id,
            capability,
            projected_amount,
            local_only=local_only,
            work_budget=work_budget,
            backend_id=backend_id,
        )

    def record_spend(self, project_id: str, amount: float) -> None:
        return self.connections.record_spend(project_id, amount)

    def confirm_remote(
        self,
        capability: str,
        backend_id: str,
        confirmed: bool = True,
        values: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.connections.confirm_remote(capability, backend_id, confirmed, values)

    def sync_image_backend_from_text(
        self, override_patch: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self.connections.sync_image_backend_from_text(override_patch)

    def list_remote_image_models(
        self, override_patch: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self.connections.list_remote_image_models(override_patch)

    def run_image_sandbox_test(
        self,
        payload: dict[str, Any] | None = None,
        *,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        return self.connections.run_image_sandbox_test(payload, on_progress=on_progress)

    def submit_image_sandbox_test(self, payload: dict[str, Any]) -> JobRecord:
        return self.connections.submit_image_sandbox_test(payload)

    def read_image_sandbox_preview(self) -> bytes | None:
        return self.connections.read_image_sandbox_preview()

    def test_backend(
        self, capability: str, override: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self.connections.test_backend(capability, override)

    def _effective_max_cost(self, project_id: str | None) -> float | None:
        return self.connections._effective_max_cost(project_id)

    def make_llm_client(
        self,
        cache_dir: Path | None = None,
        *,
        offline: bool = False,
        project_id: str | None = None,
    ) -> LLMClient | None:
        return self.connections.make_llm_client(cache_dir, offline=offline, project_id=project_id)

    def test_llm_connection(self, override_patch: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.connections.test_llm_connection(override_patch)

    def list_remote_models(self, override_patch: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.connections.list_remote_models(override_patch)

    def _project_dir(self, project_id: str) -> Path:
        return self.projects._project_dir(project_id)

    def summarize_project(self, ws_dir: Path) -> dict[str, Any]:
        return self.projects.summarize_project(ws_dir)

    def list_projects(self) -> list[dict[str, Any]]:
        return self.projects.list_projects()

    def get_project(self, project_id: str) -> dict[str, Any]:
        return self.projects.get_project(project_id)

    def delete_project(self, project_id: str) -> dict[str, Any]:
        return self.projects.delete_project(project_id)

    def update_project_meta(self, project_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        return self.projects.update_project_meta(project_id, patch)

    def submit_import(self, req: ImportProjectRequest) -> JobRecord:
        return self.projects.submit_import(req)

    def import_project(
        self,
        req: ImportProjectRequest,
        *,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        return self.projects.import_project(req, on_progress=on_progress)

    def set_project_cover(self, project_id: str, source_image_path: str) -> dict[str, Any]:
        return self.projects.set_project_cover(project_id, source_image_path)

    def read_project_cover(self, project_id: str) -> bytes | None:
        return self.projects.read_project_cover(project_id)

    def submit_job(self, project_id: str, req: JobSubmitRequest) -> JobRecord:
        return self.chapters.submit_job(project_id, req)

    def get_work(self, project_id: str) -> dict[str, Any]:
        return self.chapters.get_work(project_id)

    def update_work(self, project_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        return self.chapters.update_work(project_id, patch)

    def register_inbox_provider(self, owner: str, provider: InboxProvider) -> bool:
        return self.reviews.register_inbox_provider(owner, provider)

    def _review_issues(self, ws_dir: Path) -> list[dict[str, Any]]:
        return self.reviews._review_issues(ws_dir)

    def get_inbox(self, project_id: str) -> dict[str, Any]:
        return self.reviews.get_inbox(project_id)

    def _build_project_inbox(
        self,
        project_id: str,
        ws: Workspace,
        work: WorkConfig,
        phase: str,
        issues: list[dict[str, Any]],
        previews: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        return self.reviews._build_project_inbox(project_id, ws, work, phase, issues, previews)

    def get_publish_checks(self, project_id: str) -> dict[str, Any]:
        return self.reviews.get_publish_checks(project_id)

    def get_diagnostics(self, project_id: str) -> dict[str, Any]:
        return self.reviews.get_diagnostics(project_id)

    def resolve_inbox_item(self, project_id: str, item_id: str, action: str) -> dict[str, Any]:
        return self.reviews.resolve_inbox_item(project_id, item_id, action)

    def get_chapters(self, project_id: str) -> dict[str, Any]:
        return self.chapters.get_chapters(project_id)

    def get_workshop_overview(self, project_id: str) -> dict[str, Any]:
        return self.chapters.get_workshop_overview(project_id)

    def quick_start_plan(
        self, project_id: str, *, chapter_ids: list[str] | None = None
    ) -> dict[str, Any]:
        chapters = self.get_chapters(project_id)
        scope = (
            self.portraits.selected_art(project_id, chapter_ids)
            if chapter_ids is not None
            else None
        )
        pending = [] if scope else [row for row in chapters["chapters"] if not row["in_project"]]
        first = None
        if pending and len(pending) == len(chapters["chapters"]):
            first = next((c for c in pending if c["selected"]), pending[0])
            pending = [first]
        brief_chars = chapters["brief_chars"] if len(pending) == len(chapters["chapters"]) else 0
        masters, _ = self.portraits.master_plan(project_id, scope=scope)
        plan = {
            "total_chapters": chapters["total"],
            "total_chars": chapters["total_chars"],
            "chapter_indices": [row["index"] for row in pending],
            "starter_title": first["title"] if first else None,
            "brief_chars": brief_chars,
            "text": self.estimate_job(
                "text", sum(row["char_count"] for row in pending) + (brief_chars if pending else 0)
            ),
            "model": chapters["model_info"]["model"],
            "masters": masters,
            "art_plan": self._art_plan(project_id, masters, chapters, scope),
        }
        if not scope and not pending and chapters["chapters"]:
            rows = chapters["chapters"]
            plan["redo_chapters"] = {
                "chapter_indices": [row["index"] for row in rows],
                "text": self.estimate_job(
                    "text", chapters["total_chars"] + chapters["brief_chars"]
                ),
                "brief_chars": chapters["brief_chars"],
            }
        return plan

    def _art_plan(
        self,
        project_id: str,
        masters: dict[str, Any],
        chapters: dict[str, Any],
        scope: ChapterArt | None,
    ) -> dict[str, Any]:
        """Quote one image per distinct requirement, independent of optional redraws."""
        titles = [
            row["title"]
            for row in chapters["chapters"]
            if row["in_project"] and (not scope or row["id"] in scope.chapter_ids)
        ]
        if scope and len(titles) != len(scope.chapter_ids):
            raise ValueError("章节范围已变化，请重新选择已加入作品的章节")
        if not titles:
            return {"chapter_count": 0}
        media = self.get_media(project_id)
        groups = {"background": media["backgrounds"], "cg": [], "item": []}
        for row in media["illustrations"]:
            groups[row["kind"]].append(row)
        if scope:
            groups = {
                kind: [row for row in rows if scope.uses_media(row)]
                for kind, rows in groups.items()
            }
        targets = {
            kind: {
                row["location"]: (row["description"][:48] if kind == "cg" else "") or row["name"]
                for row in rows
                if row["needs_image"]
            }
            for kind, rows in groups.items()
        }
        required = {**masters["required"], **{k: len(rows) for k, rows in groups.items()}}
        names = {
            "portrait": masters["character_names"],
            "outfit": masters["outfit_names"],
            **{k: list(rows.values()) for k, rows in targets.items()},
        }
        missing = {k: len(rows) for k, rows in names.items()}
        total = sum(required.values())
        to_make = sum(missing.values())
        return {
            "chapter_count": len(titles),
            "image_totals": self.ledger.extra.get("image_totals", {}).get(project_id, {}).copy(),
            "chapters": titles,
            "names": names,
            "extras": masters["extras"],
            "expressions": {
                "names": masters["expressions"]["names"],
                **{
                    tier: self.estimate_job("image", len(masters["expressions"][tier]))
                    for tier in ("key", "all")
                },
                "supported": masters["supports_reference"],
            },
            "targets": targets,
            "categories": {
                kind: {
                    "total": count,
                    "missing": missing[kind],
                    "amount": self.estimate_job("image", missing[kind])["amount"],
                }
                for kind, count in required.items()
            },
            "total": total,
            "missing": to_make,
            "estimate": self.estimate_job("image", total, cached_units=total - to_make),
            "saved_amount": self.estimate_job("image", total - to_make)["amount"],
            "full_amount": self.estimate_job("image", total)["amount"],
            "default_price": "image" not in self._settings.unit_prices,
        }

    def generate_masters(self, project_id: str, plan: dict[str, Any]) -> JobRecord:
        return self.portraits.generate_assets(project_id, "", master_plan=plan)

    def estimate_chapters(
        self,
        project_id: str,
        chapter_indices: list[int],
        *,
        cumulative: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        return self.chapters.estimate_chapters(
            project_id, chapter_indices, cumulative=cumulative, force=force
        )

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
        return self.chapters.generate_chapters(
            project_id,
            chapter_indices,
            offline=offline,
            force=force,
            cumulative=cumulative,
            reuse_preview_only=reuse_preview_only,
            quick_trial=quick_trial,
        )

    def set_image_backend_factory(
        self, factory: Callable[[dict[str, Any]], ImageBackend | None] | None
    ) -> None:
        return self.connections.set_image_backend_factory(factory)

    def make_image_backend(self) -> ImageBackend | None:
        return self.connections.make_image_backend()

    def get_assets(
        self,
        project_id: str,
        *,
        cast: tuple[dict[str, str], dict[str, str]] | None = None,
        include_preview: bool = False,
    ) -> dict[str, Any]:
        return self.portraits.get_assets(project_id, cast=cast, include_preview=include_preview)

    def get_portraits(self, project_id: str) -> dict[str, Any]:
        return self.portraits.get_portraits(project_id)

    def change_outfit(self, project_id: str, character: str, body: dict) -> dict:
        return self.portraits.change_outfit(project_id, character, body)

    def estimate_assets(self, project_id: str, units: int) -> dict[str, Any]:
        return self.portraits.estimate_assets(project_id, units)

    def save_portrait_prompt(
        self, project_id: str, character: str, key: str, prompt_text: str
    ) -> dict[str, Any]:
        return self.portraits.save_portrait_prompt(project_id, character, key, prompt_text)

    def generate_assets(
        self,
        project_id: str,
        character: str,
        *,
        expressions: list[str] | None = None,
        fill_gaps: bool = False,
        overwrite: bool = False,
        variant: str | None = None,
        custom_prompt: str = "",
    ) -> JobRecord:
        return self.portraits.generate_assets(
            project_id,
            character,
            expressions=expressions,
            fill_gaps=fill_gaps,
            overwrite=overwrite,
            variant=variant,
            custom_prompt=custom_prompt,
        )

    def set_character_height_cm(
        self, project_id: str, character: str, height_cm: int | None
    ) -> dict[str, Any]:
        return self.portraits.set_character_height_cm(project_id, character, height_cm)

    def search_portrait_candidates(
        self, project_id: str, character: str, body: dict[str, Any]
    ) -> JobRecord:
        return self.portraits.search_portrait_candidates(project_id, character, body)

    def make_portrait_candidates(
        self,
        project_id: str,
        character: str,
        *,
        count: int = 4,
        round_index: int = 0,
        variant: str | None = None,
        custom_prompt: str = "",
        expression: str = "neutral",
        height_cm: int | None = None,
        model_override: str = "",
        style_override: str = "",
        reference_choice: dict[str, Any] | None = None,
        enqueue: bool = False,
    ) -> dict[str, Any] | JobRecord:
        return self.portraits.make_portrait_candidates(
            project_id,
            character,
            count=count,
            round_index=round_index,
            variant=variant,
            custom_prompt=custom_prompt,
            expression=expression,
            height_cm=height_cm,
            model_override=model_override,
            style_override=style_override,
            reference_choice=reference_choice,
            enqueue=enqueue,
        )

    def adopt_portrait_candidate(
        self,
        project_id: str,
        character: str,
        candidate_id: str,
        *,
        variant: str | None = None,
        expression: str | None = None,
        calibration: dict[str, Any] | None = None,
        portrait_sha256: str = "",
    ) -> dict[str, Any]:
        return self.portraits.adopt_portrait_candidate(
            project_id,
            character,
            candidate_id,
            variant=variant,
            expression=expression,
            calibration=calibration,
            portrait_sha256=portrait_sha256,
        )

    def save_portrait_framing_reference(
        self,
        project_id: str,
        character: str,
        variant: str,
        marks: Any,
        expected_sha256: str = "",
    ) -> dict[str, Any]:
        return self.portraits.save_portrait_framing_reference(
            project_id, character, variant, marks, expected_sha256
        )

    def read_portrait_framing_reference(self, project_id: str, key: str) -> bytes | None:
        return self.portraits.read_portrait_framing_reference(project_id, key)

    def review_portrait_framing(
        self, project_id: str, character: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        return self.portraits.review_portrait_framing(project_id, character, body)

    def read_portrait_candidate(
        self, project_id: str, character: str, candidate_id: str
    ) -> bytes | None:
        return self.portraits.read_portrait_candidate(project_id, character, candidate_id)

    def get_portrait_version(
        self, project_id: str, character: str, variant: str, expression: str, version: str
    ) -> bytes:
        return self.portraits.get_portrait_version(
            project_id, character, variant, expression, version
        )

    def select_portrait_version(
        self, project_id: str, character: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        return self.portraits.select_portrait_version(project_id, character, body)

    def delete_portrait_candidate(
        self, project_id: str, character: str, candidate_id: str
    ) -> dict[str, Any]:
        return self.portraits.delete_portrait_candidate(project_id, character, candidate_id)

    def read_character_portrait_preview(
        self,
        project_id: str,
        character: str,
        expression: str = "neutral",
        *,
        variant: str = "default",
        exact: bool = False,
    ) -> bytes | None:
        return self.portraits.read_character_portrait_preview(
            project_id, character, expression, variant=variant, exact=exact
        )

    def find_portrait_scene(
        self, project_id: str, character: str, variant: str, expression: str
    ) -> dict[str, str]:
        return self.portraits.find_portrait_scene(project_id, character, variant, expression)

    def set_character_importance(
        self, project_id: str, character: str, importance: str
    ) -> dict[str, Any]:
        return self.portraits.set_character_importance(project_id, character, importance)

    def rebuild_assets(
        self, project_id: str, *, scope: str = "all", target: str = "", rematch: bool = False
    ) -> JobRecord:
        return self.submit_job(
            project_id,
            JobSubmitRequest(
                kind="rebuild_assets",
                offline=True,
                asset_scope=scope,
                asset_target=target,
                rematch=rematch,
            ),
        )

    def list_libraries(self, project_id: str | None = None) -> dict[str, Any]:
        return self.catalog.list_libraries(project_id)

    def preview_library_import(self, source_dir: str) -> dict[str, Any]:
        return self.catalog.preview_library_import(source_dir)

    def import_library_dir(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.catalog.import_library_dir(body)

    def set_library_enabled(self, library_id: str, enabled: bool) -> dict[str, Any]:
        return self.catalog.set_library_enabled(library_id, enabled)

    def set_libraries_enabled(self, ids: list[str], enabled: bool) -> dict[str, Any]:
        return self.catalog.set_libraries_enabled(ids, enabled)

    def remove_library(self, library_id: str) -> dict[str, Any]:
        return self.catalog.remove_library(library_id)

    def set_asset_plan_libraries(self, project_id: str, library_ids: list[str]) -> dict[str, Any]:
        return self.catalog.set_asset_plan_libraries(project_id, library_ids)

    def get_media(self, project_id: str) -> dict[str, Any]:
        return self.catalog.get_media(project_id)

    def get_exploration_map(
        self, project_id: str, candidate: str = "", area_id: str = ROOT_AREA
    ) -> dict[str, Any]:
        return self.maps.get_exploration_map(project_id, candidate, area_id)

    def read_exploration_map(
        self, project_id: str, candidate: str = "", area_id: str = ROOT_AREA
    ) -> bytes | None:
        return self.maps.read_exploration_map(project_id, candidate, area_id)

    def save_exploration_map_layout(
        self,
        project_id: str,
        sha256: str,
        positions: dict[str, Any],
        candidate: str = "",
        *,
        replace_positions: bool = False,
        area_id: str = ROOT_AREA,
    ) -> dict[str, Any]:
        return self.maps.save_exploration_map_layout(
            project_id,
            sha256,
            positions,
            candidate,
            replace_positions=replace_positions,
            area_id=area_id,
        )

    def create_exploration_area(self, project_id: str, options: dict[str, Any]) -> dict[str, Any]:
        return self.maps.create_exploration_area(project_id, options)

    def organize_exploration_map(self, project_id: str, options: dict[str, Any]) -> dict[str, Any]:
        return self.maps.organize_exploration_map(project_id, options)

    def generate_exploration_map(
        self, project_id: str, options: dict[str, Any] | None = None
    ) -> JobRecord:
        return self.maps.generate_exploration_map(project_id, options)

    def save_exploration_window(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self.maps.save_exploration_window(project_id, payload)

    def get_background_editor(self, project_id: str, location: str) -> dict[str, Any]:
        return self.backgrounds.get_background_editor(project_id, location)

    def read_background_preview(
        self, project_id: str, location: str, candidate_id: str = ""
    ) -> bytes | None:
        return self.backgrounds.read_background_preview(project_id, location, candidate_id)

    def make_background_candidates(
        self,
        project_id: str,
        location: str | list[str],
        *,
        count: int = 2,
        description: str | None = None,
        style: str | None = None,
        use_reference: bool = True,
        reference_choice: dict[str, Any] | None = None,
    ) -> JobRecord:
        return self.backgrounds.make_background_candidates(
            project_id,
            location,
            count=count,
            description=description,
            style=style,
            use_reference=use_reference,
            reference_choice=reference_choice,
        )

    def adopt_background(self, project_id: str, location: str, candidate_id: str) -> dict[str, Any]:
        return self.backgrounds.adopt_background(project_id, location, candidate_id)

    def choose_background_reference(self, project_id: str, location: str) -> dict[str, Any]:
        return self.backgrounds.choose_background_reference(project_id, location)

    def delete_background_candidate(
        self, project_id: str, location: str, candidate_id: str
    ) -> dict[str, Any]:
        return self.backgrounds.delete_background_candidate(project_id, location, candidate_id)

    def _media_library_sources(self, ws_dir: Path) -> dict[str, tuple[str, Path]]:
        return self.catalog._media_library_sources(ws_dir)

    def list_library_items(
        self, project_id: str, kind: str, query: str, offset: int
    ) -> dict[str, Any]:
        return self.catalog.list_library_items(project_id, kind, query, offset)

    def browse_library(self, library: str, query: str, offset: int) -> dict[str, Any]:
        return self.catalog.browse_library(library, query, offset)

    def browse_library_tag(
        self, libraries: list[str], tag: str, query: str, offset: int
    ) -> dict[str, Any]:
        return self.catalog.browse_library_tag(libraries, tag, query, offset)

    def read_library_item(self, project_id: str | None, library: str, file: str) -> bytes:
        return self.catalog.read_library_item(project_id, library, file)

    def select_library_item(self, project_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.catalog.select_library_item(project_id, body)

    def list_voice_lines(self, project_id: str, query: str, offset: int) -> dict[str, Any]:
        return self.catalog.list_voice_lines(project_id, query, offset)

    def _scene_chapters(self, ws_dir: Path) -> dict[str, str]:
        return self.reviews._scene_chapters(ws_dir)

    def _write_studio_meta(self, ws_dir: Path, data: dict[str, Any]) -> None:
        return self.projects._write_studio_meta(ws_dir, data)

    def get_project_source_view(
        self, project_id: str, *, chapter_id: str | None = None
    ) -> dict[str, Any]:
        return self.projects.get_project_source_view(project_id, chapter_id=chapter_id)

    def reingest_project(self, project_id: str, req: ReingestRequest) -> dict[str, Any]:
        return self.projects.reingest_project(project_id, req)

    def get_project_entities(self, project_id: str) -> dict[str, Any]:
        return self.reviews.get_project_entities(project_id)

    def get_workshop_entities(self, project_id: str, preview: str = "") -> dict[str, Any]:
        return self.reviews.get_workshop_entities(project_id, preview)

    def get_project_scenes_overview(self, project_id: str) -> dict[str, Any]:
        return self.reviews.get_project_scenes_overview(project_id)

    def get_project_scene_snapshot(
        self,
        project_id: str,
        scene_id: str,
        *,
        segment_id: str | None = None,
        block_id: str | None = None,
    ) -> dict[str, Any]:
        return self.reviews.get_project_scene_snapshot(
            project_id, scene_id, segment_id=segment_id, block_id=block_id
        )

    def get_project_overrides(self, project_id: str) -> dict[str, Any]:
        return self.reviews.get_project_overrides(project_id)

    def add_project_override(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self.reviews.add_project_override(project_id, payload)

    def delete_project_override(self, project_id: str, override_id: str) -> dict[str, Any]:
        return self.reviews.delete_project_override(project_id, override_id)

    def list_plugins(self) -> dict[str, Any]:
        return self.catalog.list_plugins()

    def list_content_packs(self, project_id: str | None = None) -> dict[str, Any]:
        return self.catalog.list_content_packs(project_id)

    def set_asset_plan_content(self, project_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.catalog.set_asset_plan_content(project_id, body)

    def apply_preset(self, project_id: str, preset_id: str) -> dict[str, Any]:
        return self.catalog.apply_preset(project_id, preset_id)

    def export_standalone(self, project_id: str, req: ExportStandaloneRequest) -> dict[str, Any]:
        return self.catalog.export_standalone(project_id, req)
