"""Library operations for Studio."""

import hashlib
import json
import ntpath
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from threading import Lock
from typing import Any

from n2s.core.ids import _slug, audio_variant
from n2s.core.io import atomic_write_json
from n2s.core.library_convention import (
    BUNDLED_BACKGROUNDS_ID,
    BUNDLED_MUSIC_ID,
    BUNDLED_PORTRAITS_ID,
    BUNDLED_SFX_ID,
    LibraryManifest,
    bundled_library_directory,
    bundled_music_directory,
    portrait_prompt,
    recorded_voice_mod_dir,
)
from n2s.core.loader import load_package
from n2s.core.models import ChoiceBlock, EffectBlock, SourceLicenseInfo
from n2s.core.vocab import load_vocab
from n2s.pipeline.outfits import Outfits, Wardrobe, cg_outfits
from n2s.pipeline.runner import load_workspace
from n2s.player.archive import check_windows_shell, write_delivery_hashes
from n2s.player.runner import pack_storypack
from n2s.player.web import export_static_player
from n2s.studio.background_jobs import DEFAULT_BACKGROUND_STYLE
from n2s.studio.content_packs import plan_preferences
from n2s.studio.image_jobs import (
    GenTarget,
    background_inventory,
    portrait_history,
    read_custom_prompts,
    stage_library_selection,
)
from n2s.studio.library import (
    LIBRARY_ID_RE,
    LIBRARY_KINDS,
    ImportRequest,
    LibraryError,
    ScanItem,
    ScanReport,
    import_library,
    is_safe_rel,
    library_display_kind,
    scan_directory,
    scan_library_source,
)
from n2s.studio.library_selection import (
    BROWSE_TAG_ALIASES,
    browse_items,
    library_summary,
    select_portraits,
    selected_entry,
)
from n2s.studio.media_view import (
    background_locations,
    location_details,
    media_coverage,
    music_tracks,
)
from n2s.studio.models import ExportStandaloneRequest
from n2s.studio.operations.art_references import (
    _style_reference_options,
    read_style_reference,
    save_style_reference,
)
from n2s.studio.operations.portraits import PortraitService
from n2s.studio.operations.project_files import _sanitize_filename
from n2s.studio.operations.projects import ProjectService
from n2s.studio.operations.runtime import StudioRuntime
from n2s.studio.work import load_work, save_work

_recorded_voice_lock = Lock()


def _release_name(name: str) -> str:
    stem = _sanitize_filename(name)[:64].rstrip(" .") or "story"
    reserved = (
        ntpath.isreserved(stem)
        if sys.version_info >= (3, 13)
        else PureWindowsPath(stem).is_reserved()
    )
    return f"_{stem}" if reserved else stem


def _installed_fx(plan: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    chosen = plan.get("fx")
    available = {row["id"] for row in rows if row["valid"] and not row.get("playback_only")}
    return [str(x) for x in chosen if str(x) in available] if isinstance(chosen, list) else []


@dataclass
class LibraryService:
    state: StudioRuntime
    projects: ProjectService
    portraits: PortraitService

    def list_libraries(self, project_id: str | None = None) -> dict[str, Any]:
        """全局素材库清单；给定作品时附带该作品素材方案中启用了哪些库。"""
        plan_ids: list[str] | None = None
        bundled_enabled: bool | None = None
        if project_id:
            ws_dir = self.projects._project_dir(project_id)
            plan = load_work(ws_dir).asset_plan
            raw = plan.get("libraries") if isinstance(plan, dict) else None
            plan_ids = [str(x) for x in raw] if isinstance(raw, list) else []
            bundled_enabled = load_workspace(ws_dir).bundled_music
        rows = self.state.libraries.list()
        for row in rows:
            row["in_plan"] = (row["id"] in plan_ids) if plan_ids is not None else None
            row.update(asset_count=0, tag_counts={}, has_ai=False)
            if row["exists"]:
                try:
                    catalog = scan_directory(Path(row["dir"]))
                except (LibraryError, OSError):
                    row["scan_error"] = True
                else:
                    row["kind"] = library_display_kind(catalog, row["kind"])
                    row.update(library_summary(catalog))
            if str(row["name"]).startswith("AI来源"):
                row["has_ai"] = True
        for library_id, name, kind, enabled in (
            (BUNDLED_MUSIC_ID, "通用剧情配乐", "music", bundled_enabled),
            (BUNDLED_SFX_ID, "通用剧情音效", "sfx", True if project_id else None),
            (BUNDLED_BACKGROUNDS_ID, "通用剧情背景", "background", True if project_id else None),
        ):
            bundled = bundled_library_directory(library_id)
            if bundled is None:
                continue
            catalog = scan_directory(bundled)
            rows.append(
                {
                    "id": f"builtin:{library_id}",
                    "name": name,
                    "kind": kind,
                    "builtin": True,
                    "enabled": enabled is not False,
                    "in_plan": enabled,
                    "exists": True,
                    "license": catalog.manifest_license or "unknown",
                    **library_summary(catalog),
                    "track_count" if kind == "music" else f"{kind}_count": len(catalog.items),
                },
            )
        if (portraits := bundled_library_directory(BUNDLED_PORTRAITS_ID)) is not None:
            catalog = scan_directory(portraits)
            rows.append(
                {
                    "id": f"builtin:{BUNDLED_PORTRAITS_ID}",
                    "name": "通用人物立绘",
                    "kind": "portrait",
                    "builtin": True,
                    "enabled": True,
                    "in_plan": False,
                    "exists": True,
                    "license": catalog.manifest_license or "unknown",
                    **library_summary(catalog),
                    "portrait_count": len(browse_items(catalog, "portrait", "")),
                }
            )
        return {
            "libraries": rows,
            "tag_aliases": BROWSE_TAG_ALIASES,
            "plan_libraries": plan_ids or [],
            "kinds": list(LIBRARY_KINDS),
            "unknown_license_count": sum(
                1 for r in rows if str(r.get("license", "unknown")).lower() == "unknown"
            ),
        }

    def preview_library_import(self, source_dir: str) -> dict[str, Any]:
        """预览素材目录或 ZIP，并给出可用的入库名称与编号。"""
        try:
            source_dir = source_dir.strip()
            if not source_dir:
                raise LibraryError("请选择素材文件夹或 ZIP 素材包")
            source = Path(source_dir).expanduser()
            report = scan_library_source(source)
            identity = report.manifest.library
            stem = source.stem if source.is_file() else source.resolve().name
            name = (identity.name.strip() if identity else "") or stem or "素材包"
            preferred = (identity.id.strip() if identity else "") or stem
            base_id = re.sub(r"[^a-z0-9_-]+", "-", preferred.lower()).strip("-_")[:48]
            if not LIBRARY_ID_RE.fullmatch(base_id) or not is_safe_rel(base_id):
                base_id = re.sub(r"[^a-z0-9]", "", _slug(name))[:48]
            if not LIBRARY_ID_RE.fullmatch(base_id) or not is_safe_rel(base_id):
                base_id = "library"
            library_id = base_id
            taken = {row["id"] for row in self.state.libraries.list()} | {BUNDLED_MUSIC_ID}
            seq = 2
            while library_id in taken or (self.state.libraries_root / library_id).exists():
                suffix = f"-{seq}"
                library_id = base_id[: 48 - len(suffix)] + suffix
                seq += 1
            return {**report.to_dict(), "suggested_name": name, "suggested_id": library_id}
        except LibraryError as exc:
            raise ValueError(str(exc)) from exc

    def import_library_dir(self, body: dict[str, Any]) -> dict[str, Any]:
        """确认入库：复制文件夹或 ZIP 的素材到用户库并登记。"""
        source = str(body.get("source_dir") or "").strip()
        if not source:
            raise ValueError("请选择素材文件夹或 ZIP 素材包")
        req = ImportRequest(
            source_dir=str(Path(source).expanduser()),
            library_id=str(body.get("library_id", "")),
            name=str(body.get("name", "")),
            kind=str(body.get("kind", "")),
            license_spdx=str(body.get("license_spdx", "")),
            author=str(body.get("author", "")),
            source_url=str(body.get("source_url", "")),
            confirm_unknown_license=bool(body.get("confirm_unknown_license", False)),
            include_unclassified=bool(body.get("include_unclassified", False)),
        )
        try:
            with self.state._import_lock:
                if req.library_id == BUNDLED_MUSIC_ID or self.state.libraries.get(req.library_id):
                    raise LibraryError(f"素材库 {req.library_id} 已存在")
                result = import_library(req, self.state.libraries_root)
                self.state.libraries.register(
                    req.library_id, Path(result["dir"]), name=req.name.strip(), kind=req.kind
                )
        except LibraryError as exc:
            raise ValueError(str(exc)) from exc
        return result

    def set_library_enabled(self, library_id: str, enabled: bool) -> dict[str, Any]:
        self.set_libraries_enabled([library_id], enabled)
        return {"library_id": library_id, "enabled": enabled}

    def set_libraries_enabled(self, ids: list[str], enabled: bool) -> dict[str, Any]:
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids):
            raise ValueError("请选择要操作的素材库")
        if not isinstance(enabled, bool):
            raise ValueError("启用状态必须是布尔值")
        with self.state._import_lock:
            if not self.state.libraries.set_enabled_many(ids, enabled):
                raise KeyError("所选素材库不存在或不可修改")
        return {"libraries": ids, "enabled": enabled}

    def remove_library(self, library_id: str) -> dict[str, Any]:
        """只移除登记，不删除磁盘文件（作者的素材不由程序擅自删除）。"""
        with self.state._import_lock:
            if not self.state.libraries.remove(library_id):
                raise KeyError(f"Library not found: {library_id!r}")
        return {"library_id": library_id, "removed": True}

    def set_asset_plan_libraries(self, project_id: str, library_ids: list[str]) -> dict[str, Any]:
        """素材方案：本作品启用哪些素材库（空列表表示不使用全局库）。"""
        known = {row["id"] for row in self.state.libraries.list()}
        chosen = [lid for lid in library_ids if lid in known]
        ws_dir = self.projects._project_dir(project_id)
        work = load_work(ws_dir)
        plan = dict(work.asset_plan)
        plan["libraries"] = chosen
        work.asset_plan = plan
        save_work(ws_dir, work)
        self._sync_workspace_library_dirs(ws_dir, chosen)
        return {"project_id": project_id, "libraries": chosen}

    def _sync_workspace_library_dirs(self, ws_dir: Path, library_ids: list[str]) -> None:
        """把素材方案落到工程 ``n2s.toml`` 的 ``library_dirs``。

        登记过的全局库目录由方案决定；作者手工写入的其他目录原样保留，不会被覆盖。
        """
        toml_path = ws_dir / "n2s.toml"
        if not toml_path.is_file():
            return
        import tomllib

        text = toml_path.read_text(encoding="utf-8")
        data = tomllib.loads(text)
        current = [Path(d) for d in (data.get("assets", {}).get("library_dirs") or [])]
        merged = self.projects.library_dirs_for_plan(ws_dir, current, library_ids)
        line = "library_dirs = " + json.dumps([d.as_posix() for d in merged], ensure_ascii=False)
        if "library_dirs" in data.get("assets", {}):
            new_text = re.sub(r"(?m)^library_dirs\s*=.*$", lambda _m: line, text, count=1)
        else:
            new_text = (
                text.replace("[assets]", "[assets]\n" + line, 1)
                if "[assets]" in text
                else (text.rstrip() + "\n\n[assets]\n" + line + "\n")
            )
        toml_path.write_text(new_text, encoding="utf-8", newline="\n")

    def get_media(self, project_id: str) -> dict[str, Any]:
        """工坊的背景、剧情插画和音乐素材视图。"""
        importance, names, _ = self.portraits._character_info(project_id)
        assets = self.portraits.get_assets(project_id, cast=(importance, names))
        ws_dir = self.projects._project_dir(project_id)
        locations = location_details(self.projects._pack_dir_for(ws_dir))
        plan = load_work(ws_dir).asset_plan
        prompts = plan.get("background_prompts")
        selected, reference, library_ids = background_inventory(ws_dir)
        backgrounds = background_locations(
            assets["items"], {key: row["name"] for key, row in locations.items()}
        )
        neutral = {
            (row["character"], row["variant"] or "default"): row
            for row in assets["by_kind"].get("portrait", [])
            if row["expression"] == "neutral"
        }
        cast = {}
        if assets["by_kind"].get("cg"):
            pkg = load_package(self.projects._pack_dir_for(ws_dir))
            book = Outfits.read(ws_dir)
            removed = portrait_history(ws_dir)[1]
            people = {c.id: c for c in pkg.characters}
            choices = cg_outfits(pkg)
            for cg in assets["by_kind"]["cg"]:
                members = []
                for cid, vid in choices.get(cg["id"], {}).items():
                    if cid not in names or cid not in people:
                        continue
                    if any(c in part for c in ("/", "\\", "..", ":", "\0") for part in (cid, vid)):
                        continue
                    portrait = neutral.get((cid, vid), {})
                    rel = GenTarget(cid, "neutral", vid).rel_file
                    local = (
                        portrait.get("state") != "pinned" and (ws_dir / "generated" / rel).is_file()
                    )
                    packaged = (
                        portrait.get("resolver") not in (None, "", "placeholder")
                        and not portrait.get("fallback_variant")
                        and (rel not in removed or removed[rel] != portrait.get("sha256"))
                    )
                    label = book.root.get(cid, Wardrobe()).label(vid)
                    person = people[cid]
                    custom = read_custom_prompts(ws_dir, cid).get(f"variant:{vid}")
                    appearance = portrait_prompt(
                        person.appearance_anchors,
                        vid,
                        custom or person.variant_prompts.get(vid),
                        label,
                        default_description=person.description or names[cid],
                    )
                    members.append(
                        dict(
                            id=cid,
                            name=names[cid],
                            appearance=appearance,
                            variant=vid,
                            outfit_label=label,
                            ready=local or packaged,
                        )
                    )
                cast[cg["id"]] = members
        illustrations = []
        for asset in assets["items"]:
            kind = asset["kind"]
            if kind not in ("cg", "item"):
                continue
            label = "名场面" if kind == "cg" else "信物"
            illustrations.append(
                dict(
                    location=asset["id"],
                    name=f"{label} · {asset.get('tag') or asset['id']}",
                    description=asset.get("prompt_hint") or "",
                    state=asset["state"],
                    combos=[dict(asset, asset_id=asset["id"])],
                    kind=kind,
                    cast=cast.get(asset["id"], []),
                )
            )
        for row in backgrounds + illustrations:
            location = row["location"]
            row.setdefault("description", locations.get(location, {}).get("description", ""))
            row["prompt"] = (
                str(prompts.get(location, row["description"]))
                if isinstance(prompts, dict)
                else row["description"]
            )
            row["locked"] = all(combo["state"] == "pinned" for combo in row["combos"])
            eligible = [
                combo
                for combo in row["combos"]
                if combo["state"] != "pinned" and combo["asset_id"] not in library_ids
            ]
            row["selected"] = selected.get(location) if eligible else None
            row["needs_image"] = (
                bool(eligible)
                and not row["selected"]
                and f"bg.{location}" not in library_ids
                and all(c["state"] in ("placeholder", "missing") for c in eligible)
            )
            row["is_style_reference"] = location == reference
            if row["selected"]:
                row["pending"] = any(
                    combo.get("sha256") != row["selected"].get("sha256") for combo in eligible
                )
        music = music_tracks(assets["items"])
        if music["sfx"] and (directory := bundled_library_directory(BUNDLED_SFX_ID)):
            try:
                manifest = LibraryManifest.model_validate_json(
                    (directory / "library.json").read_bytes()
                )
                labels = {a.tag: a.tags[0] for a in manifest.assets if a.tags}
                for sound in music["sfx"]:
                    sound["name"] = labels.get(sound["tag"], sound["tag"])
            except (OSError, ValueError):
                pass
        return {
            "project_id": project_id,
            "backgrounds": backgrounds,
            "image_unit_price": self.portraits.estimate_assets(project_id, 1)["unit_price"],
            "illustrations": illustrations,
            "background_reference": reference,
            "style_reference": plan.get("style_reference", {}),
            "visual_style": plan.get("visual_style") or DEFAULT_BACKGROUND_STYLE,
            "music": music,
            "coverage": media_coverage(assets["items"]),
            "unit_note": "背景以地点为单位；时辰由运行时调色，天气由叠加层实现",
        }

    def _media_library_sources(self, ws_dir: Path) -> dict[str, tuple[str, Path]]:
        registered = self.state.libraries.list()
        sources = {
            row["id"]: (row["name"], Path(row["dir"]))
            for row in registered
            if row["enabled"] and row["exists"]
        }
        known = {Path(row["dir"]).resolve() for row in registered if row.get("dir")}
        workspace = load_workspace(ws_dir)
        bundled_music = bundled_music_directory()
        if bundled_music is not None:
            known.add(bundled_music.resolve())
            if workspace.bundled_music:
                sources.setdefault(BUNDLED_MUSIC_ID, ("通用剧情配乐（内置）", bundled_music))
        for library_id, name in (
            (BUNDLED_PORTRAITS_ID, "通用人物立绘"),
            (BUNDLED_SFX_ID, "通用剧情音效"),
            (BUNDLED_BACKGROUNDS_ID, "通用剧情背景"),
        ):
            if directory := bundled_library_directory(library_id):
                known.add(directory.resolve())
                sources[f"builtin:{library_id}"] = (f"{name}（内置）", directory)
        manual = list(workspace.library_dirs or [])
        plugins = self.state.plugins_registry.plugins_dir
        if plugins is not None:
            manual.extend(
                path.parent for path in sorted((plugins / "libraries").glob("*/library.json"))
            )
        for path in manual:
            if (
                path.resolve() in known
                or path.resolve().parent == self.state.libraries_root.resolve()
                or path.resolve() == (ws_dir / "generated").resolve()
                or not path.is_dir()
            ):
                continue
            key = "local_" + hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:16]
            sources[key] = (path.name, path)
        return sources

    def list_library_items(
        self, project_id: str, kind: str, query: str, offset: int
    ) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        rows = []
        for library, (name, directory) in self._media_library_sources(ws_dir).items():
            try:
                report = scan_directory(directory)
            except LibraryError:
                continue
            rows.extend(
                {**row, "library": library, "library_name": name}
                for row in browse_items(report, kind, query)
            )
        return {"items": rows[offset : offset + 50], "total": len(rows)}

    def _global_library_report(self, library: str) -> ScanReport:
        # 大厅允许查看已停用的库，但只能按登记编号或内置白名单取目录。
        if library.startswith("builtin:"):
            key = library.removeprefix("builtin:")
            if key not in (
                BUNDLED_MUSIC_ID,
                BUNDLED_SFX_ID,
                BUNDLED_PORTRAITS_ID,
                BUNDLED_BACKGROUNDS_ID,
            ):
                raise KeyError("找不到该素材库")
            directory = bundled_library_directory(key)
        else:
            row = self.state.libraries.get(library)
            directory = Path(row["dir"]) if row and row.get("dir") else None
        if directory is None or not directory.is_dir():
            raise KeyError("素材库已移动或移除")
        return scan_directory(directory)

    def browse_library(self, library: str, query: str, offset: int) -> dict[str, Any]:
        rows = browse_items(self._global_library_report(library), None, query)
        return {"items": rows[offset : offset + 50], "total": len(rows)}

    def browse_library_tag(
        self, libraries: list[str], tag: str, query: str, offset: int
    ) -> dict[str, Any]:
        if not tag or not libraries:
            raise ValueError("请选择标签和素材库")
        rows = []
        for library in dict.fromkeys(libraries):
            try:
                report = self._global_library_report(library)
            except (KeyError, LibraryError, OSError):
                continue
            rows.extend(
                {**row, "library": library} for row in browse_items(report, None, query, tag=tag)
            )
        return {"items": rows[offset : offset + 50], "total": len(rows)}

    def _get_library_item(
        self, ws_dir: Path | None, library: str, file: str
    ) -> tuple[ScanReport, ScanItem]:
        if ws_dir is None:
            report = self._global_library_report(library)
        else:
            source = self._media_library_sources(ws_dir).get(library)
            if source is None:
                raise KeyError("素材库已移动或停用")
            report = scan_directory(source[1])
        item = next((entry for entry in report.items if entry.rel_file == file), None)
        if item is None or (ws_dir is not None and not item.recognized):
            raise KeyError("找不到该素材")
        return report, item

    def read_library_item(self, project_id: str | None, library: str, file: str) -> bytes:
        ws_dir = self.projects._project_dir(project_id) if project_id is not None else None
        report, item = self._get_library_item(ws_dir, library, file)
        return (Path(report.root) / item.rel_file).read_bytes()

    def select_library_item(self, project_id: str, body: dict[str, Any]) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        if self.state.jobs.active_job_for_project(project_id) is not None:
            raise ValueError("请等当前作品的任务完成后再应用素材")
        library = str(body.get("library", ""))
        report, item = self._get_library_item(ws_dir, library, str(body.get("file", "")))
        kind = str(body.get("kind", ""))
        if item.asset_kind != kind:
            raise ValueError("素材类型与当前选用位置不符")
        locked: set[str] = set()
        if kind == "portrait":
            character = str(body.get("character", ""))
            variant = str(body.get("variant", "default"))
            portrait = next(
                (
                    row
                    for row in self.portraits.get_portraits(project_id)["characters"]
                    if row["id"] == character
                ),
                None,
            )
            if portrait is None or variant not in {row["id"] for row in portrait["variants"]}:
                raise ValueError("找不到该角色造型")
            if (
                item.labels.get("expression", "neutral") != "neutral"
                or Path(item.rel_file).suffix.lower() != ".png"
            ):
                raise ValueError("请选择一张中性 PNG 定妆照")
            entries = select_portraits(
                report,
                item,
                library,
                GenTarget(character, "neutral", variant),
                set(self.portraits._expression_vocab()),
            )
            locked = self.portraits._locked_files(ws_dir)
            for entry, _ in entries:
                target = GenTarget(character, entry["expression"], variant)
                if {target.asset_id, target.key, target.rel_file} & locked:
                    raise ValueError("该造型的定妆照或配套表情已锁定，请先解除素材锁定")
        elif kind == "voice":
            return self._select_voice(ws_dir, report, item, library, body)
        else:
            media = self.portraits.get_assets(project_id)["by_kind"].get(kind, [])
            target = str(body.get("target", ""))
            if kind == "background":
                ids = (
                    [f"bg.{target}"] if any(row.get("location") == target for row in media) else []
                )
            elif kind in ("bgm", "ambient", "sfx"):
                ids = [
                    row["id"]
                    for row in media
                    if row["id"] == target
                    or (kind == "bgm" and (row.get("tag") or row["id"].split(".", 1)[-1]) == target)
                ]
            else:
                ids = []
            if not ids:
                raise ValueError("找不到该作品素材需求")
            if kind in ("bgm", "sfx"):
                ids = list(dict.fromkeys(audio_variant(aid)[0] for aid in ids))
            row, data = selected_entry(report, item, library_id=library, asset_id=ids[0])
            entries = [({**row, "id": asset_id}, data) for asset_id in ids]
        stage_library_selection(ws_dir, entries, locked)
        return {"selected": len(entries), "rebuild": True}

    def list_voice_lines(self, project_id: str, query: str, offset: int) -> dict[str, Any]:
        pack_dir = self.projects._pack_dir_for(self.projects._project_dir(project_id))
        if not (pack_dir / "manifest.json").is_file():
            return {"items": [], "total": 0}
        pack = load_package(pack_dir)
        names = {character.id: character.display_name for character in pack.characters}
        mod = recorded_voice_mod_dir(pack_dir, pack.manifest.package_id)
        voices = self._read_voice_map(mod)
        lines = []
        for scene in pack.scenes.values():
            for block in scene.blocks:
                if block.type != "dialogue":
                    continue
                name = names.get(block.speaker, block.speaker)
                if query.casefold() not in f"{name} {block.text}".casefold():
                    continue
                key = f"{scene.id}:{block.id}"
                lines.append(
                    {"target": key, "speaker": name, "text": block.text, "assigned": key in voices}
                )
        return {"items": lines[offset : offset + 50], "total": len(lines)}

    @staticmethod
    def _read_voice_map(mod: Path) -> dict[str, str]:
        file = mod / "voice_map.json"
        return json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {}

    def _select_voice(
        self, ws_dir: Path, report: ScanReport, item: ScanItem, library: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        pack_dir = self.projects._pack_dir_for(ws_dir)
        pack = load_package(pack_dir)
        key = str(body.get("target", ""))
        scene_id, _, block_id = key.partition(":")
        scene = pack.scenes.get(scene_id)
        if scene is None or not any(
            b.id == block_id and b.type == "dialogue" for b in scene.blocks
        ):
            raise ValueError("找不到要配音的台词")
        mod = recorded_voice_mod_dir(pack_dir, pack.manifest.package_id)
        row, data = selected_entry(report, item, library_id=library, asset_id=key)
        rel = "clips/" + Path(row["file"]).name
        with _recorded_voice_lock:
            clip = mod / rel
            clip.parent.mkdir(parents=True, exist_ok=True)
            clip.write_bytes(data)
            licenses_path = mod / "licenses.json"
            licenses = (
                json.loads(licenses_path.read_text(encoding="utf-8"))
                if licenses_path.is_file()
                else {}
            )
            licenses[rel] = row["license"]
            atomic_write_json(licenses_path, licenses)
            atomic_write_json(
                mod / "mod.json",
                {
                    "id": mod.name,
                    "name": "作品录音",
                    "version": "1.0.0",
                    "target_package_id": pack.manifest.package_id,
                    "priority": 100,
                },
            )
            voices = self._read_voice_map(mod)
            voices[key] = rel
            atomic_write_json(mod / "voice_map.json", voices)
        return {"selected": 1, "rebuild": False}

    def list_plugins(self) -> dict[str, Any]:
        return self.state.plugins_registry.scan()

    def _available_libraries(self) -> dict[str, str]:
        return {
            r["id"]: r["name"] for r in self.state.libraries.list() if r["exists"] and r["enabled"]
        }

    def list_content_packs(self, project_id: str | None = None) -> dict[str, Any]:
        """特效包、改编风格、题材预设；给定作品时标出本作品启用了哪些。"""
        libraries = self._available_libraries()
        scan = self.state.content_packs.scan(set(libraries))
        plan: dict[str, Any] = {}
        references = []
        if project_id:
            ws_dir = self.projects._project_dir(project_id)
            plan = load_work(ws_dir).asset_plan
            references = _style_reference_options(
                ws_dir, self.portraits._character_info(project_id)[1]
            )
        chosen = plan.get("libraries")
        active = {
            "fx": _installed_fx(plan, scan["fx"]),
            "style": str(plan.get("style") or ""),
            "preset": str(plan.get("preset") or ""),
            "libraries": [str(x) for x in chosen] if isinstance(chosen, list) else [],
            "visual_style": str(plan.get("visual_style") or ""),
            "music_preference": str(plan.get("music_preference") or ""),
            "fx_genre": str(plan.get("fx_genre") or ""),
        }
        for row in scan["fx"]:
            if row["id"] == "n2s_stage_fx":
                row["fx_genre"] = plan.get("fx_genre", "")
            row["in_plan"] = (
                row["id"] in active["fx"] if project_id and not row.get("playback_only") else None
            )
        for row in scan["style"]:
            row["in_plan"] = row["id"] == active["style"] if project_id else None
        for row in scan["preset"]:
            row["in_plan"] = row["id"] == active["preset"] if project_id else None
        plugs = self.state.plugins_registry.scan()
        themes: list[dict[str, Any]] = []
        for t in plugs.get("themes", []):
            themes.append(
                {
                    "kind": "theme",
                    "id": str(t.get("id", "")),
                    "name": str(t.get("name", t.get("id", ""))),
                    "version": str(t.get("version", "1.0.0")),
                    "author": str(t.get("author", "")),
                    "license": str(t.get("license", "")),
                    "builtin": bool(t.get("builtin", False)),
                    "valid": bool(t.get("valid", False)),
                    "errors": list(t.get("errors", [])),
                    "warnings": list(t.get("warnings", [])),
                    "appearance": str(t.get("appearance", "dark")),
                    "scope": str(t.get("scope", "both")),
                    "has_script": False,
                    "in_plan": str(t.get("id", "")) == self.state._settings.active_theme,
                }
            )
        tools: list[dict[str, Any]] = []
        for ad in plugs.get("addons", []):
            if ad.get("id") != "exploration_map":
                continue
            tools.append(
                {
                    "kind": "tools",
                    "tool_kind": "addon",
                    "id": str(ad.get("id", "")),
                    "name": "探索底图",
                    "version": str(ad.get("version", "1.0.0")),
                    "author": str(ad.get("author", "")),
                    "description": "游玩时用地图展示探索地点，关闭后使用普通选项。",
                    "valid": bool(ad.get("valid", False)),
                    "errors": list(ad.get("errors", [])),
                    "warnings": list(ad.get("warnings", [])),
                    "has_script": True,
                    "in_plan": None,
                }
            )
            break
        return {
            **scan,
            "theme": themes,
            "tools": tools,
            "active": active if project_id else None,
            "suggested_visual_style": plan.get("suggested_visual_style", ""),
            "style_references": references,
            "style_reference": plan.get("style_reference", {}),
            "library_names": libraries,
            "fx_genres": sorted(load_vocab().effect_genres()),
        }

    def style_preview(self, project_id: str, digest: str) -> bytes | None:
        ws_dir = self.projects._project_dir(project_id)
        entry = load_work(ws_dir).asset_plan.get("style_reference", {})
        if not entry or entry.get("sha256") != digest:
            return None
        return read_style_reference(ws_dir, entry)

    def set_asset_plan_content(self, project_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """作品级启用特效包与改编风格，并写入素材方案。

        - 只接受已通过校验的包；未知或不合规的 id 返回错误，不会被悄悄丢弃；
        - 改编风格同时落成工程根目录的 ``style.json``（构建只读这一个文件，不依赖 ``studio``），
          取消风格则删除该文件，作品回到默认提示词。
        """
        ws_dir = self.projects._project_dir(project_id)
        if {
            "visual_style",
            "style_reference",
        } & body.keys() and self.state.jobs.active_job_for_project(project_id):
            raise ValueError("作品正在生成，请在任务完成后保存画风")
        scan = self.state.content_packs.scan(set(self._available_libraries()))
        valid = {
            kind: {r["id"]: r for r in rows if r["valid"] and not r.get("playback_only")}
            for kind, rows in scan.items()
        }
        work = load_work(ws_dir)
        plan = dict(work.asset_plan)
        skipped: list[str] = []
        libraries = []
        if "preset" in body:
            preset_id = str(body.get("preset") or "")
            if preset_id:
                preset = valid["preset"].get(preset_id)
                if not preset:
                    raise ValueError(f"题材预设不存在或未通过校验：{preset_id}")
                # 只应用预览中列出的可用项，空引用不清空手选内容。
                body = {**preset["settings"], **body}
                libraries = preset["settings"].get("libraries", [])
                skipped = preset["skipped"]
            plan["preset"] = preset_id or None
            work.genre_preset = plan["preset"]
        style_manifest: dict[str, Any] | None = None
        style_touched = False
        if "fx" in body:
            raw_fx = body.get("fx")
            if not isinstance(raw_fx, list):
                raise ValueError("fx 必须是列表")
            chosen_fx = [str(x) for x in raw_fx]
            bad = [x for x in chosen_fx if x not in valid["fx"]]
            if bad:
                raise ValueError("特效包不存在或未通过校验：" + "、".join(bad))
            plan["fx"] = list(dict.fromkeys(chosen_fx))
        plan.update(plan_preferences(body))
        if "style" in body:
            style_id = str(body.get("style") or "")
            style_touched = True
            if style_id:
                if style_id not in valid["style"]:
                    raise ValueError(f"改编风格不存在或未通过校验：{style_id}")
                style_manifest = self.state.content_packs.style_manifest(style_id)
                if style_manifest is None:
                    raise ValueError(f"改编风格不存在或未通过校验：{style_id}")
            plan["style"] = style_id or None
        if libraries:
            plan["libraries"] = libraries
            self._sync_workspace_library_dirs(ws_dir, libraries)
        if "style_reference" in body:
            plan["style_reference"] = save_style_reference(ws_dir, body["style_reference"])
        if style_touched:
            style_path = ws_dir / "style.json"
            if style_manifest is not None:
                atomic_write_json(style_path, style_manifest)
            elif style_path.is_file():
                style_path.unlink()
        work.asset_plan = plan
        save_work(ws_dir, work)
        return {
            "project_id": project_id,
            "fx": plan.get("fx", []),
            "style": plan.get("style"),
            "preset": plan.get("preset"),
            "visual_style": plan.get("visual_style", ""),
            "style_reference": plan.get("style_reference", {}),
            "libraries": plan.get("libraries", []),
            "skipped": skipped,
        }

    def apply_preset(self, project_id: str, preset_id: str) -> dict[str, Any]:
        if not preset_id:
            raise ValueError("请选择题材预设")
        return self.set_asset_plan_content(project_id, {"preset": preset_id})

    def _bundle_asset_plan(self, project_id: str, pack_dir: Path) -> dict[str, Any] | None:
        """把素材方案写进故事包副本的 ``manifest.extensions.asset_plan``，保证别人打开时一致。

        粒子预设和逐帧贴图随故事包导出，本地素材库与风格只记录 id。
        """
        plan = load_work(self.projects._project_dir(project_id)).asset_plan
        if not isinstance(plan, dict) or not plan:
            return None
        fx_ids = (
            _installed_fx(plan, self.state.content_packs.scan()["fx"]) if plan.get("fx") else []
        )
        pkg = load_package(pack_dir)
        used = set()
        for scene in pkg.scenes.values():
            for block in scene.blocks:
                if isinstance(block, EffectBlock):
                    used.add(block.effect)
                elif isinstance(block, ChoiceBlock):
                    for option in block.options:
                        used.update(b.effect for b in option.blocks if isinstance(b, EffectBlock))
        presets: dict[str, Any] = {}
        for fx_id in fx_ids:
            presets.update(self.state.content_packs.fx_presets(fx_id))
        bundled: dict[str, Any] = {
            "libraries": [str(x) for x in plan.get("libraries", [])]
            if isinstance(plan.get("libraries"), list)
            else [],
            "fx": fx_ids,
            "style": plan.get("style") or None,
            "preset": plan.get("preset") or None,
            "particle_presets": {name: spec for name, spec in presets.items() if name in used},
        }
        flipbooks = self.state.content_packs.bundle_flipbooks(fx_ids, pack_dir, used)
        if flipbooks:
            bundled["flipbooks"] = flipbooks
        pkg.manifest.extensions["asset_plan"] = bundled
        atomic_write_json(pack_dir / "manifest.json", pkg.manifest)
        return bundled

    def player_shell(self) -> Path | None:
        configured = self.state._settings.player_executable
        shell = Path(sys.executable).with_name("Novel2StagePlayer.exe")
        portable = shell.parent.parent / "Novel2StageStudio.exe"
        if configured:
            shell = Path(configured).expanduser().resolve()
        elif shell.parent.name == "engine" and portable.is_file():
            if not portable.with_suffix(".pck").is_file():
                return None
            shell = portable
        elif not shell.is_file():
            built = Path(__file__).resolve().parents[4] / "runtimes/godot-player/build/windows"
            shell = built / shell.name
        return shell if shell.is_file() else None

    def export_standalone(self, project_id: str, req: ExportStandaloneRequest) -> dict[str, Any]:
        ws_dir = self.projects._project_dir(project_id)
        if self.state.jobs.active_job_for_project(project_id) is not None:
            raise ValueError("作品正在生成或更新，请完成后再导出")
        ws = load_workspace(ws_dir)
        if not (ws.default_pack_dir / "manifest.json").is_file():
            raise ValueError(f"Project {project_id!r} has not built a StoryPackage yet")

        shell = self.player_shell()
        legacy = req.targets is None and not req.public
        targets = req.targets or {"storypack", "web", "windows"}
        if "windows" in targets and not shell and not legacy:
            raise ValueError("未找到 Windows 播放器，请在设置中配置播放器路径或取消勾选 Windows")
        if "windows" in targets and shell:
            check_windows_shell(shell)
        name = _release_name(ws.title)
        parent = self.state.workspace_root / "exports"
        if req.out_dir:
            parent = Path(req.out_dir).expanduser().resolve()
        elif legacy:
            parent /= name
        if parent.resolve().is_relative_to(ws.default_pack_dir.resolve()):
            raise ValueError("请选择故事包目录以外的导出位置")
        parent.mkdir(parents=True, exist_ok=True)

        import tomllib

        toml_data = (
            tomllib.loads((ws_dir / "n2s.toml").read_text(encoding="utf-8"))
            if (ws_dir / "n2s.toml").is_file()
            else {}
        )
        chosen_theme = req.theme_id or toml_data.get("project", {}).get("ui_theme")

        # Build the entire release before exposing it. Old API clients expect a flat layout.
        with tempfile.TemporaryDirectory(prefix="n2s_export_", dir=parent) as tmp_root:
            staged_pack = Path(tmp_root) / "pack"
            output = parent if legacy else Path(tmp_root) / "release"
            output.mkdir(exist_ok=True)
            shutil.copytree(ws.default_pack_dir, staged_pack, symlinks=True)
            if req.source_rights in ("original", "authorized"):
                # This declaration applies to the staged copy only, never the editable project.
                manifest = load_package(staged_pack).manifest
                manifest.source_license = SourceLicenseInfo(
                    spdx="LicenseRef-N2S-Original"
                    if req.source_rights == "original"
                    else "LicenseRef-Authorized",
                    note="创作者确认有权改编并分发作品所含正文和原文回看。",
                )
                atomic_write_json(staged_pack / "manifest.json", manifest)
            bundled_theme = None
            if chosen_theme:
                bundled_theme = self.state.plugins_registry.bundle_theme_into_pack_dir(
                    str(chosen_theme), staged_pack
                )
            bundled_plan = self._bundle_asset_plan(project_id, staged_pack)
            archive = pack_storypack(
                staged_pack, Path(tmp_root) / "game.storypack", public=req.public
            )
            desktop = None
            exe = None
            if "windows" in targets and shell:
                desktop = output if legacy else output / "windows"
                desktop.mkdir(exist_ok=True)
                stem = (req.executable_name or "").strip()
                if stem.lower().endswith(".exe"):
                    stem = stem[:-4]
                stem = _release_name(stem or name)
                exe = desktop / f"{stem}{shell.suffix or '.exe'}"
                shutil.copy2(shell, exe)
                if shell.with_suffix(".pck").is_file():
                    shutil.copy2(shell.with_suffix(".pck"), desktop / f"{stem}.pck")
                shutil.copy2(archive, desktop / archive.name)
                if not legacy:
                    write_delivery_hashes(desktop)

            story = None
            if "storypack" in targets:
                story = output / archive.name
                if desktop != output:
                    shutil.copy2(archive, story)
            web = None
            if "web" in targets:
                web = export_static_player(
                    archive,
                    output,
                    cover=None if legacy else ws_dir / "cover.png",
                    desktop=None if legacy else desktop,
                )
            target_dir = parent
            if not legacy:
                target_dir = parent / name
                number = 2
                while target_dir.exists():
                    target_dir = parent / f"{name} ({number})"
                    number += 1
                output.rename(target_dir)

        def published(path: Path | None) -> str | None:
            return str(target_dir / path.relative_to(output)) if path else None

        return {
            "project_id": project_id,
            "export_dir": str(target_dir),
            "storypack_path": published(story),
            "web_path": published(web),
            "executable_path": published(exe),
            "bundled_theme": bundled_theme["id"] if isinstance(bundled_theme, dict) else None,
            "bundled_plan": bundled_plan,
        }
