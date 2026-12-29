"""Read-only plugin checks using the same registries as Studio."""

from pathlib import Path

from n2s.core.io import file_sha256
from n2s.core.validation.assets import restricted_license
from n2s.core.validation.context import ValidationReport
from n2s.studio.content_packs import ContentPackRegistry
from n2s.studio.library import LibraryError, item_license, scan_directory
from n2s.studio.plugins import PluginRegistry

_EXTENSIONS = ("themes", "addons", "studio_tools")
PLUGIN_DIRS = ("libraries", "fx", "styles", "presets", *_EXTENSIONS)


def _check_library(
    folder: Path, report: ValidationReport, *, strict: bool, public: bool
) -> str | None:
    path = str(folder / "library.json")
    try:
        scan = scan_directory(folder)
    except (OSError, LibraryError) as exc:
        report.add_issue("error", "LIBRARY_MANIFEST", path, "/", str(exc))
        return None
    data = scan.manifest
    if not scan.has_manifest or not data.assets or not scan.items or scan.truncated:
        report.add_issue("error", "LIBRARY_MANIFEST", path, "/", "素材清单缺失、为空或超过扫描上限")
        return None
    found = {item.rel_file for item in scan.items}
    if len(scan.declarations) != len(data.assets):
        report.add_issue("error", "LIBRARY_FILE", path, "/", "素材路径不安全或重复")
    if strict and (extra := found - scan.declarations.keys()):
        report.add_issue("error", "LIBRARY_FILE", path, "/", f"素材未列入清单 {sorted(extra)}")
    seen = set()
    for i, item in enumerate(data.assets):
        pointer = f"/assets/{i}"
        name = item.file
        if name not in found or name.casefold() in seen:
            report.add_issue(
                "error", "LIBRARY_FILE", path, pointer, f"素材缺失、重复或不可用 · {name}"
            )
            continue
        seen.add(name.casefold())
        if strict and file_sha256(folder / name) != item.sha256:
            report.add_issue(
                "error", "LIBRARY_HASH", path, pointer, f"缺少或不匹配的 SHA-256 · {name}"
            )
        if item.license_ref and item.license_ref not in data.licenses:
            report.add_issue(
                "error",
                "LIBRARY_LICENSE_REF",
                path,
                pointer,
                f"无法解析授权引用 {item.license_ref}",
            )
    if any(
        not (lic := item_license(scan, name))
        or restricted_license(lic.spdx)
        or (public and not lic.confirmed_by_user)
        for name in found
    ):
        report.add_issue(
            "error" if public else "warning", "LIBRARY_LICENSE", path, "/", "素材许可待确认"
        )
    return data.library.id if data.library and data.library.id else folder.name


def validate_plugins(root: Path, *, strict: bool, public: bool) -> ValidationReport:
    report = ValidationReport(ok=False)
    if (root / "library.json").is_file():
        _check_library(root, report, strict=strict, public=public)
    else:
        libraries = set()
        folders = set()
        for category in PLUGIN_DIRS:
            parent = root / category
            if not parent.is_dir():
                continue
            if parent.resolve().parent != root.resolve():
                report.add_issue("error", "CONTENT_PATH", str(parent), "/", "内容目录越界")
                return report
            for folder in sorted(parent.iterdir()):
                if not folder.is_dir() or folder.name.startswith("."):
                    continue
                if folder.resolve().parent != parent.resolve():
                    report.add_issue("error", "CONTENT_PATH", str(folder), "/", "内容包目录越界")
                    return report
                if category in _EXTENSIONS:
                    continue
                if category != "libraries":
                    folders.add(folder.resolve())
                    continue
                key = _check_library(folder, report, strict=strict, public=public)
                if key in libraries:
                    report.add_issue("error", "LIBRARY_ID", str(folder), "/", "素材库 ID 重复")
                if key:
                    libraries.add(key)
        has_plugins = False
        if any((root / kind).is_dir() for kind in _EXTENSIONS):
            registry = PluginRegistry(root).scan()
            for kind in _EXTENSIONS:
                for row in registry[kind]:
                    if row.get("builtin"):
                        continue
                    has_plugins = True
                    if not row["valid"]:
                        report.add_issue(
                            "error",
                            "PLUGIN_INVALID",
                            f"{kind}/{row.get('id', '')}",
                            "/",
                            "、".join(row.get("errors", [])) or "入口无效",
                        )
        if not (folders or libraries or has_plugins or report.issues):
            report.add_issue("error", "CONTENT_EMPTY", str(root), "/", "没有可校验的内容包")
        for rows in ContentPackRegistry(root).scan(libraries).values():
            for row in rows:
                if row["builtin"]:
                    continue
                path = row["dir"]
                folders.discard(Path(path).resolve())
                for error in row["errors"]:
                    report.add_issue("error", "CONTENT_INVALID", path, "/", error)
                for warning in row["warnings"]:
                    report.add_issue(
                        "error" if strict else "warning", "CONTENT_WARNING", path, "/", warning
                    )
                if public and restricted_license(row["license"]):
                    report.add_issue("error", "CONTENT_LICENSE", path, "/", "缺少公开授权声明")
        for folder in sorted(folders):
            report.add_issue(
                "error", "CONTENT_ID", str(folder), "/", "内容包 ID 重复或被内置包遮蔽"
            )
    report.ok = not any(issue.level == "error" for issue in report.issues)
    return report
