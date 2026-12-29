import hashlib
import io
import json
import runpy
from pathlib import Path
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[3]


def test_cc0_catalog_has_distinct_sources_and_files() -> None:
    recipes = [
        ROOT / "plugins/libraries/n2s_story_backgrounds/library.json",
        *sorted((ROOT / "tools/backgrounds").glob("n2s_bg_*.json")),
    ]
    hashes = set()
    files = set()
    locations = set()
    for path in recipes:
        recipe = json.loads(path.read_text("utf-8"))
        for item in recipe["assets"]:
            source = recipe["archives"][item["archive"]]
            assert source["license_ref"] == item["license_ref"]
            license_info = recipe["licenses"][item["license_ref"]]
            assert license_info["spdx"] == "CC0-1.0" and license_info["confirmed_by_user"]
            assert item["file"] not in files and item["source_sha256"] not in hashes
            files.add(item["file"])
            locations.add(item["location"])
            hashes.add(item["source_sha256"])
    assert len(locations) >= 100


def test_bundled_background_files_match_recipe() -> None:
    root = ROOT / "plugins/libraries/n2s_story_backgrounds"
    recipe = json.loads((root / "library.json").read_text("utf-8"))
    assert {root / item["file"] for item in recipe["assets"]} == set((root / "bg").iterdir())
    for item in recipe["assets"]:
        assert hashlib.sha256((root / item["file"]).read_bytes()).hexdigest() == item["sha256"]


@pytest.mark.parametrize(
    ("size", "width"), [((1600, 900), 1920), ((1536, 864), 1536), ((1536, 832), 1472)]
)
def test_background_pack_checks_cached_zip_and_original_image(tmp_path: Path, size, width) -> None:
    image = pytest.importorskip("PIL.Image")
    build = runpy.run_path(str(ROOT / "tools/build_bg_pack.py"))["build"]
    recipe = json.loads((ROOT / "tools/backgrounds/n2s_bg_school.json").read_text("utf-8"))
    item = recipe["assets"][0]
    source = recipe["archives"][item["archive"]]
    recipe["archives"] = {item["archive"]: source}
    recipe["assets"] = [item]
    png = io.BytesIO()
    image.new("RGB", size, "green").save(png, "PNG")
    archive = io.BytesIO()
    with ZipFile(archive, "w") as original:
        original.writestr(item["member"], png.getvalue())
    source["source_sha256"] = hashlib.sha256(archive.getvalue()).hexdigest()
    cached = tmp_path / (source["source_sha256"] + ".zip")
    manifest, output = tmp_path / "recipe.json", tmp_path / "school.zip"
    manifest.write_text(json.dumps(recipe), "utf-8")
    with cached.open("wb") as f:
        f.truncate(128 * 1024 * 1024 + 1)
    with pytest.raises(ValueError, match="Archive too large"):
        build(manifest, output, tmp_path)
    cached.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="Source hash"):
        build(manifest, output, tmp_path)
    cached.write_bytes(archive.getvalue())
    with pytest.raises(ValueError, match="Image hash"):
        build(manifest, output, tmp_path)
    assert not output.exists()

    item["source_sha256"] = hashlib.sha256(png.getvalue()).hexdigest()
    manifest.write_text(json.dumps(recipe), "utf-8")
    if width != 1920:
        with pytest.raises(ValueError, match="Image too small"):
            build(manifest, output, tmp_path)
        recipe["output_width"] = width
        manifest.write_text(json.dumps(recipe), "utf-8")
    build(manifest, output, tmp_path)
    with ZipFile(output) as package:
        [entry] = json.loads(package.read("library.json"))["assets"]
        data = package.read(item["file"])
        assert hashlib.sha256(data).hexdigest() == entry["sha256"]
        with image.open(io.BytesIO(data)) as result:
            assert result.format == "WEBP" and result.size == (width, width * 9 // 16)

    item.pop("member")
    source.update(format="png", source_sha256=item["source_sha256"])
    (tmp_path / (source["source_sha256"] + ".png")).write_bytes(png.getvalue())
    manifest.write_text(json.dumps(recipe), "utf-8")
    direct = tmp_path / "direct.zip"
    build(manifest, direct, tmp_path)
    with ZipFile(direct) as package:
        assert package.read(item["file"]) == data
