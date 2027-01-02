"""Offline verification of exported deliverables through the author-facing CLI."""

import json
import runpy
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest
from PIL import Image
from typer.testing import CliRunner

from n2s.cli.main import app
from n2s.core.io import atomic_write_json, file_sha256
from n2s.player.archive import pack_storypack, write_delivery_hashes
from n2s.player.web import export_static_player
from n2s.studio.library import ImportRequest, LibraryError, import_library


def validate(folder, *args, ok=True):
    result = CliRunner().invoke(app, ["validate", str(folder), "--json", *args])
    assert result.exit_code == (0 if ok else 1), (result.output, result.exception)
    report = json.loads(result.output)
    assert report["ok"] is ok
    return {issue["code"] for issue in report["issues"]}


def test_pack_collection_reuses_registered_checks_and_rejects_shadowed_ids(tmp_path):
    assert validate(Path(__file__).resolve().parents[3] / "plugins", "--strict") <= {
        "LIBRARY_LICENSE"
    }
    root = tmp_path / "content_packs"
    first = root / "presets/ink/preset.json"
    first.parent.mkdir(parents=True)
    preset = {"id": "ink", "music_preference": "piano", "license": "CC0-1.0"}
    atomic_write_json(first, preset)
    assert not validate(root, "--strict", "--public")
    second = root / "presets/ink2/preset.json"
    second.parent.mkdir()
    atomic_write_json(second, preset)
    assert "CONTENT_ID" in validate(root, "--strict", ok=False)
    atomic_write_json(second, {**preset, "id": "ink2", "style": "missing"})
    assert "CONTENT_WARNING" in validate(root)
    assert "CONTENT_WARNING" in validate(root, "--strict", ok=False)
    second.write_bytes(b"{")
    assert "CONTENT_INVALID" in validate(root, "--strict", ok=False)


def test_imported_library_is_verifiable_and_tampering_cannot_be_reimported(tmp_path):
    source = tmp_path / "source"
    (source / "bg").mkdir(parents=True)
    (source / "bg/hall.png").write_bytes(b"illustration")
    root = tmp_path / "packs"
    request = ImportRequest(str(source), "hall", "Hall", "background", confirm_unknown_license=True)
    import_library(request, root / "libraries")
    library = root / "libraries/hall"
    manifest = json.loads((library / "library.json").read_bytes())
    art = library / "bg/hall.png"
    assert manifest["assets"][0]["sha256"] == file_sha256(art)
    assert validate(library, "--strict") == validate(root, "--strict") == {"LIBRARY_LICENSE"}
    assert "LIBRARY_LICENSE" in validate(root, "--strict", "--public", ok=False)
    art.write_bytes(b"changed")
    assert "LIBRARY_HASH" in validate(root, "--strict", ok=False)
    request.source_dir = str(library)
    with pytest.raises(LibraryError, match="校验值"):
        import_library(request, tmp_path / "other")
    assert not (tmp_path / "other/hall").exists()
    manifest["assets"][0]["file"] = "../outside.png"
    atomic_write_json(library / "library.json", manifest)
    assert "LIBRARY_FILE" in validate(root, "--strict", ok=False)


def test_library_and_plugin_root_agree_on_missing_hash_and_undeclared_files(tmp_path):
    folder = tmp_path / "libraries" / "bells"
    folder.mkdir(parents=True)
    audio = folder / "chime.ogg"
    audio.write_bytes(b"audio")
    item = {"file": audio.name, "kind": "sfx", "tag": "chime"}
    manifest = folder / "library.json"
    atomic_write_json(manifest, {"assets": [item]})
    for path in (folder, tmp_path):
        assert "LIBRARY_HASH" in validate(path, "--strict", ok=False)
    item["sha256"] = file_sha256(audio)
    atomic_write_json(manifest, {"assets": [item]})
    (folder / "extra.ogg").write_bytes(b"other")
    for path in (folder, tmp_path):
        assert "LIBRARY_FILE" in validate(path, "--strict", ok=False)
        assert "LIBRARY_FILE" not in validate(path)


def test_plugin_entry_is_checked_with_and_without_content_packs(tmp_path):
    entry = tmp_path / "addons" / "helper" / "tool.gd"
    entry.parent.mkdir(parents=True)
    atomic_write_json(entry.with_name("addon.json"), {"id": "helper", "entry": entry.name})
    assert "PLUGIN_INVALID" in validate(tmp_path, "--strict", ok=False)
    preset = tmp_path / "presets" / "sky" / "preset.json"
    preset.parent.mkdir(parents=True)
    atomic_write_json(preset, {"id": "sky", "music_preference": "piano", "license": "CC0-1.0"})
    assert "PLUGIN_INVALID" in validate(tmp_path, "--strict", ok=False)
    entry.write_bytes(b"extends Node")
    assert not validate(tmp_path, "--strict")


def test_static_release_has_no_editor_payload_and_checks_what_is_played(tmp_path):
    source = pack_storypack(Path("examples/minimal"), tmp_path / "game.storypack")
    web = export_static_player(source, tmp_path)
    assert not validate(source, "--strict")
    assert not validate(web, "--strict")
    assert "PRIVATE_PACKAGE" in validate(web, "--strict", "--public", ok=False)
    assert not (web / "provenance").exists()
    index = web / "index.html"
    original = index.read_bytes()
    index.write_bytes(b"unrelated page")
    assert "FILE_HASH_MISMATCH" in validate(web, "--strict", ok=False)
    write_delivery_hashes(web)
    assert "WEB_ENTRY" in validate(web, "--strict", ok=False)
    index.write_bytes(original)
    (web / "local.json").write_bytes(b"{}")
    write_delivery_hashes(web)
    assert "WEB_FILES" in validate(web, "--strict", ok=False)


def test_chunked_web_validates_missing_mismatched_and_untrusted_chunks(tmp_path):
    source = pack_storypack(Path("examples/ferry-lantern"), tmp_path / "game.storypack")
    web = export_static_player(source, tmp_path, cover=tmp_path / "absent.png")
    validate(web, "--strict")
    index = web / "package.json"
    data = json.loads(index.read_bytes())
    row = next(v for v in data["scenes"].values() if "chunk" in v)
    chunk = web / row["chunk"]
    original = chunk.read_bytes()
    chunk.unlink()
    assert "HASH_MANIFEST_INVALID" in validate(web, "--strict", ok=False)
    chunk.write_bytes(original)
    row["map_cast"] = ["stale"]
    atomic_write_json(index, data)
    write_delivery_hashes(web)
    assert "WEB_CHUNK" in validate(web, "--strict", ok=False)
    row["chunk"] = "../story/0.json"
    atomic_write_json(index, data)
    write_delivery_hashes(web)
    assert "WEB_CHUNK" in validate(web, "--strict", ok=False)


def test_web_revalidates_story_graph_and_asset_digests_after_reindexing(tmp_path):
    source = pack_storypack(Path("examples/minimal"), tmp_path / "game.storypack")
    web = export_static_player(source, tmp_path)
    index = web / "package.json"
    data = json.loads(index.read_bytes())
    image = web / data["assets"][0]["file"]
    image.write_bytes(b"not the exported bytes")
    data["chapters"][0]["scene_ids"].append("missing_destination")
    atomic_write_json(index, data)
    write_delivery_hashes(web)
    issues = validate(web, "--strict", ok=False)
    assert any("HASH" in code for code in issues)
    assert any("REF" in code or "SCENE" in code for code in issues)


def test_windows_delivery_requires_matched_runtime_and_archive(tmp_path):
    desktop = tmp_path / "windows"
    desktop.mkdir()
    archive = pack_storypack(Path("examples/minimal"), desktop / "game.storypack")
    exe = desktop / "夜航.exe"
    exe.write_bytes(b"MZ-runtime")
    write_delivery_hashes(desktop)
    assert "DELIVERY_READ" in validate(desktop, "--strict", ok=False)
    pck = exe.with_suffix(".pck")
    pck.write_bytes(b"GDPC-resource")
    write_delivery_hashes(desktop)
    assert not validate(desktop, "--strict")
    web = export_static_player(archive, tmp_path, cover=tmp_path / "cover.png", desktop=desktop)
    assert not validate(web, "--strict")
    assert not validate(web / "windows.zip", "--strict")
    pck.write_bytes(b"GDPC-different")
    assert "FILE_HASH_MISMATCH" in validate(desktop, "--strict", ok=False)
    pck.rename(desktop / "other.pck")
    write_delivery_hashes(desktop)
    assert "DELIVERY_READ" in validate(desktop, "--strict", ok=False)
    with ZipFile(web / "windows.zip", "a") as bundle:
        bundle.writestr("../unrelated.txt", "no")
    write_delivery_hashes(web)
    assert "PATH_UNSAFE" in validate(web, "--strict", ok=False)


def test_web_rejects_otherwise_valid_desktop_for_another_book(tmp_path):
    desktop = tmp_path / "windows"
    desktop.mkdir()
    (desktop / "play.exe").write_bytes(b"MZ-embedded-GDPC")
    pack_storypack(Path("examples/minimal"), desktop / "game.storypack")
    write_delivery_hashes(desktop)
    assert not validate(desktop, "--strict")
    other = pack_storypack(Path("examples/ferry-lantern"), tmp_path / "story.storypack")
    web = export_static_player(other, tmp_path, cover=tmp_path / "cover.png", desktop=desktop)
    assert "WEB_DESKTOP" in validate(web, "--strict", ok=False)
    shutil.copyfile(web / "package.json", desktop / "game.storypack")
    write_delivery_hashes(desktop)
    assert "FILE_MISSING" in validate(desktop, "--strict", ok=False)


def test_portable_studio_includes_style_dependencies_without_unrelated_plugins(
    tmp_path, monkeypatch
):
    root = Path(__file__).resolve().parents[3]
    stage = runpy.run_path(str(root / "tools/build_windows.py"))["stage_files"]
    allowed = [
        "LICENSE",
        "python/n2s/cli/validate_plugins.py",
        "python/n2s/cli/validation.py",
        "python/n2s/core/sentences.py",
        "python/n2s/stages/ai/direction_music.py",
        "python/n2s/stages/ai/direction_sfx.py",
        "python/n2s/stages/sentence_joins.py",
        "runtimes/godot-player/scripts/core/reading_tracks.gd",
        "runtimes/godot-player/scripts/workshop/art_style.gd",
        "runtimes/godot-player/fonts/OFL.txt",
        "runtimes/godot-player/ui/icons/LICENSE",
        "plugins/presets/visual_scifi/preset.json",
        "plugins/presets/preset_literary/preset.json",
        "plugins/styles/classic_narrative/style.json",
    ]

    def tracked(command, cwd):
        assert command[:4] == ["git", "ls-files", "-z", "--"] and cwd == root
        paths = [Path(p) for p in command[4:]]
        assert all(not Path("plugins/addons/user").is_relative_to(p) for p in paths)
        assert all(not Path("workspaces/me").is_relative_to(p) for p in paths)
        return b"\x00".join(
            name.encode() for name in allowed if any(Path(name).is_relative_to(p) for p in paths)
        )

    out, project = tmp_path / "studio", tmp_path / "godot"
    (project / "themes").mkdir(parents=True)
    monkeypatch.setattr(subprocess, "check_output", tracked)
    stage(out, project)
    for name in allowed:
        path = Path(name)
        staged = (
            project / path.relative_to("runtimes/godot-player")
            if name.startswith("runtimes/")
            else out / path
        )
        assert staged.read_bytes() == (root / path).read_bytes()
    assert not validate(out / "plugins", "--strict")


@pytest.mark.parametrize(
    ("variant", "error"),
    [
        ("independent", None),
        ("restaged", None),
        ("missing_book", "缺少示例"),
        ("missing_poster", "缺少示例"),
        ("same_id", "存档编号"),
        ("same_id_across_stories", "存档编号"),
        ("shortened", "剧情或配乐不一致"),
        ("music_changed", "剧情或配乐不一致"),
        ("private", "PRIVATE_PACKAGE"),
        ("private_standalone", "PRIVATE_PACKAGE"),
        ("extra_file", "PRIVATE_FILE"),
    ],
)
def test_portable_studio_checks_all_demos_and_compares_editions_within_story(
    tmp_path, variant, error
):
    root = Path(__file__).resolve().parents[3]
    stage = runpy.run_path(str(root / "tools/build_windows.py"))["stage_demos"]
    inputs = tmp_path / "release"
    demos = tmp_path / "studio/examples"
    editions = ("fourth-key", "qiyun-rain", "wenjiu")
    fixtures = ("guxiang", "kongyiji", "minimal")
    if variant in {"restaged", "shortened", "music_changed", "same_id"}:
        # 用同一故事的两个版本单独验证跨版本约束，不依赖当前书架的选书。
        editions = ("standalone", "first", "alternate")
        fixtures = ("guxiang", "minimal", "minimal")
        stage.__globals__["DEMO_GROUPS"] = (editions[:1], editions[1:])
    for number, edition in enumerate(editions, start=1):
        fixture = fixtures[number - 1]
        source = shutil.copytree(root / "examples" / fixture, tmp_path / edition)
        manifest = json.loads((source / "manifest.json").read_bytes())
        if edition == "alternate":
            ending = source / "story/scenes/sc_0003.json"
            scene = json.loads(ending.read_bytes())
            scene["blocks"][0]["position"] = "left"
            if variant == "shortened":
                scene["blocks"].pop()
            if variant == "music_changed":
                scene["blocks"].append(
                    {"id": "b_00000000", "type": "command", "command": "music", "action": "stop"}
                )
            atomic_write_json(ending, scene)
        duplicate = (variant, number) in {("same_id", 3), ("same_id_across_stories", 2)}
        save_id = number - 1 if duplicate else number
        manifest["package_id"] = f"urn:n2s:00000000-0000-4000-8000-{save_id:012d}"
        atomic_write_json(source / "manifest.json", manifest)
        public = (variant, number) not in {("private", 2), ("private_standalone", 1)}
        book = pack_storypack(source, inputs / f"{edition}.storypack", public=public)
        Image.new("RGB", (16, 9)).save(book.with_suffix(".webp"))
    if variant == "extra_file":
        with ZipFile(book, "a") as archive:
            archive.writestr("personal.txt", b"private")
    if variant == "missing_book":
        book.unlink()
    if variant == "missing_poster":
        book.with_suffix(".webp").unlink()
    (inputs / "private.storypack").write_bytes(b"private")
    if error:
        with pytest.raises(ValueError, match=error):
            stage(inputs, demos)
    else:
        stage(inputs, demos)
        assert {p.name for p in demos.iterdir()} == {
            f"{name}.{ext}" for name in editions for ext in ("storypack", "webp")
        }
        for path in demos.iterdir():
            assert file_sha256(path) == file_sha256(inputs / path.name)
