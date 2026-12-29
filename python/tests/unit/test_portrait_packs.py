import hashlib
import json
import runpy
from pathlib import Path
from zipfile import ZipFile

import pytest

from n2s.studio.image_jobs import GenTarget
from n2s.studio.library import ImportRequest, import_library, scan_directory, scan_library_source
from n2s.studio.library_selection import browse_items, select_portraits

TOOLS = Path(__file__).resolve().parents[3] / "tools"


def test_portrait_pack_round_trip(tmp_path: Path) -> None:
    image = pytest.importorskip("PIL.Image")
    build = runpy.run_path(str(TOOLS / "build_portrait_pack.py"))["build"]
    source = tmp_path / "student.png"
    sprite = image.new("RGBA", (256, 512))
    sprite.paste("blue", (50, 10, 205, 510))
    sprite.save(source)
    recipe = TOOLS / "portraits/n2s_academy.json"
    spec = json.loads(recipe.read_text(encoding="utf-8"))
    del spec["archive"]
    spec["assets"] = spec["assets"][:1]
    raw = {"source_file": source.name, "source_sha256": "0" * 64}
    spec["assets"][0]["images"] = {"neutral": raw, "happy": raw}
    manifest = tmp_path / "recipe.json"
    manifest.write_text(json.dumps(spec), encoding="utf-8")
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="哈希"):
        build(manifest, out, tmp_path)
    assert not list(out.iterdir())

    raw["source_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(spec), encoding="utf-8")
    build(manifest, out, tmp_path)
    key = spec["library"]["id"]
    package = out / f"{key}.zip"
    assert scan_library_source(package).manifest_license == "CC0-1.0"
    import_library(ImportRequest(str(package), key, "测试", "portrait", "CC0-1.0"), tmp_path)
    report = scan_directory(tmp_path / key)
    (row,) = browse_items(report, "portrait", "男生 校服")
    assert row["labels"]["character"] == spec["assets"][0]["name"]
    master = next(i for i in report.items if i.labels["expression"] == "neutral")
    assert master.labels["character"] == "generic"
    entries = select_portraits(report, master, key, GenTarget("char_a", "neutral"), {"happy"})
    (neutral, data), (happy, _) = entries
    assert neutral["bank_id"] == happy["bank_id"] == f"{key}_boy"
    assert neutral["portrait_facing"] == happy["portrait_facing"] == "left"
    assert happy["reference_sha256"] == hashlib.sha256(data).hexdigest()
    assert neutral["license"]["author"] == "Anna"


@pytest.mark.parametrize("key", ["wata_city", "tokudaya_city"])
def test_artist_archives_stay_local(tmp_path: Path, monkeypatch, key: str) -> None:
    image = pytest.importorskip("PIL.Image")
    monkeypatch.syspath_prepend(str(TOOLS))
    build = runpy.run_path(str(TOOLS / "build_local_portraits.py"))["build"]
    spec = json.loads((TOOLS / f"portraits/local/{key}.json").read_bytes())
    spec["assets"] = spec["assets"][:1]
    role = spec["assets"][0]
    sprite = image.new("RGBA", (200, 400))
    sprite.paste("blue", (30, 20, 160, 370))
    source = tmp_path / role["source_file"]
    separator = "版" if key == "tokudaya_city" else "_"
    with ZipFile(source, "w") as bundle:
        for suffix in role["images"].values():
            with bundle.open(f"original{separator}{suffix}.png", "w") as stream:
                sprite.save(stream, "PNG")
    role["source_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(spec), encoding="utf-8")
    output = tmp_path / "local"
    build(manifest, output, tmp_path)
    assert list(output.iterdir()) == [output / key]
    report = scan_directory(output / key)
    assert not report.manifest.default_license.confirmed_by_user
    assert len(report.manifest.assets) == len(role["images"])
    asset = report.manifest.assets[0]
    primary = output / key / asset.file
    if key == "tokudaya_city":
        assert asset.character == role["name"]
        with ZipFile(source) as bundle:
            assert primary.read_bytes() == bundle.read(asset.source_file)
    else:
        assert asset.character == "generic"
        with image.open(primary) as normalized:
            assert normalized.size == (1100, 1700)
