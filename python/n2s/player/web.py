"""内置本地 Web 播放器服务（供 ``n2s play --web`` 与 M4 审核台内嵌预览使用）。

支持：
- ``GET /``：返回交互式视觉小说播放器页面 ``player.html``
- ``GET /api/package``（含 ``?reload=1``）：返回完整 ``StoryPackage`` JSON（含 ``assets`` 清单）
- ``GET /assets/<rel_path>``：从故事包目录或 ``.storypack`` 归档安全读取图片/音频/字体字节流
- ``POST /api/resolve-save``：调用 ``SaveSystem`` 执行按 ``block_id`` 的三级容错定位
"""

import hashlib
import json
import tempfile
import webbrowser
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlparse
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from jinja2 import Template

from n2s.core.io import dump_canonical_json
from n2s.core.library_convention import recorded_voice_mod_dir
from n2s.core.loader import (
    PackageLoadError,
    _PackageReader,
    is_compatible_spec_version,
    is_safe_relative_posix_path,
    load_package,
)
from n2s.core.models import LicensesFile, StoryPackage
from n2s.core.validation.assets import playback_media
from n2s.core.vocab import default_vocab_dir
from n2s.player.archive import check_delivery_files, check_playback_package, write_delivery_hashes
from n2s.player.runner import SaveSystem

_MIME_BY_EXT: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}


def _compact(data: object) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def load_player_html(edition: Literal["preview", "local", "static"] = "preview") -> bytes:
    static_dir = Path(__file__).with_name("static")
    lighting = (static_dir / "scene_lighting.json").read_bytes()
    moods = (static_dir / "stage_moods.json").read_bytes().replace(b"<", b"\\u003c")
    mood_fx = (static_dir / "cloud_moods.json").read_bytes().replace(b"<", b"\\u003c")
    vocab = json.loads((default_vocab_dir() / "effects.json").read_bytes())["effects"]
    effects = {
        key: {k: spec[k] for k in ("anchor", "fallback", "kind", "params") if k in spec}
        for key, spec in vocab.items()
    }
    html = (
        (static_dir / "player.html")
        .read_bytes()
        .replace(b"/* stage-fx */", (static_dir / "stage_fx.js").read_bytes(), 1)
        .replace(b"/* effects */ null", _compact(effects).replace(b"<", b"\\u003c"), 1)
        .replace(b"/* stage-moods */ null", moods, 1)
        .replace(b"/* stage-mood-fx */ null", mood_fx, 1)
        .replace(b"/* scene-lighting */ null", lighting, 1)
    )
    if edition == "static":
        html = html.replace(b"const staticPlayer = false;", b"const staticPlayer = true;", 1)
    if edition != "preview":
        html = (
            html.replace(b"<body>", b'<body class="published">', 1)
            .replace(b"/* reader-style */", (static_dir / "reader.css").read_bytes(), 1)
            .replace(b"/* reader-script */", (static_dir / "reader.js").read_bytes(), 1)
        )
    return html


def _voiced_block_ids(pkg: StoryPackage) -> list[str]:
    """The Web reader only needs binding keys to give recorded lines a separate turn."""
    if pkg.root is None:
        return []
    keys: set[str] = set()
    recorded = recorded_voice_mod_dir(pkg.root, pkg.manifest.package_id)
    for root in (pkg.root, recorded):
        if not root.is_file() and not (root / "voice_map.json").is_file():
            continue
        try:
            with closing(_PackageReader(root)) as reader:
                if root == recorded:
                    manifest = reader.read_json("mod.json")
                    if (
                        not isinstance(manifest, dict)
                        or manifest.get("target_package_id") != pkg.manifest.package_id
                    ):
                        continue
                if not reader.exists("voice_map.json"):
                    continue
                bindings = reader.read_json("voice_map.json")
                if isinstance(bindings, dict):
                    keys.update(
                        key
                        for key, clip in bindings.items()
                        if isinstance(clip, str)
                        and is_safe_relative_posix_path(clip)
                        and reader.exists(clip)
                    )
        except (OSError, PackageLoadError, BadZipFile):
            continue
    return sorted(keys)


def _player_data(pkg: StoryPackage) -> dict:
    return {
        "manifest": pkg.manifest.model_dump(mode="json", by_alias=True),
        "characters": [c.model_dump(mode="json", by_alias=True) for c in pkg.characters],
        "locations": [loc.model_dump(mode="json", by_alias=True) for loc in pkg.locations],
        "chapters": [ch.model_dump(mode="json", by_alias=True) for ch in pkg.chapters],
        "assets": [a.model_dump(mode="json", by_alias=True) for a in pkg.assets],
        "voiced_block_ids": _voiced_block_ids(pkg),
        "scenes": {
            sid: sc.model_dump(mode="json", by_alias=True) for sid, sc in sorted(pkg.scenes.items())
        },
    }


def _serialize_pkg(pkg: StoryPackage) -> bytes:
    return dump_canonical_json(_player_data(pkg)).encode("utf-8")


def _web_image(raw: bytes) -> bytes | None:
    """Transcode large stills only. Keep the source if WebP would cost more."""
    if len(raw) < 64 * 1024:
        return None
    try:
        from PIL import Image
    except ImportError:  # Older offline workshops can still export an uncompressed copy.
        return None
    try:
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG")) as image:
            if getattr(image, "is_animated", False) or image.width * image.height > 24_000_000:
                return None
            if image.getexif().get(274, 1) != 1:
                return None
            image.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
            out = BytesIO()
            image.save(out, "WEBP", quality=86, method=3)
            return out.getvalue() if out.tell() < len(raw) else None
    except (OSError, ValueError, KeyError, Image.DecompressionBombError):
        return None


def _chunk_stub(sid: str, scene: dict, chunk: str) -> dict:
    # Map pins need their destination's cast and location before a visit.
    cast = []
    for block in scene["blocks"]:
        if block.get("condition"):
            continue
        if block["type"] == "dialogue":
            cast.append(block.get("speaker"))
        elif block.get("command") == "show" and not block.get("backstage"):
            cast.append(block.get("character"))
        elif block["type"] == "narration":
            cast.append(block.get("actor"))
    return {
        "id": sid,
        "title": scene.get("title"),
        "location_id": scene.get("location_id"),
        "character_variants": scene.get("character_variants"),
        "map_cast": list(dict.fromkeys(filter(None, cast))),
        "chunk": chunk,
    }


def _write_story(root: Path, data: dict) -> None:
    """Keep the entry playable without another round trip. Bound long chapter chunks."""
    scenes = data["scenes"]
    if len(scenes) > 8 or len(_compact(scenes)) > 192 * 1024:
        chunks = root / "story"
        chunks.mkdir()
        group: dict = {}
        previous = None
        size = 0
        index = 0
        for sid, scene in scenes.items():
            if sid == data["manifest"]["entry_scene"]:
                continue
            chapter = scene.get("chapter_id")
            length = len(_compact(scene))
            if group and (chapter != previous or len(group) >= 8 or size + length > 192 * 1024):
                (chunks / f"{index}.json").write_bytes(_compact(group))
                group, size = {}, 0
                index += 1
            group[sid] = scene
            previous = chapter
            size += length
            scenes[sid] = _chunk_stub(sid, scene, f"./story/{index}.json")
        if group:
            (chunks / f"{index}.json").write_bytes(_compact(group))
    (root / "package.json").write_bytes(_compact(data))


def load_static_player(root: Path, *, strict: bool, public: bool) -> StoryPackage:
    """Rehydrate the exact graph addressed by the static player's index."""
    files = check_delivery_files(root, strict=strict or public)
    reader = _PackageReader(root)
    index = reader.read_bytes("index.html")
    expected = {"index.html", "package.json", "licenses/assets.json"}
    player = index
    if "play.html" in files:
        if b"./play.html" not in index:
            raise PackageLoadError("index.html", "发布页缺少播放入口", "WEB_ENTRY")
        player = reader.read_bytes("play.html")
        expected.add("play.html")
        if b'src="cover.webp"' in index:
            expected.add("cover.webp")
        if b'href="./windows.zip"' in index:
            expected.add("windows.zip")
    if b"const staticPlayer = true;" not in player or b"./package.json" not in player:
        raise PackageLoadError("index.html", "静态播放器入口不完整", "WEB_ENTRY")
    data = reader.read_json("package.json")
    try:
        manifest = data["manifest"]
        if not is_compatible_spec_version(manifest["spec_version"]):
            raise PackageLoadError("package.json", "不兼容的规范版本", "SCHEMA_VERSION")
        if public and manifest.get("visibility") != "public":
            raise PackageLoadError("package.json", "请从工程重新导出公开发行包", "PRIVATE_PACKAGE")
        scenes = data["scenes"]
        if "blocks" not in scenes[manifest["entry_scene"]]:
            raise PackageLoadError("package.json", "首场必须内联", "WEB_ENTRY")
        chunks: dict[str, set[str]] = {}
        for sid, row in scenes.items():
            if "chunk" in row:
                chunks.setdefault(row["chunk"], set()).add(sid)
        for i in range(len(chunks)):
            name = f"story/{i}.json"
            url = f"./{name}"
            if url not in chunks:
                raise PackageLoadError("package.json", "无效的场景分片路径", "WEB_CHUNK")
            expected.add(name)
            group = reader.read_json(name)
            if not isinstance(group, dict) or set(group) != chunks[url]:
                raise PackageLoadError(name, "分片场景与入口索引不符", "WEB_CHUNK")
            for sid, scene in group.items():
                if scenes[sid] != _chunk_stub(sid, scene, url):
                    raise PackageLoadError(name, "分片与场景摘要不符", "WEB_CHUNK")
                scenes[sid] = scene
        if any(scene["id"] != sid for sid, scene in scenes.items()):
            raise PackageLoadError("package.json", "场景 ID 与索引不符", "WEB_CHUNK")
        for asset in data["assets"]:
            asset["request"]["kind"] = asset["kind"]
        licenses = LicensesFile.model_validate(reader.read_json("licenses/assets.json"))
        pkg = StoryPackage(
            root=root,
            manifest=manifest,
            characters=data["characters"],
            locations=data["locations"],
            chapters=data["chapters"],
            assets=data["assets"],
            scenes=scenes,
            licenses=licenses.licenses,
        )
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise PackageLoadError("package.json", "网页数据结构无效", "WEB_STRUCTURE") from exc
    expected.update(playback_media(pkg))
    if files != expected:
        raise PackageLoadError(
            sorted(expected ^ files)[0], "网页缺少文件或包含非播放文件", "WEB_FILES"
        )
    return pkg


def _cover_art(root: Path, cover: Path) -> str:
    # The workshop stores PNG, JPEG and WebP uploads under the same cover.png name.
    if not cover.is_file():
        return ""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return ""
    try:
        with Image.open(cover, formats=("PNG", "JPEG", "WEBP")) as source:
            if source.width * source.height > 24_000_000:
                return ""
            source.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
            ImageOps.exif_transpose(source).save(root / "cover.webp", quality=86)
        return "cover.webp"
    except (OSError, ValueError, KeyError, Image.DecompressionBombError):
        return ""


def _write_landing(root: Path, data: dict, cover: Path, desktop: Path | None) -> None:
    manifest = data["manifest"]
    opening = data["scenes"][manifest["entry_scene"]]["blocks"]
    image = _cover_art(root, cover)
    if not image:
        first = next((b.get("asset") for b in opening if b.get("command") == "background"), None)
        for asset in data["assets"]:
            name = asset["file"]
            if (
                asset["id"] == first
                and asset["kind"] == "background"
                and is_safe_relative_posix_path(name)
                and (root / name).is_file()
            ):
                image = quote(name)
                break
    size = None
    if desktop:
        download = root / "windows.zip"
        with ZipFile(download, "w") as bundle:
            for file in desktop.iterdir():
                compression = ZIP_STORED if file.suffix == ".storypack" else ZIP_DEFLATED
                bundle.write(file, file.name, compress_type=compression)
        size = f"{download.stat().st_size / (1024 * 1024):.1f} MB"
    intro = next((b["text"] for b in opening if b["type"] == "narration" and b.get("text")), "")
    template = Path(__file__).with_name("static") / "landing.html"
    page = Template(template.read_text(encoding="utf-8"), autoescape=True).render(
        title=manifest["title"],
        image=image,
        size=size,
        chapters=len(data["chapters"]),
        scenes=len(data["scenes"]),
        intro=intro if len(intro) <= 80 else intro[:79] + "…",
    )
    (root / "index.html").write_text(page, encoding="utf-8")


def export_static_player(
    archive: Path, target: Path, *, cover: Path | None = None, desktop: Path | None = None
) -> Path:
    """Write the static player and optionally a landing page with a full desktop ZIP."""
    pkg = load_package(archive)
    check_playback_package(pkg, public=pkg.manifest.visibility == "public")
    with tempfile.TemporaryDirectory(dir=target) as temp:
        root = Path(temp) / "web"
        root.mkdir()
        (root / ("play.html" if cover else "index.html")).write_bytes(load_player_html("static"))
        data = _player_data(pkg)
        images: dict[str, list[dict]] = {}
        for asset in data["assets"]:
            # Anonymous portraits require both the outfit and the shared slot's owner.
            keys = (
                ("character", "expression", "variant")
                if asset["kind"] == "portrait"
                else ("time_of_day",)
            )
            asset["request"] = {key: asset["request"].get(key) for key in keys}
            if asset["kind"] in {"portrait", "background", "cg", "item"}:
                images.setdefault(asset["file"], []).append(asset)
        with ZipFile(archive) as source:
            (root / "licenses").mkdir()
            (root / "licenses/assets.json").write_bytes(source.read("licenses/assets.json"))
            for name in source.namelist():
                if (
                    name.startswith("assets/")
                    and Path(name).suffix.lower() in _MIME_BY_EXT
                    and ":" not in name
                    and is_safe_relative_posix_path(name)
                ):
                    raw = source.read(name)
                    if name in images and Path(name).suffix.lower() in {".png", ".jpg", ".jpeg"}:
                        compressed = _web_image(raw)
                        if compressed:
                            raw = compressed
                            digest = hashlib.sha256(raw).hexdigest()
                            for asset in images[name]:
                                asset.update(file=f"assets/web/{digest}.webp", sha256=digest)
                            name = f"assets/web/{digest}.webp"
                    file = root / name
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(raw)
        if cover:
            _write_landing(root, data, cover, desktop)
        _write_story(root, data)
        write_delivery_hashes(root)
        dest = target / "web"
        if dest.exists():
            dest = target / f"web-{Path(temp).name}"
        return root.rename(dest)


def create_web_player_server(
    pkg_or_path: StoryPackage | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    standalone: bool = False,
) -> ThreadingHTTPServer:
    source_path: Path | None = pkg_or_path if isinstance(pkg_or_path, Path) else pkg_or_path.root
    current_pkg: StoryPackage = (
        load_package(pkg_or_path) if isinstance(pkg_or_path, Path) else pkg_or_path
    )
    cached_pkg_bytes = _serialize_pkg(current_pkg)
    asset_cache: dict[str, bytes] = {}

    def get_current_package(force_reload: bool = False) -> tuple[StoryPackage, bytes]:
        nonlocal current_pkg, cached_pkg_bytes
        if force_reload and source_path is not None and source_path.exists():
            current_pkg = load_package(source_path)
            cached_pkg_bytes = _serialize_pkg(current_pkg)
            asset_cache.clear()
        return current_pkg, cached_pkg_bytes

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            route = unquote(parsed.path)

            if route in ("/", "/index.html"):
                live_html = load_player_html("local") if standalone else load_player_html()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(live_html)))
                self.end_headers()
                self.wfile.write(live_html)
                return

            if route == "/api/package":
                _pkg, body = get_current_package(force_reload=True)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if route.startswith("/assets/"):
                rel_asset = route.lstrip("/")
                if not is_safe_relative_posix_path(rel_asset):
                    self.send_error(HTTPStatus.FORBIDDEN, "Unsafe asset path")
                    return
                pkg, _ = get_current_package(force_reload=False)
                root_path = source_path or pkg.root
                if root_path is None or not root_path.exists():
                    self.send_error(HTTPStatus.NOT_FOUND, "Package root unavailable")
                    return
                data = asset_cache.get(rel_asset)
                if data is None:
                    reader = _PackageReader(root_path)
                    try:
                        if not reader.exists(rel_asset):
                            self.send_error(HTTPStatus.NOT_FOUND, f"Asset not found: {rel_asset}")
                            return
                        data = reader.read_bytes(rel_asset)
                        asset_cache[rel_asset] = data
                    finally:
                        reader.close()

                ext = Path(rel_asset).suffix.lower()
                mime = _MIME_BY_EXT.get(ext, "application/octet-stream")
                try:
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", mime)
                    editable = source_path is not None and source_path.is_dir()
                    self.send_header(
                        "Cache-Control", "no-store" if editable else "public, max-age=3600"
                    )
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    pass
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/api/resolve-save":
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
                try:
                    save_data = json.loads(raw_body)
                except json.JSONDecodeError:
                    self.send_error(HTTPStatus.BAD_REQUEST, "Invalid JSON")
                    return
                pkg, _ = get_current_package(force_reload=False)
                sc_id, blk_idx, mode = SaveSystem.resolve_resume_position(pkg, save_data)
                resp = json.dumps(
                    {
                        "scene_id": sc_id,
                        "block_index": blk_idx,
                        "resolution_mode": mode,
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def log_message(self, format: str, *args: object) -> None:
            return

    return ThreadingHTTPServer((host, port), _Handler)


def serve_web_player(
    pkg_or_path: StoryPackage | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8766,
    open_browser: bool = True,
) -> None:
    try:
        server = create_web_player_server(pkg_or_path, host=host, port=port, standalone=True)
    except OSError:
        server = create_web_player_server(pkg_or_path, host=host, port=0, standalone=True)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
