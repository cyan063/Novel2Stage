"""客户端三级美化主题与插件发现及安全校验（设计文档 6.9.10、6.15 节）。"""

import importlib.util
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from n2s.core.io import atomic_write_json
from n2s.core.loader import is_safe_relative_posix_path, load_package
from n2s.core.theme import resolve_theme, theme_asset_refs, validate_theme
from n2s.studio.content_packs import ContentPackRegistry
from n2s.studio.models import FXPackManifest, StudioToolManifest, ThemeManifest

BUILTIN_THEMES_DIR = Path(__file__).resolve().parents[3] / "runtimes" / "godot-player" / "themes"

SAFE_DATA_ASSET_EXTS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".ttf", ".otf", ".ogg", ".wav", ".mp3"}
)

BUILTIN_DEFAULT_THEME = ThemeManifest(
    id="default_ink_dark",
    name="墨韵鎏金（内置默认）",
    version="2.0.0",
    author="Novel2Stage",
    license="Apache-2.0",
    scope="both",
    appearance="dark",
    colors={
        "bg_primary": "#0D121B",
        "bg_panel": "#151B27",
        "bg_elevated": "#1E2636",
        "text_primary": "#F1F5F9",
        "text_muted": "#94A3B8",
        "accent": "#E6B46A",
        "accent_hover": "#F2CB8E",
        "border": "#34405A",
        "dialogue_bg": "#0B0F17E8",
    },
    metrics={"corner_radius": 8, "dialogue_opacity": 0.91, "font_size_dialogue": 28},
)


def _validate_asset_map(base_dir: Path, mapping: dict[str, str]) -> list[str]:
    errors: list[str] = []
    for key, rel in mapping.items():
        if not is_safe_relative_posix_path(rel):
            errors.append(f"{key}: unsafe path {rel!r}")
            continue
        ext = Path(rel).suffix.lower()
        if ext not in SAFE_DATA_ASSET_EXTS:
            errors.append(f"{key}: disallowed asset extension {ext!r} ({rel})")
            continue
        if not (base_dir / rel).is_file():
            errors.append(f"{key}: missing file {rel!r}")
    return errors


class PluginRegistry:
    """扫描并校验本地 ``plugins/{themes,fx,addons}`` 目录。"""

    def __init__(self, plugins_dir: Path | None = None) -> None:
        self.plugins_dir = plugins_dir

    def scan(self) -> dict[str, Any]:
        themes: list[dict[str, Any]] = [
            {**BUILTIN_DEFAULT_THEME.model_dump(mode="json"), "builtin": True, "valid": True}
        ]
        fx_packs = ContentPackRegistry(None).scan()["fx"]
        addons: list[dict[str, Any]] = []

        self._scan_themes(themes)

        if self.plugins_dir and self.plugins_dir.is_dir():
            fx_root = self.plugins_dir / "fx"
            if fx_root.is_dir():
                for sub in sorted(p for p in fx_root.iterdir() if p.is_dir()):
                    fx_file = sub / "fx.json"
                    if not fx_file.is_file():
                        continue
                    try:
                        fm = FXPackManifest.model_validate_json(fx_file.read_text(encoding="utf-8"))
                        if any(fm.id == pack["id"] for pack in fx_packs):
                            continue
                        errs = _validate_asset_map(sub, fm.transition_masks)
                        fx_packs.append(
                            {**fm.model_dump(mode="json"), "valid": not errs, "errors": errs}
                        )
                    except Exception as exc:
                        fx_packs.append({"id": sub.name, "valid": False, "errors": [str(exc)]})

            addons_root = self.plugins_dir / "addons"
            if addons_root.is_dir():
                for sub in sorted(p for p in addons_root.iterdir() if p.is_dir()):
                    af = sub / "addon.json"
                    if af.is_file():
                        try:
                            ad_data = json.loads(af.read_text(encoding="utf-8"))
                            entry_ok = (
                                is_safe_relative_posix_path(str(ad_data.get("entry", "")))
                                and (sub / str(ad_data.get("entry", ""))).is_file()
                            )
                            addons.append({**ad_data, "valid": entry_ok, "trusted_local": True})
                        except Exception as exc:
                            addons.append({"id": sub.name, "valid": False, "errors": [str(exc)]})
                for pck in sorted(addons_root.glob("*.pck")):
                    addons.append(
                        {"id": pck.stem, "file": pck.name, "valid": True, "trusted_local": True}
                    )

        studio_tools: list[dict[str, Any]] = []
        mods_list: list[dict[str, Any]] = []
        if self.plugins_dir and self.plugins_dir.is_dir():
            tools_root = self.plugins_dir / "studio_tools"
            if tools_root.is_dir():
                for sub in sorted(p for p in tools_root.iterdir() if p.is_dir()):
                    tf = sub / "tool.json"
                    if not tf.is_file():
                        continue
                    try:
                        tm_tool = StudioToolManifest.model_validate_json(
                            tf.read_text(encoding="utf-8")
                        )
                        entry_ok = (
                            is_safe_relative_posix_path(tm_tool.entry)
                            and (sub / tm_tool.entry).is_file()
                        )
                        studio_tools.append(
                            {
                                **tm_tool.model_dump(mode="json"),
                                "valid": entry_ok,
                                "dir": str(sub.resolve()),
                            }
                        )
                    except Exception as exc:
                        studio_tools.append({"id": sub.name, "valid": False, "errors": [str(exc)]})

            repo_mods = self.plugins_dir.parent / "mods"
            if repo_mods.is_dir():
                for sub in sorted(p for p in repo_mods.iterdir() if p.is_dir()):
                    mf = sub / "mod.json"
                    if mf.is_file():
                        try:
                            md = json.loads(mf.read_text(encoding="utf-8"))
                            mods_list.append({**md, "valid": True, "path": str(sub.resolve())})
                        except Exception as exc:
                            mods_list.append({"id": sub.name, "valid": False, "errors": [str(exc)]})

        return {
            "themes": themes,
            "fx_packs": fx_packs,
            "addons": addons,
            "studio_tools": studio_tools,
            "mods": mods_list,
        }

    def _theme_roots(self) -> list[tuple[Path, bool]]:
        roots: list[tuple[Path, bool]] = []
        if BUILTIN_THEMES_DIR.is_dir():
            roots.append((BUILTIN_THEMES_DIR, True))
        if self.plugins_dir and (self.plugins_dir / "themes").is_dir():
            roots.append((self.plugins_dir / "themes", False))
        return roots

    def _theme_dirs_by_id(self) -> dict[str, Path]:
        """``id`` → 主题目录；社区目录覆盖内置目录。"""
        found: dict[str, Path] = {}
        for root, _builtin in self._theme_roots():
            for sub in sorted(p for p in root.iterdir() if p.is_dir()):
                manifest_file = sub / "theme.json"
                if not manifest_file.is_file():
                    continue
                try:
                    raw = json.loads(manifest_file.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if isinstance(raw, dict):
                    found[str(raw.get("id", sub.name))] = sub
        return found

    def resolve_saved_theme_id(self, theme_id: str) -> str:
        """旧设置和工程可以继续打开，也允许用户自行安装同名主题。"""
        if theme_id == "pixel_retro" and theme_id not in self._theme_dirs_by_id():
            return BUILTIN_DEFAULT_THEME.id
        return theme_id

    def _scan_themes(self, themes: list[dict[str, Any]]) -> None:
        """扫描内置与社区主题；同 ``id`` 时社区目录覆盖内置目录。"""
        by_id: dict[str, dict[str, Any]] = {t["id"]: t for t in themes}
        raw_themes: list[tuple[Path, dict[str, Any], bool]] = []
        known_ids = {BUILTIN_DEFAULT_THEME.id}
        for root, builtin in self._theme_roots():
            for sub in sorted(p for p in root.iterdir() if p.is_dir()):
                manifest_file = sub / "theme.json"
                if not manifest_file.is_file():
                    continue
                try:
                    raw = json.loads(manifest_file.read_text(encoding="utf-8"))
                except Exception as exc:
                    by_id[sub.name] = {"id": sub.name, "valid": False, "errors": [str(exc)]}
                    continue
                if isinstance(raw, dict):
                    raw_themes.append((sub, raw, builtin))
                    known_ids.add(str(raw.get("id", sub.name)))
        for sub, raw, builtin in raw_themes:
            report = validate_theme(raw, sub, known_ids=known_ids)
            theme_id = str(raw.get("id", sub.name))
            by_id[theme_id] = {
                "id": theme_id,
                "name": raw.get("name", sub.name),
                "version": raw.get("version", "1.0.0"),
                "author": raw.get("author", ""),
                "license": raw.get("license", ""),
                "description": raw.get("description", ""),
                "scope": raw.get("scope", "both"),
                "extends": raw.get("extends"),
                "builtin": builtin,
                "valid": report.ok,
                "errors": report.errors,
                "warnings": report.warnings,
                "dir": str(sub.resolve()),
            }
        themes[:] = list(by_id.values())

    def load_studio_tool_runner(
        self, tool_id: str
    ) -> Callable[[Path, dict[str, Any], Callable[[dict[str, Any]], None]], dict[str, Any]]:
        if not self.plugins_dir or "/" in tool_id or "\\" in tool_id or ".." in tool_id:
            raise KeyError(f"Studio tool not found: {tool_id!r}")
        tool_dir = (self.plugins_dir / "studio_tools" / tool_id).resolve()
        manifest_file = tool_dir / "tool.json"
        if not manifest_file.is_file():
            raise KeyError(f"Studio tool not found: {tool_id!r}")
        tm = StudioToolManifest.model_validate_json(manifest_file.read_text(encoding="utf-8"))
        if not is_safe_relative_posix_path(tm.entry):
            raise ValueError(f"Unsafe tool entry path: {tm.entry!r}")
        entry_py = (tool_dir / tm.entry).resolve()
        if not entry_py.is_file() or tool_dir not in entry_py.parents:
            raise FileNotFoundError(f"Tool entry script missing: {entry_py}")
        spec = importlib.util.spec_from_file_location(f"n2s_studio_tool_{tool_id}", entry_py)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Cannot load studio tool module: {entry_py}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        runner = getattr(module, "run_tool", None)
        if not callable(runner):
            raise ValueError(f"Tool {tool_id!r} must define callable run_tool(...)")
        return runner

    def bundle_theme_into_pack_dir(self, theme_id: str, pack_dir: Path) -> dict[str, Any]:
        """将选定 L1 主题的纯数据资源安全封入故事包副本并更新 ``manifest.extensions.ui_theme``。"""
        theme_id = self.resolve_saved_theme_id(theme_id)
        pkg = load_package(pack_dir)
        if theme_id == BUILTIN_DEFAULT_THEME.id:
            pkg.manifest.extensions["ui_theme"] = BUILTIN_DEFAULT_THEME.model_dump(mode="json")
            atomic_write_json(pack_dir / "manifest.json", pkg.manifest)
            return pkg.manifest.extensions["ui_theme"]

        theme_dirs = self._theme_dirs_by_id()
        theme_dir = theme_dirs.get(theme_id)
        if theme_dir is None:
            raise ValueError(f"Theme {theme_id!r} not found")
        raw = json.loads((theme_dir / "theme.json").read_text(encoding="utf-8"))
        known_ids = {BUILTIN_DEFAULT_THEME.id, *theme_dirs}
        report = validate_theme(raw, theme_dir, known_ids=known_ids)
        if not report.ok:
            raise ValueError(f"Invalid theme {theme_id!r}: {'; '.join(report.errors)}")

        def lookup(parent_id: str) -> tuple[dict[str, Any], Path | None] | None:
            parent_dir = theme_dirs.get(parent_id)
            if parent_dir is None:
                if parent_id == BUILTIN_DEFAULT_THEME.id:
                    return BUILTIN_DEFAULT_THEME.model_dump(mode="json"), None
                return None
            parent_raw = json.loads((parent_dir / "theme.json").read_text(encoding="utf-8"))
            parent_report = validate_theme(parent_raw, parent_dir, known_ids=known_ids)
            if not parent_report.ok:
                raise ValueError(
                    f"Invalid parent theme {parent_id!r}: {'; '.join(parent_report.errors)}"
                )
            return parent_raw, parent_dir

        merged, _warnings = resolve_theme(raw, lookup, theme_dir)
        owner_dirs = [theme_dir.resolve(), *(p.resolve() for p in theme_dirs.values())]
        dest_root = pack_dir / "assets" / "ui_theme" / theme_id
        resolved_sections: dict[str, dict[str, str]] = {"assets": {}, "icons": {}, "fonts": {}}
        for section, key, abs_path in theme_asset_refs(merged):
            src_file = Path(abs_path)
            if not src_file.is_file():
                raise ValueError(
                    f"Theme {theme_id!r}: missing file for {section}.{key}: {abs_path}"
                )
            owner_dir = next((d for d in owner_dirs if d in src_file.parents), src_file.parent)
            dst_file = dest_root / src_file.relative_to(owner_dir)
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            resolved_sections[section][key] = dst_file.relative_to(pack_dir).as_posix()

        payload = dict(merged)
        for section, mapping in resolved_sections.items():
            if mapping:
                payload[section] = {**payload.get(section, {}), **mapping}
        payload.pop("extends_chain", None)
        pkg.manifest.extensions["ui_theme"] = payload
        atomic_write_json(pack_dir / "manifest.json", pkg.manifest)
        return payload
