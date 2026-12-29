"""Convert reviewed artist archives to private local library directories only."""

import argparse
import hashlib
import json
import re
import shutil
import uuid
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from build_portrait_pack import checked
from PIL import Image

from n2s.core.expression_fallback import EXPRESSION_FALLBACK_CHAIN
from n2s.core.io import dump_canonical_json
from n2s.core.library_convention import LibraryManifest
from n2s.studio.image_gen import portrait_height_ratio
from n2s.studio.library import LIBRARY_ID_RE, is_safe_rel
from n2s.studio.matting import RULER_CANVAS_HEIGHT, RULER_CANVAS_WIDTH


def build(recipe: Path, output: Path, cache: Path) -> None:
    spec = json.loads(recipe.read_text(encoding="utf-8"))
    library, terms = spec["library"], spec["default_license"]
    key = library["id"]
    if not LIBRARY_ID_RE.fullmatch(key) or not is_safe_rel(key) or not spec["assets"]:
        raise ValueError(key)
    if terms["spdx"] not in {"LicenseRef-Tokudaya", "LicenseRef-Wataokiba"}:
        raise ValueError(terms["spdx"])
    original = terms["spdx"] == "LicenseRef-Tokudaya"
    output.mkdir(parents=True, exist_ok=True)
    if (output / key).exists():
        raise FileExistsError(key)
    assets = []
    # Inherit the destination's Windows permissions so the player can read the library.
    stage = output / f".{key}-{uuid.uuid4().hex}"
    stage.mkdir()
    try:
        for role in spec["assets"]:
            bank = role["bank_id"]
            if not re.fullmatch("[fm][0-9]{2}", bank):
                raise ValueError(bank)
            group = f"{key}_{bank}"
            target = stage / "ch" / group
            target.mkdir(parents=True)
            with ZipFile(BytesIO(checked(cache, role))) as archive:
                images = role["images"]
                for expr in ["neutral", *sorted(images.keys() - {"neutral"})]:
                    if expr not in EXPRESSION_FALLBACK_CHAIN:
                        raise ValueError(expr)
                    suffix = ("版" if original else "_") + images[expr] + ".png"
                    (source,) = [f for f in archive.infolist() if f.filename.endswith(suffix)]
                    if source.file_size > 32 * 1024 * 1024:
                        raise ValueError(source.filename)
                    data = archive.read(source)
                    with Image.open(BytesIO(data), formats=["PNG"]) as im:
                        if min(im.size) < 128 or max(im.size) > 8192:
                            raise ValueError(source.filename)
                        if expr == "neutral":
                            size = im.size
                        if im.size != size:
                            raise ValueError(source.filename)
                        if not original:
                            image = im.convert("RGBA")
                            if expr == "neutral":
                                left, top, right, bottom = image.getbbox()
                                # Keep the same crop for all native expressions, including hair.
                                height = round(
                                    RULER_CANVAS_HEIGHT * portrait_height_ratio(role["height_cm"])
                                )
                                depth = max(
                                    round((bottom - top) * 0.61),
                                    round((right - left) * height / (RULER_CANVAS_WIDTH - 20)),
                                )
                                depth = min(depth, bottom - top)
                                width = min(
                                    RULER_CANVAS_WIDTH - 20, round(height * (right - left) / depth)
                                )
                                height = round(width * depth / (right - left))
                                box = left, top, right, top + depth
                            sprite = image.crop(box).resize(
                                (width, height), Image.Resampling.LANCZOS
                            )
                            canvas = Image.new("RGBA", (RULER_CANVAS_WIDTH, RULER_CANVAS_HEIGHT))
                            canvas.paste(
                                sprite, ((canvas.width - width) // 2, canvas.height - height)
                            )
                            png = BytesIO()
                            canvas.save(png, "PNG")
                            data = png.getvalue()
                    file = target / f"{expr}.png"
                    file.write_bytes(data)
                    assets.append(
                        {
                            "kind": "portrait",
                            "file": file.relative_to(stage).as_posix(),
                            "character": role["name"] if original else "generic",
                            "tags": role["tags"]
                            if original
                            else ["名称:" + role["name"], *role["tags"]],
                            "bank_id": group,
                            "expression": expr,
                            "portrait_facing": role.get("portrait_facing"),
                            "source_file": source.filename,
                            "sha256": hashlib.sha256(data).hexdigest(),
                        }
                    )
        manifest = {"library": library, "default_license": terms, "assets": assets}
        LibraryManifest.model_validate(manifest)
        (stage / "library.json").write_text(dump_canonical_json(manifest), encoding="utf-8")
        (stage / "使用前请读.txt").write_text(
            terms["author"]
            + "\n"
            + terms["source_url"]
            + "\n"
            + terms["terms_note"]
            + "\n"
            + "\n".join(a["name"] + "  " + a["page"] for a in spec["assets"]),
            encoding="utf-8",
        )
        stage.rename(output / key)
    except BaseException:
        shutil.rmtree(stage)
        raise
    print(f"{key} · {len(spec['assets'])} 人 · {len(assets)} 张")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("build/portrait-cache"))
    args = parser.parse_args()
    for recipe in sorted(Path(__file__).with_name("portraits").joinpath("local").glob("*.json")):
        build(recipe, args.output, args.cache)
