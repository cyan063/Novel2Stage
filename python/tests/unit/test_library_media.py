"""素材库导入、素材方案、背景/音乐视图（设计文档 6.16.5 / 6.16.3）。全部离线。"""

import hashlib
import json
import os
import shutil
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest

from n2s.core.library_convention import BUNDLED_MUSIC_ID, BUNDLED_PORTRAITS_ID
from n2s.pipeline.runner import build_workspace, init_workspace, load_workspace
from n2s.resolvers import make_silent_wav
from n2s.resolvers.local_library import LocalLibraryResolver
from n2s.studio import StudioService, create_studio_server
from n2s.studio.image_gen import FakeImageBackend, ImageRequest
from n2s.studio.library import (
    LIBRARY_ID_RE,
    MAX_FILES,
    ImportRequest,
    LibraryError,
    LibraryRegistry,
    ScanItem,
    ScanReport,
    import_library,
    is_safe_rel,
    read_library_license,
    scan_directory,
    validate_import,
)
from n2s.studio.library_selection import browse_items, library_summary
from n2s.studio.media_view import background_locations, media_coverage, music_tracks

TOKEN = "lib-token"
REPO = Path(__file__).resolve().parents[3]
PNG = FakeImageBackend().generate(ImageRequest(prompt="x", seed=1)).png
OGG = b"OggS" + b"0" * 64


def _call(
    base: str, method: str, path: str, body: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{base}{path}", data=data, method=method)
    req.add_header("X-N2S-Token", TOKEN)
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=utf-8")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def make_pack(root: Path) -> Path:
    (root / "bg").mkdir(parents=True)
    (root / "ch" / "孔乙己").mkdir(parents=True)
    (root / "bgm").mkdir()
    (root / "bg" / "酒馆_night.png").write_bytes(PNG)
    (root / "ch" / "孔乙己" / "happy.png").write_bytes(PNG)
    (root / "bgm" / "calm_slow.ogg").write_bytes(OGG)
    (root / "notes.txt").write_text("hi", encoding="utf-8")
    (root / "random.png").write_bytes(PNG)
    return root


def test_music_catalog_is_searchable_and_has_verified_sources() -> None:
    folder = REPO / "plugins/libraries" / BUNDLED_MUSIC_ID
    report = scan_directory(folder)
    hits = browse_items(report, "bgm", "钢琴 慢速 snowfall")
    assert len(hits) == 1 and "无缝循环" in hits[0]["labels"]["tags"]
    assert any(t.startswith("时长:") for t in hits[0]["labels"]["tags"])
    for item in report.manifest.assets:
        lic = report.manifest.licenses[item.license_ref]
        assert lic.spdx == "CC0-1.0" and lic.author and lic.source_url
        assert hashlib.sha256((folder / item.file).read_bytes()).hexdigest() == item.sha256


def test_music_style_rotation_preview_and_manual_selection(tmp_path: Path) -> None:
    text = tmp_path / "novel.txt"
    text.write_text("第一章 清晨\n灯影落在窗边。\n第二章 午后\n落叶飘过窗台。", encoding="utf-8")
    ws = init_workspace(text, tmp_path / "demo.n2s")
    (ws.root / "work.json").write_text('{"genre_preset":"preset_wuxia"}', encoding="utf-8")
    library = tmp_path / "tracks"
    library.mkdir()
    rows = []
    for index, style in enumerate(["现代", "武侠", "古风"]):
        name = f"{index}.wav"
        (library / name).write_bytes(make_silent_wav(400 + index * 100))
        rows.append({"file": name, "kind": "bgm", "tag": "calm_slow", "tags": [style]})
    manifest = library / "library.json"
    manifest.write_text(json.dumps({"assets": rows}), encoding="utf-8")
    full, report = build_workspace(ws, library_dirs=[library])
    assert report.ok, report.issues
    tracks = [a for a in full.assets if a.kind == "bgm"]
    assert len(tracks) == 2
    assert {(full.root / a.file).read_bytes() for a in tracks} == {
        (library / name).read_bytes() for name in ("1.wav", "2.wav")
    }
    preview, report = build_workspace(ws, library_dirs=[library], chapter_ids=[full.chapters[1].id])
    assert report.ok
    second = next(a for a in preview.assets if a.kind == "bgm")
    assert second.id == "bgm.calm_slow.v2"
    assert second.sha256 == next(a.sha256 for a in tracks if a.id == second.id)
    rows[0].update(id="bgm.calm_slow", selected=True)
    manifest.write_text(json.dumps({"assets": rows}), encoding="utf-8")
    assert LocalLibraryResolver([library]).selected_asset(second.id, second.request)
    rebuilt, report = build_workspace(ws, library_dirs=[library])
    assert report.ok
    chosen = [a for a in rebuilt.assets if a.kind == "bgm"]
    assert len(chosen) == 1 and chosen[0].extensions["library_selected"]
    assert (rebuilt.root / chosen[0].file).read_bytes() == (library / "0.wav").read_bytes()
    same_recording = [
        dict(id=a.id, tag=a.request.tag, kind="bgm", state="lib", sha256=chosen[0].sha256)
        for a in tracks
    ]
    assert music_tracks(same_recording)["bgm"][0]["count"] == 1


def test_bundled_music_is_default_and_yields_to_project_library(tmp_path: Path) -> None:
    text = tmp_path / "novel.txt"
    text.write_text("灯影落在窗边。", encoding="utf-8")
    ws = init_workspace(text, tmp_path / "demo.n2s")

    pkg, _ = build_workspace(ws)
    stock = next(asset for asset in pkg.assets if asset.kind == "bgm")
    assert stock.extensions["bundled_music"] is True
    assert pkg.licenses[stock.license_ref].spdx == "CC0-1.0"

    svc = StudioService(tmp_path, settings_path=tmp_path / "settings.json")
    try:
        assert BUNDLED_MUSIC_ID in svc._media_library_sources(ws.root)
        library = tmp_path / "original-music"
        (library / "bgm").mkdir(parents=True)
        preference = make_silent_wav(400)
        # A same-theme project track outranks the built-in exact match, even on rebuild.
        (library / "bgm" / "calm.wav").write_bytes(preference)
        rebuilt, _ = build_workspace(ws, library_dirs=[library])
        chosen = next(asset for asset in rebuilt.assets if asset.kind == "bgm")
        assert not chosen.extensions.get("bundled_music")
        assert (ws.default_pack_dir / chosen.file).read_bytes() == preference

        config = ws.root / "n2s.toml"
        config.write_text(
            config.read_text(encoding="utf-8").replace(
                "[assets]", "[assets]\nbundled_music = false", 1
            ),
            encoding="utf-8",
        )
        disabled = load_workspace(ws.root)
        assert BUNDLED_MUSIC_ID not in svc._media_library_sources(ws.root)
        rebuilt, _ = build_workspace(disabled, pack_out_dir=tmp_path / "silent")
        assert next(asset for asset in rebuilt.assets if asset.kind == "bgm").resolver == (
            "placeholder"
        )
    finally:
        svc.close()


@pytest.fixture()
def env(tmp_path: Path):
    ws_root = tmp_path / "ws"
    ws_root.mkdir()
    init_workspace(
        REPO / "eval" / "gold" / "kongyiji" / "source.txt", ws_root / "kongyiji.n2s", title="孔乙己"
    )
    build_workspace(load_workspace(ws_root / "kongyiji.n2s"), llm=None)
    svc = StudioService(ws_root, settings_path=tmp_path / "settings.json", token=TOKEN)
    server, _ = create_studio_server(ws_root, port=0, service=svc)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base, svc, make_pack(tmp_path / "pack"), ws_root / "kongyiji.n2s"
    finally:
        server.shutdown()
        server.server_close()
        svc.close()


@pytest.mark.parametrize(
    ("rel", "ok"),
    [
        ("bg/a.png", True),
        ("ch/角色/h.png", True),
        ("", False),
        ("/etc/passwd", False),
        ("../x.png", False),
        ("a/../../x", False),
        ("a\\b.png", False),
        ("C:/x.png", False),
        ("a/./b.png", False),
    ],
)
def test_is_safe_rel(rel: str, ok: bool) -> None:
    assert is_safe_rel(rel) is ok


def test_scan_classifies_recognized_unclassified_and_skipped(tmp_path: Path) -> None:
    rep = scan_directory(make_pack(tmp_path / "p")).to_dict()
    assert rep["counts"]["recognized"] == 3 and rep["counts"]["unclassified"] == 1
    assert rep["counts"]["by_kind"] == {"background": 1, "bgm": 1, "portrait": 1}
    assert [s["file"] for s in rep["skipped"]] == ["notes.txt"]
    bg = next(i for i in rep["recognized"] if i["asset_kind"] == "background")
    assert bg["labels"]["location"] == "酒馆" and bg["labels"]["time_of_day"] == "night"
    assert rep["unclassified"][0]["file"] == "random.png"


def test_scan_is_read_only(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "p")
    before = sorted(p.relative_to(pack).as_posix() for p in pack.rglob("*"))
    scan_directory(pack)
    assert sorted(p.relative_to(pack).as_posix() for p in pack.rglob("*")) == before


def test_scan_rejects_non_directory(tmp_path: Path) -> None:
    with pytest.raises(LibraryError):
        scan_directory(tmp_path / "missing")
    f = tmp_path / "f.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(LibraryError):
        scan_directory(f)


def test_scan_ignores_symlinks_that_escape_the_folder(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "p")
    outside = tmp_path / "secret.png"
    outside.write_bytes(PNG)
    link = pack / "bg" / "escape_day.png"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this platform")
    rep = scan_directory(pack).to_dict()
    assert all("escape" not in i["file"] for i in rep["recognized"] + rep["unclassified"])
    assert any("符号链接" in s["reason"] for s in rep["skipped"])


def test_scan_caps_file_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("n2s.studio.library.MAX_FILES", 3)
    pack = tmp_path / "p"
    (pack / "bg").mkdir(parents=True)
    for i in range(8):
        (pack / "bg" / f"loc{i}_day.png").write_bytes(PNG)
    rep = scan_directory(pack)
    assert rep.truncated and len(rep.items) == 3
    assert MAX_FILES > 3


def test_scan_skips_oversized_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("n2s.studio.library.MAX_FILE_BYTES", 10)
    pack = tmp_path / "p"
    (pack / "bg").mkdir(parents=True)
    (pack / "bg" / "big_day.png").write_bytes(PNG)
    rep = scan_directory(pack).to_dict()
    assert rep["counts"]["recognized"] == 0 and any("过大" in s["reason"] for s in rep["skipped"])


@pytest.mark.parametrize("bad", ["", "A", "has space", "../x", "UPPER", "x" * 60, "a/b"])
def test_library_id_validation(bad: str) -> None:
    assert LIBRARY_ID_RE.match(bad) is None
    errs = validate_import(ImportRequest("d", bad, "n", "background", license_spdx="CC0-1.0"))
    assert any("编号" in e for e in errs)


def test_validate_import_requires_license_or_explicit_unknown() -> None:
    base = {"source_dir": "d", "library_id": "ok-id", "name": "n", "kind": "background"}
    assert any("许可证" in e for e in validate_import(ImportRequest(**base)))
    assert validate_import(ImportRequest(**base, confirm_unknown_license=True)) == []
    assert validate_import(ImportRequest(**base, license_spdx="CC-BY-4.0")) == []
    bad = validate_import(ImportRequest(**base, license_spdx="MIT; rm -rf /"))
    assert any("许可证标识" in e for e in bad)
    assert any(
        "类型" in e
        for e in validate_import(ImportRequest(**{**base, "kind": "nope"}, license_spdx="MIT"))
    )


def test_import_copies_without_touching_source_and_writes_manifest(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "p")
    before = sorted(p.relative_to(pack).as_posix() for p in pack.rglob("*"))
    res = import_library(
        ImportRequest(str(pack), "pk", "包", "background", license_spdx="CC-BY-4.0", author="我"),
        tmp_path / "libs",
    )
    assert res["imported"] == 3 and res["license"] == "CC-BY-4.0" and not res["license_unknown"]
    assert sorted(p.relative_to(pack).as_posix() for p in pack.rglob("*")) == before
    dest = tmp_path / "libs" / "pk"
    manifest = json.loads((dest / "library.json").read_text(encoding="utf-8"))
    assert manifest["default_license"]["spdx"] == "CC-BY-4.0"
    assert manifest["default_license"]["author"] == "我"
    assert manifest["default_license"]["confirmed_by_user"] is True
    assert (dest / "bg" / "酒馆_night.png").read_bytes() == PNG
    assert not (dest / "notes.txt").exists() and not (dest / "random.png").exists()
    assert read_library_license(dest) == "CC-BY-4.0"


def test_import_unknown_license_is_recorded_as_unknown_and_unconfirmed(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "p")
    res = import_library(
        ImportRequest(str(pack), "pk", "包", "background", confirm_unknown_license=True),
        tmp_path / "libs",
    )
    assert res["license_unknown"] is True
    lic = json.loads((tmp_path / "libs" / "pk" / "library.json").read_text(encoding="utf-8"))
    assert lic["default_license"]["spdx"] == "unknown"
    assert lic["default_license"]["confirmed_by_user"] is False


def test_import_can_include_unclassified_files_on_request(tmp_path: Path) -> None:
    pack = make_pack(tmp_path / "p")
    res = import_library(
        ImportRequest(
            str(pack), "pk", "包", "portrait", license_spdx="CC0-1.0", include_unclassified=True
        ),
        tmp_path / "libs",
    )
    assert res["imported"] == 4


def test_import_is_atomic_on_failure_and_refuses_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = make_pack(tmp_path / "p")
    real_copy = shutil.copyfile
    calls = {"n": 0}

    def flaky(src: Any, dst: Any, *a: Any, **k: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk full")
        return real_copy(src, dst, *a, **k)

    monkeypatch.setattr("n2s.studio.library.shutil.copyfile", flaky)
    with pytest.raises(OSError):
        import_library(
            ImportRequest(str(pack), "pk", "包", "background", license_spdx="CC0-1.0"),
            tmp_path / "libs",
        )
    assert not (tmp_path / "libs" / "pk").exists()
    assert not (tmp_path / "libs" / ".pk.importing").exists()
    monkeypatch.undo()
    import_library(
        ImportRequest(str(pack), "pk", "包", "background", license_spdx="CC0-1.0"),
        tmp_path / "libs",
    )
    with pytest.raises(LibraryError):
        import_library(
            ImportRequest(str(pack), "pk", "包", "background", license_spdx="CC0-1.0"),
            tmp_path / "libs",
        )


def test_import_rejects_empty_or_unrecognizable_source(tmp_path: Path) -> None:
    (tmp_path / "e").mkdir()
    with pytest.raises(LibraryError, match="没有可导入"):
        import_library(
            ImportRequest(str(tmp_path / "e"), "pk", "包", "background", license_spdx="CC0-1.0"),
            tmp_path / "libs",
        )


def test_registry_roundtrip_enable_remove_and_garbage(tmp_path: Path) -> None:
    path = tmp_path / "reg.json"
    reg = LibraryRegistry(path)
    d = tmp_path / "lib"
    d.mkdir()
    reg.register("a-lib", d, name="甲", kind="music")
    assert reg.enabled_dirs() == [d.resolve()]
    assert reg.set_enabled("a-lib", False) and reg.enabled_dirs() == []
    assert reg.set_enabled("nope", True) is False
    assert LibraryRegistry(path).get("a-lib")["enabled"] is False
    assert reg.remove("a-lib") and reg.remove("a-lib") is False
    with pytest.raises(LibraryError):
        reg.register("Bad Id", d, name="x", kind="music")
    with pytest.raises(LibraryError):
        reg.register("ok-id", d, name="x", kind="weird")
    path.write_text("{not json", encoding="utf-8")
    assert LibraryRegistry(path).list() == []
    path.write_text(
        json.dumps({"libraries": {"x": "str", "y": {"dir": "/missing"}}}), encoding="utf-8"
    )
    rows = LibraryRegistry(path).list()
    assert [r["id"] for r in rows] == ["y"] and rows[0]["exists"] is False


def test_registry_enabled_dirs_filters_by_plan_and_missing_dirs(tmp_path: Path) -> None:
    reg = LibraryRegistry(tmp_path / "r.json")
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    reg.register("lib-a", a, name="a", kind="music")
    reg.register("lib-b", b, name="b", kind="music")
    assert reg.enabled_dirs(["lib-a"]) == [a.resolve()]
    assert reg.enabled_dirs([]) == []
    shutil.rmtree(b)
    assert reg.enabled_dirs() == [a.resolve()]


def test_background_locations_collapse_time_weather_matrix_and_take_worst_state() -> None:
    items = [
        {
            "kind": "background",
            "id": "bg.loc_a.night",
            "location": "loc_a",
            "time_of_day": "night",
            "state": "lib",
            "file": "x",
        },
        {
            "kind": "background",
            "id": "bg.loc_a.day",
            "location": "loc_a",
            "time_of_day": "day",
            "state": "placeholder",
            "file": "y",
        },
        {
            "kind": "background",
            "id": "bg.loc_b.day",
            "location": "loc_b",
            "time_of_day": "day",
            "state": "gen",
            "file": "z",
        },
        {"kind": "portrait", "id": "p", "state": "lib"},
    ]
    rows = background_locations(items, {"loc_a": "客栈"})
    assert [r["location"] for r in rows] == ["loc_a", "loc_b"]
    a = rows[0]
    assert a["name"] == "客栈" and a["state"] == "placeholder" and a["combo_count"] == 2
    assert rows[1]["name"] == "loc_b" and rows[1]["state"] == "gen"


def test_music_tracks_group_by_theme_and_separate_ambient_sfx() -> None:
    items = [
        {"kind": "bgm", "id": "bgm.calm_slow", "tag": "calm_slow", "state": "lib"},
        {"kind": "bgm", "id": "bgm.tense_mid", "tag": "tense_mid", "state": "placeholder"},
        {"kind": "ambient", "id": "amb.rain", "tag": "rain", "state": "placeholder"},
        {"kind": "sfx", "id": "sfx.sigh", "state": "placeholder"},
    ]
    music = music_tracks(items)
    assert [t["tag"] for t in music["bgm"]] == ["calm_slow", "tense_mid"]
    assert music["ambient"][0]["tag"] == "rain" and music["sfx"][0]["tag"] == "sigh"
    cov = media_coverage([*items, {"kind": "background", "state": "lib"}])
    assert cov["music"]["total"] == 4 and cov["background"]["real"] == 1


def test_media_views_degrade_on_empty_input() -> None:
    assert background_locations([], {}) == []
    assert music_tracks([]) == {"bgm": [], "ambient": [], "sfx": []}


def test_libraries_endpoints_roundtrip_and_error_codes(env) -> None:
    base, svc, pack, _ws_dir = env
    code, res = _call(base, "POST", "/api/studio/libraries/preview", {"source_dir": str(pack)})
    assert code == 200 and res["counts"]["recognized"] == 3
    code, err = _call(
        base, "POST", "/api/studio/libraries/preview", {"source_dir": str(pack / "nope")}
    )
    assert code == 400
    body = {
        "source_dir": str(pack),
        "library_id": "my-pack",
        "name": "我的包",
        "kind": "background",
    }
    code, err = _call(base, "POST", "/api/studio/libraries/import", body)
    assert code == 400 and "许可证" in err["error"]
    code, ok = _call(
        base, "POST", "/api/studio/libraries/import", {**body, "license_spdx": "CC0-1.0"}
    )
    assert code == 201 and ok["imported"] == 3
    code, _dup = _call(
        base, "POST", "/api/studio/libraries/import", {**body, "license_spdx": "CC0-1.0"}
    )
    assert code == 400
    code, listing = _call(base, "GET", "/api/studio/libraries")
    assert code == 200
    assert [r["id"] for r in listing["libraries"] if not r.get("builtin")] == ["my-pack"]
    assert listing["kinds"] == ["portrait", "background", "cg", "music", "sfx", "voice"]
    assert next(r["kind"] for r in listing["libraries"] if r.get("sfx_count")) == "sfx"
    builtin = next(row for row in listing["libraries"] if row.get("track_count"))
    assert builtin["enabled"] and builtin["track_count"] > 0
    assert listing["unknown_license_count"] == 1  # Bundled portrait examples.
    code, off = _call(base, "POST", "/api/studio/libraries/my-pack/enabled", {"enabled": False})
    assert code == 200 and off["enabled"] is False
    code, _miss = _call(base, "POST", "/api/studio/libraries/nope/enabled", {"enabled": True})
    assert code == 404
    code, _rem = _call(base, "DELETE", "/api/studio/libraries/my-pack")
    assert code == 200
    assert (svc.libraries_root / "my-pack").is_dir(), "removal only unregisters; files are kept"
    code, _miss = _call(base, "DELETE", "/api/studio/libraries/my-pack")
    assert code == 404


def test_browse_tags_group_unseen_series_and_compare_item_sets_without_changing_sources():
    tags = [
        ["雾港 ０１", "索引：雾港", "FOG_bank", "赤潮", "名称:插画甲", "P840", "时长:3:20"],
        ["雾港（02）", "fog-bank", "高架桥", "名称:插画乙", "P841"],
        ["星尘-1", "索引:赤潮", "Stardust", "3D", "车站 12", "潮汐01", "纪年 2018"],
        ["星尘_2", "星尘", "STARDUST", "3D", "第2站", "2025", "潮汐02", "纪年 2019"],
    ]
    report = ScanReport(
        root=".",
        items=[
            ScanItem(f"bg/{i}.png", "background", 1, {"tags": row}) for i, row in enumerate(tags)
        ],
    )
    summary = library_summary(report)
    counts, groups = summary["tag_counts"], summary["tag_groups"]
    assert counts == {
        "雾港": 2,
        "fog bank": 2,
        "赤潮": 2,
        "高架桥": 1,
        "星尘": 2,
        "stardust": 2,
        "3d": 2,
        "车站 12": 1,
        "第2站": 1,
        "2025": 1,
        "潮汐": 2,
        "纪年 2018": 1,
        "纪年 2019": 1,
    }
    assert groups["雾港"] == groups["fog bank"] != groups["赤潮"]
    assert groups["星尘"] == groups["stardust"] != groups["雾港"]
    for name, count in counts.items():
        assert len(browse_items(report, None, "", tag=name)) == count
    (hit,) = browse_items(report, None, "雾港 01", tag="Fog_Bank")
    assert hit["labels"]["tags"] == tags[0] and hit["browse_tags"] == ["雾港", "fog bank", "赤潮"]
    assert len(browse_items(report, None, "插画乙")) == 1


def test_tag_aliases_match_single_language_imports_without_substring_hits():
    report = ScanReport(
        root=".",
        items=[
            ScanItem("one.png", "portrait", 1, {"tags": ["索引:男", "ＭＡＬＥ", "男"]}),
            ScanItem("two.png", "portrait", 1, {"tags": ["Male"]}),
            ScanItem("three.png", "portrait", 1, {"tags": ["男"]}),
            ScanItem("four.png", "portrait", 1, {"tags": ["female"]}),
        ],
    )
    assert library_summary(report)["tag_counts"] == {"男": 3, "女": 1}
    for term in ("male", "男"):
        assert len(browse_items(report, None, "", tag=term)) == 3
        assert len(browse_items(report, None, term)) == 3


def test_library_exact_tags_ai_metadata_and_scope(env, tmp_path: Path) -> None:
    base, svc, _, _ = env
    for key, tags, entry in (
        ("rain", ["古风", "索引:古风", "禁用于生成式AI"], {}),
        ("ink", ["索引:古风", "索引:AI来源"], {}),
        ("other", ["古风场景"], {"generated": True}),
        ("source", ["古风"], {"license_ref": "gen"}),
    ):
        folder = tmp_path / key
        folder.mkdir()
        (folder / "same.png").write_bytes(PNG)
        manifest = {
            "licenses": {"gen": {"generator": {"model": "sample"}}},
            "assets": [{"file": "same.png", "kind": "portrait", "tags": tags, **entry}],
        }
        (folder / "library.json").write_text(json.dumps(manifest), encoding="utf-8")
        svc.libraries.register(key, folder, name=key, kind="portrait")
    svc.libraries.register("lost", tmp_path / "lost", name="lost", kind="music")
    svc.set_library_enabled("ink", False)
    _, data = _call(base, "GET", "/api/studio/libraries")
    rows = {r["id"]: r for r in data["libraries"] if not r.get("builtin")}
    assert {k for k, r in rows.items() if r["has_ai"]} == {"ink", "other", "source"}
    assert rows["rain"]["tag_counts"]["古风"] == rows["rain"]["asset_count"] == 1
    assert rows["lost"]["asset_count"] == 0
    params = {"library": ["ink", "other", "rain", "ink"], "tag": "古风"}
    path = "/api/studio/libraries/items?" + urllib.parse.urlencode(params, doseq=True)
    code, page = _call(base, "GET", path)
    assert code == 200 and page["total"] == 2
    assert [item["library"] for item in page["items"]] == ["ink", "rain"]
    assert _call(base, "GET", path + "&offset=1")[1]["items"] == page["items"][1:]
    query = urllib.parse.urlencode({"q": "AI来源"})
    assert _call(base, "GET", f"{path}&{query}")[1]["items"] == page["items"][:1]


def test_batch_library_toggle_validates_before_saving(env) -> None:
    base, svc, pack, _ = env
    for key in ("one", "two", "hidden"):
        svc.libraries.register(key, pack, name=key, kind="portrait")
    path = "/api/studio/libraries/enabled"
    body = {"libraries": ["one", "two"], "enabled": False}
    assert _call(base, "POST", path, {**body, "enabled": "false"})[0] == 400
    assert _call(base, "POST", path, {**body, "libraries": ["one", "missing"]})[0] == 404
    assert svc.libraries.get("one")["enabled"]
    assert _call(base, "POST", path, body)[0] == 200
    saved = LibraryRegistry(svc.libraries.path)
    assert [r["id"] for r in saved.list() if r["enabled"]] == ["hidden"]
    assert _call(base, "POST", path, {**body, "enabled": True})[0] == 200
    assert all(r["enabled"] for r in svc.libraries.list())


def test_legacy_media_groups_display_without_changing_registration(env, tmp_path: Path) -> None:
    _, svc, _, _ = env
    for lib_id, registered, files in (
        ("sounds", "music", ["sfx/door.ogg", "amb/rain.ogg"]),
        ("art", "background", ["cg/reunion.png"]),
        ("mixed", "music", ["sfx/door.ogg", "bgm/theme.ogg"]),
    ):
        source = tmp_path / lib_id
        for file in files:
            (source / file).parent.mkdir(parents=True, exist_ok=True)
            (source / file).write_bytes(b"sample")
        svc.import_library_dir(
            dict(
                source_dir=str(source),
                library_id=lib_id,
                name=lib_id,
                kind=registered,
                license_spdx="CC0-1.0",
            )
        )
    rows = svc.list_libraries()["libraries"]
    assert {r["id"]: r["kind"] for r in rows if not r.get("builtin")} == {
        "sounds": "sfx",
        "art": "cg",
        "mixed": "music",
    }
    assert svc.libraries.get("sounds")["kind"] == "music"


def test_global_library_preview_keeps_mixed_and_unclassified_media_read_only(env) -> None:
    base, svc, pack, _ = env
    portrait = "ch/孔乙己/happy.png"
    (pack / "library.json").write_text(
        json.dumps(
            {
                "assets": [
                    {
                        "file": portrait,
                        "action": "作揖",
                        "outfit": "长衫",
                        "tags": ["古风", "书生"],
                        "license": {"spdx": "CC-BY-4.0"},
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    svc.import_library_dir(
        {
            "source_dir": str(pack),
            "library_id": "mixed",
            "name": "混合包",
            "kind": "background",
            "include_unclassified": True,
            "license_spdx": "CC0-1.0",
        }
    )
    svc.set_library_enabled("mixed", False)
    path = "/api/studio/libraries/mixed"
    code, page = _call(base, "GET", path + "/items")
    assert code == 200 and page["total"] == 4
    assert {row["asset_kind"] for row in page["items"]} == {"background", "portrait", "bgm", None}
    query = urllib.parse.urlencode({"q": "长衫 作揖 书生"})
    _, filtered = _call(base, "GET", f"{path}/items?{query}")
    [row] = filtered["items"]
    assert row["labels"]["expression"] == "happy" and row["license"] == "CC-BY-4.0"
    for file in (portrait, "bgm/calm_slow.ogg", "random.png"):
        req = urllib.request.Request(
            f"{base}{path}/preview?{urllib.parse.urlencode({'file': file})}",
            headers={"X-N2S-Token": TOKEN},
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            assert response.read() == (pack / file).read_bytes()
    for file in ("../random.png", "library.json", "notes.txt"):
        assert _call(base, "GET", f"{path}/preview?file={file}")[0] == 404
    assert _call(base, "GET", "/api/studio/libraries/builtin%3A..%2Fmixed/items")[0] == 404
    assert "mixed" not in svc._media_library_sources(svc._project_dir("kongyiji"))
    svc.remove_library("mixed")
    assert _call(base, "GET", path + "/items")[0] == 404


def test_zip_library_roundtrip_reads_labels_and_suggests_available_id(env, tmp_path: Path) -> None:
    base, svc, _pack, _ws = env
    archive = tmp_path / "夜行配乐.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr(
            "包装层/library.json",
            json.dumps(
                {
                    "library": {"id": "night-music", "name": "夜行曲库"},
                    "default_license": {"spdx": "CC0-1.0", "author": "Test composer"},
                    "assets": [{"kind": "bgm", "file": "audio/moon.ogg", "tag": "calm_slow"}],
                },
                ensure_ascii=False,
            ),
        )
        bundle.writestr("包装层/audio/moon.ogg", OGG)
    original_bytes = archive.read_bytes()
    source = {"source_dir": str(archive)}
    code, preview = _call(base, "POST", "/api/studio/libraries/preview", source)
    assert code == 200
    assert preview["suggested_name"] == "夜行曲库"
    assert preview["suggested_id"] == "night-music"
    assert preview["licenses_complete"]
    assert preview["counts"]["by_kind"] == {"bgm": 1}
    assert preview["recognized"][0]["labels"]["tag"] == "calm_slow"
    assert not svc.libraries_root.exists()
    code, result = _call(
        base,
        "POST",
        "/api/studio/libraries/import",
        {
            **source,
            "library_id": preview["suggested_id"],
            "name": preview["suggested_name"],
            "kind": "music",
        },
    )
    assert code == 201 and result["imported"] == 1
    installed = Path(result["dir"])
    assert (installed / "audio" / "moon.ogg").read_bytes() == OGG
    assert archive.read_bytes() == original_bytes
    code, preview = _call(base, "POST", "/api/studio/libraries/preview", source)
    assert code == 200 and preview["suggested_id"] == "night-music-2"


@pytest.mark.parametrize("unsafe_name", ["../track.wav", "pack/COM1.ogg", "pack/clip.ogg."])
def test_zip_library_rejects_unsafe_paths(tmp_path: Path, unsafe_name: str) -> None:
    archive = tmp_path / "invalid.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr(unsafe_name, OGG)
    target = tmp_path / "installed"
    with pytest.raises(LibraryError, match="不安全"):
        import_library(ImportRequest(str(archive), "unsafe", "无效包", "music"), target)
    assert not target.exists()


def test_unknown_license_libraries_are_counted(env) -> None:
    base, _svc, pack, _ws_dir = env
    code, _ = _call(
        base,
        "POST",
        "/api/studio/libraries/import",
        {
            "source_dir": str(pack),
            "library_id": "u-lib",
            "name": "u",
            "kind": "background",
            "confirm_unknown_license": True,
        },
    )
    assert code == 201
    code, listing = _call(base, "GET", "/api/studio/libraries")
    assert listing["unknown_license_count"] == 2


def test_asset_plan_writes_toml_preserves_manual_dirs_and_changes_resolution(env) -> None:
    base, _svc, pack, ws_dir = env
    manual = ws_dir.parent / "manual_lib"
    manual.mkdir()
    toml = ws_dir / "n2s.toml"
    toml.write_text(
        toml.read_text(encoding="utf-8").replace(
            "library_dirs = []", f"library_dirs = [{json.dumps(manual.as_posix())}]"
        ),
        encoding="utf-8",
    )
    _call(
        base,
        "POST",
        "/api/studio/libraries/import",
        {
            "source_dir": str(pack),
            "library_id": "my-pack",
            "name": "包",
            "kind": "portrait",
            "license_spdx": "CC0-1.0",
        },
    )
    code, plan = _call(
        base, "POST", "/api/studio/projects/kongyiji/assets/libraries", {"libraries": ["my-pack"]}
    )
    assert code == 200 and plan["libraries"] == ["my-pack"]
    dirs = [Path(d).as_posix() for d in load_workspace(ws_dir).library_dirs or []]
    assert manual.as_posix() in dirs and any(d.endswith("/my-pack") for d in dirs)

    build_workspace(load_workspace(ws_dir), llm=None, from_stage="s7_assets")
    code, assets = _call(base, "GET", "/api/studio/projects/kongyiji/assets")
    states = {i["expression"]: i["state"] for i in assets["items"] if i["kind"] == "portrait"}
    assert states["happy"] == "lib"

    code, plan = _call(
        base, "POST", "/api/studio/projects/kongyiji/assets/libraries", {"libraries": []}
    )
    dirs = [Path(d).as_posix() for d in load_workspace(ws_dir).library_dirs or []]
    assert manual.as_posix() in dirs and not any(d.endswith("/my-pack") for d in dirs)
    code, listing = _call(base, "GET", "/api/studio/libraries?project_id=kongyiji")
    assert listing["libraries"][0]["in_plan"] is False


def test_rematch_recovers_missing_portrait_tags_from_legacy_packages(env, tmp_path: Path) -> None:
    from n2s.core import load_package
    from n2s.pipeline.steps.assets import stage_assets

    _, _, _, ws_dir = env
    ws = load_workspace(ws_dir)
    pkg = load_package(ws.default_pack_dir)
    actor = next(c for c in pkg.characters if c.id == "char_kongyiji")
    actor.style_tags = []
    actor.variant_prompts = {}
    relative = next(c for c in pkg.characters if c.id != actor.id)
    relative.display_name = "四婶"
    actor.description = "四婶的儿子，穿长衫的读书人"
    for asset in pkg.assets:
        if asset.request.character == actor.id:
            asset.request.tags = []
            asset.request.prompt_hint = None
    library = tmp_path / "legacy"
    library.mkdir()
    (library / "face.png").write_bytes(PNG)
    face = dict(file="face.png", kind="portrait", character="generic", tags=["书生", "男"])
    (library / "library.json").write_text(json.dumps({"assets": [face]}), encoding="utf-8")
    ws.library_dirs = [library]
    counts = stage_assets(ws, pkg, tmp_path / "out", "portrait", "", {}, rematch=True)
    assert counts["matched"] > 0
    neutral = next(a for a in pkg.assets if a.id == "ch.char_kongyiji.neutral")
    assert neutral.resolver == "local_library"
    assert neutral.request.tags == []


def test_rematch_uses_live_plan_and_does_not_reapply_other_pages(env) -> None:
    from n2s.core import load_package

    base, svc, source, ws_dir = env
    project = "/api/studio/projects/kongyiji/assets"
    pack = load_workspace(ws_dir).default_pack_dir
    initial = load_package(pack)
    theme = next(a for a in initial.assets if a.kind == "bgm")
    sound = next(a for a in initial.assets if a.kind == "sfx")
    location = next(a for a in initial.assets if a.kind == "background")
    neutral = "ch.char_kongyiji.neutral"
    rows = [
        dict(file="face.png", kind="portrait", character="孔乙己", expression="neutral"),
        dict(file="room.png", kind="background", location=location.request.location),
        dict(file="theme.wav", kind="bgm", tag=theme.request.tag),
        dict(file="effect.wav", kind="sfx", tag=sound.request.tag),
    ]
    (source / "library.json").write_text(json.dumps({"assets": rows}), encoding="utf-8")
    for i, key in enumerate(["ink", "city"]):
        for row in rows:
            data = PNG if row["file"].endswith(".png") else make_silent_wav(400 + i * 100)
            (source / row["file"]).write_bytes(data)
        svc.import_library_dir(
            dict(
                source_dir=str(source),
                library_id=key,
                name=["古风水墨", "现代写实"][i],
                kind="portrait",
                license_spdx="CC0-1.0",
                author=key,
            )
        )

    def rematch(scope):
        status, job = _call(
            base, "POST", project + "/rebuild", {"asset_scope": scope, "rematch": True}
        )
        assert status == 202
        finished = svc.jobs.wait(job["job_id"], timeout=30)
        assert finished.status == "succeeded" and finished.summary["validation_ok"], finished
        pkg = load_package(pack)
        return finished.generation, {
            a.id: (pkg.licenses[a.license_ref].author, a) for a in pkg.assets
        }

    assert not _call(base, "GET", project)[1]["has_project_libraries"]
    assert _call(base, "POST", project + "/libraries", {"libraries": ["city", "ink"]})[0] == 200
    assert _call(base, "GET", project)[1]["has_project_libraries"]
    invalid = {"asset_scope": "portrait", "rematch": "true"}
    assert _call(base, "POST", project + "/rebuild", invalid)[0] == 400
    prefs = {"visual_style": "水墨古风", "music_preference": "古风、笛子"}
    assert _call(base, "POST", project + "/packs", prefs)[0] == 200
    counts, assets = rematch("portrait")
    assert counts["matched"] >= 1 and assets[neutral][0] == "ink"
    assert assets[location.id][1] == location and assets[theme.id][1] == theme
    assert rematch("background")[1][location.id][0] == "ink"
    counts, assets = rematch("music")
    assert counts["matched"] >= 2 and assets[theme.id][1].request.tags == ["古风", "笛子"]
    assert assets[theme.id][0] == assets[sound.id][0] == "ink"
    assert rematch("music")[0]["changed"] == 0
    prefs = {"visual_style": "现代", "music_preference": "现代"}
    assert _call(base, "POST", project + "/packs", prefs)[0] == 200
    assert rematch("music")[1][theme.id][0] == "city"
    lock = {"id": "pin", "op": "set_asset", "target": "ch.char_kongyiji.happy", "value": "custom"}
    overrides = ws_dir / "overrides.json"
    overrides.write_text(json.dumps({"entries": [lock]}), encoding="utf-8")
    assert rematch("portrait")[1][neutral][0] == "ink"
    overrides.write_text('{"entries":[]}', encoding="utf-8")
    svc.set_library_enabled("city", False)
    assert rematch("music")[1][theme.id][0] not in {"city", "ink"}
    svc.set_library_enabled("city", True)
    assert rematch("portrait")[1][neutral][0] == "city"
    svc.select_library_item(
        "kongyiji",
        {
            "kind": "bgm",
            "target": theme.request.tag,
            "library": "city",
            "file": "theme.wav",
        },
    )
    job = svc.rebuild_assets("kongyiji", scope="music", target=theme.request.tag)
    assert svc.jobs.wait(job.job_id, timeout=30).summary["validation_ok"]
    svc.remove_library("city")
    assert rematch("portrait")[1][neutral][1].resolver == "placeholder"
    assert rematch("music")[1][theme.id][1].extensions["library_selected"]
    assert all(path.name != "city" for _, path in svc._media_library_sources(ws_dir).values())
    svc.set_asset_plan_libraries("kongyiji", ["ink"])
    assert all(path.name != "city" for path in load_workspace(ws_dir).library_dirs)


def test_asset_plan_ignores_unknown_library_ids(env) -> None:
    base, _svc, _pack, _ws_dir = env
    code, plan = _call(
        base,
        "POST",
        "/api/studio/projects/kongyiji/assets/libraries",
        {"libraries": ["ghost", "../x"]},
    )
    assert code == 200 and plan["libraries"] == []


def test_media_endpoint_returns_locations_and_tracks(env) -> None:
    base, _svc, _pack, _ws_dir = env
    code, media = _call(base, "GET", "/api/studio/projects/kongyiji/media")
    assert code == 200
    assert media["backgrounds"] and media["backgrounds"][0]["name"]
    assert media["music"]["bgm"] and "background" in media["coverage"]
    assert "地点" in media["unit_note"]
    code, _miss = _call(base, "GET", "/api/studio/projects/nope/media")
    assert code == 404


def test_builtin_background_browse_and_manual_night_selection(env) -> None:
    base, svc, _, ws = env
    pid = "kongyiji"
    _, listing = _call(base, "GET", "/api/studio/libraries")
    stock = next(row for row in listing["libraries"] if row.get("background_count"))
    assert stock["kind"] == "background" and stock["license"] == "CC0-1.0"
    assert svc.browse_library(stock["id"], "", 0)["total"] == stock["background_count"]
    [row] = svc.list_library_items(pid, "background", "林间小径 night", 0)["items"]
    assert row["library"] == stock["id"]
    _, media = _call(base, "GET", f"/api/studio/projects/{pid}/media")
    target = media["backgrounds"][0]["location"]
    body = {"kind": "background", "library": stock["id"], "file": row["file"], "target": target}
    assert svc.select_library_item(pid, body)["selected"] == 1
    [entry] = json.loads((ws / "generated/library.json").read_bytes())["assets"]
    assert entry["time_of_day"] == "night"


def test_library_resolution_beats_placeholder_for_matching_background(env) -> None:
    base, _svc, _pack, ws_dir = env
    code, media = _call(base, "GET", "/api/studio/projects/kongyiji/media")
    loc = media["backgrounds"][0]["location"]
    lib = ws_dir.parent / "biglib"
    (lib / "bg").mkdir(parents=True)
    (lib / "bg" / f"{loc}_unknown.png").write_bytes(PNG)
    (lib / "library.json").write_text(
        json.dumps({"default_license": {"spdx": "CC0-1.0", "confirmed_by_user": True}}),
        encoding="utf-8",
    )
    code, _ = _call(
        base,
        "POST",
        "/api/studio/libraries/import",
        {
            "source_dir": str(lib),
            "library_id": "biglib",
            "name": "bg",
            "kind": "background",
            "license_spdx": "CC0-1.0",
        },
    )
    assert code == 201
    _call(base, "POST", "/api/studio/projects/kongyiji/assets/libraries", {"libraries": ["biglib"]})
    build_workspace(load_workspace(ws_dir), llm=None, from_stage="s7_assets")
    code, media = _call(base, "GET", "/api/studio/projects/kongyiji/media")
    assert media["backgrounds"][0]["state"] == "lib"


def test_bundled_portraits_are_opt_in_and_select_the_whole_outfit(env) -> None:
    from n2s.core import load_package, validate_package
    from n2s.studio.image_gen import decode_png_rgba

    base, svc, _, ws = env
    pid, cid = "kongyiji", "char_kongyiji"
    library = f"builtin:{BUNDLED_PORTRAITS_ID}"
    assert not (ws / "generated" / "ch" / cid / "neutral.png").exists()
    outfits = []
    for query in ("古风 书生", "现代 记者"):
        [row] = svc.list_library_items(pid, "portrait", query, 0)["items"]
        assert row["library"] == library and row["license"] == "unknown"
        body = {"kind": "portrait", "character": cid, "library": library, "file": row["file"]}
        assert svc.select_library_item(pid, body)["selected"] == 3
        manifest = json.loads((ws / "generated/library.json").read_bytes())
        entries = {entry["expression"]: entry for entry in manifest["assets"]}
        outfits.append(entries)
        assert set(entries) == {"neutral", "happy", "sad"}
        alpha = []
        for expr, entry in entries.items():
            assert entry["source_library"] == library
            assert not entry["license"]["confirmed_by_user"]
            width, height, rgba = decode_png_rgba((ws / "generated" / entry["file"]).read_bytes())
            assert (width, height) == (1100, 1700)
            alpha.append(rgba[3::4])
            if expr != "neutral":
                assert entry["reference_sha256"] == entries["neutral"]["sha256"]
        assert min(alpha[0]) == 0 and max(alpha[0]) >= 240 and alpha[0] == alpha[1] == alpha[2]
    for expected in outfits:
        actor = next(c for c in svc.get_portraits(pid)["characters"] if c["id"] == cid)
        neutral = next(c for c in actor["full_grid"] if c["expression"] == "neutral")
        svc.select_portrait_version(pid, cid, {"version": neutral["history"][0]})
        manifest = json.loads((ws / "generated/library.json").read_bytes())
        restored = {row["expression"]: row for row in manifest["assets"]}
        assert restored["neutral"]["sha256"] == expected["neutral"]["sha256"]
        for expr in ("happy", "sad"):
            assert restored[expr] == expected[expr]
    code, job = _call(base, "POST", f"/api/studio/projects/{pid}/assets/rebuild", {})
    assert code == 202 and svc.jobs.wait(job["job_id"], timeout=30).status == "succeeded"
    package = load_package(load_workspace(ws).default_pack_dir)
    master = next(asset for asset in package.assets if asset.id == entries["neutral"]["id"])
    assert master.sha256 == entries["neutral"]["sha256"]
    assert any(
        issue.level == "error"
        and issue.pointer == f"/licenses/{master.license_ref}/confirmed_by_user"
        for issue in validate_package(package, public=True).issues
    )
    lock = {"id": "pin", "op": "set_asset", "target": f"ch.{cid}.happy", "value": "custom"}
    (ws / "overrides.json").write_text(json.dumps({"entries": [lock]}), encoding="utf-8")
    with pytest.raises(ValueError, match="锁定"):
        svc.select_library_item(pid, body)


def test_author_selects_existing_media_and_binds_recording(env) -> None:
    from n2s.core.loader import load_package
    from n2s.studio.image_jobs import read_reference

    base, svc, source, ws_dir = env
    project = "/api/studio/projects/kongyiji"
    wav = (REPO / "examples/kongyiji/assets/audio/bgm_comic_mid.wav").read_bytes()
    files = {
        "custom/master.png": PNG,
        "custom/smile.png": FakeImageBackend().generate(ImageRequest(prompt="y", seed=2)).png,
        "custom/scenery.png": PNG,
        "custom/track.wav": wav,
        "custom/clip.wav": wav,
    }
    for name, data in files.items():
        dest = source / name
        dest.parent.mkdir(exist_ok=True)
        dest.write_bytes(data)
    rows = [
        {"kind": "portrait", "bank_id": "cast", "expression": "neutral", "id": "master"},
        {"kind": "portrait", "bank_id": "cast", "expression": "happy"},
        {"kind": "background"},
        {"kind": "bgm"},
        {"kind": "voice"},
    ]
    license_spec = {"spdx": "CC-BY-4.0", "author": "测试作者", "confirmed_by_user": True}
    (source / "library.json").write_text(
        json.dumps(
            {
                "licenses": {"original": license_spec},
                "assets": [
                    {**row, "file": file, "license_ref": "original"}
                    for row, file in zip(rows, files, strict=True)
                ],
            }
        ),
        encoding="utf-8",
    )
    assert (
        _call(
            base,
            "POST",
            "/api/studio/libraries/import",
            {
                "source_dir": str(source),
                "library_id": "curated",
                "name": "精选",
                "kind": "portrait",
                "license_spdx": "CC0-1.0",
            },
        )[0]
        == 201
    )

    code, library = _call(base, "GET", f"{project}/assets/library-items?kind=portrait&q=master")
    assert code == 200
    assert [(r["file"], r["license"]) for r in library["items"]] == [
        ("custom/master.png", "CC-BY-4.0")
    ]
    preview = urllib.request.Request(
        f"{base}{project}/assets/library-preview?library=curated&file=custom%2Fmaster.png",
        headers={"X-N2S-Token": TOKEN},
    )
    with urllib.request.urlopen(preview, timeout=20) as response:
        assert response.read() == PNG

    _, portraits = _call(base, "GET", f"{project}/portraits")
    character = next(c["id"] for c in portraits["characters"] if c["name"] == "孔乙己")
    _, media = _call(base, "GET", f"{project}/media")
    background = media["backgrounds"][0]
    track = media["music"]["bgm"][0]
    _, voice_lines = _call(base, "GET", f"{project}/assets/voice-lines")
    voice_line = voice_lines["items"][0]["target"]
    for kind, targets, file in [
        ("portrait", {"character": character}, "custom/master.png"),
        ("background", {"target": background["location"]}, "custom/scenery.png"),
        ("bgm", {"target": track["tag"]}, "custom/track.wav"),
        ("voice", {"target": voice_line}, "custom/clip.wav"),
    ]:
        code, result = _call(
            base,
            "POST",
            f"{project}/assets/library-select",
            {
                **targets,
                "kind": kind,
                "library": "curated",
                "file": file,
            },
        )
        assert code == 200, result
        assert result["selected"] == (2 if kind == "portrait" else 1)

    assert _call(base, "DELETE", "/api/studio/libraries/curated")[0] == 200
    code, job = _call(base, "POST", f"{project}/assets/rebuild", {})
    assert code == 202
    assert svc.jobs.wait(job["job_id"], timeout=30).status == "succeeded"
    assert read_reference(ws_dir, character) == PNG
    pack_dir = load_workspace(ws_dir).default_pack_dir
    package = load_package(pack_dir)
    assert all(
        (pack_dir / item.file).read_bytes() == files[name]
        and package.licenses[item.license_ref].author == "测试作者"
        for asset_id, name in [
            (background["asset_id"], "custom/scenery.png"),
            (track["asset_id"], "custom/track.wav"),
        ]
        for item in [next(asset for asset in package.assets if asset.id == asset_id)]
    )
    voice_mod = next((pack_dir.parent / "mods").glob("n2s_recorded_voices_*"))
    voice_map = json.loads((voice_mod / "voice_map.json").read_text(encoding="utf-8"))
    assert (voice_mod / voice_map[voice_line]).read_bytes() == wav


def test_library_module_does_not_import_resolvers() -> None:
    src = (REPO / "python" / "n2s" / "studio" / "library.py").read_text(encoding="utf-8")
    assert "n2s.resolvers" not in src
    for module in ("library.py", "media_view.py"):
        text = (REPO / "python" / "n2s" / "studio" / module).read_text(encoding="utf-8")
        assert "urllib" not in text and "requests" not in text


def test_scan_skips_symlinks_even_when_the_platform_cannot_create_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = make_pack(tmp_path / "p")
    target = pack / "bg" / "酒馆_night.png"
    real_is_symlink = Path.is_symlink

    def fake_is_symlink(self: Path) -> bool:
        return self.name == target.name or real_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    rep = scan_directory(pack).to_dict()
    assert all(i["file"] != "bg/酒馆_night.png" for i in rep["recognized"])
    assert any("符号链接" in s["reason"] for s in rep["skipped"])
    res = import_library(
        ImportRequest(str(pack), "sym", "包", "background", license_spdx="CC0-1.0"),
        tmp_path / "libs",
    )
    assert not (tmp_path / "libs" / "sym" / "bg" / "酒馆_night.png").exists()
    assert res["imported"] == 2


WORKSHOP_GD = REPO / "runtimes" / "godot-player" / "scripts" / "workshop"


def test_library_and_media_pages_are_presentation_only_and_theme_driven() -> None:
    import re

    for name in ("library_view.gd", "media_pages.gd"):
        src = (WORKSHOP_GD / name).read_text(encoding="utf-8")
        assert "request_json" not in src and "HTTPRequest" not in src, name
        assert not re.search(r"Color\(\s*[\d.]+\s*,", src), f"{name}: use UITheme tokens"
        assert "UITheme" in src and "refresh_theme" in src


def test_media_pages_render_unknown_states_and_tags_literally() -> None:
    src = (WORKSHOP_GD / "media_pages.gd").read_text(encoding="utf-8")
    assert "STATE_META.get(state, [state" in src
    assert "TIME_CN.get(tod, tod)" in src
    assert "MOOD_CN.get(parts[0], parts[0])" in src


def test_library_view_never_deletes_files_and_requires_license_wording() -> None:
    src = (WORKSHOP_GD / "library_view.gd").read_text(encoding="utf-8")
    assert "DirAccess.remove" not in src and "OS.move_to_trash" not in src
    assert "只移除登记" in src and "unknown" in src


def test_home_registry_allows_library_action_for_extensions() -> None:
    import re

    src = (REPO / "runtimes/godot-player/scripts/home/home_registry.gd").read_text(encoding="utf-8")

    def actions(name: str) -> set[str]:
        match = re.search(rf"const {name}: Array\[String\] = \[(.*?)\]", src, re.S)
        assert match is not None, name
        return set(re.findall(r'"([a-z_]+)"', match.group(1)))

    core, ext = actions("CORE_ACTIONS"), actions("EXTERNAL_ACTIONS")
    assert core and ext, "action lists must not be empty"
    assert "library" in core and "library" in ext and ext <= core
    assert "quit" not in ext and "continue" not in ext


def test_studio_view_wires_library_and_media_endpoints() -> None:
    src = (REPO / "runtimes/godot-player/scripts/studio/studio_view.gd").read_text(encoding="utf-8")
    for route in (
        "/api/studio/libraries/preview",
        "/api/studio/libraries/import",
        "/api/studio/libraries",
        "/media",
        "/enabled",
    ):
        assert route in src


def test_core_library_convention_is_reexported_for_old_import_paths() -> None:
    from n2s.core.library_convention import LibraryAssetItem as core_item
    from n2s.core.library_convention import infer_from_rel_path
    from n2s.resolvers.local_library import LibraryAssetItem as legacy_item

    assert core_item is legacy_item
    inferred = infer_from_rel_path("ch/孔乙己/happy.png")
    assert (
        inferred is not None and inferred.character == "孔乙己" and inferred.expression == "happy"
    )


def test_no_class_method_shadows_builtin_annotations_on_py312() -> None:
    """Guard against Py<3.14 TypeError when `def list/set/dict` shadows annotations."""
    import ast

    py_root = Path(__file__).resolve().parents[2] / "n2s"
    builtins_names = {
        "list",
        "dict",
        "set",
        "tuple",
        "type",
        "int",
        "float",
        "str",
        "bool",
        "bytes",
    }
    offenders: list[str] = []

    for py_file in sorted(py_root.rglob("*.py")):
        src = py_file.read_text(encoding="utf-8")
        if "from __future__ import annotations" in src:
            continue
        tree = ast.parse(src, filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            shadowed: set[str] = set()
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    anns = [
                        item.returns,
                        *[
                            a.annotation
                            for a in (item.args.posonlyargs + item.args.args + item.args.kwonlyargs)
                        ],
                        item.args.vararg.annotation if item.args.vararg else None,
                        item.args.kwarg.annotation if item.args.kwarg else None,
                    ]
                    for an in anns:
                        if an is None:
                            continue
                        for sub in ast.walk(an):
                            if isinstance(sub, ast.Name) and sub.id in shadowed:
                                offenders.append(
                                    f"{py_file.relative_to(py_root)}:{item.lineno} "
                                    f"{node.name}.{item.name} -> {sub.id}"
                                )
                    if item.name in builtins_names:
                        shadowed.add(item.name)
                elif isinstance(item, (ast.Assign, ast.AnnAssign)):
                    targets = item.targets if isinstance(item, ast.Assign) else [item.target]
                    for tgt in targets:
                        if isinstance(tgt, ast.Name) and tgt.id in builtins_names:
                            shadowed.add(tgt.id)
    assert not offenders, f"Class-scope annotation shadowing on Py3.12: {offenders}"
