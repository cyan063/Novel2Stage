"""Exploration operations for Studio."""

import hashlib
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from n2s.core.exploration_map import (
    ROOT_AREA,
    ExplorationVisit,
    ExplorationWindow,
    MapArea,
    MapHierarchy,
    exploration_plan_path,
    group_positions,
    is_map_point,
    load_exploration_plan,
    load_map_hierarchy,
    map_asset_id,
    map_directory,
    map_hierarchy_path,
    map_positions,
    organize_regions,
    save_map,
    selected_map,
)
from n2s.core.io import atomic_write_json, dump_canonical_json
from n2s.core.loader import load_package
from n2s.llm import (
    BudgetExceeded,
    ContextOverflow,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
)
from n2s.pipeline.runner import load_workspace
from n2s.studio.background_jobs import DEFAULT_BACKGROUND_STYLE
from n2s.studio.budget import BudgetBlocked
from n2s.studio.exploration_map import (
    area_catalog,
    landmark_suggestions,
    list_map_candidates,
    locate_landmarks,
    map_candidates_dir,
    map_locations,
    map_request,
    read_map_candidate,
)
from n2s.studio.image_gen import (
    ImageBackend,
    ImageGenError,
    prepare_style_reference,
    validate_output,
)
from n2s.studio.image_jobs import (
    generate_candidate_batch,
    report_image_progress,
)
from n2s.studio.models import JobRecord
from n2s.studio.operations.art_references import _chosen_style_reference, _style_reference_options
from n2s.studio.operations.backgrounds import BackgroundService
from n2s.studio.operations.catalog import LibraryService
from n2s.studio.operations.connections import ConnectionService
from n2s.studio.operations.projects import ProjectService
from n2s.studio.operations.reviews import ReviewOperations
from n2s.studio.operations.runtime import StudioRuntime
from n2s.studio.work import WorkConfig, load_work


def _map_revision(hierarchy: MapHierarchy, catalog: list[dict[str, Any]]) -> str:
    return hashlib.sha256(
        (dump_canonical_json(hierarchy) + dump_canonical_json(catalog)).encode()
    ).hexdigest()


def _detach_groups(area: MapArea, ids: set[str]) -> None:
    remaining = [[key for key in group if key not in ids] for group in area.groups]
    area.groups = [group for group in remaining if len(group) > 1]


@dataclass
class ExplorationService:
    state: StudioRuntime
    connections: ConnectionService
    projects: ProjectService
    reviews: ReviewOperations
    catalog: LibraryService
    backgrounds: BackgroundService

    def get_exploration_map(
        self, project_id: str, candidate: str = "", area_id: str = ROOT_AREA
    ) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        package = load_package(self.projects._pack_dir_for(ws_dir))
        hierarchy = load_map_hierarchy(ws_dir)
        catalog = area_catalog(package, hierarchy, area_id)
        by_id = {row["id"]: row for row in catalog}
        work = load_work(ws_dir)
        candidate_rows = [
            row
            for row in list_map_candidates(ws_dir, area_id)
            if all(site["id"] in by_id for site in row["locations"])
        ]
        selected = selected_map(ws_dir, area_id)
        area = next(node for node in hierarchy.areas if node.id == area_id)
        proposal = (
            organize_regions(package, ws_dir, hierarchy) if area_id == ROOT_AREA else hierarchy
        )
        existing = {key for node in hierarchy.areas for key in node.location_ids}
        moves = [
            {"name": node.name, "ids": [key for key in node.location_ids if key not in existing]}
            for node in proposal.areas
            if any(key not in existing for key in node.location_ids)
        ]
        response = {
            "area": area_id,
            "revision": _map_revision(hierarchy, catalog),
            "can_undo": hierarchy.previous is not None,
            "region_moves": moves,
            "suggestions": landmark_suggestions(catalog),
            "areas": [node.model_dump(mode="json") for node in hierarchy.areas],
            "story_locations": map_locations(package),
            "catalog": catalog,
            "candidates": [{"id": row["id"], "model": row["model"]} for row in candidate_rows],
            "style_references": _style_reference_options(
                ws_dir,
                {char.id: char.display_name for char in package.characters},
                self.catalog.get_media(project_id)["backgrounds"],
            ),
            "style": str(work.asset_plan.get("visual_style") or DEFAULT_BACKGROUND_STYLE),
        }
        if candidate:
            preview = read_map_candidate(ws_dir, candidate, area_id)
            if preview is None:
                raise ValueError("找不到地图候选")
            data, png = preview
            digest = hashlib.sha256(png).hexdigest()
            selected_positions = (
                map_positions(selected[0])
                if selected and selected[0]["sha256"] == digest
                else map_positions(data)
            )
            locations = [by_id[row["id"]] for row in data["locations"] if row["id"] in by_id]
            return {
                **response,
                "candidate": candidate,
                "locations": locations,
                "positions": {
                    row["id"]: selected_positions[row["id"]]
                    for row in locations
                    if row["id"] in selected_positions
                },
                "style": data["style"],
                "geography": data["geography"],
                "anchor_status": data.get("anchor_status", ""),
                "sha256": digest,
                "has_image": True,
                "applied": False,
            }
        if selected is None:
            return {
                **response,
                "locations": catalog,
                "positions": {},
                "has_image": False,
                "applied": False,
            }
        data, _ = selected
        spec = package.manifest.extensions.get("exploration_map", {})
        applied = spec["areas"].get(area_id, {}) if "areas" in spec else spec
        positions = {
            loc_id: point for loc_id, point in map_positions(data).items() if loc_id in by_id
        }
        return {
            **response,
            "locations": [by_id[row["id"]] for row in data["locations"] if row["id"] in by_id],
            "positions": positions,
            "style": data.get("style", response["style"]),
            "geography": data.get("geography", ""),
            "anchor_status": data.get("anchor_status", ""),
            "sha256": data["sha256"],
            "has_image": True,
            "applied": (
                applied.get("groups", []) == area.groups
                and {**applied.get("locations", {}), **applied.get("portals", {})}
                == group_positions(positions, area.groups)
                and any(
                    asset.id == map_asset_id(area_id) and asset.sha256 == data["sha256"]
                    for asset in package.assets
                )
            ),
        }

    def read_exploration_map(
        self, project_id: str, candidate: str = "", area_id: str = ROOT_AREA
    ) -> bytes | None:
        ws_dir = self.projects._project_dir(project_id)
        if candidate:
            preview = read_map_candidate(ws_dir, candidate, area_id)
            return preview[1] if preview else None
        selected = selected_map(ws_dir, area_id)
        return selected[1].read_bytes() if selected else None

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
        ws_dir = self.projects._project_dir(project_id)
        package = load_package(self.projects._pack_dir_for(ws_dir))
        catalog = area_catalog(package, load_map_hierarchy(ws_dir), area_id)
        catalog_ids = {row["id"] for row in catalog}
        selected = selected_map(ws_dir, area_id)
        if candidate:
            preview = read_map_candidate(ws_dir, candidate, area_id)
            if not preview or hashlib.sha256(preview[1]).hexdigest() != sha256:
                raise ValueError("地图候选已变化，请重新加载预览")
            metadata, png = preview
            data = self._exploration_map_metadata(metadata)
        else:
            if not selected or selected[0]["sha256"] != sha256:
                raise ValueError("地图底图已更新，请重新加载预览")
            data, image = selected
            png = image.read_bytes()

        allowed = {row["id"] for row in data["locations"]} & catalog_ids
        if not positions.keys() <= allowed:
            raise ValueError("该地图不包含指定地点，请重新加载预览")
        anchors = {} if replace_positions else map_positions(data)
        if not replace_positions and selected and selected[0]["sha256"] == sha256:
            anchors = {
                key: point for key, point in map_positions(selected[0]).items() if key in allowed
            }
        for location_id, point in positions.items():
            if point is None:
                anchors.pop(location_id, None)
            elif is_map_point(point):
                anchors[location_id] = [round(value, 4) for value in point]
            else:
                raise ValueError("地图坐标必须是 0 到 1 之间的两个数")
        # Keep dormant anchors so moving a site back restores its calibration.
        anchors.update({k: v for k, v in map_positions(data).items() if k not in allowed})
        save_map(ws_dir, png, {**data, "positions": anchors}, area_id)
        return self.get_exploration_map(project_id, area_id=area_id)

    def organize_exploration_map(self, project_id: str, options: dict[str, Any]) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        area_id = str(options.get("area", ROOT_AREA))
        action = options.get("action")
        keys = options.get("location_ids", [])
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            raise ValueError("无效的地图地点选择")
        ids = set(keys)
        with self.state._work_update_lock:
            if self.state.jobs.active_job_for_project(project_id) is not None:
                raise ValueError("请等待当前任务完成后再整理地图")
            package = load_package(self.projects._pack_dir_for(ws_dir))
            before = load_map_hierarchy(ws_dir)
            catalog = area_catalog(package, before, area_id)
            if options.get("revision") != _map_revision(before, catalog):
                raise ValueError("地图已变化，请刷新后再整理")
            if not ids <= {row["id"] for row in catalog if row.get("kind") != "area"}:
                raise ValueError("只能整理本区域中的剧情地点")
            nodes = before.model_copy(deep=True).areas
            area = next(node for node in nodes if node.id == area_id)
            automatic = before.auto_regions
            if action == "undo" and before.previous is not None:
                updated = MapHierarchy(areas=before.previous, auto_regions=before.undo_auto_regions)
                if not any(node.id == area_id for node in updated.areas):
                    area_id = ROOT_AREA
            else:
                if action == "regions" and area_id == ROOT_AREA:
                    nodes = organize_regions(package, ws_dir, before).areas
                    automatic = True
                elif action == "move" and ids:
                    target = next((a for a in nodes if a.id == options.get("target")), None)
                    if not target or target == area:
                        raise ValueError("请选择其他地图区域")
                    target.groups.extend(g for g in area.groups if ids.issuperset(g))
                    _detach_groups(area, ids)
                    area.location_ids = [k for k in area.location_ids if k not in ids]
                    target.location_ids.extend(sorted(ids))
                elif action == "merge" and len(ids) >= 2:
                    _detach_groups(area, ids)
                    area.location_ids.extend(sorted(ids.difference(area.location_ids)))
                    area.groups.append(list(dict.fromkeys(keys)))
                elif action == "split" and ids:
                    _detach_groups(area, ids)
                else:
                    raise ValueError("请检查整理操作和选择的地点")
                if nodes == before.areas:
                    raise ValueError("没有可应用的变化")
                updated = MapHierarchy(
                    areas=nodes,
                    previous=before.areas,
                    auto_regions=automatic,
                    undo_auto_regions=action != "regions" and before.auto_regions,
                )
            atomic_write_json(map_hierarchy_path(ws_dir), updated)
        return {"area": area_id}

    def create_exploration_area(self, project_id: str, options: dict[str, Any]) -> dict[str, Any]:
        if self.state.jobs.active_job_for_project(project_id) is not None:
            raise ValueError("请等待当前任务完成后再调整地图层级")
        ws_dir = self.projects._project_dir(project_id)
        package = load_package(self.projects._pack_dir_for(ws_dir))
        parent = str(options.get("parent_id") or ROOT_AREA)
        name = str(options.get("name", "")).strip()
        location_ids = options.get("location_ids", [])
        if not isinstance(location_ids, list) or not all(isinstance(x, str) for x in location_ids):
            raise ValueError("无效的地图地点选择")
        with self.state._work_update_lock:
            hierarchy = load_map_hierarchy(ws_dir)
            catalog = area_catalog(package, hierarchy, parent)
            available = {row["id"] for row in catalog if row.get("kind") != "area"}
            assigned = set(location_ids)
            if not assigned <= available:
                raise ValueError("只能移动当前区域中的剧情地点")
            area = MapArea(
                id="area_" + secrets.token_hex(6),
                name=name,
                parent_id=parent,
                location_ids=sorted(assigned),
            )
            selected = selected_map(ws_dir, parent) if options.get("reuse_artwork") else None
            if selected is not None:
                data, image = selected
                artwork_sites = {row["id"] for row in data["locations"]}
                if not artwork_sites <= available:
                    raise ValueError("底图已有子区域入口，无法整张移入新区域")
                area.location_ids = sorted(assigned | artwork_sites)
                save_map(ws_dir, image.read_bytes(), data, area.id)
            nodes = [
                node.model_copy(
                    update={
                        "location_ids": [
                            site for site in node.location_ids if site not in area.location_ids
                        ]
                    }
                )
                if node.id == parent
                else node
                for node in hierarchy.areas
            ]
            for node in nodes:
                if node.id == parent:
                    moved = set(area.location_ids)
                    area.groups = [group for group in node.groups if moved.issuperset(group)]
                    _detach_groups(node, moved)
            updated = MapHierarchy(areas=[*nodes, area], auto_regions=hierarchy.auto_regions)
            hierarchy_path = map_hierarchy_path(ws_dir)
            atomic_write_json(hierarchy_path, updated)
            if selected is not None:
                try:
                    (map_directory(ws_dir, parent) / "selected.json").unlink()
                except OSError:
                    atomic_write_json(hierarchy_path, hierarchy)
                    raise
        return {"area": area.id}

    @staticmethod
    def _exploration_map_metadata(candidate: dict[str, Any]) -> dict[str, Any]:
        license_id = candidate["declared_license"]
        return {
            "locations": candidate["locations"],
            "positions": map_positions(candidate),
            "anchor_status": candidate.get("anchor_status", ""),
            "style": candidate["style"],
            "geography": candidate["geography"],
            "reference": candidate.get("reference", {}),
            "license": {
                "spdx": license_id or "unknown",
                "author": "n2s-generated",
                "confirmed_by_user": bool(license_id),
                "generator": {
                    "model": candidate["model"],
                    "workflow": candidate["workflow"],
                    "seed": candidate["seed"],
                },
            },
        }

    def generate_exploration_map(
        self, project_id: str, options: dict[str, Any] | None = None
    ) -> JobRecord:
        ws_dir = self.projects._project_dir(project_id)
        params = options or {}
        area_id = str(params.get("area") or ROOT_AREA)
        package = load_package(self.projects._pack_dir_for(ws_dir))
        catalog = area_catalog(package, load_map_hierarchy(ws_dir), area_id)
        selected_ids = params.get("location_ids")
        if selected_ids is None:
            picked = catalog
        else:
            if not isinstance(selected_ids, list) or not all(
                isinstance(value, str) for value in selected_ids
            ):
                raise ValueError("无效的地图地点选择")
            requested = set(selected_ids)
            if not requested <= {row["id"] for row in catalog}:
                raise ValueError("地图地点已变化，请重新选择")
            picked = [row for row in catalog if row["id"] in requested]
        if not picked:
            raise ValueError("请至少选择一个地图地点")
        backend = self.connections.make_image_backend()
        if backend is None:
            raise ValueError("请先在连接中心配置生图后端")
        backend_id, _ = self.connections._image_backend_config()
        count = int(params.get("count", 1))
        if not 1 <= count <= 4:
            raise ValueError("每轮可生成 1–4 张地图候选")
        style = params.get("style")
        geography = params.get("geography", "")
        reference_choice = params.get("reference")
        if reference_choice is not None and not isinstance(reference_choice, dict):
            raise ValueError("无效的参考图选择")
        if style is not None and (not isinstance(style, str) or len(style) > 1200):
            raise ValueError("地图画风说明过长或格式无效")
        if not isinstance(geography, str) or len(geography) > 2000:
            raise ValueError("地理关系说明过长或格式无效")
        estimate = self.connections.estimate_job("image", count)
        declared_license = self.connections._declared_image_license()

        def preflight() -> WorkConfig:
            work = load_work(ws_dir)
            self.connections.preflight(
                project_id,
                "image",
                estimate["amount"],
                local_only=work.privacy.local_only,
                work_budget=work.budget.limit,
                backend_id=backend_id,
            )
            return work

        preflight()

        def render(on_progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
            work = preflight()
            visual_style = style or work.asset_plan.get("visual_style") or DEFAULT_BACKGROUND_STYLE
            reference, reference_meta = (
                _chosen_style_reference(ws_dir, backend, reference_choice)
                if reference_choice
                else self._automatic_map_reference(
                    project_id, backend, {row["id"] for row in picked}
                )
            )
            report_image_progress(on_progress, "正在绘制探索地图底图")
            result = generate_candidate_batch(
                map_candidates_dir(ws_dir, area_id),
                backend,
                map_request(
                    picked,
                    story_brief=work.story_brief or load_workspace(ws_dir).title,
                    style=visual_style,
                    geography=geography,
                    reference=reference,
                ),
                seed_parts=("exploration-map", project_id, area_id),
                round_index=time.time_ns(),
                count=count,
                concurrency=self.state._settings.image_concurrency,
                metadata={
                    "locations": picked,
                    "style": visual_style,
                    "geography": geography,
                    "reference": reference_meta,
                },
                declared_license=declared_license,
                on_progress=on_progress,
            )
            candidates = result["candidates"]
            self.connections.record_image_spend(
                project_id, result, estimate["unit_price"], on_progress
            )
            if not candidates:
                error = result["failed"][0]
                raise ImageGenError(error["error"], kind=error["kind"])
            if self.state._llm_factory is not None or not (
                self.state._settings.demo_mode or getattr(backend, "id", "") == "fake"
            ):
                report_image_progress(on_progress, "正在识别成图上的地标")
                self._locate_map_candidates(project_id, ws_dir, area_id, work, candidates)
            if not params and selected_map(ws_dir, area_id) is None:
                candidate = candidates[0]
                preview = read_map_candidate(ws_dir, candidate["id"], area_id)
                if preview:
                    save_map(
                        ws_dir,
                        validate_output(preview[1]),
                        self._exploration_map_metadata(candidate),
                        area_id,
                    )
            return result

        return self.state.jobs.submit(project_id, "run_tool", render)

    def _locate_map_candidates(
        self,
        project_id: str,
        workspace: Path,
        area_id: str,
        work: WorkConfig,
        candidates: list[dict[str, Any]],
    ) -> None:
        client = None
        try:
            if work.privacy.local_only and self.state._settings.locality == "remote":
                raise PermissionError("作品仅允许本地模型")
            self.connections.preflight(
                project_id,
                "text",
                0.0,
                local_only=work.privacy.local_only,
                work_budget=work.budget.limit,
            )
            client = self.connections.make_llm_client(workspace / "cache", project_id=project_id)
            if client is None:
                raise ValueError("未配置支持图像输入的模型")
            vision_model = self.state._settings.map_vision_model.strip()
            if vision_model:
                client.endpoint = client.endpoint.model_copy(update={"model": vision_model})
            for candidate in candidates:
                preview = read_map_candidate(workspace, candidate["id"], area_id)
                if preview is None:
                    continue
                candidate["positions"] = locate_landmarks(
                    client, preview[1], candidate["locations"], candidate["geography"]
                )
                candidate["anchor_status"] = "located" if candidate["positions"] else "unmatched"
        except (
            PrivacyBlocked,
            PermissionError,
            BudgetBlocked,
            BudgetExceeded,
            LLMTransportError,
            LLMOutputInvalid,
            ContextOverflow,
            ImageGenError,
            ValueError,
        ):
            for candidate in candidates:
                candidate.setdefault("anchor_status", "unavailable")
        finally:
            if client is not None:
                self.connections.record_spend(project_id, client.spent_cny)
                client.close()
        folder = map_candidates_dir(workspace, area_id)
        for candidate in candidates:
            atomic_write_json(folder / f"{candidate['id']}.json", candidate)

    def _automatic_map_reference(
        self, project_id: str, backend: ImageBackend, selected_locations: set[str]
    ) -> tuple[bytes | None, dict[str, Any]]:
        if not getattr(backend, "supports_reference_images", True):
            return None, {}
        media = self.catalog.get_media(project_id)
        project_reference = media["background_reference"]
        options = [
            row["location"]
            for row in media["backgrounds"]
            if row["location"] in selected_locations
            and (
                row["selected"]
                or any(combo["state"] not in ("missing", "placeholder") for combo in row["combos"])
            )
        ]
        for location in dict.fromkeys([project_reference, *options]):
            if not location:
                continue
            try:
                source = self.backgrounds.read_background_preview(project_id, location)
                if source:
                    return prepare_style_reference(source), {
                        "style_reference_sha256": hashlib.sha256(source).hexdigest(),
                        "reference_kind": "background",
                        "reference_id": location,
                    }
            except (KeyError, OSError, ValueError, ImageGenError):
                continue
        return None, {}

    def save_exploration_window(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        review = self.reviews._make_review_service(project_id)
        anchor = payload.get("after_segment_id")
        candidate = next(
            (
                item
                for scene in review.list_scenes()["scenes"]
                for item in scene["exploration_candidates"]
                if item["after_segment_id"] == anchor
            ),
            None,
        )
        visits = payload.get("visits")
        if not isinstance(visits, list):
            raise ValueError("需要提供地图对话")
        with self.state._work_update_lock:
            before = load_exploration_plan(ws_dir)
            plan = before.model_copy(deep=True)
            if not visits:
                plan.windows = [item for item in plan.windows if item.after_segment_id != anchor]
                if candidate is not None and anchor not in plan.disabled_anchors:
                    plan.disabled_anchors.append(anchor)
            else:
                if (
                    not candidate
                    or not candidate["can_insert"]
                    or candidate["anchor_sha256"] != payload.get("anchor_sha256")
                    or candidate["next_paragraph_id"] != payload.get("next_paragraph_id")
                ):
                    raise ValueError("原文锚点或接回场景已变化，请重新打开分镜")
                entries = [ExplorationVisit.model_validate(row) for row in visits]
                locations = {row["id"] for row in map_locations(review.load_story_package())}
                characters = set(candidate["character_ids"])
                for visit in entries:
                    if visit.location_id not in locations or visit.character_id not in characters:
                        raise ValueError("地点或人物已变化，请重新选择")
                    if any(not line.strip() or len(line) > 500 for line in visit.dialogue):
                        raise ValueError("每句对话需有内容，最多 500 字")
                window = ExplorationWindow(
                    after_segment_id=anchor,
                    anchor_sha256=candidate["anchor_sha256"],
                    next_paragraph_id=candidate["next_paragraph_id"],
                    visits=entries,
                )
                plan.windows = [item for item in plan.windows if item.after_segment_id != anchor]
                plan.windows.append(window)
                if anchor in plan.disabled_anchors:
                    plan.disabled_anchors.remove(anchor)
            review.validate_exploration_edit(before, plan, anchor)
            atomic_write_json(exploration_plan_path(ws_dir), plan)
        return {"saved": bool(visits)}
