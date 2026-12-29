"""故事包（StoryPackage）加载器与原子保存器（设计文档 6.1 与 NFR-S-2 节）。"""

import json
import shutil
import stat
import tempfile
import zipfile
import zlib
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import ValidationError

from n2s.core.io import atomic_write_json, rename_with_retry
from n2s.core.models import (
    SPEC_VERSION,
    AssetsFile,
    ChaptersFile,
    CharactersFile,
    GenerationRunsFile,
    LicensesFile,
    LocationsFile,
    Manifest,
    Scene,
    SourcesFile,
    StoryPackage,
)

DEFAULT_MAX_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
DEFAULT_MAX_FILE_BYTES = 200 * 1024 * 1024  # 200 MiB


class PackageLoadError(Exception):
    """故事包文件缺失、JSON 语法错误或安全检查未通过时抛出。"""

    def __init__(self, path: Path | str, reason: str, code: str = "LOAD_ERROR") -> None:
        self.path = str(path)
        self.reason = reason
        self.code = code
        super().__init__(f"{self.path}: {reason}")


class SchemaVersionError(Exception):
    """故事包 spec_version 与当前运行库不兼容时抛出。"""

    def __init__(self, found: str, supported: str = SPEC_VERSION) -> None:
        self.found = found
        self.supported = supported
        super().__init__(f"Incompatible spec_version {found!r} (supported: {supported!r})")


def parse_semver(version: str) -> tuple[int, int, int] | None:
    """解析形如 ``MAJOR.MINOR.PATCH`` 的语义化版本号。"""
    core = version.split("-", 1)[0].strip()
    parts = core.split(".")
    if not core.isascii() or len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    try:
        return int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return None


def is_compatible_spec_version(found: str, supported: str = SPEC_VERSION) -> bool:
    """主版本号相同，且次版本号 <= 当前支持版本即为兼容（6.2 节检查项 1）。"""
    found_ver = parse_semver(found)
    sup_ver = parse_semver(supported)
    if found_ver is None or sup_ver is None:
        return False
    return found_ver[0] == sup_ver[0] and found_ver[1] <= sup_ver[1]


def is_safe_relative_posix_path(rel_path: str) -> bool:
    """检查包内路径是否为安全的 POSIX 相对路径（无 ``\\``、无 ``..``、非绝对路径）。"""
    if not rel_path or "\\" in rel_path or "\0" in rel_path or ":" in rel_path:
        return False
    return all(part not in ("", ".", "..") for part in rel_path.split("/"))


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    return stat.S_ISLNK(mode)


class _PackageReader:
    """统一封装目录与 zip 归档的读取接口。"""

    def __init__(
        self,
        root: Path,
        *,
        max_unpacked_bytes: int = DEFAULT_MAX_UNPACKED_BYTES,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    ) -> None:
        self.root = root
        self.max_unpacked_bytes = max_unpacked_bytes
        self.max_file_bytes = max_file_bytes
        self._zip: zipfile.ZipFile | None = None
        if root.is_file():
            if not zipfile.is_zipfile(root):
                raise PackageLoadError(root, "Not a directory or valid zip archive", "FILE_MISSING")
            try:
                self._zip = zipfile.ZipFile(root, "r")
                self._validate_zip_safety(self._zip)
            except (zipfile.BadZipFile, UnicodeDecodeError) as error:
                raise PackageLoadError(root, str(error)) from error
            except PackageLoadError:
                self.close()
                raise
        elif not root.is_dir():
            raise PackageLoadError(root, "Package path does not exist", "FILE_MISSING")

    def _validate_zip_safety(self, archive: zipfile.ZipFile) -> None:
        seen: set[str] = set()
        total_bytes = 0
        for info in archive.infolist():
            name = info.filename
            if name in seen:
                raise PackageLoadError(self.root, f"Duplicate zip entry: {name}", "PATH_UNSAFE")
            seen.add(name)
            if info.orig_filename != name or not is_safe_relative_posix_path(
                name.removesuffix("/")
            ):
                raise PackageLoadError(
                    self.root, f"Unsafe path in zip archive: {name}", "PATH_UNSAFE"
                )
            if _is_zip_symlink(info):
                raise PackageLoadError(
                    self.root, f"Symlink entry forbidden in zip archive: {name}", "PATH_UNSAFE"
                )
            if info.file_size > self.max_file_bytes:
                raise PackageLoadError(
                    self.root,
                    (
                        f"File {name} exceeds max_file_bytes "
                        f"({info.file_size} > {self.max_file_bytes})"
                    ),
                    "ASSET_SIZE_EXCEEDED",
                )
            total_bytes += info.file_size
            if total_bytes > self.max_unpacked_bytes:
                raise PackageLoadError(
                    self.root,
                    (
                        f"Archive unpacked size exceeds max_unpacked_bytes "
                        f"({total_bytes} > {self.max_unpacked_bytes})"
                    ),
                    "ASSET_SIZE_EXCEEDED",
                )

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()

    def archive_files(self) -> set[str] | None:
        return set(self._zip.namelist()) if self._zip is not None else None

    def exists(self, rel_path: str) -> bool:
        if not is_safe_relative_posix_path(rel_path):
            raise PackageLoadError(rel_path, f"Unsafe relative path: {rel_path}", "PATH_UNSAFE")
        if self._zip is not None:
            return rel_path in self._zip.namelist()
        target = self.root.joinpath(*PurePosixPath(rel_path).parts)
        return target.is_file()

    def read_bytes(self, rel_path: str) -> bytes:
        if self._zip is not None:
            if not is_safe_relative_posix_path(rel_path):
                raise PackageLoadError(rel_path, f"Unsafe relative path: {rel_path}", "PATH_UNSAFE")
            try:
                return self._zip.read(rel_path)
            except KeyError as error:
                raise PackageLoadError(
                    rel_path, f"Missing file: {rel_path}", "FILE_MISSING"
                ) from error
            except (
                zipfile.BadZipFile,
                zlib.error,
                RuntimeError,
                EOFError,
                UnicodeDecodeError,
            ) as error:
                raise PackageLoadError(rel_path, f"Unreadable archive entry: {error}") from error
        self.file_size(rel_path)
        return (self.root / rel_path).read_bytes()

    def file_size(self, rel_path: str) -> int:
        if not is_safe_relative_posix_path(rel_path):
            raise PackageLoadError(rel_path, f"Unsafe relative path: {rel_path}", "PATH_UNSAFE")
        if self._zip is not None:
            return self._zip.getinfo(rel_path).file_size
        target = self.root.joinpath(*PurePosixPath(rel_path).parts)
        try:
            info = target.lstat()
        except (FileNotFoundError, NotADirectoryError, ValueError) as error:
            raise PackageLoadError(rel_path, f"Missing file: {rel_path}", "FILE_MISSING") from error
        if stat.S_ISLNK(info.st_mode):
            raise PackageLoadError(rel_path, f"Symlink forbidden: {rel_path}", "PATH_UNSAFE")
        if not stat.S_ISREG(info.st_mode):
            raise PackageLoadError(rel_path, f"Missing file: {rel_path}", "FILE_MISSING")
        size = info.st_size
        if size > self.max_file_bytes:
            raise PackageLoadError(
                rel_path,
                f"File {rel_path} exceeds max_file_bytes ({size} > {self.max_file_bytes})",
                "ASSET_SIZE_EXCEEDED",
            )
        return size

    def read_json(self, rel_path: str) -> Any:
        return self._decode_json(self.read_bytes(rel_path), rel_path)

    @staticmethod
    def _decode_json(raw: bytes, rel_path: str) -> Any:
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError) as error:
            raise PackageLoadError(
                rel_path, f"Invalid JSON in {rel_path}: {error}", "JSON_PARSE"
            ) from error

    def _read_scene(self, rel_path: str, raw: bytes | None = None) -> Scene:
        if raw is None:
            raw = self.read_bytes(rel_path)
        try:
            return Scene.model_validate_json(raw)
        except ValidationError:
            # Preserve the legacy decoder's accepted inputs and JSON vs schema diagnostics.
            return _parse_model(Scene, self._decode_json(raw, rel_path), rel_path)

    def _prefetch_scene(self, rel_path: str) -> bytes | None:
        # Large scenes stay serial so a batch cannot buffer dozens of 200 MiB files.
        if self.file_size(rel_path) > 1024 * 1024:
            return None
        return (self.root / rel_path).read_bytes()

    def read_scenes(self, scenes_dir: str) -> Iterator[tuple[str, Scene]]:
        files = self.list_scene_files(scenes_dir)
        workers = 16
        if self._zip is not None or len(files) < workers:
            for rel_path in files:
                yield rel_path, self._read_scene(rel_path)
            return
        # Bound work ahead of a bad scene and keep the original sorted error and ID order.
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i in range(0, len(files), workers * 2):
                batch = files[i : i + workers * 2]
                for rel_path, raw in zip(batch, pool.map(self._prefetch_scene, batch), strict=True):
                    yield rel_path, self._read_scene(rel_path, raw)

    def list_scene_files(self, scenes_dir: str) -> list[str]:
        clean = scenes_dir.rstrip("/")
        if not is_safe_relative_posix_path(clean):
            raise PackageLoadError(
                scenes_dir, f"Unsafe scenes directory: {scenes_dir}", "PATH_UNSAFE"
            )
        prefix = f"{clean}/"
        if self._zip is not None:
            return sorted(
                name
                for name in self._zip.namelist()
                if name.startswith(prefix)
                and name.endswith(".json")
                and "/" not in name[len(prefix) :]
            )
        folder = self.root.joinpath(*PurePosixPath(clean).parts)
        if not folder.is_dir():
            raise PackageLoadError(
                scenes_dir, f"Missing scenes directory: {scenes_dir}", "FILE_MISSING"
            )
        return sorted(f"{clean}/{p.name}" for p in folder.glob("*.json") if p.is_file())


def _parse_model(model_cls: type, data: Any, rel_path: str) -> Any:
    try:
        return model_cls.model_validate(data)
    except ValidationError as error:
        raise PackageLoadError(
            rel_path, f"Schema validation error: {error}", "SCHEMA_VIOLATION"
        ) from error


def load_package(
    path: Path,
    *,
    max_unpacked_bytes: int = DEFAULT_MAX_UNPACKED_BYTES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> StoryPackage:
    """从目录或 ``.storypack`` 压缩包加载故事包。"""
    reader = _PackageReader(
        path, max_unpacked_bytes=max_unpacked_bytes, max_file_bytes=max_file_bytes
    )
    try:
        manifest_raw = reader.read_json("manifest.json")
        if isinstance(manifest_raw, dict) and "spec_version" in manifest_raw:
            found_version = str(manifest_raw["spec_version"])
            if not is_compatible_spec_version(found_version, SPEC_VERSION):
                raise SchemaVersionError(found_version, SPEC_VERSION)
        manifest: Manifest = _parse_model(Manifest, manifest_raw, "manifest.json")

        files = manifest.files
        chars_file: CharactersFile = _parse_model(
            CharactersFile, reader.read_json(files.characters), files.characters
        )
        locs_file: LocationsFile = _parse_model(
            LocationsFile, reader.read_json(files.locations), files.locations
        )
        chaps_file: ChaptersFile = _parse_model(
            ChaptersFile, reader.read_json(files.chapters), files.chapters
        )
        assets_file: AssetsFile = _parse_model(
            AssetsFile, reader.read_json(files.assets), files.assets
        )

        scenes: dict[str, Scene] = {}
        for scene_rel, scene_obj in reader.read_scenes(files.scenes):
            if scene_obj.id in scenes:
                raise PackageLoadError(
                    scene_rel, f"Duplicate scene id: {scene_obj.id}", "DUPLICATE_ID"
                )
            scenes[scene_obj.id] = scene_obj

        sources = SourcesFile()
        if reader.exists("provenance/sources.json"):
            sources = _parse_model(
                SourcesFile,
                reader.read_json("provenance/sources.json"),
                "provenance/sources.json",
            )

        runs = GenerationRunsFile()
        if reader.exists("provenance/generation-runs.json"):
            runs = _parse_model(
                GenerationRunsFile,
                reader.read_json("provenance/generation-runs.json"),
                "provenance/generation-runs.json",
            )

        licenses_file = LicensesFile()
        if reader.exists("licenses/assets.json"):
            licenses_file = _parse_model(
                LicensesFile,
                reader.read_json("licenses/assets.json"),
                "licenses/assets.json",
            )

        embedded_sources: dict[str, str] = {}
        for src_entry in sources.sources:
            if src_entry.embedded_path and reader.exists(src_entry.embedded_path):
                try:
                    embedded_sources[src_entry.source_id] = reader.read_bytes(
                        src_entry.embedded_path
                    ).decode("utf-8")
                except UnicodeDecodeError as error:
                    raise PackageLoadError(
                        src_entry.embedded_path, "Invalid UTF-8 source"
                    ) from error

        return StoryPackage(
            manifest=manifest,
            characters=chars_file.characters,
            locations=locs_file.locations,
            chapters=chaps_file.chapters,
            scenes=scenes,
            assets=assets_file.assets,
            sources=sources,
            runs=runs,
            licenses=licenses_file.licenses,
            embedded_sources=embedded_sources,
            root=path,
        )
    finally:
        reader.close()


def save_package(pkg: StoryPackage, out_dir: Path) -> None:
    """将内存中的 ``StoryPackage`` 原子写出到目标目录（写临时目录后替换）。"""
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=".n2s-", suffix=".tmp", dir=str(out_dir.parent)))
    try:
        files = pkg.manifest.files
        atomic_write_json(tmp_dir / "manifest.json", pkg.manifest)
        atomic_write_json(
            tmp_dir / PurePosixPath(files.characters),
            CharactersFile(characters=pkg.characters),
        )
        atomic_write_json(
            tmp_dir / PurePosixPath(files.locations),
            LocationsFile(locations=pkg.locations),
        )
        atomic_write_json(
            tmp_dir / PurePosixPath(files.chapters),
            ChaptersFile(chapters=pkg.chapters),
        )
        scenes_prefix = PurePosixPath(files.scenes.rstrip("/"))
        for scene_id, scene in sorted(pkg.scenes.items()):
            atomic_write_json(tmp_dir / scenes_prefix / f"{scene_id}.json", scene)
        atomic_write_json(
            tmp_dir / PurePosixPath(files.assets),
            AssetsFile(assets=pkg.assets),
        )
        atomic_write_json(tmp_dir / "provenance" / "sources.json", pkg.sources)
        atomic_write_json(tmp_dir / "provenance" / "generation-runs.json", pkg.runs)
        atomic_write_json(
            tmp_dir / "licenses" / "assets.json",
            LicensesFile(licenses=pkg.licenses),
        )
        for src_entry in pkg.sources.sources:
            if src_entry.embedded_path and src_entry.source_id in pkg.embedded_sources:
                emb_target = tmp_dir / PurePosixPath(src_entry.embedded_path)
                emb_target.parent.mkdir(parents=True, exist_ok=True)
                emb_target.write_text(
                    pkg.embedded_sources[src_entry.source_id],
                    encoding="utf-8",
                    newline="\n",
                )
        if pkg.root and pkg.root.is_dir():
            for asset in pkg.assets:
                if is_safe_relative_posix_path(asset.file):
                    src_asset = pkg.root.joinpath(*PurePosixPath(asset.file).parts)
                    if src_asset.is_file():
                        dst_asset = tmp_dir.joinpath(*PurePosixPath(asset.file).parts)
                        dst_asset.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_asset, dst_asset)
        if out_dir.exists():
            # Keep the old directory intact until the replacement has succeeded.
            backup = tmp_dir.with_suffix(".previous")
            rename_with_retry(out_dir, backup)
            try:
                rename_with_retry(tmp_dir, out_dir, replace=True)
            except BaseException:
                rename_with_retry(backup, out_dir)
                raise
            shutil.rmtree(backup, ignore_errors=True)
        else:
            rename_with_retry(tmp_dir, out_dir, replace=True)
        pkg.root = out_dir
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
