"""Validate packaged asset paths, content and license provenance."""

import hashlib
from collections import Counter
from pathlib import Path
from typing import Literal

from n2s.core.loader import (
    PackageLoadError,
    _PackageReader,
    is_safe_relative_posix_path,
)
from n2s.core.models import StoryPackage
from n2s.core.theme import SAFE_THEME_ASSET_EXTS, theme_asset_refs
from n2s.core.validation.context import ValidationReport

ALLOWED_ASSET_EXTENSIONS: dict[str, set[str]] = {
    "portrait": {".png", ".jpg", ".jpeg", ".webp"},
    "background": {".png", ".jpg", ".jpeg", ".webp"},
    "item": {".png", ".jpg", ".jpeg", ".webp"},
    "cg": {".png", ".jpg", ".jpeg", ".webp"},
    "cover": {".png", ".jpg", ".jpeg", ".webp"},
    "bgm": {".ogg", ".mp3", ".wav"},
    "ambient": {".ogg", ".mp3", ".wav"},
    "sfx": {".ogg", ".mp3", ".wav"},
    "font": {".ttf", ".otf"},
}


def playback_media(pkg: StoryPackage) -> set[str]:
    """Only referenced media, including theme files and external effect sheets."""
    media = {asset.file for asset in pkg.assets}
    extensions = pkg.manifest.extensions
    theme = extensions.get("ui_theme", {})
    plan = extensions.get("asset_plan", {})
    if not isinstance(theme, dict) or not isinstance(plan, dict):
        raise ValueError("无效的主题或素材方案")
    media.update(path for _, _, path in theme_asset_refs(theme))
    sheets = plan.get("flipbooks", {})
    if not isinstance(sheets, dict):
        raise ValueError("无效的特效贴图配置")
    for sheet in sheets.values():
        name = sheet.get("file") if isinstance(sheet, dict) else None
        if not isinstance(name, str) or not name.endswith(".png"):
            raise ValueError("缺少特效贴图路径")
        media.add(name)
    for name in media:
        if (
            not is_safe_relative_posix_path(name)
            or ":" in name
            or not name.startswith("assets/")
            or Path(name).suffix.lower() not in SAFE_THEME_ASSET_EXTS
        ):
            raise ValueError(f"无效的播放素材路径：{name}")
    return media


def _check_playback_files(
    pkg: StoryPackage,
    reader: _PackageReader,
    report: ValidationReport,
    *,
    public: bool,
    staged: _PackageReader | None,
) -> dict[str, str]:
    names = reader.archive_files()
    if names is not None and public and pkg.manifest.visibility != "public":
        report.add_issue(
            "error",
            "PRIVATE_PACKAGE",
            "manifest.json",
            "/visibility",
            "这是个人试玩包。请核实授权后从工程选择公开发行并重新导出。",
        )
    files = pkg.manifest.files
    try:
        media = playback_media(pkg)
    except ValueError as error:
        report.add_issue("error", "PATH_UNSAFE", "manifest.json", "/extensions", str(error))
        return {}
    documents = {
        "manifest.json",
        "licenses/assets.json",
        files.characters,
        files.locations,
        files.assets,
        files.chapters,
        *(f"{files.scenes.rstrip('/')}/{sid}.json" for sid in pkg.scenes),
    }
    # Regular assets have their own checks and JSON pointers below.
    for name in sorted(media - {asset.file for asset in pkg.assets}):
        if not reader.exists(name):
            report.add_issue("error", "ASSET_MISSING", name, "/", f"缺少播放素材：{name}")
    if names is None:
        total = 0
        for name in sorted(documents | media):
            source = staged if staged and staged.exists(name) else reader
            if source.exists(name):
                total += source.file_size(name)
                if total > reader.max_unpacked_bytes:
                    raise PackageLoadError(name, "播放文件总大小超出限制", "ASSET_SIZE_EXCEEDED")
        return {}

    index = "provenance/hashes.json"
    if public:
        for name in sorted(names - documents - media - {index}):
            report.add_issue(
                "error",
                "PRIVATE_FILE",
                name,
                "/",
                f"请从工程重新导出，发行包包含非播放文件：{name}",
            )
    if index not in names:
        # Earlier private previews could be plain ZIPs of editable directories.
        if public:
            report.add_issue("error", "HASH_MANIFEST_MISSING", index, "/", "发行包缺少哈希清单")
        return {}
    manifest = reader.read_json(index)
    hashes = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(hashes, dict) or set(hashes) != names - {index}:
        report.add_issue(
            "error", "HASH_MANIFEST_INVALID", index, "/files", "哈希清单与包内文件不一致"
        )
        return {}
    actual = {}
    for name in sorted(hashes):
        actual[name] = hashlib.sha256(reader.read_bytes(name)).hexdigest()
        if hashes[name] != actual[name]:
            report.add_issue(
                "error", "FILE_HASH_MISMATCH", name, "/", "文件 SHA-256 与哈希清单不一致"
            )
    return actual


def restricted_license(spdx: str) -> bool:
    return spdx.strip().casefold() in {
        "",
        "unknown",
        "none",
        "noassertion",
        "private",
        "licenseref-private",
        "licenseref-unknown",
        "proprietary-eval",
    }


def check_assets(
    pkg: StoryPackage,
    report: ValidationReport,
    *,
    strict: bool,
    public: bool,
    staged_assets: Path | None = None,
    max_unpacked_bytes: int,
    max_file_bytes: int,
) -> None:
    is_public = public or (pkg.manifest.visibility == "public")
    if is_public:
        theme = pkg.manifest.extensions.get("ui_theme")
        if isinstance(theme, dict) and theme_asset_refs(theme):
            license_id = theme.get("license")
            if not isinstance(license_id, str) or restricted_license(license_id):
                report.add_issue(
                    "error",
                    "LICENSE_MISSING",
                    "manifest.json",
                    "/extensions/ui_theme/license",
                    "自定义主题含字体、图片或音频，请先核实并声明主题素材许可。",
                )
        plan = pkg.manifest.extensions.get("asset_plan")
        sheets = plan.get("flipbooks") if isinstance(plan, dict) else None
        if isinstance(sheets, dict):
            for name, sheet in sheets.items():
                license_id = sheet.get("license") if isinstance(sheet, dict) else None
                if not isinstance(license_id, str) or restricted_license(license_id):
                    report.add_issue(
                        "error",
                        "LICENSE_MISSING",
                        "manifest.json",
                        f"/extensions/asset_plan/flipbooks/{name}/license",
                        f"特效贴图 {name} 缺少公开发行许可，请核实特效包许可或更换素材。",
                    )
    lic_level: Literal["error", "warning"] = "error" if is_public else "warning"

    src_spdx = pkg.manifest.source_license.spdx.strip()
    if restricted_license(src_spdx):
        report.add_issue(
            lic_level,
            "LICENSE_MISSING",
            "manifest.json",
            "/source_license/spdx",
            f"原著许可 {src_spdx!r} 未允许公开发行，请核实原著改编和分发授权。",
        )

    reader: _PackageReader | None = None
    if pkg.root is not None and pkg.root.exists():
        reader = _PackageReader(
            pkg.root, max_unpacked_bytes=max_unpacked_bytes, max_file_bytes=max_file_bytes
        )

    staged = None
    try:
        if staged_assets is not None:
            staged = _PackageReader(
                staged_assets, max_unpacked_bytes=max_unpacked_bytes, max_file_bytes=max_file_bytes
            )
        digests = {}
        if reader and (strict or is_public):
            digests = _check_playback_files(pkg, reader, report, public=is_public, staged=staged)
        counts = Counter(asset.license_ref for asset in pkg.assets)
        checked: set[str] = set()
        for idx, asset in enumerate(pkg.assets):
            a_ptr = f"/assets/{idx}"
            if not is_safe_relative_posix_path(asset.file):
                report.add_issue(
                    "error",
                    "PATH_UNSAFE",
                    pkg.manifest.files.assets,
                    f"{a_ptr}/file",
                    f"Unsafe asset file path: {asset.file!r}",
                )
                continue

            ext = Path(asset.file).suffix.lower()
            allowed_exts = ALLOWED_ASSET_EXTENSIONS.get(asset.kind, set())
            if ext not in allowed_exts:
                report.add_issue(
                    "error",
                    "ASSET_TYPE_FORBIDDEN",
                    pkg.manifest.files.assets,
                    f"{a_ptr}/file",
                    f"Asset {asset.id} has forbidden extension {ext!r} for kind {asset.kind!r}",
                )

            if not asset.license_ref:
                report.add_issue(
                    lic_level,
                    "LICENSE_MISSING",
                    pkg.manifest.files.assets,
                    f"{a_ptr}/license_ref",
                    f"Asset {asset.id} has empty license_ref",
                )
            elif asset.license_ref not in pkg.licenses:
                report.add_issue(
                    "error",
                    "REF_UNKNOWN_LICENSE",
                    pkg.manifest.files.assets,
                    f"{a_ptr}/license_ref",
                    f"Asset {asset.id} references unknown license_ref {asset.license_ref!r}",
                )
            elif asset.license_ref not in checked:
                checked.add(asset.license_ref)
                lic_entry = pkg.licenses[asset.license_ref]
                spdx_val = lic_entry.spdx.strip()
                label = f"{asset.license_ref}（{counts[asset.license_ref]} 项，含 {asset.id}）"
                if restricted_license(spdx_val):
                    report.add_issue(
                        lic_level,
                        "LICENSE_MISSING",
                        "licenses/assets.json",
                        f"/licenses/{asset.license_ref}/spdx",
                        f"素材许可 {label} 为 {spdx_val!r}，请更换素材或核实许可。",
                    )
                if is_public and not lic_entry.confirmed_by_user:
                    report.add_issue(
                        "error",
                        "LICENSE_MISSING",
                        "licenses/assets.json",
                        f"/licenses/{asset.license_ref}/confirmed_by_user",
                        f"素材许可 {label} 尚未确认（confirmed_by_user=true）。",
                    )

            source = staged if staged and staged.exists(asset.file) else reader
            if source is not None:
                if not source.exists(asset.file):
                    report.add_issue(
                        "error",
                        "ASSET_MISSING",
                        pkg.manifest.files.assets,
                        f"{a_ptr}/file",
                        f"Asset file missing on disk: {asset.file}",
                    )
                elif strict:
                    actual_sha = (
                        digests.get(asset.file) if source is reader else None
                    ) or hashlib.sha256(source.read_bytes(asset.file)).hexdigest()
                    if actual_sha != asset.sha256:
                        report.add_issue(
                            "error",
                            "ASSET_HASH_MISMATCH",
                            pkg.manifest.files.assets,
                            f"{a_ptr}/sha256",
                            (
                                f"Asset {asset.id} sha256 mismatch: "
                                f"expected {asset.sha256}, got {actual_sha}"
                            ),
                        )
    finally:
        if staged is not None:
            staged.close()
        if reader is not None:
            reader.close()
