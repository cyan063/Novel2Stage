"""n2s.core（ID、IO、词表、Schema、加载器与 12 项静态验证器）单元测试。"""

import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

from n2s.cli.main import app
from n2s.core import (
    AssetEntry,
    AssetRequest,
    ChoiceBlock,
    ChoiceOption,
    CommandBlock,
    EffectBlock,
    LicenseEntry,
    NarrationBlock,
    PackageLoadError,
    Scene,
    SceneEdge,
    SourceRef,
    SourceSpan,
    atomic_write_json,
    block_id,
    character_id,
    load_package,
    load_vocab,
    location_id,
    save_package,
    scene_id,
    sha1_text,
    sha256_text,
    stable_slug,
    validate_package,
)
from n2s.core.schema import check_schemas, export_schemas

MINIMAL_PACK = Path("examples/minimal")
BROKEN_PACK = Path("python/tests/fixtures/packs/broken_sample")
runner = CliRunner()


def test_validate_plugin_libraries_checks_actual_files_and_licenses(tmp_path):
    root = tmp_path / "catalog"
    library = root / "libraries" / "sounds"
    library.mkdir(parents=True)
    sound = library / "bell.ogg"
    sound.write_bytes(b"recording")
    row = {
        "file": sound.name,
        "kind": "sfx",
        "tag": "bell",
        "license_ref": "credit",
        "sha256": hashlib.sha256(sound.read_bytes()).hexdigest(),
    }
    manifest = {"licenses": {"credit": {"spdx": "CC0-1.0"}}, "assets": [row]}
    atomic_write_json(library / "library.json", manifest)
    args = ["validate", str(root), "--strict", "--json"]
    assert json.loads(runner.invoke(app, args).stdout)["ok"]
    assert runner.invoke(app, [*args, "--public"]).exit_code == 1
    sound.write_bytes(b"changed")
    result = runner.invoke(app, args)
    assert result.exit_code == 1 and "SHA-256" in result.stdout
    row["license_ref"] = "absent"
    atomic_write_json(library / "library.json", manifest)
    assert "absent" in runner.invoke(app, args).stdout
    row["file"] = "../bell.ogg"
    atomic_write_json(library / "library.json", manifest)
    assert runner.invoke(app, args).exit_code == 1


def test_validate_plugin_root_does_not_mask_a_broken_package(tmp_path):
    (tmp_path / "libraries").mkdir()
    atomic_write_json(tmp_path / "manifest.json", {})
    result = runner.invoke(app, ["validate", str(tmp_path), "--strict", "--json"])
    assert result.exit_code == 1 and "LIBRARY_MISSING" not in result.stdout


def test_failed_package_swap_retains_previous_playable_copy(tmp_path, monkeypatch):
    out = tmp_path / "book.storypack"
    pkg = load_package(MINIMAL_PACK)
    save_package(pkg, out)
    previous = pkg.manifest.title
    pkg.manifest.title = "新标题"
    replace = os.replace

    def interrupted(source, target):
        if target == out:
            raise PermissionError("busy")
        return replace(source, target)

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(PermissionError, match="busy"):
        save_package(pkg, out)
    assert load_package(out).manifest.title == previous
    assert validate_package(out, strict=True).ok


@pytest.mark.parametrize("phase", ["backup", "publish", "restore", "persistent"])
def test_package_swap_handles_windows_sharing_conflicts(tmp_path, monkeypatch, phase):
    from n2s.core import io

    out = tmp_path / "release.storypack"
    pkg = load_package(MINIMAL_PACK)
    save_package(pkg, out)
    old_title = pkg.manifest.title
    pkg.manifest.title = "Updated"
    rename, replace = os.rename, os.replace
    waits = []

    def busy(code):
        error = PermissionError("busy")
        error.winerror = code
        return error

    def move(source, target):
        step = "backup" if source == out else "restore" if target == out else ""
        if step == phase and not waits:
            raise busy(32)
        rename(source, target)

    def publish(source, target):
        if target == out:
            if phase == "restore":
                raise OSError("publish failed")
            if phase == "persistent" or (phase == "publish" and not waits):
                raise busy(5)
        replace(source, target)

    monkeypatch.setattr(os, "rename", move)
    monkeypatch.setattr(os, "replace", publish)
    monkeypatch.setattr(io.time, "sleep", waits.append)
    success = phase in ("backup", "publish")
    if success:
        save_package(pkg, out)
    else:
        with pytest.raises(OSError):
            save_package(pkg, out)
    assert len(waits) == (4 if phase == "persistent" else 1)
    assert load_package(out).manifest.title == (pkg.manifest.title if success else old_title)
    assert validate_package(out, strict=True).ok
    assert list(tmp_path.iterdir()) == [out]


def test_ids_and_hashes() -> None:
    taken: set[str] = set()
    cid1 = character_id("闰土", taken)
    taken.add(cid1)
    cid2 = character_id("闰土", taken)
    assert cid1 == "char_runtu"
    assert cid2 == "char_runtu_2"

    lid = location_id("鲁镇", set())
    assert lid == "loc_luzhen"
    assert scene_id(1) == "sc_0001"
    assert stable_slug("！！！", set(), "char") == "char_0001"

    bid = block_id("p_000001.s01", "dialogue", 0)
    assert bid.startswith("b_") and len(bid) == 10
    assert len(sha256_text("故乡")) == 64
    assert len(sha1_text("故乡")) == 40


def test_atomic_write_json(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "data.json"
    atomic_write_json(target, {"b": 1, "a": "中文"})
    content = target.read_text(encoding="utf-8")
    assert content.index('"a"') < content.index('"b"')
    assert content.endswith("\n")


@pytest.mark.parametrize(
    ("code", "failures", "expected"), [(5, 2, 3), (32, 1, 2), (33, 6, 5), (19, 1, 1)]
)
def test_atomic_write_retries_only_transient_windows_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, failures: int, expected: int
) -> None:
    from n2s.core import io

    target = tmp_path / "data.json"
    target.write_text("old", encoding="utf-8")
    replace = io.os.replace
    attempts = []

    def busy(source, destination):
        attempts.append(source)
        assert target.read_text(encoding="utf-8") == "old"
        if len(attempts) <= failures:
            error = PermissionError("busy")
            error.winerror = code
            raise error
        replace(source, destination)

    monkeypatch.setattr(io.os, "replace", busy)
    monkeypatch.setattr(io.time, "sleep", lambda seconds: None)
    if failures < expected:
        atomic_write_json(target, {"done": True})
        assert '"done": true' in target.read_text(encoding="utf-8")
    else:
        with pytest.raises(PermissionError):
            atomic_write_json(target, {"done": True})
        assert target.read_text(encoding="utf-8") == "old"
    assert len(attempts) == expected and len(set(attempts)) == 1
    assert list(tmp_path.iterdir()) == [target]


def test_atomic_write_json_keeps_staging_name_short(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mkstemp = tempfile.mkstemp

    def check_path(*, prefix: str, suffix: str, dir: str) -> tuple[int, str]:
        assert len(prefix + suffix) <= 12
        return mkstemp(prefix=prefix, suffix=suffix, dir=dir)

    monkeypatch.setattr(tempfile, "mkstemp", check_path)
    target = tmp_path / ("a" * 64 + ".json")
    atomic_write_json(target, {"ready": True})
    assert target.is_file()
    assert list(tmp_path.iterdir()) == [target]


def test_vocab_loader() -> None:
    vocab = load_vocab()
    assert "awkward" in vocab.expressions
    assert "jump" in vocab.actions
    assert "hesitant" in vocab.deliveries
    assert "flashback" in vocab.timelines
    assert "despair" in vocab.moods
    assert "melancholy_slow" in vocab.music_tags
    assert "door_knock" in vocab.sfx_tags
    assert "offscreen_left" in vocab.positions
    assert "lightning" in vocab.effects
    with pytest.raises(ValueError, match="Unsupported vocab version"):
        load_vocab("9.9.9")


def test_schemas_in_sync(tmp_path: Path) -> None:
    assert check_schemas() == []
    exported = export_schemas(tmp_path)
    assert len(exported) >= 11
    assert check_schemas(tmp_path) == []
    (tmp_path / "manifest.schema.json").write_text("{}", encoding="utf-8")
    diffs = check_schemas(tmp_path)
    assert any("manifest.schema.json" in d for d in diffs)


def test_minimal_example_validates_strictly() -> None:
    report = validate_package(MINIMAL_PACK, strict=True)
    assert report.ok is True
    assert [i for i in report.issues if i.level == "error"] == []


def test_broken_fixture_reports_expected_errors() -> None:
    report = validate_package(BROKEN_PACK, strict=True)
    assert report.ok is False
    codes = {issue.code for issue in report.issues}
    assert {
        "VOCAB_UNKNOWN",
        "REF_UNKNOWN_LOCATION",
        "RICHTEXT_FORBIDDEN",
        "SOURCE_MISSING",
        "REF_UNKNOWN_CHARACTER",
        "REF_UNKNOWN_LICENSE",
        "ASSET_MISSING",
    }.issubset(codes)


def test_zip_storypack_load_and_security(tmp_path: Path) -> None:
    pkg = load_package(MINIMAL_PACK)
    unpacked = tmp_path / "pkg"
    save_package(pkg, unpacked)

    zip_path = tmp_path / "minimal.storypack"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for file_path in unpacked.rglob("*"):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(unpacked).as_posix())

    report = validate_package(zip_path, strict=True)
    assert report.ok is True

    unsafe_zip = tmp_path / "unsafe.storypack"
    with zipfile.ZipFile(unsafe_zip, "w") as zf:
        zf.writestr("../evil.json", "{}")
    with pytest.raises(PackageLoadError) as exc_info:
        load_package(unsafe_zip)
    assert exc_info.value.code == "PATH_UNSAFE"


def test_many_scene_files_preserve_order_limits_and_parse_errors(tmp_path: Path) -> None:
    pack = tmp_path / "many"
    pkg = load_package(MINIMAL_PACK)
    original = pkg.scenes["sc_0001"]
    pkg.scenes = {
        scene_id(i): original.model_copy(update={"id": scene_id(i), "title": f"巡航 {i}"})
        for i in range(40, 0, -1)
    }
    save_package(pkg, pack)
    loaded = load_package(pack)
    assert list(loaded.scenes) == sorted(pkg.scenes)
    assert loaded.scenes == pkg.scenes

    scenes = pack / "story/scenes"
    first = scenes / "sc_0002.json"
    second = scenes / "sc_0003.json"
    first.write_bytes(b" " * (1024 * 1024) + first.read_bytes())
    assert load_package(pack).scenes == pkg.scenes
    second.write_bytes(b"{")
    for options, path, code in [
        ({"max_file_bytes": 65536}, first, "ASSET_SIZE_EXCEEDED"),
        ({}, second, "JSON_PARSE"),
    ]:
        with pytest.raises(PackageLoadError) as error:
            load_package(pack, **options)
        assert (error.value.path, error.value.code) == (f"story/scenes/{path.name}", code)
    first.write_bytes((scenes / "sc_0001.json").read_bytes())
    with pytest.raises(PackageLoadError) as error:
        load_package(pack)
    assert error.value.path == "story/scenes/sc_0002.json"
    assert error.value.code == "DUPLICATE_ID"
    first.write_bytes(b"{}")
    with pytest.raises(PackageLoadError) as error:
        load_package(pack)
    assert error.value.path == "story/scenes/sc_0002.json"
    assert error.value.code == "SCHEMA_VIOLATION"


def test_public_theme_requires_license_for_embedded_files() -> None:
    pkg = load_package(MINIMAL_PACK)
    theme = {"fonts": {"body": "assets/text.ttf"}}
    pkg.manifest.extensions["ui_theme"] = theme
    pointer = "/extensions/ui_theme/license"
    assert any(i.pointer == pointer for i in validate_package(pkg, public=True).issues)
    theme["license"] = "OFL-1.1"
    assert not any(i.pointer == pointer for i in validate_package(pkg, public=True).issues)


def test_validator_graph_effects_licenses_and_sources(tmp_path: Path) -> None:
    pkg = load_package(MINIMAL_PACK)
    pkg.manifest.visibility = "public"
    pkg.licenses["lic_cc0"] = LicenseEntry(spdx="CC0-1.0", confirmed_by_user=False)

    # 制造环、不可达场景、多出边、非空条件、特效参数越界、密度过高、降级链与原文偏移不匹配
    sc1 = pkg.scenes["sc_0001"]
    sc1.next = [
        SceneEdge(to="sc_0002", condition="flag == 1"),
        SceneEdge(to="sc_0003", condition=None),
    ]
    sc3 = pkg.scenes["sc_0003"]
    sc3.next = [SceneEdge(to="sc_0001", condition=None)]  # 形成环且无终止场景
    pkg.scenes["sc_0099"] = Scene(
        id="sc_0099",
        chapter_id="ch_0001",
        title="孤岛场景",
        source_span=SourceSpan(**{"from": "p_000001", "to": "p_000001"}),
        blocks=[
            ChoiceBlock(
                id="b_choice01",
                options=[ChoiceOption(text="选我", to="sc_0001")],
            )
        ],
        next=[],
    )

    sc2 = pkg.scenes["sc_0002"]
    sc2.blocks.extend(
        [
            EffectBlock(
                id="b_eff_bad1",
                effect="lightning",
                action="trigger",
                params={"count": 99},
            ),
            EffectBlock(
                id="b_eff_bad2",
                effect="lightning",
                action="trigger",
                params={"count": 1},
            ),
            EffectBlock(
                id="b_eff_bad3",
                effect="camera_push",
                action="trigger",
                params={"zoom": 1.1},
            ),
            NarrationBlock(
                id="b_bad_src",
                text="被篡改的文字",
                presentation="verbatim",
                source_refs=[
                    SourceRef(segment="p_000001.s01", char_start=0, char_end=5, match="exact")
                ],
            ),
            CommandBlock(
                id="b_bad_cmd",
                command="act",
                character="char_runtu",
                action="fly_to_moon",
                position="roof",
            ),
        ]
    )

    # 破坏资产哈希并添加非法扩展名资产
    pkg.assets[0].sha256 = "f" * 64
    pkg.assets.append(
        AssetEntry(
            id="bgm.bad_ext",
            kind="bgm",
            file="assets/evil.exe",
            sha256="0" * 64,
            request=AssetRequest(kind="bgm"),
            license_ref="lic_cc0",
        )
    )

    report = validate_package(pkg, target_runtime="minimal", strict=True)
    assert report.ok is False
    codes = {i.code for i in report.issues}
    assert "GRAPH_CYCLE" in codes
    assert "GRAPH_UNREACHABLE" in codes
    assert "GRAPH_MULTIPLE_OUT_EDGES" in codes
    assert "GRAPH_NON_NULL_CONDITION" in codes
    assert "SCENE_TYPE_MISMATCH" in codes
    assert "EFFECT_PARAM_RANGE" in codes
    assert "EFFECT_DENSITY" in codes
    assert "EFFECT_FALLBACK" in codes
    assert "EFFECT_DROPPED" in codes
    assert "SOURCE_TEXT_MISMATCH" in codes
    assert "LICENSE_MISSING" in codes
    assert "ASSET_HASH_MISMATCH" in codes
    assert "ASSET_TYPE_FORBIDDEN" in codes
    assert any(fb.requested == "lightning" and fb.resolved == "flash" for fb in report.fallbacks)


def test_cli_validate_and_schema_check() -> None:
    res_schema = runner.invoke(app, ["schema", "check"])
    assert res_schema.exit_code == 0
    assert "all schemas are up to date" in res_schema.stdout

    res_ok = runner.invoke(app, ["validate", str(MINIMAL_PACK), "--strict"])
    assert res_ok.exit_code == 0
    assert "OK" in res_ok.stdout

    res_json = runner.invoke(app, ["validate", str(BROKEN_PACK), "--json"])
    assert res_json.exit_code == 1
    assert '"ok": false' in res_json.stdout


def test_public_reference_stories_validate() -> None:
    repo_root = MINIMAL_PACK.parents[1]
    for demo_name in ("kongyiji", "guxiang", "zhufu"):
        demo_pack = repo_root / "examples" / demo_name
        report = validate_package(demo_pack, strict=True, public=True)
        assert report.ok is True
        assert len(report.issues) == 0


def test_readme_local_links_and_images() -> None:
    root = Path(__file__).resolve().parents[3]
    readme = (root / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r'\]\(([^)\s]+)\)|(?:href|src)="([^"]+)"', readme)
    assert targets
    for markdown, html in targets:
        path = (markdown or html).split("#", 1)[0]
        if path and "://" not in path:
            assert (root / path).exists(), f"Broken README link: {path}"


def test_validator_branching_choice_inline_blocks_and_conditions() -> None:
    from n2s.core.models import DialogueBlock, SetBlock
    from n2s.core.validate import apply_set_block, apply_set_dict, evaluate_condition

    pkg = load_package(MINIMAL_PACK)
    sc1 = pkg.scenes["sc_0001"]
    sc1.type = "branching"
    sc1.blocks.append(SetBlock(id="b_set_init", variable="courage", op="=", value=5))
    sc1.blocks.append(
        ChoiceBlock(
            id="b_choice_if",
            prompt="面对闰土的称呼，你决定——",
            source_refs=[
                SourceRef(segment="p_000001.s01", char_start=0, char_end=5, match="exact")
            ],
            options=[
                ChoiceOption(
                    id="opt_canon",
                    text="默然应声（原著线）",
                    lineage="canon",
                    blocks=[
                        DialogueBlock(
                            id="b_inline_canon",
                            speaker="char_runtu",
                            text="阿！闰土哥，——你来了？",
                            presentation="condensed",
                            source_refs=[
                                SourceRef(
                                    segment="p_000001.s01",
                                    char_start=0,
                                    char_end=5,
                                    match="derived",
                                )
                            ],
                        )
                    ],
                ),
                ChoiceOption(
                    id="opt_if",
                    text="上前握住他的手（IF·改命）",
                    lineage="derived",
                    condition="courage >= 5 && !betrayed",
                    disabled_hint="需勇气 ≥ 5",
                    set={"courage+": 10, "saved_runtu": True},
                    to="sc_0002",
                ),
            ],
        )
    )

    report = validate_package(pkg, strict=True)
    assert report.ok is True, [i.model_dump() for i in report.issues if i.level == "error"]

    # 验证运行时条件求值与变量操作
    vars_map: dict[str, object] = {}
    apply_set_block(SetBlock(id="b_s1", variable="courage", op="=", value=5), vars_map)
    assert evaluate_condition("courage >= 5 && !betrayed", vars_map) is True
    assert evaluate_condition("courage >= 10 || saved_runtu", vars_map) is False
    apply_set_dict({"courage+": 10, "saved_runtu": True}, vars_map)
    assert vars_map["courage"] == 15
    assert vars_map["saved_runtu"] is True
    assert evaluate_condition("courage >= 10 && saved_runtu == true", vars_map) is True

    # 制造非法条件、空副作用选项与非法 set key
    sc1.blocks.append(
        ChoiceBlock(
            id="b_choice_bad",
            options=[
                ChoiceOption(
                    id="opt_bad",
                    text="无效选项",
                    condition="courage >>> 5",
                    set={"123bad": 1},
                )
            ],
        )
    )
    bad_report = validate_package(pkg)
    assert bad_report.ok is False
    bad_codes = {i.code for i in bad_report.issues}
    assert "INVALID_CONDITION_SYNTAX" in bad_codes
    assert "INVALID_SET_KEY" in bad_codes
