"""Portrait operations for Studio."""

import base64
import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from n2s.core.library_convention import portrait_prompt
from n2s.core.loader import load_package
from n2s.core.models_internal import EntityTable
from n2s.pipeline.cache import _load_stage_cache
from n2s.pipeline.outfits import Outfits, Wardrobe
from n2s.pipeline.workspace import (
    GENERATED_LIBRARY_DIRNAME,
    generated_portraits,
    load_workspace,
    portrait_revision,
)
from n2s.studio.assets_view import (
    IMPORTANCE_POLICY,
    ChapterArt,
    build_requirements,
    chapter_art,
    expressions_for,
    gap_ids,
    pinned_asset_ids,
    portrait_grid,
    visual_gaps,
)
from n2s.studio.backends import missing_required_fields
from n2s.studio.budget import LocalOnlyViolation, check_privacy
from n2s.studio.image_gen import (
    HttpImageBackend,
    ImageGenError,
    hex_to_rgb,
    make_debug_portrait_png,
)
from n2s.studio.image_jobs import (
    REFERENCE_REQUIRED,
    STANDARD_VARIANT_SLOTS,
    GenTarget,
    adopt_candidate,
    apply_current_portrait_framing,
    change_portrait_version,
    delete_candidate,
    expression_description,
    generate_targets,
    get_framing_reference,
    list_candidates,
    make_candidates,
    portrait_history,
    preview_portrait_framing,
    read_candidate,
    read_custom_prompts,
    read_framing_reference,
    read_portrait_version,
    read_reference,
    report_image_progress,
    require_expression_reference,
    save_custom_prompt,
    save_framing_reference,
    set_portrait_facing,
)
from n2s.studio.matting import infer_character_height_cm, resolve_matting_runtime
from n2s.studio.media_view import location_details
from n2s.studio.models import JobRecord
from n2s.studio.operations.art_references import (
    _chosen_style_reference,
    _style_reference_options,
    read_style_reference,
)
from n2s.studio.operations.connections import ConnectionService
from n2s.studio.operations.outfits import change_outfit, scene_choices
from n2s.studio.operations.preview_files import (
    _chapter_previews,
    _reusable_preview_chapters,
)
from n2s.studio.operations.projects import ProjectService
from n2s.studio.operations.reviews import ReviewOperations
from n2s.studio.operations.runtime import StudioRuntime
from n2s.studio.portrait_framing import FramingMarks
from n2s.studio.portrait_search import SEARCH_SOURCES, search_portraits
from n2s.studio.work import WorkCharacter, WorkConfig, load_work, save_work


@dataclass
class PortraitService:
    state: StudioRuntime
    connections: ConnectionService
    projects: ProjectService
    reviews: ReviewOperations

    def _character_info(
        self,
        project_id: str,
        *,
        entities: dict[str, Any] | None = None,
        work: WorkConfig | None = None,
    ) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        """（重要度, 显示名, 外观提示）；重要度优先取 work.json，否则按提及次数推导。"""
        if work is None:
            work = load_work(self.projects._project_dir(project_id))
        try:
            ents = self.reviews.get_project_entities(project_id) if entities is None else entities
        except Exception:
            return {}, {}, {}
        chars = [
            c
            for c in ents.get("effective", {}).get("characters", [])
            if c.get("id") not in ("char_unknown", "char_crowd")
        ]
        ws = load_workspace(self.projects._project_dir(project_id))
        ready = (ws.default_pack_dir / "manifest.json").is_file()
        appearances = Counter()
        dialogue = Counter()
        cg_cast = set()
        if ready:
            for scene in load_package(ws.default_pack_dir).scenes.values():
                shown = set()
                for block in scene.blocks:
                    if block.type == "dialogue":
                        dialogue[block.speaker] += 1
                    elif block.type == "command":
                        if block.command == "show" and not block.backstage:
                            shown.add(block.character)
                        if block.extensions.get("n2s.event_cg"):
                            cg_cast.update(block.extensions.get("n2s.cg_characters", []))
                appearances.update(shown)
        counts = ents.get("mention_counts", {})
        ranked = sorted(
            chars,
            key=lambda c: (
                bool(appearances[c["id"]]),
                appearances[c["id"]] * 3 + dialogue[c["id"]],
                counts.get(c["id"], 0) if not c.get("is_narrator") else 0,
            ),
            reverse=True,
        )
        importance: dict[str, str] = {}
        for idx, c in enumerate(ranked):
            cid = str(c.get("id", ""))
            rec = work.characters.get(cid)
            if rec is not None and rec.importance:
                importance[cid] = rec.importance
            elif ready and (not appearances[cid] or (appearances[cid] == 1 and dialogue[cid] <= 1)):
                importance[cid] = "support" if cid in cg_cast else "extra"
            else:
                importance[cid] = "lead" if idx == 0 else ("key" if idx < 3 else "support")
        names = {str(c.get("id", "")): str(c.get("display_name", c.get("id", ""))) for c in chars}
        looks: dict[str, str] = {}
        for c in chars:
            vp = c.get("variant_prompts") or {}
            looks[str(c.get("id", ""))] = portrait_prompt(
                c.get("appearance_anchors") or {},
                "default",
                vp.get("default") if isinstance(vp, dict) else None,
                default_description=c.get("description") or "",
            )
        return importance, names, looks

    def _resolve_character_height_cm(
        self, project_id: str, character: str, appearance: str = ""
    ) -> int:
        ws_dir = self.projects._project_dir(project_id)
        work = load_work(ws_dir)
        w_rec = work.characters.get(character)
        if w_rec is not None and w_rec.height_cm is not None:
            return w_rec.height_cm
        try:
            ents = self.reviews.get_project_entities(project_id)
            for c in ents.get("effective", {}).get("characters", []):
                if str(c.get("id", "")) == character:
                    return self._infer_portrait_height(c, appearance)
        except Exception:
            pass
        return infer_character_height_cm(None, appearance)

    @staticmethod
    def _infer_portrait_height(entity: dict[str, Any], appearance: str) -> int:
        raw = entity.get("height_cm")
        return infer_character_height_cm(
            raw if isinstance(raw, int) else None,
            appearance,
            str(entity.get("display_name", "")),
            str(entity.get("description", "")),
            str(entity.get("persona", "")),
        )

    def get_assets(
        self,
        project_id: str,
        *,
        cast: tuple[dict[str, str], dict[str, str]] | None = None,
        include_preview: bool = False,
    ) -> dict[str, Any]:
        """素材需求清单与覆盖率；未构建时返回空清单而不是报错。"""
        ws_dir = self.projects._project_dir(project_id)
        importance, names = self._character_info(project_id)[:2] if cast is None else cast
        overrides: Any = None
        ovr_path = ws_dir / "overrides.json"
        if ovr_path.is_file():
            try:
                overrides = json.loads(ovr_path.read_text(encoding="utf-8"))
            except Exception:
                overrides = None
        ws = (
            self.projects.workspace_for_build(ws_dir) if include_preview else load_workspace(ws_dir)
        )
        pack = ws.default_pack_dir
        data = build_requirements(pack, overrides, char_importance=importance, char_names=names)
        data["project_id"] = project_id
        data["backend"] = self.connections._image_backend_config()[0]
        data["importance_policy"] = {k: v["label"] for k, v in IMPORTANCE_POLICY.items()}
        data["visual_gaps"] = visual_gaps(data["items"])
        if data["visual_gaps"]["backgrounds"]:
            locations = location_details(pack)
            for gap in data["visual_gaps"]["backgrounds"]:
                gap["name"] = locations.get(gap["location"], {}).get("name", gap["location"])
        if include_preview:
            data["pack_ready"] = (pack / "manifest.json").is_file()
            data["has_project_libraries"] = any(
                path != ws_dir / GENERATED_LIBRARY_DIRNAME and path.is_dir()
                for path in ws.library_dirs or []
            )
            data["preview_indices"] = []
            if not data["pack_ready"] and (ws.artifacts_dir / "previews" / "index.json").is_file():
                source = self.projects._chapter_index(load_workspace(ws_dir))
                previews = _chapter_previews(ws_dir, source["full_source_key"])
                indices = {row["id"]: row["index"] for row in source["full_chapters"]}
                reusable = _reusable_preview_chapters(ws, previews, set(indices))
                data["preview_indices"] = [indices[cid] for cid in reusable]
        return data

    def get_portraits(self, project_id: str) -> dict[str, Any]:
        """Return portrait inventory with independent grids for each variant."""
        ws_dir = self.projects._project_dir(project_id)
        work = load_work(ws_dir)
        ws = load_workspace(ws_dir)
        cumulative = bool(ws.chapter_selection())
        applied = _load_stage_cache(ws.artifacts_dir).get("s7_assets", {}).get("portraits")
        manifest = ws.default_pack_dir / "manifest.json"
        legacy_time = manifest.stat().st_mtime if applied is None and manifest.is_file() else None
        try:
            entity_data = self.reviews.get_project_entities(project_id)
        except Exception:
            entity_data = {}
        importance, names, looks = self._character_info(project_id, entities=entity_data, work=work)
        assets = self.get_assets(project_id, cast=(importance, names))
        vocab = self._expression_vocab()
        generated = generated_portraits(ws_dir)
        versions, removed = portrait_history(ws_dir)
        book = Outfits.read(ws_dir)
        choices = scene_choices(ws.artifacts_dir, book)
        entities = {c["id"]: c for c in entity_data.get("effective", {}).get("characters", [])}
        requirements: dict[str, list[dict[str, Any]]] = {}
        for item in assets["by_kind"].get("portrait", []):
            requirements.setdefault(item["character"], []).append(item)
        onstage = Counter()
        annotations = ws.artifacts_dir / "40_annotations.json"
        if annotations.is_file():
            onstage.update(
                a["speaker"]
                for a in json.loads(annotations.read_text(encoding="utf-8"))["annotations"]
                if a.get("block_type") == "dialogue" and a.get("presence") == "on_stage"
            )
        characters = []
        slot_details = {slot["id"]: slot for slot in STANDARD_VARIANT_SLOTS}
        expression_suffixes = sorted((f"_{expr}.png" for expr in vocab), key=len, reverse=True)
        for cid, imp in importance.items():
            entity = entities.get(cid, {})
            source = entity.get("portrait_source_id")
            if source == cid or source not in requirements:
                source = None
            rows = requirements.get(cid, [])
            work_character = work.characters.get(cid)
            height = work_character.height_cm if work_character else None
            prompts = read_custom_prompts(ws_dir, cid)
            wardrobe = book.root.get(cid, Wardrobe())
            candidates = list_candidates(ws_dir, cid)
            variant_ids = dict.fromkeys(
                [
                    "default",
                    *entity.get("variants", []),
                    *(row["variant"] for row in rows if row["variant"]),
                    *(s["variant"] for s in choices[cid]),
                    *wardrobe.labels,
                    *wardrobe.scenes.values(),
                    *(variant for character, variant, _ in generated if character == cid),
                    *(c["variant"] for c in candidates if isinstance(c.get("variant"), str)),
                ]
            )
            for key in prompts:
                prefix, sep, suffix = key.partition(":")
                if prefix == "variant" and sep:
                    variant_ids.setdefault(suffix)
                elif sep and suffix in vocab:
                    variant_ids.setdefault(prefix)
            history_prefix = f"ch__{cid}__"
            for filename in versions:
                if filename.startswith(history_prefix):
                    stem = filename.removeprefix(history_prefix)
                    suffix = next(
                        (suffix for suffix in expression_suffixes if stem.endswith(suffix)), ""
                    )
                    if suffix:
                        variant_ids.setdefault(stem.removesuffix(suffix))
            variants = []
            reference_versions: dict[str, str | None] = {}
            for vid in variant_ids:
                if (
                    vid in wardrobe.removed
                    or not vid
                    or any(c in vid for c in ("/", "\\", "..", ":", "\0"))
                ):
                    continue
                slot = slot_details.get(
                    vid, {"group": "outfit", "label": wardrobe.label(vid), "hint": ""}
                )
                label = wardrobe.labels.get(vid, slot["label"])
                by_expr = {
                    row["expression"] or "neutral": row
                    for row in rows
                    if (row["variant"] or "default") == vid
                }
                master = read_reference(ws_dir, cid, variant=vid)
                master_sha = hashlib.sha256(master).hexdigest() if master else None
                neutral_row = by_expr.get("neutral", {})
                if neutral_row.get("state") == "pinned" and neutral_row.get("sha256") != master_sha:
                    master_sha = None
                reference_versions[vid] = master_sha
                local = {
                    expr: item
                    for (character, variant, expr), item in generated.items()
                    if character == cid
                    and variant == vid
                    and (expr == "neutral" or item["reference_sha256"] == master_sha)
                    and (ws_dir / "generated" / GenTarget(cid, expr, vid).rel_file).is_file()
                }
                has_set = master is not None or GenTarget(cid, "neutral", vid).rel_file in removed
                grid = portrait_grid(rows, cid, imp, vocab, generated=set(local), variant=vid)
                for cell in grid:
                    expr = cell["expression"]
                    row = by_expr.get(expr, {})
                    item = local.get(expr)
                    target = GenTarget(cid, expr, vid)
                    history = versions.get(target.rel_file.replace("/", "__"), [])
                    cell["prompt"] = expression_description(
                        expr, prompts.get(target.prompt_key, "")
                    )
                    cell["sprite_metrics"] = row.get("sprite_metrics")
                    cell["fallback_variant"] = row.get("fallback_variant") if item is None else None
                    cell["has_image"] = item is not None or bool(row.get("file"))
                    cell["candidate_id"] = (item or {}).get("candidate_id")
                    if cell["state"] != "pinned" and item is not None:
                        cell["framing"] = item.get("framing")
                        if item.get("source_url"):
                            cell["source_url"] = item["source_url"]
                        if item.get("identity_reference"):
                            cell["identity_reference"] = item["identity_reference"]
                    cell["image_version"] = row.get("sha256")
                    cell["history"] = history
                    cell["has_local"] = item is not None
                    if cell["state"] == "pinned":
                        continue
                    if item is None and expr != "neutral" and has_set:
                        cell.update(
                            has_image=False,
                            image_version=None,
                            sprite_metrics=None,
                            state="missing" if cell["used"] else "unused",
                            fallback="neutral" if master_sha else None,
                        )
                    elif (
                        item is None
                        and target.rel_file in removed
                        and row.get("sha256") == removed[target.rel_file]
                    ):
                        cell.update(has_image=False, state="missing", pending=True)
                    if item is not None:
                        digest = item.get("sha256")
                        if not digest:
                            existing = ws_dir / "generated" / target.rel_file
                            digest = hashlib.sha256(existing.read_bytes()).hexdigest()
                        cell["image_version"] = digest
                    current = cell["image_version"] if item is not None else None
                    if applied is not None:
                        revision = (
                            portrait_revision(item) if item and item.get("sha256") else current
                        )
                        cell["pending"] = applied.get(target.rel_file) != revision
                    elif row and item is not None:
                        cell["pending"] = row.get("sha256") != current
                    elif not row and legacy_time is not None:
                        # shortcut: legacy timestamps, use hashes after the next valid build.
                        if item is not None:
                            image = ws_dir / "generated" / target.rel_file
                            cell["pending"] = image.stat().st_mtime > legacy_time
                        elif history:
                            built_at = datetime.fromtimestamp(legacy_time, UTC)
                            cell["pending"] = history[0] > built_at.strftime("%Y%m%dT%H%M%S%f")
                allowed = set(expressions_for(imp, vocab))
                scoped_grid = [
                    cell
                    for cell in grid
                    if cell["expression"] in allowed
                    or cell["history"]
                    or (cumulative and imp != "extra" and cell["used"])
                ]
                detail = prompts.get(f"variant:{vid}") or (entity.get("variant_prompts") or {}).get(
                    vid
                )
                variants.append(
                    {
                        **slot,
                        "id": vid,
                        "label": label,
                        "has_reference": master_sha is not None,
                        "reference_sha256": master_sha,
                        "portrait_facing": local.get("neutral", {}).get("portrait_facing")
                        or "right",
                        "prompt": portrait_prompt(
                            entity.get("appearance_anchors") or {},
                            vid,
                            detail,
                            label,
                            default_description=entity.get("description") or names[cid],
                        ),
                        "grid": scoped_grid,
                        "full_grid": grid,
                        "gaps": gap_ids(scoped_grid),
                        "pending": sum(bool(cell.get("pending")) for cell in grid),
                        "used": any(cell["used"] for cell in grid),
                        "scene_count": sum(s["variant"] == vid for s in choices[cid]),
                    }
                )
            base = variants[0]
            candidates = [
                c
                for c in candidates
                if c.get("expression") == "neutral"
                or (
                    c.get("reference_sha256")
                    and c["reference_sha256"] == reference_versions.get(c["variant"])
                )
            ]
            characters.append(
                {
                    "id": cid,
                    "name": names.get(cid, cid),
                    "importance": imp,
                    "portrait_source_id": source,
                    "stage_warning": (
                        f"{onstage[cid]} 句在场对白，出镜不足两场。可在人物立绘中调整定位。"
                        if onstage[cid]
                        and imp == "extra"
                        and not (work_character and work_character.importance)
                        else ""
                    ),
                    "policy": IMPORTANCE_POLICY.get(imp, {}).get("note", ""),
                    "appearance": looks.get(cid, ""),
                    "appearance_anchors": entity.get("appearance_anchors") or {},
                    "height_cm": height or self._infer_portrait_height(entity, looks.get(cid, "")),
                    "grid": base["grid"],
                    "full_grid": base["full_grid"],
                    "gaps": base["gaps"],
                    "has_reference": base["has_reference"],
                    "variants": variants,
                    "scenes": choices[cid],
                    "candidates": candidates,
                }
            )
        _, values = self.connections._image_backend_config()
        return {
            "project_id": project_id,
            "title": ws.title,
            "local_only": work.privacy.local_only,
            "demo_mode": self.state._settings.demo_mode,
            "backend": assets["backend"],
            "image_unit_price": self.connections.estimate_job("image", 1)["unit_price"],
            "can_list_image_models": assets["backend"] == "image_cloud",
            "active_model": str(values.get("model", "")),
            "visual_style": str(work.asset_plan.get("visual_style") or ""),
            "style_reference": work.asset_plan.get("style_reference", {}),
            "matting_ready": resolve_matting_runtime() is not None,
            "framing_reference": get_framing_reference(ws_dir),
            "style_references": _style_reference_options(ws_dir, names),
            "expressions": vocab,
            "characters": characters,
        }

    def change_outfit(self, project_id: str, character: str, body: dict) -> dict:
        with self.state._work_update_lock:
            if self.state.jobs.active_job_for_project(project_id):
                raise ValueError("请等待当前作品任务完成再修改造型")
            inventory = self.get_portraits(project_id)
            char = next((c for c in inventory["characters"] if c["id"] == character), None)
            if char is None:
                raise ValueError("角色不存在")
            ws = self.projects.workspace_for_build(self.projects._project_dir(project_id))
            return change_outfit(ws, char, body)

    def _expression_vocab(self) -> list[str]:
        try:
            from n2s.core.vocab import load_vocab

            raw = load_vocab()
            exprs = getattr(raw, "expressions", None)
            if exprs:
                return [str(e) for e in exprs]
        except Exception:
            pass
        from n2s.core.expression_fallback import EXPRESSION_FALLBACK_CHAIN

        return list(EXPRESSION_FALLBACK_CHAIN)

    def estimate_assets(self, project_id: str, units: int) -> dict[str, Any]:
        return {
            "project_id": project_id,
            **self.connections.estimate_job("image", float(max(0, units))),
        }

    def selected_art(self, project_id: str, chapter_ids: list[str]) -> ChapterArt:
        ws = load_workspace(self.projects._project_dir(project_id))
        if not (ws.default_pack_dir / "manifest.json").is_file():
            raise ValueError("请先生成章节并加入作品")
        return chapter_art(load_package(ws.default_pack_dir), chapter_ids)

    def master_plan(
        self,
        project_id: str,
        *,
        outfits: bool = True,
        expressions: str = "none",
        scope: ChapterArt | None = None,
    ) -> tuple[dict[str, Any], list[GenTarget]]:
        """Price each distinct portrait slot once. Optional facial edits use their own master."""
        inventory = self.get_portraits(project_id)
        cast = inventory["characters"]
        if scope:
            cast = [c for c in cast if c["id"] in scope.portraits]
        locked = self._locked_files(self.projects._project_dir(project_id))
        targets, existing, edits = [], [], []
        expression_names = []
        required = {"portrait": 0, "outfit": 0}
        versions = {}
        for char in cast:
            if char["importance"] == "extra":
                continue
            for slot in char["variants"]:
                vid = slot["id"]
                if scope and vid not in scope.portraits[char["id"]]:
                    continue
                if vid != "default" and not (slot["used"] or slot["scene_count"]):
                    continue
                cell = next(c for c in slot["full_grid"] if c["expression"] == "neutral")
                # A shared portrait is priced at its owner unless the package requests its own slot.
                if char["portrait_source_id"] and not cell["used"]:
                    continue
                required["portrait" if vid == "default" else "outfit"] += 1
                target = GenTarget(
                    char["id"],
                    "neutral",
                    None if vid == "default" else vid,
                    prompt=slot["prompt"],
                    name=char["name"] + " · " + slot["label"],
                    height_cm=char["height_cm"],
                )
                if cell["state"] == "pinned" or locked.intersection(
                    (target.asset_id, target.rel_file, target.key)
                ):
                    continue
                ready = (
                    slot["has_reference"]
                    or cell["has_local"]
                    or (
                        cell["state"] not in ("missing", "placeholder", "unused")
                        and not cell["fallback_variant"]
                    )
                )
                if ready:
                    existing.append(target)
                    versions[target.key] = cell["image_version"]
                else:
                    targets.append(target)
                if slot["has_reference"] or not ready:
                    for expr in sorted(slot["gaps"]):
                        if expr == "neutral" or (
                            scope and expr not in scope.portraits[char["id"]][vid]
                        ):
                            continue
                        edit = GenTarget(
                            target.character,
                            expr,
                            target.variant,
                            name=target.name + " · " + expr,
                            height_cm=target.height_cm,
                        )
                        if not locked.intersection((edit.asset_id, edit.rel_file, edit.key)):
                            edits.append((edit, char["importance"] in ("lead", "key"), ready))
                            expression_names.append({"name": target.name, "expression": expr})
        try:
            backend = self.connections.make_image_backend()
            supports_reference = backend is not None and getattr(
                backend, "supports_reference_images", True
            )
        except (ImageGenError, OSError):
            supports_reference = False
        names = {c["id"]: c["name"] for c in cast}
        plan = {
            "extras": [c["name"] for c in cast if c["importance"] == "extra"],
            "stage_warnings": [
                c["name"] + " · " + c["stage_warning"] for c in cast if c["stage_warning"]
            ],
            "supports_reference": supports_reference,
            "required": required,
            "characters": [t.character for t in targets if not t.variant],
            "character_names": [names[t.character] for t in targets if not t.variant],
            "outfits": [t.key for t in targets if t.variant],
            "outfit_names": [t.name for t in targets if t.variant],
            "expressions": {
                "names": expression_names,
                "key": [e.key for e, key, _ in edits if key],
                "all": [e.key for e, _, _ in edits],
                "dependent": [e.key for e, _, ready in edits if e.variant and not ready],
            },
            "backend": inventory["backend"],
            "model": inventory["active_model"],
            "visual_style": inventory["visual_style"],
            "style_reference": inventory["style_reference"],
            "needs_framing": bool(inventory["framing_reference"]),
            "estimate": self.estimate_assets(project_id, len(targets)),
        }
        if scope:
            plan["chapter_ids"] = scope.chapter_ids
        if not targets and existing:
            plan["redo"] = {
                **plan,
                "characters": [t.character for t in existing if not t.variant],
                "character_names": [names[t.character] for t in existing if not t.variant],
                "outfits": [t.key for t in existing if t.variant],
                "outfit_names": [t.name for t in existing if t.variant],
                "versions": versions,
                "estimate": self.estimate_assets(project_id, len(existing)),
            }
            targets = existing
        chosen = [t for t in targets if outfits or not t.variant]
        if expressions != "none":
            chosen.extend(
                e
                for e, key, ready in edits
                if (expressions == "all" or key) and (outfits or not e.variant or ready)
            )
        return plan, chosen

    def _locked_files(self, ws_dir: Path) -> set[str]:
        overrides: Any = None
        ovr_path = ws_dir / "overrides.json"
        if ovr_path.is_file():
            try:
                overrides = json.loads(ovr_path.read_text(encoding="utf-8"))
            except Exception:
                overrides = None
        return pinned_asset_ids(overrides)

    def _resolve_gen_targets(
        self,
        project_id: str,
        character: str,
        expressions: list[str],
        *,
        fill_gaps: bool,
        variant: str | None = None,
        custom_prompt: str = "",
    ) -> list[GenTarget]:
        portraits = self.get_portraits(project_id)
        char = next((c for c in portraits["characters"] if c["id"] == character), None)
        if char is None:
            raise KeyError(f"Character not found: {character!r}")
        vid = variant or "default"
        slot = next((v for v in char["variants"] if v["id"] == vid), None)
        if slot is None:
            raise ValueError("未知立绘造型")
        wanted = slot["gaps"] if fill_gaps else list(dict.fromkeys(expressions))
        if any(expr not in portraits["expressions"] for expr in wanted):
            raise ValueError("未知立绘表情")
        if any(expr != "neutral" for expr in wanted) and not slot["has_reference"]:
            raise ValueError(REFERENCE_REQUIRED)
        eff_var = None if vid == "default" else vid
        prompt = slot["prompt"]
        if custom_prompt.strip() and wanted == ["neutral"]:
            prompt = portrait_prompt(
                char["appearance_anchors"], vid, custom_prompt.strip(), slot["label"]
            )
        return [
            GenTarget(
                character=character,
                expression=e,
                variant=eff_var,
                prompt=prompt,
                name=f"{char['name']} · {e}",
            )
            for e in wanted
        ]

    def save_portrait_prompt(
        self, project_id: str, character: str, key: str, prompt_text: str
    ) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        _, names, _ = self._character_info(project_id)
        if character not in names:
            raise KeyError(f"Character not found: {character!r}")
        saved = save_custom_prompt(ws_dir, character, key, prompt_text)
        return {"character": character, "key": key, "prompts": saved}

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
        master_plan: dict[str, Any] | None = None,
    ) -> JobRecord:
        """补缺口 / 生成选中项：先隐私与预算闸门，再入队；已锁定素材一律跳过。"""
        ws_dir = self.projects._project_dir(project_id)
        backend = self.connections.make_image_backend()
        if backend is None:
            raise ValueError("尚未配置生图后端，请先在连接中心选择 ComfyUI 或云端图像 API")
        backend_id, values = self.connections._image_backend_config()
        spec = self.state.backends.get("image", backend_id)
        if spec is not None:
            missing = missing_required_fields(spec, values)
            if missing and self.state._image_backend_factory is None:
                raise ValueError("生图配置不完整，缺少：" + "、".join(missing))
        if master_plan is not None:
            if self.state.jobs.active_job_for_project(project_id) is not None:
                raise ValueError("请等待当前作品的任务完成")
            quote = master_plan.copy()
            options = quote.pop("selection", {})
            if not isinstance(options, dict) or options.get("expressions", "none") not in (
                "none",
                "key",
                "all",
            ):
                raise ValueError("无效的生成范围")
            tier = options.get("expressions", "none")
            current, targets = self.master_plan(
                project_id,
                outfits=options.get("outfits", True) is True,
                expressions=tier,
                scope=self.selected_art(project_id, quote["chapter_ids"])
                if "chapter_ids" in quote
                else None,
            )
            overwrite = "redo" in current
            if overwrite and tier != "none":
                targets = [t for t in targets if t.expression != "neutral"]
                overwrite = False
            if (
                not targets
                or quote != current.get("redo", current)
                or options.get("count", len(targets)) != len(targets)
            ):
                raise ValueError("角色或费用已变化，请重新打开一键生成确认")
        else:
            targets = self._resolve_gen_targets(
                project_id,
                character,
                expressions or [],
                fill_gaps=fill_gaps,
                variant=variant,
                custom_prompt=custom_prompt,
            )
        if get_framing_reference(ws_dir) and any(t.expression == "neutral" for t in targets):
            targets = [t for t in targets if t.expression != "neutral"]
            if not targets:
                raise ValueError("请在定妆照里生成候选，再校准并选用")
        if not targets:
            raise ValueError("没有需要生成的表情")
        work = load_work(ws_dir)
        est = self.connections.estimate_job("image", float(len(targets)))
        self.connections.preflight(
            project_id,
            "image",
            est["amount"],
            local_only=work.privacy.local_only,
            work_budget=work.budget.limit,
            backend_id=backend_id,
        )
        edit_target = next((target for target in targets if target.expression != "neutral"), None)
        if edit_target is not None:
            if master_plan is None:
                require_expression_reference(ws_dir, edit_target, backend)
            elif not getattr(backend, "supports_reference_images", True):
                raise ValueError("当前生图后端不支持表情参考图，请仅生成定妆照")
        if custom_prompt.strip() and len(targets) == 1:
            save_custom_prompt(ws_dir, character, targets[0].prompt_key, custom_prompt.strip())
        appearance = next((t.prompt for t in targets if t.prompt), "") if character else ""
        char_height = (
            self._resolve_character_height_cm(project_id, character, appearance)
            if character
            else None
        )
        declared = self.connections._declared_image_license()
        locked = self._locked_files(ws_dir)
        style_reference = None
        if any(t.expression == "neutral" for t in targets):
            style_reference = read_style_reference(
                ws_dir, work.asset_plan.get("style_reference", {}), backend
            )

        def _task(on_progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
            report = generate_targets(
                ws_dir,
                backend,
                targets,
                concurrency=self.state._settings.image_concurrency,
                appearance=appearance,
                base_prompt=custom_prompt.strip(),
                visual_style=str(work.asset_plan.get("visual_style") or ""),
                style_reference=style_reference,
                story_brief=work.story_brief or "",
                locked_files=locked,
                overwrite=overwrite or bool(custom_prompt.strip()),
                declared_license=declared,
                height_cm=char_height,
                on_progress=on_progress,
            )
            summary = self.connections.record_image_spend(
                project_id, report, est["unit_price"], on_progress
            )
            if report.failed and not report.generated:
                error = report.failed[0]
                raise ImageGenError(error["error"], kind=error["kind"])
            return summary

        return self.state.jobs.submit(project_id, "run_tool", _task)

    def set_character_height_cm(
        self, project_id: str, character: str, height_cm: int | None
    ) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        work = load_work(ws_dir)
        rec = work.characters.get(character) or WorkCharacter()
        rec.height_cm = max(100, min(230, int(height_cm))) if isinstance(height_cm, int) else None
        work.characters[character] = rec
        save_work(ws_dir, work)
        return {"character": character, "height_cm": rec.height_cm}

    def search_portrait_candidates(
        self, project_id: str, character: str, body: dict[str, Any]
    ) -> JobRecord:
        ws_dir = self.projects._project_dir(project_id)
        query = body.get("query")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 100:
            raise ValueError("请输入 1 到 100 个字符的搜图关键词")
        source = body.get("source", "360")
        if not isinstance(source, str) or source not in SEARCH_SOURCES:
            raise ValueError("不支持的搜图来源")
        variant = str(body.get("variant") or "default")
        expression = str(body.get("expression", "neutral"))
        target = self._portrait_version_target(character, variant, expression)

        def preflight() -> None:
            if self.state._settings.demo_mode:
                raise LocalOnlyViolation("演示模式下不能联网搜图")
            check_privacy(
                locality="remote",
                capability="image_search",
                backend_id=source,
                local_only=load_work(ws_dir).privacy.local_only,
                confirmed={f"image_search/{source}": body.get("confirmed") is True},
            )
            if {target.asset_id, target.rel_file, target.key} & self._locked_files(ws_dir):
                raise ValueError("该素材已锁定，请先解除素材锁定")

        preflight()
        slot = self._resolve_gen_targets(
            project_id, character, [expression], fill_gaps=False, variant=variant
        )[0]
        height = self._resolve_character_height_cm(project_id, character, slot.prompt)

        def search(on_progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
            preflight()
            return search_portraits(
                ws_dir, character, variant, query.strip(), height, on_progress, source, expression
            )

        return self.state.jobs.submit(project_id, "run_tool", search)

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
        """Generate a trial round without changing the selected portrait."""
        ws_dir = self.projects._project_dir(project_id)
        backend_id, _ = self.connections._image_backend_config()
        backend = self.connections.make_image_backend()
        if backend is None:
            raise ValueError("尚未配置生图后端，请先在连接中心选择 ComfyUI 或云端图像 API")
        if model_override.strip() and isinstance(backend, HttpImageBackend):
            backend = HttpImageBackend(
                backend.base_url,
                backend.api_key,
                model_override.strip(),
                timeout_s=backend.timeout_s,
                auto_remove_bg=backend.auto_remove_bg,
            )
        target = self._resolve_gen_targets(
            project_id,
            character,
            [expression],
            fill_gaps=False,
            variant=variant,
            custom_prompt=custom_prompt,
        )[0]
        if expression != "neutral":
            require_expression_reference(ws_dir, target, backend)
            if reference_choice:
                raise ValueError("表情差分使用当前造型的定妆照")
        eff_count = max(1, min(int(count), 8))
        est = self.connections.estimate_job("image", float(eff_count))

        def preflight() -> None:
            if {target.asset_id, target.rel_file, target.key} & self._locked_files(ws_dir):
                raise ValueError("该素材已锁定，请先解除素材锁定")
            work = load_work(ws_dir)
            self.connections.preflight(
                project_id,
                "image",
                est["amount"],
                local_only=work.privacy.local_only,
                work_budget=work.budget.limit,
                backend_id=backend_id,
            )

        preflight()
        appearance = target.prompt
        prompt = ""
        if expression != "neutral":
            prompt = custom_prompt.strip() or read_custom_prompts(ws_dir, character).get(
                target.prompt_key, ""
            )
        char_height = (
            height_cm
            if isinstance(height_cm, int) and 100 <= height_cm <= 230
            else self._resolve_character_height_cm(project_id, character, appearance)
        )
        index = round_index if round_index > 0 else time.time_ns()
        declared = self.connections._declared_image_license()

        def render(on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
            if on_progress:
                report_image_progress(on_progress, "准备角色提示词和参考图")
                preflight()
            work = load_work(ws_dir)
            style_reference, reference_meta = _chosen_style_reference(
                ws_dir, backend, reference_choice, target
            )
            if (
                expression == "neutral"
                and not reference_choice
                and (entry := work.asset_plan.get("style_reference"))
            ):
                style_reference = read_style_reference(ws_dir, entry, backend)
                reference_meta = {
                    "reference_kind": "project",
                    "style_reference_sha256": entry["sha256"],
                }
            out = make_candidates(
                ws_dir,
                backend,
                character,
                appearance=appearance,
                count=eff_count,
                concurrency=self.state._settings.image_concurrency,
                round_index=index,
                variant=target.variant,
                height_cm=char_height,
                style_override=style_override.strip(),
                style_reference=style_reference,
                style_reference_meta=reference_meta,
                automatic_reference=not reference_choice,
                visual_style=str(work.asset_plan.get("visual_style") or ""),
                story_brief=work.story_brief or "",
                expression=expression,
                custom_prompt=prompt,
                declared_license=declared,
                on_progress=on_progress,
            )
            self.connections.record_image_spend(project_id, out, est["unit_price"], on_progress)
            if on_progress is not None and not out["candidates"] and out["failed"]:
                error = out["failed"][0]
                raise ImageGenError(error["error"], kind=error["kind"])
            return out

        if enqueue:
            return self.state.jobs.submit(project_id, "run_tool", render)
        return render()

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
        ws_dir = self.projects._project_dir(project_id)
        _, names, _ = self._character_info(project_id)
        if character not in names:
            raise KeyError(f"Character not found: {character!r}")
        if calibration is not None and not isinstance(calibration, dict):
            raise ValueError("无效的构图校准数据")
        locked = self._locked_files(ws_dir)
        if not candidate_id and calibration is not None:
            target = self._portrait_version_target(character, variant or "default", "neutral")
            if {target.asset_id, target.rel_file, target.key} & locked:
                raise ValueError("该素材已锁定，请先解除素材锁定")
            apply_current_portrait_framing(
                ws_dir,
                target,
                calibration,
                self._resolve_character_height_cm(project_id, character, ""),
                portrait_sha256,
                locked,
            )
            return {"character": character, "variant": variant, "expression": "neutral"}
        target = adopt_candidate(
            ws_dir,
            character,
            candidate_id,
            declared_license=self.connections._declared_image_license(),
            variant=variant,
            expression=expression,
            locked_files=locked,
            calibration=calibration,
            height_cm=(
                self._resolve_character_height_cm(project_id, character, "")
                if calibration is not None
                else 172
            ),
        )
        if target is None:
            raise KeyError(f"Candidate not found: {candidate_id!r}")
        return {
            "character": character,
            "variant": target.variant or "default",
            "expression": target.expression,
            "adopted": candidate_id,
            "file": target.rel_file,
        }

    def save_portrait_framing_reference(
        self,
        project_id: str,
        character: str,
        variant: str,
        marks: Any,
        expected_sha256: str = "",
    ) -> dict[str, Any]:
        target = self._resolve_gen_targets(
            project_id, character, ["neutral"], fill_gaps=False, variant=variant
        )[0]
        height = self._resolve_character_height_cm(project_id, character, target.prompt)
        return save_framing_reference(
            self.projects._project_dir(project_id),
            target,
            FramingMarks.parse(marks),
            height,
            expected_sha256,
        )

    def read_portrait_framing_reference(self, project_id: str, key: str) -> bytes | None:
        return read_framing_reference(self.projects._project_dir(project_id), key)

    def review_portrait_framing(
        self, project_id: str, character: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        target = self._resolve_gen_targets(
            project_id,
            character,
            ["neutral"],
            fill_gaps=False,
            variant=str(body.get("variant", "")),
        )[0]
        height = self._resolve_character_height_cm(project_id, character, target.prompt)
        image, framing = preview_portrait_framing(
            self.projects._project_dir(project_id),
            target,
            str(body.get("candidate_id", "")),
            body,
            height,
        )
        return {"image": base64.b64encode(image).decode("ascii"), **framing}

    def read_portrait_candidate(
        self, project_id: str, character: str, candidate_id: str
    ) -> bytes | None:
        return read_candidate(self.projects._project_dir(project_id), character, candidate_id)

    def _portrait_version_target(self, character: str, variant: str, expression: str) -> GenTarget:
        if any(
            not part or part == "." or any(c in part for c in ("/", "\\", "..", ":", "\0"))
            for part in (character, variant, expression)
        ):
            raise ValueError("无效的立绘位置")
        if expression not in self._expression_vocab():
            raise ValueError("未知立绘表情")
        return GenTarget(character, expression, None if variant == "default" else variant)

    def set_portrait_facing(
        self, project_id: str, character: str, body: dict[str, Any]
    ) -> dict[str, str]:
        master = self._portrait_version_target(character, str(body.get("variant", "")), "neutral")
        facing = str(body.get("facing", ""))
        root = self.projects._project_dir(project_id)
        set_portrait_facing(
            root, master, facing, str(body.get("portrait_sha256", "")), self._locked_files(root)
        )
        return {"portrait_facing": facing}

    def get_portrait_version(
        self, project_id: str, character: str, variant: str, expression: str, version: str
    ) -> bytes:
        target = self._portrait_version_target(character, variant, expression)
        return read_portrait_version(self.projects._project_dir(project_id), target, version)

    def select_portrait_version(
        self, project_id: str, character: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        variant = str(body.get("variant") or "default")
        expression = str(body.get("expression") or "neutral")
        target = self._portrait_version_target(character, variant, expression)
        locked = self._locked_files(ws_dir)
        if {target.asset_id, target.rel_file, target.key} & locked:
            raise ValueError("该素材已锁定，请先解除素材锁定")
        if self.state.jobs.active_job_for_project(project_id) is not None:
            raise ValueError("请等当前作品的任务完成后再修改素材")
        version = str(body.get("version") or "")
        applied_sha = ""
        if not version:
            rows = build_requirements(self.projects._pack_dir_for(ws_dir), None)["by_kind"].get(
                "portrait", []
            )
            applied_sha = next(
                (
                    row["sha256"] or ""
                    for row in rows
                    if row["id"] == target.asset_id
                    and row["state"] == "gen"
                    and not row["fallback_expression"]
                    and not row["fallback_variant"]
                ),
                "",
            )
        change_portrait_version(
            ws_dir,
            target,
            version,
            locked_files=locked,
            expected=str(body.get("image_version") or ""),
            applied_sha=applied_sha,
        )
        return {
            "character": character,
            "variant": variant,
            "expression": expression,
            "version": version,
        }

    def delete_portrait_candidate(
        self, project_id: str, character: str, candidate_id: str
    ) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        _, names, _ = self._character_info(project_id)
        if character not in names:
            raise KeyError(f"Character not found: {character!r}")
        delete_candidate(ws_dir, character, candidate_id)
        return {"deleted": candidate_id}

    def read_character_portrait_preview(
        self,
        project_id: str,
        character: str,
        expression: str = "neutral",
        *,
        variant: str = "default",
        exact: bool = False,
    ) -> bytes | None:
        """返回角色在指定表情下的立绘 PNG（优先取已生成或包内立绘，缺失时合成调试半身像）。"""
        if not character or "/" in character or "\\" in character or ".." in character:
            return None
        expr = (expression or "neutral").strip()
        if "/" in expr or "\\" in expr or ".." in expr:
            expr = "neutral"
        var_clean = (variant or "default").strip()
        if "/" in var_clean or "\\" in var_clean or ".." in var_clean:
            var_clean = "default"
        from n2s.core.expression_fallback import EXPRESSION_FALLBACK_CHAIN

        ws_dir = self.projects._project_dir(project_id)
        target = GenTarget(character, expr, var_clean)
        locked = target.asset_id in self._locked_files(ws_dir)
        master = None if locked else read_reference(ws_dir, character, variant=var_clean)
        if master:
            if expr == "neutral":
                return master
            digest = hashlib.sha256(master).hexdigest()
            portraits = generated_portraits(ws_dir)
            chain = (expr,) if exact else EXPRESSION_FALLBACK_CHAIN.get(expr, (expr,))
            for name in chain:
                item = portraits.get((character, var_clean, name))
                if item and item.get("reference_sha256") == digest:
                    path = ws_dir / "generated" / GenTarget(character, name, var_clean).rel_file
                    if path.is_file():
                        return path.read_bytes()
            return None if exact else master
        _, removed = portrait_history(ws_dir)
        removed_master = (
            not locked and GenTarget(character, "neutral", var_clean).rel_file in removed
        )
        pack_dir = self.projects._pack_dir_for(ws_dir).resolve()
        if not removed_master and (exact or var_clean != "default"):
            rows = build_requirements(pack_dir, None)["by_kind"].get("portrait", [])
            matches = {
                row["expression"] or "neutral": row
                for row in rows
                if row["character"] == character
                and (row["variant"] or "default") == var_clean
                and not (exact and row.get("fallback_variant"))
            }
            for name in (expr,) if exact else (expr, "neutral"):
                row = matches.get(name)
                if not row or not row.get("file"):
                    continue
                rel = GenTarget(character, name, var_clean).rel_file
                if rel in removed and removed[rel] == row.get("sha256"):
                    continue
                pack_file = (pack_dir / row["file"]).resolve()
                if pack_file.is_relative_to(pack_dir) and pack_file.is_file():
                    return pack_file.read_bytes()
        if exact:
            return None
        if var_clean != "default":
            return self.read_character_portrait_preview(project_id, character, expr)
        if not removed_master:
            for cand_expr in (expr, "neutral"):
                pack_p = pack_dir / "assets" / "characters" / character / f"{cand_expr}.png"
                if pack_p.is_file():
                    return pack_p.read_bytes()
        color_hex = "#C0803A"
        s2_file = ws_dir / "artifacts" / "20_entities.json"
        if s2_file.is_file():
            try:
                ent = EntityTable.model_validate_json(s2_file.read_text(encoding="utf-8"))
                for c in ent.characters:
                    if c.id == character and c.name_color:
                        color_hex = c.name_color
                        break
            except Exception:
                pass
        if color_hex == "#C0803A":
            digest = hashlib.sha256(character.encode("utf-8")).digest()
            rgb = (68 + (digest[0] % 136), 68 + (digest[1] % 136), 68 + (digest[2] % 136))
        else:
            rgb = hex_to_rgb(color_hex)
        return make_debug_portrait_png(
            rgb, expression=expr, variant="default", width=96, height=168
        )

    def find_portrait_scene(
        self, project_id: str, character: str, variant: str, expression: str
    ) -> dict[str, str]:
        pack = load_package(self.projects._pack_dir_for(self.projects._project_dir(project_id)))
        for scene in pack.scenes.values():
            scene_variant = scene.character_variants.get(character, "default")
            for block in scene.blocks:
                if block.type == "command" and block.command in ("show", "expression"):
                    if block.character != character:
                        continue
                    scene_variant = block.variant or scene_variant
                elif block.type in ("dialogue", "thought"):
                    if block.speaker != character:
                        continue
                elif block.type == "narration":
                    if block.actor != character:
                        continue
                else:
                    continue
                if scene_variant == variant and (
                    not expression or (block.expression or "neutral") == expression
                ):
                    return {"scene_id": scene.id, "title": scene.title}
        return {}

    def set_character_importance(
        self, project_id: str, character: str, importance: str
    ) -> dict[str, Any]:
        if importance not in IMPORTANCE_POLICY:
            raise ValueError(f"Unknown importance: {importance!r}")
        ws_dir = self.projects._project_dir(project_id)
        work = load_work(ws_dir)
        rec = work.characters.get(character) or WorkCharacter()
        rec.importance = importance  # type: ignore[assignment]
        work.characters[character] = rec
        save_work(ws_dir, work)
        return {"character": character, "importance": importance}
