"""全局素材库（设计文档 6.16.5）：登记、导入预览、确认入库、许可证校验。

素材库是“带 ``library.json`` 的普通目录”，与手工放入 ``library_dirs`` 的目录完全同构，
解析仍由 ``local_library`` 完成；本模块只负责把外部文件**安全地**整理成这种目录：

- **导入预览不写盘**：读取文件夹或 ZIP 目录，识别标签、未分类文件和授权；
- **许可证强制**：每个素材包必须声明许可证；缺失记为 ``unknown``，``--public`` 门禁会拦截；
- **路径安全**：只接受白名单扩展名与受控的相对路径，拒绝绝对路径、``..``、符号链接逃逸；
- **体积与数量上限**：防止误拖入整个磁盘；
- **不改源文件**：入库是复制，源目录保持原样。

登记表（``<settings>_libraries.json``）只存“库 id → 目录/元数据”，不存素材内容，
未知字段原样保留，损坏时降级为空表。
"""

from __future__ import annotations

import json
import re
import shutil
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from zipfile import BadZipFile, ZipFile, ZipInfo

from n2s.core.io import atomic_write_json, file_sha256
from n2s.core.library_convention import (
    LibraryAssetItem,
    LibraryLicenseSpec,
    LibraryManifest,
    infer_from_rel_path,
)
from n2s.core.validate import ALLOWED_ASSET_EXTENSIONS

LIBRARY_KINDS = ("portrait", "background", "cg", "music", "sfx", "voice")
KIND_FOR_ASSET: dict[str, str] = {
    "portrait": "portrait",
    "background": "background",
    "cg": "cg",
    "bgm": "music",
    "ambient": "sfx",
    "sfx": "sfx",
    "voice": "voice",
}
MAX_FILES = 5000
MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024
MAX_FILE_BYTES = 256 * 1024 * 1024
LIBRARY_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,47}$")
SAFE_SPDX_RE = re.compile(r"^[A-Za-z0-9.\-+:()/ ]{1,64}$")
ALL_ASSET_EXTENSIONS: frozenset[str] = frozenset(
    ext for exts in ALLOWED_ASSET_EXTENSIONS.values() for ext in exts if ext not in {".ttf", ".otf"}
)
_WINDOWS_DEVICE_NAMES = frozenset(("CON", "PRN", "AUX", "NUL")) | {
    f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "123456789¹²³"
}


class LibraryError(ValueError):
    """导入或登记失败；消息面向作者。"""


@dataclass
class ScanItem:
    rel_file: str
    asset_kind: str | None
    size: int
    labels: dict[str, Any] = field(default_factory=dict)

    @property
    def recognized(self) -> bool:
        return self.asset_kind is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.rel_file,
            "asset_kind": self.asset_kind,
            "library_kind": KIND_FOR_ASSET.get(self.asset_kind or ""),
            "size": self.size,
            "labels": self.labels,
            "recognized": self.recognized,
        }


@dataclass
class ScanReport:
    root: str
    items: list[ScanItem] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    truncated: bool = False
    has_manifest: bool = False
    manifest_license: str | None = None
    manifest: LibraryManifest = field(default_factory=LibraryManifest)
    declarations: dict[str, LibraryAssetItem] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        recognized = [i for i in self.items if i.recognized]
        unknown = [i for i in self.items if not i.recognized]
        by_kind: dict[str, int] = {}
        for it in recognized:
            by_kind[it.asset_kind or ""] = by_kind.get(it.asset_kind or "", 0) + 1
        return {
            "root": self.root,
            "recognized": [i.to_dict() for i in recognized],
            "unclassified": [i.to_dict() for i in unknown],
            "skipped": self.skipped,
            "counts": {
                "recognized": len(recognized),
                "unclassified": len(unknown),
                "skipped": len(self.skipped),
                "by_kind": by_kind,
            },
            "truncated": self.truncated,
            "has_manifest": self.has_manifest,
            "manifest_license": self.manifest_license,
            "manifest_author": (
                self.manifest.default_license.author if self.manifest.default_license else None
            ),
            "has_item_licenses": bool(
                self.manifest.licenses or any(a.license for a in self.manifest.assets)
            ),
            "licenses_complete": _licenses_cover(self, recognized),
            "all_items_licensed": _licenses_cover(self, self.items),
        }


def is_safe_rel(rel: str) -> bool:
    """受控相对路径：不含绝对路径、盘符、反斜杠，且每一段都是普通名字（拒绝 ``.``、``..``、空段）。

    直接按字符串分段检查，因为 ``Path.parts`` 会悄悄吞掉 ``.`` 段。
    """
    if not rel or rel.startswith("/") or re.search(r'[\\<>:"|?*\x00-\x1f]', rel):
        return False
    return all(
        bool(seg)
        and not seg.endswith((" ", "."))
        and seg.split(".", 1)[0].rstrip().upper() not in _WINDOWS_DEVICE_NAMES
        for seg in rel.split("/")
    )


def _labels_of(inferred: Any) -> dict[str, Any]:
    if inferred is None:
        return {}
    out: dict[str, Any] = {}
    for key in (
        "character",
        "variant",
        "expression",
        "action",
        "outfit",
        "location",
        "time_of_day",
        "weather",
        "tag",
        "tags",
        "bank_id",
        "portrait_facing",
    ):
        val = getattr(inferred, key, None)
        if val:
            out[key] = val
    return out


def _load_manifest(report: ScanReport, content: bytes) -> None:
    try:
        report.manifest = LibraryManifest.model_validate_json(content.decode("utf-8-sig"))
    except ValueError as exc:
        raise LibraryError("无法读取素材清单 library.json") from exc
    report.has_manifest = True
    if report.manifest.default_license:
        report.manifest_license = report.manifest.default_license.spdx
    report.declarations = {a.file: a for a in report.manifest.assets if is_safe_rel(a.file)}


def _scan_item(report: ScanReport, rel: str, size: int, total: int) -> int:
    ext = Path(rel).suffix.lower()
    if ext not in ALL_ASSET_EXTENSIONS:
        report.skipped.append({"file": rel, "reason": f"不支持的类型 {ext or '无扩展名'}"})
        return total
    if size > MAX_FILE_BYTES:
        report.skipped.append({"file": rel, "reason": "文件过大"})
        return total
    if len(report.items) >= MAX_FILES or total + size > MAX_TOTAL_BYTES:
        report.truncated = True
        return total
    inferred = infer_from_rel_path(rel)
    declared = report.declarations.get(rel)
    kind = (declared.kind if declared else None) or (inferred.kind if inferred else None)
    if kind and ext not in ALLOWED_ASSET_EXTENSIONS["sfx" if kind == "voice" else kind]:
        report.skipped.append({"file": rel, "reason": "文件格式与素材类型不符"})
        return total
    report.items.append(ScanItem(rel, kind, size, {**_labels_of(inferred), **_labels_of(declared)}))
    return total + size


def scan_directory(root: Path) -> ScanReport:
    """只读扫描：识别文件名约定，不写盘、不跟随符号链接。"""
    root = Path(root)
    if not root.is_dir():
        raise LibraryError("所选路径不是文件夹")
    report = ScanReport(root=str(root.resolve()))
    resolved_root = root.resolve()
    total = 0
    manifest = root / "library.json"
    if manifest.is_file() and not manifest.is_symlink():
        try:
            _load_manifest(report, manifest.read_bytes())
        except OSError as exc:
            raise LibraryError("无法读取素材清单 library.json") from exc
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            report.skipped.append({"file": path.name, "reason": "符号链接，已忽略"})
            continue
        if not path.is_file() or path.name == "library.json":
            continue
        try:
            resolved = path.resolve()
            resolved.relative_to(resolved_root)
        except Exception:
            report.skipped.append({"file": path.name, "reason": "位于所选文件夹之外"})
            continue
        rel = path.relative_to(root).as_posix()
        if not is_safe_rel(rel):
            report.skipped.append({"file": rel, "reason": "路径不安全"})
            continue
        total = _scan_item(report, rel, path.stat().st_size, total)
        if report.truncated:
            break
    return report


def _scan_archive(archive: ZipFile, source: Path) -> tuple[ScanReport, dict[str, ZipInfo]]:
    report = ScanReport(root=str(source.resolve()))
    files: dict[str, ZipInfo] = {}
    names: set[str] = set()
    entries = archive.infolist()
    if len(entries) > MAX_FILES * 2:
        raise LibraryError("ZIP 中的条目过多，请拆成多个素材包")
    for member in entries:
        name = member.orig_filename.removesuffix("/")
        if not is_safe_rel(name) or stat.S_ISLNK(member.external_attr >> 16):
            raise LibraryError("ZIP 包含不安全的路径或链接")
        if member.flag_bits & 1:
            raise LibraryError("请选择未加密的 ZIP 素材包")
        normalized = name.casefold()
        if normalized in names:
            raise LibraryError(f"ZIP 包含重名条目：{name}")
        names.add(normalized)
        if not member.is_dir() and not name.startswith("__MACOSX/"):
            files[name] = member

    manifests = [name for name in files if name.split("/")[-1] == "library.json"]
    if len(manifests) > 1:
        raise LibraryError("ZIP 中有多个素材清单，请分别导入")
    prefix = ""
    if manifests:
        name = manifests[0]
        prefix = name.removesuffix("library.json")
        manifest = files.pop(name)
        if manifest.file_size > MAX_FILE_BYTES:
            raise LibraryError("素材清单 library.json 过大")
        _load_manifest(report, archive.read(manifest))
    else:
        assets = [name for name in files if Path(name).suffix.lower() in ALL_ASSET_EXTENSIONS]
        while assets and not any(infer_from_rel_path(name) for name in assets):
            top = assets[0].partition("/")[0] + "/"
            if not all(name.startswith(top) for name in assets):
                break
            prefix += top
            assets = [name.removeprefix(top) for name in assets]

    total = 0
    members: dict[str, ZipInfo] = {}
    for name, member in sorted(files.items()):
        if not name.startswith(prefix):
            continue
        rel = name.removeprefix(prefix)
        total = _scan_item(report, rel, member.file_size, total)
        if report.truncated:
            break
        members[rel] = member
    return report, members


@contextmanager
def _library_source(source: Path) -> Iterator[tuple[ScanReport, Callable[[str, Path], None]]]:
    if source.is_dir():

        def copy_file(rel: str, dest: Path) -> None:
            shutil.copyfile(source / rel, dest)

        yield scan_directory(source), copy_file
        return
    if not source.is_file() or source.suffix.lower() != ".zip":
        raise LibraryError("请选择素材文件夹或 ZIP 素材包")

    try:
        archive = ZipFile(source)
    except (BadZipFile, OSError) as exc:
        raise LibraryError("无法打开 ZIP 素材包，请检查文件是否完整") from exc
    with archive:
        try:
            report, members = _scan_archive(archive, source)
        except (BadZipFile, RuntimeError, OSError) as exc:
            raise LibraryError("无法读取 ZIP 素材包，请检查文件是否完整") from exc

        def copy_member(rel: str, dest: Path) -> None:
            try:
                with archive.open(members[rel]) as stream, dest.open("wb") as out:
                    shutil.copyfileobj(stream, out)
            except (BadZipFile, RuntimeError) as exc:
                raise LibraryError(f"无法解压素材：{rel}") from exc

        yield report, copy_member


def scan_library_source(source: Path) -> ScanReport:
    with _library_source(source) as (report, _copy):
        return report


@dataclass
class ImportRequest:
    source_dir: str
    library_id: str
    name: str
    kind: str
    license_spdx: str = ""
    author: str = ""
    source_url: str = ""
    confirm_unknown_license: bool = False
    include_unclassified: bool = False


def validate_import(req: ImportRequest) -> list[str]:
    """返回错误列表（为空才可入库）。许可证缺失不是错误，但需要作者明确确认。"""
    errs: list[str] = []
    if not LIBRARY_ID_RE.fullmatch(req.library_id or "") or not is_safe_rel(req.library_id):
        errs.append("素材库编号只能用小写字母、数字、下划线和连字符（2–48 位）")
    if not (req.name or "").strip():
        errs.append("请填写素材库名称")
    if req.kind not in LIBRARY_KINDS:
        errs.append(f"未知的素材库类型：{req.kind}")
    spdx = (req.license_spdx or "").strip()
    if spdx and not SAFE_SPDX_RE.match(spdx):
        errs.append("许可证标识含有不允许的字符")
    if not spdx and not req.confirm_unknown_license:
        errs.append("请填写许可证；若确实不清楚，需明确确认“记为 unknown”，公开发布会被拦截")
    return errs


def _library_license(req: ImportRequest) -> dict[str, Any]:
    spdx = (req.license_spdx or "").strip() or "unknown"
    return {
        "spdx": spdx,
        "author": req.author.strip() or None,
        "source_url": req.source_url.strip() or None,
        "terms_note": None if spdx != "unknown" else "导入时未声明许可证",
        "confirmed_by_user": spdx != "unknown",
    }


def import_library(req: ImportRequest, target_root: Path) -> dict[str, Any]:
    """把已识别的文件复制进 ``target_root/<library_id>/`` 并写 ``library.json``。

    原子性：先复制到临时目录，全部成功后再改名；任何失败都不留下半成品。
    """
    if not req.source_dir.strip():
        raise LibraryError("请选择素材文件夹或 ZIP 素材包")
    with _library_source(Path(req.source_dir)) as (report, copy_file):
        return _install_library(req, target_root, report, copy_file)


def _install_library(
    req: ImportRequest,
    target_root: Path,
    report: ScanReport,
    copy_file: Callable[[str, Path], None],
) -> dict[str, Any]:
    items = [i for i in report.items if i.recognized or req.include_unclassified]
    default_license = report.manifest.default_license
    source_covers_items = _licenses_cover(report, items)
    errs = validate_import(req)
    if source_covers_items and not req.license_spdx.strip():
        errs = [err for err in errs if not err.startswith("请填写许可证")]
    if errs:
        raise LibraryError("；".join(errs))
    if not items:
        raise LibraryError("没有可导入的素材：文件需要按 bg/ · ch/角色/ · bgm/ 的约定放置")
    target_root = Path(target_root)
    dest = target_root / req.library_id
    if dest.exists():
        raise LibraryError(f"素材库 {req.library_id} 已存在")
    target_root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target_root, prefix=f".{req.library_id}.importing-") as temp:
        staging = Path(temp)
        assets: list[dict[str, Any]] = []
        for it in items:
            dst = staging / it.rel_file
            dst.parent.mkdir(parents=True, exist_ok=True)
            copy_file(it.rel_file, dst)
            entry = report.declarations.get(it.rel_file, LibraryAssetItem(file=it.rel_file))
            digest = file_sha256(dst)
            if entry.sha256 and entry.sha256 != digest:
                raise LibraryError(f"素材校验值与清单不符：{it.rel_file}")
            assets.append(
                entry.model_copy(update={"sha256": digest}).model_dump(
                    mode="json",
                    exclude_none=True,
                    exclude_defaults=True,
                    exclude={"selected"},
                )
            )
        fallback = _library_license(req)
        if default_license is not None and default_license.spdx.strip().lower() not in (
            "",
            "unknown",
            "none",
        ):
            fallback = default_license.model_dump(mode="json", exclude_none=True)
            fallback["author"] = default_license.author or req.author.strip() or None
            fallback["source_url"] = default_license.source_url or req.source_url.strip() or None
            if req.license_spdx.strip() == default_license.spdx.strip():
                fallback["confirmed_by_user"] = True
        manifest = {
            "default_license": fallback,
            "licenses": {
                k: v.model_dump(mode="json", exclude_none=True)
                for k, v in report.manifest.licenses.items()
            },
            "library": {"id": req.library_id, "name": req.name.strip(), "kind": req.kind},
            "assets": assets,
        }
        atomic_write_json(staging / "library.json", manifest)
        try:
            staging.rename(dest)
        except FileExistsError as exc:
            raise LibraryError(f"素材库 {req.library_id} 已存在") from exc
    return {
        "library_id": req.library_id,
        "dir": str(dest),
        "imported": len(items),
        "license": manifest["default_license"]["spdx"],
        "license_unknown": not source_covers_items and fallback["spdx"] == "unknown",
    }


def item_license(report: ScanReport, rel_file: str) -> LibraryLicenseSpec | None:
    item = report.declarations.get(rel_file)
    if item is not None:
        return (
            item.license
            or report.manifest.licenses.get(item.license_ref or "")
            or report.manifest.default_license
        )
    return report.manifest.default_license


def _licenses_cover(report: ScanReport, items: list[ScanItem]) -> bool:
    return bool(items) and all(
        (license := item_license(report, item.rel_file)) is not None
        and license.spdx.strip().lower() not in ("", "unknown", "none")
        for item in items
    )


class LibraryRegistry:
    """素材库登记表：库 id → {dir, name, kind, enabled, builtin}。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("libraries"), dict):
                    return data
            except Exception:
                pass
        return {"libraries": {}}

    def _save(self) -> None:
        atomic_write_json(self.path, self._data)

    def list(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for lib_id, meta in sorted(self._data["libraries"].items()):
            if not isinstance(meta, dict):
                continue
            row = {"id": lib_id, "enabled": True, "kind": "portrait", "name": lib_id, **meta}
            row["exists"] = bool(meta.get("dir")) and Path(str(meta["dir"])).is_dir()
            row["license"] = read_library_license(Path(str(meta.get("dir", ""))))
            out.append(row)
        return out

    def get(self, lib_id: str) -> dict[str, Any] | None:
        meta = self._data["libraries"].get(lib_id)
        return dict(meta) if isinstance(meta, dict) else None

    def register(self, lib_id: str, directory: Path, *, name: str, kind: str) -> None:
        if not LIBRARY_ID_RE.match(lib_id):
            raise LibraryError("素材库编号不合法")
        if kind not in LIBRARY_KINDS:
            raise LibraryError(f"未知的素材库类型：{kind}")
        prev = self._data["libraries"].get(lib_id, {})
        self._data["libraries"][lib_id] = {
            **(prev if isinstance(prev, dict) else {}),
            "dir": str(Path(directory).resolve()),
            "name": name,
            "kind": kind,
            "enabled": True,
        }
        self._save()

    def set_enabled(self, lib_id: str, enabled: bool) -> bool:
        return self.set_enabled_many([lib_id], enabled)

    def set_enabled_many(self, ids: list[str], enabled: bool) -> bool:
        libraries = self._data["libraries"].copy()
        for lib_id in ids:
            meta = libraries.get(lib_id)
            if not isinstance(meta, dict) or meta.get("builtin"):
                return False
            libraries[lib_id] = {**meta, "enabled": bool(enabled)}
        updated = {**self._data, "libraries": libraries}
        atomic_write_json(self.path, updated)
        self._data = updated
        return True

    def remove(self, lib_id: str) -> bool:
        if lib_id not in self._data["libraries"]:
            return False
        del self._data["libraries"][lib_id]
        self._save()
        return True

    def managed_dirs(self) -> set[Path]:
        return {
            Path(meta["dir"]).resolve()
            for meta in self._data["libraries"].values()
            if isinstance(meta, dict) and meta.get("dir")
        }

    def enabled_dirs(self, ids: list[str] | None = None) -> list[Path]:
        """启用的库目录；``ids`` 给定时只取其中（素材方案）。目录不存在的库被跳过。"""
        out: list[Path] = []
        libraries = self._data["libraries"]
        for lib_id in sorted(libraries) if ids is None else dict.fromkeys(ids):
            meta = libraries.get(lib_id)
            if not isinstance(meta, dict) or not meta.get("enabled", True):
                continue
            if not meta.get("dir"):
                continue
            d = Path(meta["dir"])
            if d.is_dir():
                out.append(d)
        return out


def library_display_kind(report: ScanReport, kind: str) -> str:
    # 旧版把音效归入音乐，且允许把媒体库登记为特效包或预设。只修正单一类型的展示。
    if kind not in ("music", "background", "fx", "preset"):
        return kind
    kinds = set()
    for entry in report.declarations.values():
        asset = entry if entry.kind else infer_from_rel_path(entry.file)
        if asset and asset.kind in KIND_FOR_ASSET:
            kinds.add(KIND_FOR_ASSET[asset.kind])
        if len(kinds) > 1 or kind in kinds:
            return kind
    if kinds and (kind in ("fx", "preset") or kinds in ({"sfx"}, {"cg"})):
        return kinds.pop()
    return kind


def read_library_license(directory: Path) -> str:
    manifest = Path(directory) / "library.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            dl = data.get("default_license") if isinstance(data, dict) else None
            if isinstance(dl, dict) and str(dl.get("spdx", "")).strip():
                return str(dl["spdx"]).strip()
        except Exception:
            pass
    return "unknown"
