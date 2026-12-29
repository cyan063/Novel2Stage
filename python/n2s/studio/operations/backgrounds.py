"""Background operations for Studio."""

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from n2s.studio.assets_view import IMPORTANCE_POLICY
from n2s.studio.background_jobs import background_request, event_cg_request, item_popup_request
from n2s.studio.image_gen import (
    ImageGenError,
    prepare_style_reference,
)
from n2s.studio.image_jobs import (
    BackgroundTarget,
    adopt_background_candidate,
    candidate_dir,
    delete_candidate,
    generate_candidate_batch,
    list_candidates,
    read_candidate,
    read_reference,
    report_image_progress,
    run_image_batch,
    set_background_reference,
)
from n2s.studio.models import JobRecord
from n2s.studio.operations.art_references import (
    _chosen_style_reference,
    _style_reference_options,
    read_style_reference,
)
from n2s.studio.operations.catalog import LibraryService
from n2s.studio.operations.connections import ConnectionService
from n2s.studio.operations.portraits import PortraitService
from n2s.studio.operations.projects import ProjectService
from n2s.studio.operations.runtime import StudioRuntime
from n2s.studio.work import load_work, patch_work


def _cg_reference_allowed(choice, cast) -> bool:
    if choice.get("kind") == "portrait":
        return any(
            member["ready"]
            and member["id"] == choice.get("id")
            and member["variant"] == (choice.get("variant") or "default")
            for member in cast
        )
    if choice.get("kind") == "background":
        return BackgroundTarget(str(choice.get("id"))).kind == "background"
    return True


@dataclass
class BackgroundService:
    state: StudioRuntime
    connections: ConnectionService
    projects: ProjectService
    portraits: PortraitService
    catalog: LibraryService

    def _background_location(
        self, project_id: str, location: str
    ) -> tuple[Path, BackgroundTarget, dict[str, Any], dict[str, Any]]:
        data = self.catalog.get_media(project_id)
        row = self._background_row(data, location)
        return self.projects._project_dir(project_id), BackgroundTarget(location), row, data

    @staticmethod
    def _background_row(data: dict[str, Any], location: str) -> dict[str, Any]:
        if (
            not location
            or location == "."
            or any(c in location for c in ("/", "\\", "..", ":", "\0"))
        ):
            raise ValueError("无效的地点 ID")
        rows = (
            data["illustrations"] if location.startswith(("item.", "cg.")) else data["backgrounds"]
        )
        row = next((item for item in rows if item["location"] == location), None)
        if row is None:
            raise KeyError("找不到该作品的地点")
        return row

    def _background_portrait(self, project_id: str, ws_dir: Path) -> tuple[str, str]:
        """Pick an approved neutral sprite, preferring the leading cast."""
        importance, names, _ = self.portraits._character_info(project_id)
        rank = {name: index for index, name in enumerate(IMPORTANCE_POLICY)}
        assets = self.portraits.get_assets(project_id, cast=(importance, names))
        neutral = {
            item["character"]: item
            for item in assets["by_kind"].get("portrait", [])
            if item["expression"] == "neutral" and item["variant"] in (None, "default")
        }
        for cid in sorted(names, key=lambda key: (rank.get(importance.get(key), 99), key)):
            row = neutral.get(cid, {})
            if row.get("state") != "pinned" and read_reference(ws_dir, cid):
                return cid, names[cid]
            if row.get("resolver") not in (None, "", "placeholder"):
                return cid, names[cid]
        return "", ""

    def get_background_editor(self, project_id: str, location: str) -> dict[str, Any]:
        ws_dir, target, row, data = self._background_location(project_id, location)
        is_cg = target.kind == "cg"
        anchor = data["style_reference"] if not is_cg else {}
        cid, name = ("", "") if is_cg or anchor else self._background_portrait(project_id, ws_dir)
        candidates = list_candidates(ws_dir, target)
        reference = "" if is_cg else data["background_reference"]
        ref_name = next(
            (item["name"] for item in data["backgrounds"] if item["location"] == reference),
            reference,
        )
        references = _style_reference_options(
            ws_dir, self.portraits._character_info(project_id)[1], data["backgrounds"]
        )
        return {
            **row,
            "candidates": candidates,
            "visual_style": data["visual_style"],
            "unit_price": self.connections.estimate_job("image", 1)["unit_price"],
            "reference_name": anchor.get("label") or ref_name or name,
            "reference_kind": "project"
            if anchor
            else "background"
            if reference
            else "portrait"
            if cid
            else "",
            "preview_character": cid,
            "preview_character_name": name,
            "style_references": [
                r for r in references if not is_cg or _cg_reference_allowed(r, row["cast"])
            ],
        }

    def read_background_preview(
        self, project_id: str, location: str, candidate_id: str = ""
    ) -> bytes | None:
        ws_dir, target, row, _ = self._background_location(project_id, location)
        if candidate_id:
            return read_candidate(ws_dir, target, candidate_id)
        if row["selected"]:
            return (ws_dir / "generated" / target.rel_file).read_bytes()
        pack = self.projects._pack_dir_for(ws_dir).resolve()
        for combo in row["combos"]:
            file = (pack / combo["file"]).resolve()
            if combo["state"] not in ("missing", "placeholder") and file.is_relative_to(pack):
                if file.is_file():
                    return file.read_bytes()
        return None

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
        production: dict[str, Any] | None = None,
    ) -> JobRecord:
        locations = [location] if isinstance(location, str) else location
        if not locations or not all(isinstance(key, str) for key in locations):
            raise ValueError("请选择背景地点")
        if len(set(locations)) != len(locations):
            raise ValueError("背景地点不能重复")
        if production is not None:
            if (
                not isinstance(production, dict)
                or self.state.jobs.active_job_for_project(project_id) is not None
            ):
                raise ValueError("无效的制作计划或作品正在生成")
            count = 1
        if isinstance(location, list):
            if any(key.startswith(("cg.", "item.")) for key in locations):
                raise ValueError("批量生成仅支持场景背景")
            count = 1
        ws_dir = self.projects._project_dir(project_id)

        def checked_media() -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
            media = self.catalog.get_media(project_id)
            rows = {key: self._background_row(media, key) for key in locations}
            if production is not None and "chapter_ids" in production:
                scope = self.portraits.selected_art(project_id, production["chapter_ids"])
                if not all(scope.uses_media(row) for row in rows.values()):
                    raise ValueError("素材不属于所选章节，请重新确认制作计划")
            if any(row["locked"] for row in rows.values()):
                raise ValueError("该地点的背景均已锁定")
            if production is not None and any(not row["needs_image"] for row in rows.values()):
                raise ValueError("素材已变更，请重新确认制作计划")
            return media, rows

        data, rows = checked_media()
        cg = locations[0].startswith("cg.")
        if reference_choice is not None and not isinstance(reference_choice, dict):
            raise ValueError("无效的参考图选择")
        cast_ids = None
        if reference_choice and reference_choice.get("kind") == "cast":
            cast_ids = reference_choice.get("ids")
            if (
                not cg
                or not isinstance(cast_ids, list)
                or not all(isinstance(c, str) for c in cast_ids)
            ):
                raise ValueError("无效的 CG 角色选择")
        backend = self.connections.make_image_backend()
        if backend is None:
            raise ValueError("请先在连接中心配置生图后端")
        backend_id, values = self.connections._image_backend_config()
        count = max(1, min(count, 8))
        estimate = self.connections.estimate_job("image", count * len(locations))
        expected = {
            "backend": backend_id,
            "model": str(values.get("model", "")),
            "count": len(locations),
            "unit_price": estimate["unit_price"],
        }
        if production is not None:
            if "chapter_ids" in production:
                expected["chapter_ids"] = production["chapter_ids"]
            selected_style = load_work(ws_dir).asset_plan.get("visual_style") or ""
            if selected_style or "visual_style" in production:
                expected["visual_style"] = selected_style
            if data["style_reference"] or "style_reference" in production:
                expected["style_reference"] = data["style_reference"]
        if production is not None and production != expected:
            raise ValueError("生图服务、数量或费用已变化，请重新确认制作计划")
        prompts = {
            key: (row["prompt"] if description is None else description).strip()
            for key, row in rows.items()
        }
        visual_style = str(data["visual_style"] if style is None else style).strip()
        if any(len(text) > 4000 for text in prompts.values()) or len(visual_style) > 1200:
            raise ValueError("地点描述或画风说明过长")

        def preflight() -> None:
            work = load_work(ws_dir)
            self.connections.preflight(
                project_id,
                "image",
                estimate["amount"],
                local_only=work.privacy.local_only,
                work_budget=work.budget.limit,
                backend_id=backend_id,
            )

        preflight()
        declared_license = self.connections._declared_image_license()

        def render(on_progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
            preflight()
            media, current_rows = checked_media()
            concurrency = self.state._settings.image_concurrency
            reference = None
            portraits = []
            descriptions = []
            metadata: dict[str, Any] = {}
            if cg:
                cast = current_rows[locations[0]]["cast"]
                if reference_choice and not _cg_reference_allowed(reference_choice, cast):
                    raise ValueError("参考图与当前 CG 的在场角色或造型不一致")
                metadata["cg_cast"] = {c["id"]: c["variant"] for c in cast}
                descriptions = [
                    c["name"] + ("：" + c["appearance"] if c["appearance"] else "") for c in cast
                ]
            if cg and (not reference_choice or cast_ids is not None):
                ready = {c["id"]: c for c in cast if c["ready"]}
                if cast_ids is not None and not set(cast_ids).issubset(ready):
                    raise ValueError("所选角色不在该 CG 中或定妆照已变更，请重新打开 CG")
                selected_ids = [cid for cid in ready if cast_ids is None or cid in cast_ids]
                if use_reference and selected_ids:
                    if not getattr(backend, "supports_reference_images", True):
                        raise ValueError("当前生图后端不支持定妆照，请切换模型或选择不使用参考图")
                    report_image_progress(on_progress, "准备登场角色定妆照")
                    for cid in selected_ids:
                        source = self.portraits.read_character_portrait_preview(
                            project_id, cid, variant=ready[cid]["variant"], exact=True
                        )
                        if not source:
                            raise ValueError(f"无法读取{ready[cid]['name']}的定妆照")
                        portraits.append(prepare_style_reference(source))
                    reference = portraits[0]
                    metadata.update(
                        reference_kind="cast",
                        reference_ids=selected_ids,
                        reference_variants=[ready[cid]["variant"] for cid in selected_ids],
                        reference_names=[ready[cid]["name"] for cid in selected_ids],
                        reference_hashes=[hashlib.sha256(p).hexdigest() for p in portraits],
                    )
            elif reference_choice:
                reference, selected = _chosen_style_reference(ws_dir, backend, reference_choice)
                metadata.update(selected)
                if reference:
                    metadata["reference_sha256"] = selected["style_reference_sha256"]
            if (
                not reference_choice
                and use_reference
                and not portraits
                and media["style_reference"]
            ):
                entry = media["style_reference"]
                reference = read_style_reference(ws_dir, entry, backend)
                metadata.update(reference_kind="project", reference_sha256=entry["sha256"])
            elif (
                not cg
                and not reference_choice
                and use_reference
                and getattr(backend, "supports_reference_images", True)
            ):
                report_image_progress(on_progress, "准备画风参考图")
                ref_loc = media["background_reference"]
                if ref_loc:
                    ref_path = ws_dir / "generated" / BackgroundTarget(ref_loc).rel_file
                    source = ref_path.read_bytes()
                    ref_kind, ref_id = "background", ref_loc
                else:
                    ref_id, _ = self._background_portrait(project_id, ws_dir)
                    source = (
                        self.portraits.read_character_portrait_preview(
                            project_id, ref_id, exact=True
                        )
                        if ref_id
                        else None
                    )
                    ref_kind = "portrait"
                if source:
                    reference = prepare_style_reference(source)
                    metadata.update(
                        reference_kind=ref_kind,
                        reference_id=ref_id,
                        reference_sha256=hashlib.sha256(source).hexdigest(),
                    )
            plan_patch: dict[str, Any] = {}
            if style is not None:
                plan_patch["visual_style"] = visual_style
            if description is not None:
                plan_patch["background_prompts"] = prompts
            if plan_patch:
                patch_work(ws_dir, {"asset_plan": plan_patch})
            brief = load_work(ws_dir).story_brief or ""

            def draw(location: str, progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
                row = rows[location]
                target = BackgroundTarget(location)
                location_description = prompts[location]
                if target.kind == "item":
                    request = item_popup_request(
                        location,
                        row["name"],
                        location_description,
                        visual_style,
                        reference=reference,
                        story_brief=brief,
                    )
                elif target.kind == "cg":
                    request = event_cg_request(
                        location,
                        location_description or row["name"],
                        visual_style,
                        character_descriptions=descriptions,
                        reference=reference,
                        reference_names=metadata.get("reference_names"),
                        extra_references=tuple(portraits[1:]),
                    )
                else:
                    request = background_request(
                        location,
                        row["name"],
                        location_description,
                        visual_style,
                        reference=reference,
                        reference_kind=metadata.get("reference_kind", ""),
                        story_brief=brief,
                    )
                return generate_candidate_batch(
                    candidate_dir(ws_dir, target),
                    backend,
                    request,
                    seed_parts=("background", location),
                    round_index=time.time_ns(),
                    count=count,
                    concurrency=concurrency,
                    metadata={
                        **metadata,
                        "location": location,
                        "description": location_description,
                    },
                    declared_license=declared_license,
                    on_progress=progress,
                )

            if len(locations) == 1:
                result = draw(locations[0], on_progress)
            else:

                def draw_one(key: str, stage: Callable[[str], None]) -> dict[str, Any]:
                    name = rows[key]["name"]
                    try:
                        batch = draw(key, lambda event: stage(f"{name} · {event['stage']}"))
                    except OSError:
                        batch = {
                            "candidates": [],
                            "failed": [{"kind": "output", "error": "无法写入候选图片"}],
                        }
                    for failure in batch["failed"]:
                        failure["location"] = key
                        failure["error"] = f"{name}：{failure['error']}"
                    return batch

                batches = run_image_batch(locations, draw_one, concurrency, on_progress)
                result = {
                    field: [entry for batch in batches for entry in batch[field]]
                    for field in ("candidates", "failed")
                }
            self.connections.record_image_spend(
                project_id, result, estimate["unit_price"], on_progress
            )
            if not result["candidates"] and result["failed"]:
                error = result["failed"][0]
                raise ImageGenError(error["error"], kind=error["kind"])
            if production is not None:
                checked_media()
                for item in result["candidates"]:
                    target = BackgroundTarget(item["location"])
                    if not adopt_background_candidate(ws_dir, target, item["id"]):
                        raise ValueError("生成结果已保存，自动选用失败，请在素材页检查")
            return result

        return self.state.jobs.submit(project_id, "run_tool", render)

    def adopt_background(self, project_id: str, location: str, candidate_id: str) -> dict[str, Any]:
        ws_dir, target, row, _ = self._background_location(project_id, location)
        if self.state.jobs.active_job_for_project(project_id) is not None:
            raise ValueError("请等待当前作品的任务完成")
        if row["locked"]:
            raise ValueError("该地点的背景均已锁定")
        replacing = frozenset(
            combo["asset_id"] for combo in row["combos"] if combo["state"] != "pinned"
        )
        if not adopt_background_candidate(
            ws_dir,
            target,
            candidate_id,
            replaced_asset_ids=replacing,
            cg_cast={c["id"]: c["variant"] for c in row["cast"]} if target.kind == "cg" else None,
        ):
            raise KeyError("找不到该候选背景")
        return {"adopted": candidate_id, "file": target.rel_file}

    def choose_background_reference(self, project_id: str, location: str) -> dict[str, Any]:
        ws_dir, target, _, _ = self._background_location(project_id, location)
        set_background_reference(ws_dir, target)
        return {"background_reference": location}

    def delete_background_candidate(
        self, project_id: str, location: str, candidate_id: str
    ) -> dict[str, Any]:
        ws_dir, target, _, _ = self._background_location(project_id, location)
        delete_candidate(ws_dir, target, candidate_id)
        return {"deleted": candidate_id}
