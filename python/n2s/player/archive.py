"""Validate and archive only the data needed by the standalone players."""

import hashlib
import shutil
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from n2s.core.io import atomic_write_json, dump_canonical_json, file_sha256
from n2s.core.loader import (
    DEFAULT_MAX_UNPACKED_BYTES,
    PackageLoadError,
    _PackageReader,
    is_safe_relative_posix_path,
    load_package,
)
from n2s.core.models import (
    AssetsFile,
    ChaptersFile,
    CharactersFile,
    ChoiceBlock,
    DialogueBlock,
    LicensesFile,
    LocationsFile,
    StoryPackage,
    ThoughtBlock,
)
from n2s.core.validate import validate_package
from n2s.core.validation.assets import playback_media


def _delivery_files(root: Path) -> set[str]:
    files = set()
    base = root.resolve()
    total = 0
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        if (
            path.is_symlink()
            or path.resolve() != base / name
            or not is_safe_relative_posix_path(name)
        ):
            raise PackageLoadError(name, "交付目录包含不安全路径", "PATH_UNSAFE")
        if path.is_file():
            total += path.stat().st_size
            if total > DEFAULT_MAX_UNPACKED_BYTES:
                raise PackageLoadError(name, "交付目录超过大小限制", "ASSET_SIZE_EXCEEDED")
            files.add(name)
    return files - {"hashes.json"}


def write_delivery_hashes(root: Path) -> None:
    hashes = {name: file_sha256(root / name) for name in sorted(_delivery_files(root))}
    atomic_write_json(root / "hashes.json", {"files": hashes})


def check_windows_shell(exe: Path) -> None:
    pck = exe.with_suffix(".pck")
    with exe.open("rb") as stream:
        if exe.suffix.lower() != ".exe" or stream.read(2) != b"MZ":
            raise ValueError("请选择 Windows 版 Godot 播放器可执行文件")
        if not pck.is_file():
            stream.seek(max(0, exe.stat().st_size - 4))
            if stream.read(4) != b"GDPC":
                raise ValueError("未找到内嵌资源或同名 .pck，请使用完整的 Godot 播放器")
            return
    with pck.open("rb") as stream:
        if stream.read(4) != b"GDPC":
            raise ValueError("播放器 .pck 文件格式不正确")


def _windows_exe(files: set[str]) -> str:
    executables = [n for n in files if n.lower().endswith(".exe") and Path(n).name == n]
    if len(executables) != 1 or "game.storypack" not in files:
        raise ValueError("Windows 目录需要一个播放器和 game.storypack")
    exe = executables[0]
    if files - {exe, str(Path(exe).with_suffix(".pck")), "game.storypack", "hashes.json"}:
        raise ValueError("Windows 交付物含有多余文件或资源文件名不匹配")
    return exe


@contextmanager
def windows_story(path: Path, *, strict: bool) -> Iterator[Path]:
    if path.is_dir():
        files = check_delivery_files(path, strict=strict)
        check_windows_shell(path / _windows_exe(files))
        yield path / "game.storypack"
        return
    with closing(_PackageReader(path, max_file_bytes=DEFAULT_MAX_UNPACKED_BYTES)) as reader:
        files = reader.archive_files() or set()
        _windows_exe(files)
        with tempfile.TemporaryDirectory(prefix="n2s-validate-") as temp:
            root = Path(temp)
            with zipfile.ZipFile(path) as bundle:
                for name in files:
                    with bundle.open(name) as src, (root / name).open("xb") as dest:
                        shutil.copyfileobj(src, dest)
            with windows_story(root, strict=strict) as story:
                yield story


def check_delivery_files(root: Path, *, strict: bool) -> set[str]:
    files = _delivery_files(root)
    if strict:
        index = _PackageReader(root).read_json("hashes.json")
        hashes = index.get("files") if isinstance(index, dict) else None
        if not isinstance(hashes, dict) or set(hashes) != files:
            raise PackageLoadError(
                "hashes.json", "交付目录与文件清单不一致", "HASH_MANIFEST_INVALID"
            )
        for name in sorted(files):
            if file_sha256(root / name) != hashes[name]:
                raise PackageLoadError(name, "文件 SHA-256 与清单不一致", "FILE_HASH_MISMATCH")
    return files


def check_playback_package(package: StoryPackage | Path, public: bool) -> None:
    report = validate_package(package, strict=True, public=public)
    if not report.ok:
        errors = "\n".join(f"{i.code}: {i.message}" for i in report.issues if i.level == "error")
        raise ValueError(f"故事包未通过校验：\n{errors}")


def _playback_documents(pkg: StoryPackage):
    # The build retains the complete manuscript for editing, even for a one-chapter preview.
    files = pkg.manifest.files
    for character in pkg.characters:
        character.appearance_anchors.clear()
        character.variant_prompts.clear()
    for asset in pkg.assets:
        asset.request.prompt_hint = None
    used = {asset.license_ref for asset in pkg.assets}
    licenses = {key: value for key, value in pkg.licenses.items() if key in used}
    yield "manifest.json", pkg.manifest
    yield files.characters, CharactersFile(characters=pkg.characters)
    yield files.locations, LocationsFile(locations=pkg.locations)
    yield files.chapters, ChaptersFile(chapters=pkg.chapters)
    yield files.assets, AssetsFile(assets=pkg.assets)
    yield "licenses/assets.json", LicensesFile(licenses=licenses)
    for scene_id, scene in sorted(pkg.scenes.items()):
        for block in scene.blocks:
            if isinstance(block, ChoiceBlock):
                for option in block.options:
                    for child in option.blocks:
                        if isinstance(child, DialogueBlock | ThoughtBlock):
                            child.speaker_evidence = None
            elif isinstance(block, DialogueBlock | ThoughtBlock):
                block.speaker_evidence = None
        yield f"{files.scenes.rstrip('/')}/{scene_id}.json", scene


def pack_storypack(
    pack_dir: Path,
    out_file: Path | None = None,
    *,
    public: bool = False,
) -> Path:
    """从可编辑的构建目录生成播放包；完整校验成功后才替换旧文件。"""
    pkg = load_package(pack_dir)
    pkg.manifest.visibility = "public" if public else "private"
    check_playback_package(pkg, public)
    suffix = ".release.storypack" if pack_dir.suffix.lower() == ".storypack" else ".storypack"
    target = out_file or pack_dir.with_suffix(suffix)
    if target.resolve().is_relative_to(pack_dir.resolve()):
        raise ValueError("请选择故事包目录以外的输出文件")
    target.parent.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix=".n2s-pack-", dir=target.parent) as folder:
        staged = Path(folder) / "game.storypack"
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, document in _playback_documents(pkg):
                if (
                    not is_safe_relative_posix_path(name)
                    or name in hashes
                    or name.startswith("provenance/")
                ):
                    raise ValueError(f"无效的故事包文件路径：{name}")
                data = dump_canonical_json(document).encode("utf-8")
                hashes[name] = hashlib.sha256(data).hexdigest()
                archive.writestr(name, data)
            for name in sorted(playback_media(pkg)):
                path = pack_dir / name
                if (
                    name in hashes
                    or not path.resolve().is_relative_to(pack_dir.resolve())
                    or path.is_symlink()
                ):
                    raise ValueError(f"无效的素材路径：{name}")
                data = path.read_bytes()
                hashes[name] = hashlib.sha256(data).hexdigest()
                archive.writestr(name, data)
            archive.writestr("provenance/hashes.json", dump_canonical_json({"files": hashes}))
        check_playback_package(staged, public)
        staged.replace(target)
    return target
