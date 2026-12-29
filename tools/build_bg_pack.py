"""Build a reviewed CC0 background ZIP from the original itch.io uploads."""

import argparse
import hashlib
import html
import io
import json
import re
import tempfile
from contextlib import ExitStack
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, build_opener
from zipfile import ZipFile, ZipInfo

from PIL import Image, ImageOps

MAX_ARCHIVE = 128 * 1024 * 1024
MAX_IMAGE = 16 * 1024 * 1024


def write_new(path: Path, data: bytes) -> None:
    # Windows keeps the ACL of a file moved out of a private temporary directory.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as part:
        temp = Path(part.name)
        try:
            part.write(data)
            part.close()
            temp.rename(path)
        finally:
            temp.unlink(missing_ok=True)


def download(page: str, file_url: str) -> bytes:
    # itch.io issues temporary mirrors through its free download form.
    browser = build_opener(HTTPCookieProcessor(CookieJar()))
    browser.addheaders = [("User-Agent", "Novel2Stage/0.1 (CC0 backgrounds)")]
    with browser.open(page, timeout=30) as response:
        listing = response.read(2_000_000).decode()
    token = re.search(r'<meta name="csrf_token" value="([^"]+)"', listing)
    # Lambert published the license on the linked jam entry.
    if page == "https://prismshard77.itch.io/handpainted-visual-novel-backgrounds":
        jam = "https://itch.io/jam/make-visual-novels-assets-jam/rate/3329475"
        with browser.open(jam, timeout=30) as response:
            entry = response.read(2_000_000).decode()
        cc0 = jam in listing and page in entry and "creativecommons.org/public-domain/cc0/" in entry
    else:
        cc0 = bool(re.search(r"\bcc0\b|Creative Commons Zero v1\.0 Universal", listing, re.I))
    if not token or '"actual_price":0' not in listing or not cc0:
        raise ValueError(f"Recheck free download and license: {page}")
    form = urlencode({"csrf_token": html.unescape(token[1])}).encode()
    browser.addheaders.append(("Referer", page))
    with browser.open(page + "/download_url", form, timeout=30) as response:
        downloads = json.load(response)["url"]
    if not downloads.startswith(page + "/download/"):
        raise ValueError(f"Unexpected download page: {page}")
    with browser.open(downloads, timeout=30) as response:
        if (
            f'data-upload_id="{file_url.rsplit("/", 1)[1]}"'
            not in response.read(2_000_000).decode()
        ):
            raise ValueError(f"Missing upload: {file_url}")
    with browser.open(file_url + "?source=game_download", form, timeout=30) as response:
        mirror = json.load(response)["url"]
    url = urlsplit(mirror)
    if url.scheme != "https" or not (url.hostname or "").endswith(
        (".r2.cloudflarestorage.com", ".itch.zone")
    ):
        raise ValueError(f"Unexpected mirror for {file_url}")
    with browser.open(mirror, timeout=120) as response:
        data = response.read(MAX_ARCHIVE + 1)
    if len(data) > MAX_ARCHIVE:
        raise ValueError(f"Archive too large: {file_url}")
    return data


def source_bytes(source: dict, license_spec: dict, cache: Path) -> bytes:
    page = license_spec["source_url"]
    url = source["source_file"]
    sha = source["source_sha256"]
    fmt = source.get("format", "zip")
    if (
        fmt not in ("zip", "jpg", "png")
        or license_spec["spdx"] != "CC0-1.0"
        or not license_spec["author"].strip()
        or license_spec["confirmed_by_user"] is not True
        or not re.fullmatch(
            r"https://(?:willyee|iletora|obsydianx|the-outlander|lazyneonstudio|vgdr|prismshard77)"
            r"\.itch\.io/[\w-]+",
            page,
        )
        or not re.fullmatch(re.escape(page) + r"/file/[0-9]+", url)
        or not re.fullmatch("[a-f0-9]{64}", sha)
    ):
        raise ValueError(f"Invalid source: {url}")
    path = cache / f"{sha}.{fmt}"
    limit = MAX_ARCHIVE if fmt == "zip" else MAX_IMAGE
    if path.exists() and path.stat().st_size > limit:
        raise ValueError(f"Archive too large: {url}")
    data = path.read_bytes() if path.exists() else download(page, url)
    if len(data) > limit or hashlib.sha256(data).hexdigest() != sha:
        raise ValueError(f"Source hash mismatch: {url}")
    if not path.exists():
        write_new(path, data)
    return data


def build(manifest: Path, output: Path, cache: Path) -> None:
    if output.exists():
        raise FileExistsError(output)
    data = json.loads(manifest.read_text("utf-8"))
    width = data.get("output_width", 1920)
    if (
        not isinstance(width, int)
        or width not in (1920, 1536, 1472)
        or data["default_license"]["spdx"] != "CC0-1.0"
        or data["default_license"]["confirmed_by_user"] is not True
        or not data["assets"]
    ):
        raise ValueError(manifest)
    size = (width, width * 9 // 16)
    min_width, min_height = (1600, 900) if width == 1920 else size
    cache.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        archives = {}
        for key, source in data["archives"].items():
            spec = data["licenses"][source["license_ref"]]
            raw = source_bytes(source, spec, cache)
            if source.get("format", "zip") == "zip":
                archives[key] = stack.enter_context(ZipFile(io.BytesIO(raw)))
            else:
                archives[key] = raw

        package = io.BytesIO()
        with ZipFile(package, "w") as dest:
            for item in data["assets"]:
                name = item["file"]
                key = item["archive"]
                if (
                    not re.fullmatch(r"bg/[a-z0-9_-]+\.webp", name)
                    or name in dest.namelist()
                    or item["kind"] != "background"
                    or not item["location"].strip()
                    or not item["tags"]
                    or "license" in item
                    or item["license_ref"] != data["archives"][key]["license_ref"]
                ):
                    raise ValueError(name)
                raw = archives[key]
                if isinstance(raw, ZipFile):
                    if raw.getinfo(item["member"]).file_size > MAX_IMAGE:
                        raise ValueError(name)
                    raw = raw.read(item["member"])
                if hashlib.sha256(raw).hexdigest() != item["source_sha256"]:
                    raise ValueError(f"Image hash mismatch: {name}")
                with Image.open(io.BytesIO(raw)) as image:
                    if image.width < min_width or image.height < min_height:
                        raise ValueError(f"Image too small: {name}")
                    fitted = ImageOps.fit(image.convert("RGB"), size, Image.Resampling.LANCZOS)
                    encoded = io.BytesIO()
                    fitted.save(encoded, "WEBP", quality=90, method=6)
                item["sha256"] = hashlib.sha256(encoded.getvalue()).hexdigest()
                dest.writestr(ZipInfo(name), encoded.getvalue())
            dest.writestr(
                ZipInfo("library.json"), json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            )
        write_new(output, package.getvalue())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("build/bg-cache"))
    args = parser.parse_args()
    build(args.manifest, args.output, args.cache)
