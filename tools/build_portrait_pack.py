"""Build a reviewed portrait ZIP and a separate contact sheet from local source files."""

import argparse
import hashlib
import json
import math
import re
import tempfile
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from PIL import Image, ImageDraw, ImageFont

from n2s.core.expression_fallback import EXPRESSION_FALLBACK_CHAIN
from n2s.core.io import dump_canonical_json
from n2s.core.library_convention import LibraryManifest
from n2s.studio.image_gen import portrait_height_ratio, remove_portrait_background
from n2s.studio.library import LIBRARY_ID_RE, is_safe_rel
from n2s.studio.matting import RULER_CANVAS_HEIGHT, RULER_CANVAS_WIDTH

LICENSES = {
    "CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "CC-BY-3.0": "https://creativecommons.org/licenses/by/3.0/",
    "CC-BY-4.0": "https://creativecommons.org/licenses/by/4.0/",
}


def checked(path: Path | ZipFile, spec: dict) -> bytes:
    name = spec["source_file"]
    if not is_safe_rel(name):
        raise ValueError(name)
    if isinstance(path, ZipFile):
        if path.getinfo(name).file_size > 32 * 1024 * 1024:
            raise ValueError(name)
        data = path.read(name)
    else:
        if "/" in name or (path / name).is_symlink():
            raise ValueError(name)
        data = (path / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != spec["source_sha256"]:
        raise ValueError(f"原文件哈希不符：{name}")
    return data


def read_sprite(raw: bytes) -> Image.Image:
    image = Image.open(BytesIO(raw), formats=["PNG", "JPEG", "WEBP"])
    if min(image.size) < 128 or max(image.size) > 8192:
        raise ValueError(f"原图尺寸不适用：{image.size}")
    image = image.convert("RGBA")
    if image.getchannel("A").getextrema()[0] == 255:
        buf = BytesIO()
        image.save(buf, "PNG")
        image = Image.open(BytesIO(remove_portrait_background(buf.getvalue()))).convert("RGBA")
    low, high = image.getchannel("A").getextrema()
    if low > 16 or high < 128:
        raise ValueError("请复查立绘透明通道")
    return image


def build(manifest: Path, output: Path, cache: Path) -> None:
    spec = json.loads(manifest.read_text(encoding="utf-8"))
    library, license = spec["library"], spec["default_license"]
    key, spdx = library["id"], license["spdx"]
    if not LIBRARY_ID_RE.fullmatch(key) or not is_safe_rel(key) or not spec["assets"]:
        raise ValueError(key)
    if (
        spdx not in LICENSES
        or not license["author"].strip()
        or not license["source_url"].startswith("https://")
        or LICENSES[spdx] not in license["terms_note"]
    ):
        raise ValueError("请核对作者、来源、许可链接与修改声明")
    output.mkdir(parents=True, exist_ok=True)
    package, preview = output / f"{key}.zip", output / f"{key}.png"
    if package.exists() or preview.exists():
        raise FileExistsError(key)
    lines = [
        "# " + library["name"],
        "",
        f"{license['author']} · {spdx} · {license['source_url']}",
        license["terms_note"],
        "",
    ]
    assets = []
    count = len(spec["assets"])
    cols = min(5, count, math.ceil(math.sqrt(count * 1.4)))
    sheet = Image.new("RGB", (230 * cols, 86 + 348 * math.ceil(count / cols)), "#eff0ee")
    font = Path(__file__).resolve().parents[1] / "runtimes/godot-player/fonts/n2s_sans_bold.ttf"
    draw = ImageDraw.Draw(sheet)
    label = ImageFont.truetype(font, 16)
    draw.text((20, 11), library["name"], "#202e3e", ImageFont.truetype(font, 23))
    draw.text((20, 46), f"{count} 套   /   {license['author']}   /   {spdx}", "#536274", label)
    with ExitStack() as stack:
        inputs = cache
        if "archive" in spec:
            inputs = stack.enter_context(ZipFile(BytesIO(checked(cache, spec["archive"]))))
        tmp = tempfile.NamedTemporaryFile(dir=output, delete=False)
        stack.callback(Path(tmp.name).unlink, missing_ok=True)
        bundle = stack.enter_context(ZipFile(stack.enter_context(tmp), "w"))
        seen = set()
        for index, item in enumerate(spec["assets"]):
            bank = item["bank_id"]
            height = item["height_cm"]
            crop = item.get("crop", spec.get("crop", 1))
            if (
                not re.fullmatch("[a-z0-9_]+", bank)
                or bank in seen
                or not 100 <= height <= 230
                or not 0.5 <= crop <= 1
                or not item["name"].strip()
                or not item["tags"]
            ):
                raise ValueError(bank)
            seen.add(bank)
            lines.append(f"- {item['name']}（{bank}）")
            images = item["images"]
            for expr in ["neutral", *sorted(images.keys() - {"neutral"})]:
                source = images[expr]
                name = source["source_file"]
                if expr not in EXPRESSION_FALLBACK_CHAIN:
                    raise ValueError(name)
                image = read_sprite(checked(inputs, source))
                # Use the neutral crop for every expression so the face stays registered.
                if expr == "neutral":
                    size = image.size
                    left, top, right, bottom = image.getbbox()
                    box = left, top, right, top + round((bottom - top) * crop)
                    visible = round(RULER_CANVAS_HEIGHT * portrait_height_ratio(height))
                    width = round(visible * (right - left) / (box[3] - top))
                    if width > RULER_CANVAS_WIDTH - 16:
                        raise ValueError(f"立绘过宽，请调整裁切：{name}")
                if image.size != size:
                    raise ValueError(f"表情与定妆照尺寸不一致：{name}")
                sprite = image.crop(box).resize((width, visible), Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", (RULER_CANVAS_WIDTH, RULER_CANVAS_HEIGHT))
                canvas.paste(sprite, ((canvas.width - width) // 2, canvas.height - visible))
                buf = BytesIO()
                canvas.save(buf, "PNG")
                png = buf.getvalue()
                filename = f"ch/{key}_{bank}/{expr}.png"
                bundle.writestr(ZipInfo(filename), png)
                assets.append(
                    {
                        "kind": "portrait",
                        "file": filename,
                        "character": "generic",
                        "bank_id": f"{key}_{bank}",
                        "portrait_facing": item.get("portrait_facing", "right"),
                        "expression": expr,
                        "tags": ["名称:" + item["name"], *item["tags"]],
                        "sha256": hashlib.sha256(png).hexdigest(),
                        "source_file": name,
                        "source_sha256": source["source_sha256"],
                    }
                )
                if expr == "neutral":
                    x, y = index % cols * 230 + 7, index // cols * 348 + 79
                    thumb = canvas.crop((0, 160, 1100, 1700)).resize(
                        (216, 302), Image.Resampling.LANCZOS
                    )
                    draw.rectangle((x, y, x + 215, y + 301), "#cdd5de")
                    sheet.paste(thumb, (x, y), thumb)
                    draw.text((x + 108, y + 321), item["name"], "#202e3e", label, anchor="mm")
        data = {"library": library, "default_license": license, "assets": assets}
        LibraryManifest.model_validate(data)
        bundle.writestr(ZipInfo("library.json"), dump_canonical_json(data))
        bundle.writestr(ZipInfo("README.md"), "\n".join(lines) + "\n")
        bundle.close()
        tmp.close()
        with preview.open("xb") as file:
            sheet.save(file, "PNG")
        Path(tmp.name).rename(package)
    print(f"{package} · {len(seen)} 套 · {len(assets)} 张")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("build/portrait-cache"))
    args = parser.parse_args()
    build(args.manifest, args.output, args.cache)
