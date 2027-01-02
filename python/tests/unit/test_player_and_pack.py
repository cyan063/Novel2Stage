"""播放器状态机、7 种特效与降级链、9 类微动作、光敏保护、Backlog、存档容错、打包及 Web 服务测试。"""

import json
import shutil
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

import pytest
from typer.testing import CliRunner

from n2s.cli.main import app
from n2s.core import load_package, load_vocab, validate_package
from n2s.core.stage_adaptation import reading_text, reconstruct_verbatim_text
from n2s.player import (
    ACTION_TWEEN_SPECS,
    PlayerRunner,
    SaveSystem,
    StageCharacterState,
    StageSnapshot,
    create_web_player_server,
    pack_storypack,
)
from n2s.player.web import export_static_player

runner = CliRunner()
MINIMAL_PACK = Path("examples/minimal")
SHOWCASE_PACK = Path("examples/effects-showcase")


def test_godot_vocab_and_m2_files_match_spec() -> None:
    spec_vocab = Path("spec/vocab")
    godot_vocab = Path("runtimes/godot-player/vocab")
    for spec_file in spec_vocab.glob("*.json"):
        target = godot_vocab / spec_file.name
        assert target.is_file(), f"Missing {target}"
        assert target.read_text(encoding="utf-8") == spec_file.read_text(encoding="utf-8")

    assert Path("runtimes/godot-player/shaders/transitions.gdshader").is_file()
    assert Path("runtimes/godot-player/scripts/audio_director.gd").is_file()
    assert Path("runtimes/godot-player/export_presets.cfg").is_file()

    vocab = load_vocab()
    non_none_actions = {a for a in vocab.actions if a != "none"}
    assert set(ACTION_TWEEN_SPECS.keys()) == non_none_actions


def test_autoplay_minimal_and_effects_showcase(tmp_path: Path) -> None:
    trace_file = tmp_path / "trace.jsonl"
    player = PlayerRunner(SHOWCASE_PACK)
    events = player.autoplay(trace_path=trace_file)
    assert events[-1]["event"] == "playback_ended"
    assert events[-1]["errors"] == 0
    assert len(player.backlog) >= 1

    triggered_effects = {e["requested"] for e in events if e.get("event") == "effect"}
    assert triggered_effects == {
        "rain",
        "snow",
        "lightning",
        "flash",
        "screen_shake",
        "character_hit",
        "camera_push",
    }

    # 验证当某个特效被设为未实现时，按 fallback 降级或跳过
    limited_player = PlayerRunner(SHOWCASE_PACK, supported_effects={"flash", "screen_shake"})
    fb_events = limited_player.autoplay()
    eff_map = {
        e["requested"]: (e["status"], e["resolved"])
        for e in fb_events
        if e.get("event") == "effect"
    }
    assert eff_map["lightning"] == ("fallback", "flash")
    assert eff_map["character_hit"] == ("fallback", "screen_shake")
    assert eff_map["camera_push"] == ("dropped", None)


def test_reduce_effects_photosensitivity_clamping() -> None:
    player = PlayerRunner(SHOWCASE_PACK, reduce_effects=True)
    events = player.autoplay()
    eff_events = [e for e in events if e.get("event") == "effect" and e.get("params")]
    assert eff_events
    for ev in eff_events:
        assert ev["reduce_effects"] is True
        if ev["resolved"] in ("flash", "lightning") and "intensity" in ev["params"]:
            assert ev["params"]["intensity"] <= 0.25
        if ev["resolved"] == "screen_shake" and "intensity" in ev["params"]:
            assert ev["params"]["intensity"] <= 0.20


def test_save_system_resume_and_jump_to_block() -> None:
    pkg = load_package(MINIMAL_PACK)
    sc3 = pkg.scenes["sc_0003"]
    target_blk = sc3.blocks[-1]

    snap = StageSnapshot(
        background="bg.loc_old_house.dusk",
        bgm="bgm.melancholy_slow",
        timeline="present",
        on_stage={
            "char_runtu": StageCharacterState(
                character_id="char_runtu",
                position="center",
                facing="left",
                expression="sad",
                last_action="bow",
            )
        },
        persistent_effects={"rain": {"intensity": 0.5}},
    )
    save_data = SaveSystem.create_save(pkg, "sc_0003", target_blk.id, len(sc3.blocks) - 1, snap)

    player = PlayerRunner(pkg)
    sc_id, idx, mode = player.resume_from_save(save_data)
    assert (sc_id, idx, mode) == ("sc_0003", len(sc3.blocks) - 1, "exact_block_id")
    assert player.stage.background == "bg.loc_old_house.dusk"
    assert player.stage.on_stage["char_runtu"].expression == "sad"
    assert player.stage.persistent_effects["rain"]["intensity"] == 0.5

    for kind in ("command", "dialogue"):
        sc, index = next(
            (scene, i)
            for scene in pkg.scenes.values()
            for i, block in enumerate(scene.blocks)
            if block.type == kind
        )
        saved = SaveSystem.create_save(pkg, sc.id, sc.blocks[index].id, index, snap)
        assert player.resume_from_save(saved)[1] == index
        saved["after_command"] = True
        assert player.resume_from_save(saved)[1] == index + int(kind == "command")
        saved["block_id"] = "missing"
        assert player.resume_from_save(saved)[1] == index

    # 模拟包更新后原 block_id 被修改，回退到 block_index_hint
    save_data["block_id"] = "b_deleted_block"
    save_data["block_index_hint"] = 1
    sc_id2, idx2, mode2 = SaveSystem.resolve_resume_position(pkg, save_data)
    assert (sc_id2, idx2, mode2) == ("sc_0003", 1, "fallback_index_hint")

    # 模拟 block_index_hint 也越界，回退到场景开头 0
    save_data["block_index_hint"] = 999
    sc_id3, idx3, mode3 = SaveSystem.resolve_resume_position(pkg, save_data)
    assert (sc_id3, idx3, mode3) == ("sc_0003", 0, "fallback_scene_start")

    # 测试 jump_to_block 重放场景前置指令
    j_sc, j_idx = player.jump_to_block("sc_0001", pkg.scenes["sc_0001"].blocks[-1].id)
    assert j_sc == "sc_0001"
    assert j_idx == len(pkg.scenes["sc_0001"].blocks) - 1
    assert player.stage.background is not None


def test_cli_public_pack_needs_consent_and_private_export_stays_private(tmp_path: Path) -> None:
    out = tmp_path / "demo.storypack"
    args = ["pack", "examples/guxiang", "-o", str(out)]
    assert runner.invoke(app, [*args, "--public"]).exit_code != 0
    assert not out.exists()
    assert runner.invoke(app, args).exit_code == 0
    assert load_package(out).manifest.visibility == "private"
    assert any(i.code == "PRIVATE_PACKAGE" for i in validate_package(out, public=True).issues)
    assert runner.invoke(app, [*args, "--public", "--confirm-rights"]).exit_code == 0
    assert validate_package(out, strict=True, public=True).ok


@pytest.mark.parametrize(
    ("name", "package_id", "scene_id", "block_id"),
    [
        ("fourth-key", "urn:n2s:c48f36f7-20ea-513c-8a10-0c9eb53275da", "sc_0003", "b_1d549d65"),
        ("qiyun-rain", "urn:n2s:9bcd2f30-b584-5b28-8f83-3dd5a680ba7e", "sc_0002", "b_75f71483"),
        ("wenjiu", "urn:n2s:b03dae4f-1cf6-5cf0-8268-cc6066a07760", "sc_0017", "b_7b3b6de5"),
    ],
)
def test_public_showcase_keeps_saves_tracks_and_art(
    name: str, package_id: str, scene_id: str, block_id: str
) -> None:
    packed = Path("examples") / f"{name}.storypack"
    assert packed.with_suffix(".webp").is_file()
    assert validate_package(packed, strict=True, public=True).ok
    pkg = load_package(packed)
    assert pkg.manifest.package_id == package_id
    # 原试玩包和旧发行版的存档都应按块 ID 续读。
    saved = {"package_id": package_id, "scene_id": scene_id, "block_id": block_id}
    scene, index, mode = SaveSystem.resolve_resume_position(pkg, saved)
    assert mode == "exact_block_id"
    assert pkg.scenes[scene].blocks[index].type == "dialogue"

    lines = [
        block
        for scene in sorted(pkg.scenes.values(), key=lambda s: s.source_span.from_)
        for block in scene.blocks
        if block.type in ("narration", "dialogue", "thought")
    ]
    assert all(line.source_refs for line in lines)
    if name == "fourth-key":
        original = Path("examples/fourth-key/废部前夜的第四把钥匙.txt")
        assert len(pkg.scenes) == 4
        assert sum(a.kind == "portrait" for a in pkg.assets) == 12
        assert sum(a.kind == "background" for a in pkg.assets) == 4
        assert sum(a.kind == "cg" for a in pkg.assets) == 3
    elif name == "qiyun-rain":
        original = Path("examples/qiyun-rain/栖云峰夜雨.txt")
        assert len(pkg.scenes) == 3
        assert sum(a.kind == "portrait" for a in pkg.assets) == 18
        assert sum(a.kind == "background" for a in pkg.assets) == 3
        assert sum(a.kind == "cg" for a in pkg.assets) == 3
    else:
        original = Path("python/tests/fixtures/wenjiu.txt")
        assert len(pkg.scenes) == 25
        assert {"bgm", "sfx"} <= {a.kind for a in pkg.assets}
    assert "".join(map(reconstruct_verbatim_text, lines)) == original.read_text(encoding="utf-8")
    for line in lines:
        if line.type == "dialogue" and line.display_name_override == "？？？":
            assert line.extensions.get("n2s.anonymous"), line.id
    full, condensed, brief = (
        sum(len(reading_text(line, mode)) for line in lines)
        for mode in ("faithful", "stage_condensed", "stage_brief")
    )
    assert 0 < brief < condensed < full
    assert any(line.extensions.get("n2s.brief", {}).get("hold_ms") for line in lines)
    assert {"portrait", "background"} <= {a.kind for a in pkg.assets}
    music = {a.id: a.sha256 for a in pkg.assets if a.kind == "bgm"}
    assert len(set(music.values())) == len(music) == (8 if name == "wenjiu" else 0)
    assert music.keys() == {
        block.asset
        for scene in pkg.scenes.values()
        for block in scene.blocks
        if block.type == "command" and block.command == "music" and block.action == "play"
    }
    cg = {a.id for a in pkg.assets if a.kind == "cg"}
    assert cg
    assert len({a.request.expression for a in pkg.assets if a.kind == "portrait"}) > 1
    assert cg == {
        block.asset
        for scene in pkg.scenes.values()
        for block in scene.blocks
        if block.type == "command"
        and block.command == "background"
        and block.extensions.get("n2s.event_cg")
    }
    assert all(
        a.resolver != "placeholder" and not a.extensions.get("fallback_expression")
        for a in pkg.assets
    )


def test_pack_and_cli_play_autoplay(tmp_path: Path) -> None:
    out_zip = tmp_path / "minimal.storypack"
    packed = pack_storypack(MINIMAL_PACK, out_zip, public=True)
    assert packed.is_file()
    assert validate_package(packed, strict=True, public=True).ok is True

    trace_out = tmp_path / "cli_trace.jsonl"
    res = runner.invoke(app, ["play", str(packed), "--autoplay", "--trace", str(trace_out)])
    assert res.exit_code == 0, res.stdout
    assert "0 errors" in res.stdout
    lines = trace_out.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) >= 5
    last = json.loads(lines[-1])
    assert last["event"] == "playback_ended"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("scene", "FILE_HASH_MISMATCH"),
        ("digest", "FILE_HASH_MISMATCH"),
        ("missing", "HASH_MANIFEST_MISSING"),
        ("partial", "HASH_MANIFEST_INVALID"),
        ("extra", "HASH_MANIFEST_INVALID"),
        ("malformed", "HASH_MANIFEST_INVALID"),
    ],
)
def test_release_hashes_cover_all_playback_files(
    tmp_path: Path, change: str, expected: str
) -> None:
    path = pack_storypack(MINIMAL_PACK, tmp_path / "release.storypack", public=True)
    with ZipFile(path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    index = "provenance/hashes.json"
    hashes = json.loads(entries.pop(index))["files"]
    scene = next(name for name in hashes if name.startswith("story/scenes/"))
    if change == "scene":
        entries[scene] = json.dumps(dict(json.loads(entries[scene]), title="New title")).encode()
    elif change == "partial":
        del hashes[scene]
    elif change == "extra":
        hashes["unused.json"] = "0" * 64
    elif change == "digest":
        hashes[scene] = "0" * 64
    if change != "missing":
        entries[index] = json.dumps({} if change == "malformed" else {"files": hashes}).encode()
    with ZipFile(path, "w") as archive:
        for name, raw in entries.items():
            archive.writestr(name, raw)
    assert expected in {issue.code for issue in validate_package(path, strict=True).issues}
    with pytest.raises(ValueError, match=expected):
        export_static_player(path, tmp_path)
    assert not (tmp_path / "web").exists()


def test_release_size_limits_and_bad_crc_are_reported(tmp_path: Path) -> None:
    path = pack_storypack(MINIMAL_PACK, tmp_path / "private.storypack")
    with ZipFile(path) as archive:
        sizes = [member.file_size for member in archive.infolist()]
        entries = {name: archive.read(name) for name in archive.namelist()}
    assert validate_package(
        path, strict=True, max_file_bytes=max(sizes), max_unpacked_bytes=sum(sizes)
    ).ok
    for source in [path, load_package(path)]:
        for options in [{"max_file_bytes": max(sizes) - 1}, {"max_unpacked_bytes": sum(sizes) - 1}]:
            report = validate_package(source, strict=True, **options)
            assert not report.ok and report.issues[-1].code == "ASSET_SIZE_EXCEEDED"
    assert not validate_package(MINIMAL_PACK, strict=True, max_unpacked_bytes=1).ok
    with ZipFile(path, "w") as archive:
        for name, raw in entries.items():
            archive.writestr(name, raw)
    payload = entries["manifest.json"]
    path.write_bytes(path.read_bytes().replace(payload, b"!" + payload[1:], 1))
    report = validate_package(path, strict=True)
    assert not report.ok and report.issues[0].file == "manifest.json"


def test_staged_media_count_towards_limits_and_cannot_bypass_public_check(tmp_path: Path) -> None:
    pkg = load_package(MINIMAL_PACK)
    stage = tmp_path / "staged"
    assert validate_package(pkg, strict=True).ok
    asset = stage / pkg.assets[0].file
    asset.parent.mkdir(parents=True)
    asset.write_bytes(bytes(60000))
    report = validate_package(pkg, strict=True, staged_assets=stage, max_unpacked_bytes=50000)
    assert any(issue.code == "ASSET_SIZE_EXCEEDED" for issue in report.issues)
    archive = pack_storypack(MINIMAL_PACK, tmp_path / "preview.storypack")
    report = validate_package(archive, public=True, strict=True, staged_assets=stage)
    assert {"PRIVATE_PACKAGE", "ASSET_HASH_MISMATCH"} <= {i.code for i in report.issues}


def test_cli_build_directory_default_output_and_invalid_inputs(tmp_path: Path) -> None:
    folder = tmp_path / "草稿.storypack"
    shutil.copytree(MINIMAL_PACK, folder)
    assert runner.invoke(app, ["pack", str(folder)]).exit_code == 0
    output = tmp_path / "草稿.release.storypack"
    original = output.read_bytes()
    manifest = folder / "manifest.json"
    data = json.loads(manifest.read_bytes())
    data["extensions"] = {"ui_theme": {"fonts": {"body": "assets/missing.ttf"}}}
    manifest.write_text(json.dumps(data), encoding="utf-8")
    assert "ASSET_MISSING" in runner.invoke(app, ["pack", str(folder)]).output
    data["files"]["scenes"] = "../scenes/"
    manifest.write_text(json.dumps(data), encoding="utf-8")
    result = runner.invoke(app, ["pack", str(folder)])
    assert result.exit_code == 1 and "error:" in result.output
    assert output.read_bytes() == original


def test_cli_play_reports_unreadable_manifest(tmp_path: Path, monkeypatch) -> None:
    manifest = tmp_path / "manifest.json"
    original_stat = Path.stat

    def stat(path, *args, **kwargs):
        if path == manifest:
            raise PermissionError(str(manifest))
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    res = runner.invoke(app, ["play", str(tmp_path), "--autoplay"])
    assert res.exit_code == 2
    assert "当前账户无法读取" in res.output
    assert "manifest.json" in res.output


def test_cli_play_rejects_container_directory(tmp_path: Path) -> None:
    res = runner.invoke(app, ["play", str(tmp_path), "--autoplay"])
    assert res.exit_code == 2
    assert "故事包子目录" in res.output


def test_web_player_server_assets_reload_and_resolve_save() -> None:
    server = create_web_player_server(MINIMAL_PACK, port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(f"http://127.0.0.1:{port}/") as resp:
            html = resp.read().decode("utf-8")
            assert "Novel2Stage Web Player" in html
            assert "backlog-modal" in html
            assert "chk-reduce-effects" in html

        with urlopen(f"http://127.0.0.1:{port}/api/package?reload=1") as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data["manifest"]["title"] == "故乡（最小样例包）"
            assert len(data["assets"]) > 0
            first_asset_file = data["assets"][0]["file"]

        with urlopen(f"http://127.0.0.1:{port}/{first_asset_file}") as asset_resp:
            raw_bytes = asset_resp.read()
            assert len(raw_bytes) > 0

        with pytest.raises(HTTPError) as exc_info:
            urlopen(f"http://127.0.0.1:{port}/assets/../manifest.json")
        assert exc_info.value.code in (403, 404)

        req = Request(
            f"http://127.0.0.1:{port}/api/resolve-save",
            data=json.dumps(
                {
                    "scene_id": "sc_0001",
                    "block_id": "b_nonexistent",
                    "block_index_hint": 1,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as save_resp:
            resolved = json.loads(save_resp.read().decode("utf-8"))
            assert resolved["scene_id"] == "sc_0001"
            assert resolved["block_index"] == 1
            assert resolved["resolution_mode"] == "fallback_index_hint"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("wing", ["SL", "SR", "offscreen_left", "offscreen_right"])
def test_offstage_speaker_keeps_voice_without_visual_focus(wing: str) -> None:
    from n2s.core.models import CommandBlock, DialogueBlock, SourceRef

    player = PlayerRunner(load_package(MINIMAL_PACK))
    scene = next(iter(player.pkg.scenes.values()))
    cid = "char_guide"
    scene.character_variants[cid] = "look_winter"
    line = DialogueBlock(
        id="speech",
        speaker=cid,
        text="我听得见。",
        expression="happy",
        source_refs=[SourceRef(segment="p_000001.s01", char_start=0, char_end=5)],
    )
    for i, position in enumerate(["M", wing, "R1"]):
        args = (
            {"command": "show", "position": position, "extensions": {"n2s.anonymous": True}}
            if not i
            else {"command": "move", "to_position": position}
        )
        player._execute_block(scene.id, CommandBlock(id=f"cue{i}", character=cid, **args))
        actor = player.stage.on_stage[cid]
        if i == 1:
            assert not actor.focused and actor.mood_bubble is None
            snapshot = player.stage.to_dict()
            snapshot["on_stage"][0].update(focused=True, brightness=1, mood_bubble="sparkle")
            restored = StageSnapshot.from_dict(snapshot).on_stage[cid]
            assert not restored.focused and not restored.visible and restored.mood_bubble is None
        player._execute_block(scene.id, line.model_copy(update={"id": f"line{i}"}))
        assert actor.variant is None
        assert actor.anonymous and actor.visible == (i != 1)
        assert actor.focused == actor.visible
        assert player.trace[-1]["speaker"] == cid
        assert player.trace[-1]["focus"] == (cid if actor.visible else None)
        assert player.trace[-1]["mood_bubble"] == ("sparkle" if actor.visible else None)
    player._execute_block(scene.id, CommandBlock(id="reveal", command="show", character=cid))
    assert player.stage.on_stage[cid].variant == "look_winter"


def test_focus_dimmed_hide_mood_emotion_pulse_and_backstage() -> None:
    """验证在场焦点、场外署名、微动效和心声遮罩。"""
    from n2s.core.models import CommandBlock, DialogueBlock, SourceRef, ThoughtBlock

    pkg = load_package(MINIMAL_PACK)
    player = PlayerRunner(pkg)

    # 后台角色保留表情数据，不能在画布上显示气泡。
    player._execute_block(
        "sc_0001",
        CommandBlock(
            id="b_cmd_1",
            command="show",
            character="char_runtu",
            position="L1",
            expression="awkward",
            backstage=True,
        ),
    )
    player._execute_block(
        "sc_0001",
        CommandBlock(
            id="b_cmd_2",
            command="show",
            character="char_mother",
            position="R1",
            expression="sad",
            backstage=False,
        ),
    )
    assert player.stage.on_stage["char_runtu"].backstage is True
    assert player.stage.on_stage["char_runtu"].mood_bubble is None
    assert player.stage.on_stage["char_mother"].mood_bubble == "sigh_wisp"

    # 2. 表情变化只更新焦点和气泡，不额外触发运动。
    #    非说话人 char_mother 统一 Dimmed(z=10, 亮度 0.55) 且立即 HideMood(mood_bubble=None)
    player._execute_block(
        "sc_0001",
        DialogueBlock(
            id="b_dlg_1",
            speaker="char_runtu",
            expression="surprised",
            text="阿！闰土哥，——你是きましたが……",
            source_refs=[SourceRef(segment="p_000001.s01", char_start=0, char_end=5)],
        ),
    )
    runtu_st = player.stage.on_stage["char_runtu"]
    mother_st = player.stage.on_stage["char_mother"]
    assert player.trace[-1]["speaker"] == "char_runtu"
    assert player.trace[-1]["focus"] is None and player.trace[-1]["mood_bubble"] is None
    assert runtu_st.expression == "surprised"
    assert not runtu_st.focused
    assert runtu_st.z_index == 10
    assert runtu_st.brightness == 0.55
    assert runtu_st.mood_bubble is None
    assert mother_st.focused is False
    assert mother_st.z_index == 10
    assert mother_st.brightness == 0.55
    assert mother_st.mood_bubble is None
    assert player.trace[-1]["emotion_pulse"] is None

    # 3. 心理独白 ThoughtBlock 自动开启 os_mask
    player._execute_block(
        "sc_0001",
        ThoughtBlock(
            id="b_th_1",
            speaker="char_mother",
            expression="angry",
            text="原来如此！",
            source_refs=[SourceRef(segment="p_000001.s01", char_start=0, char_end=5)],
        ),
    )
    assert player.trace[-1]["os_mask"] is True
    assert player.trace[-1]["emotion_pulse"] is None
    assert player.stage.on_stage["char_mother"].focused is True
    assert player.stage.on_stage["char_runtu"].focused is False
    assert player.stage.on_stage["char_runtu"].mood_bubble is None

    for cid, pulse in [("char_mother", "shake_x"), ("char_runtu", None)]:
        player._execute_block(
            "sc_0001",
            DialogueBlock(
                id=f"b_cue_{cid}",
                speaker=cid,
                expression="angry",
                action="tremble",
                text="慢一点。",
                source_refs=[SourceRef(segment="p_000002.s01", char_start=0, char_end=4)],
            ),
        )
        assert player.trace[-1]["emotion_pulse"] == pulse

    # 4. 检查 Web 与 Godot 播放器静态资源包含 7 槽、backstage、exit-drop、wipe-lr 与 os_mask
    html = Path("python/n2s/player/static/player.html").read_text(encoding="utf-8")
    for token in ("L3:", "R3:", "backstage", "exit-drop", "wipe-lr", "os_mask", "act-tremble"):
        assert token in html, f"Missing {token} in player.html"

    gd = Path("runtimes/godot-player/scripts/story_runner.gd").read_text(encoding="utf-8")
    for token in ("SLOT_POSITIONS_X", "_focus_character", "backstage", "os_mask_active"):
        assert token in gd, f"Missing {token} in story_runner.gd"

    shader = Path("runtimes/godot-player/shaders/transitions.gdshader").read_text(encoding="utf-8")
    assert "wipe_lr" in shader


def test_player_dual_mode_branching_stage_gather_and_save_variables() -> None:
    from n2s.core.models import (
        ChoiceBlock,
        ChoiceOption,
        CommandBlock,
        DialogueBlock,
        SetBlock,
        SourceRef,
    )

    pkg = load_package(MINIMAL_PACK)
    sc1 = pkg.scenes["sc_0001"]
    sc1.type = "branching"
    sc1.blocks.append(SetBlock(id="b_set_courage", variable="courage", op="=", value=5))
    sc1.blocks.append(
        ChoiceBlock(
            id="b_choice_01",
            prompt="面对闰土，你决定——",
            options=[
                ChoiceOption(
                    id="opt_canon",
                    text="遵循原著",
                    lineage="canon",
                    blocks=[
                        CommandBlock(
                            id="b_cmd_inline_hide",
                            command="hide",
                            character="char_runtu",
                        ),
                        DialogueBlock(
                            id="b_dlg_canon",
                            speaker="char_runtu",
                            text="老爷！……",
                            presentation="condensed",
                            source_refs=[
                                SourceRef(
                                    segment="p_000001.s01",
                                    char_start=0,
                                    char_end=5,
                                    match="derived",
                                )
                            ],
                        ),
                    ],
                ),
                ChoiceOption(
                    id="opt_if",
                    text="逆天改命",
                    lineage="derived",
                    condition="courage >= 5",
                    set={"courage+": 10, "if_taken": True},
                    to="sc_0002",
                ),
            ],
        )
    )

    # 1. 默认走 opt_canon，内联块 hide 角色后汇合自动恢复 preChoiceStageSnapshot
    player = PlayerRunner(pkg)
    trace1 = player.autoplay()
    gather_events = [e for e in trace1 if e["event"] == "choice_gather"]
    assert len(gather_events) == 1
    assert gather_events[0]["stage_restored"] is True

    # 2. 指定选择 opt_if，触发变量累加并跨场景跳转
    trace2 = player.autoplay(choice_decisions={"b_choice_01": "opt_if"})
    choice_events = [e for e in trace2 if e["event"] == "choice"]
    assert len(choice_events) == 1
    assert choice_events[0]["selected_option"] == "opt_if"
    assert player.variables["courage"] == 15
    assert player.variables["if_taken"] is True

    # 3. 验证存档保存与恢复变量字典
    save_payload = SaveSystem.create_save(
        pkg,
        "sc_0001",
        "b_choice_01",
        0,
        player.stage,
        variables=player.variables,
    )
    player2 = PlayerRunner(pkg)
    player2.resume_from_save(save_payload)
    assert player2.variables == {"courage": 15, "if_taken": True, "opt_if": True}


def test_choice_flags_auto_history_and_flat_block_conditions() -> None:
    from n2s.core.models import ChoiceBlock, ChoiceOption, DialogueBlock, SourceRef

    pkg = load_package(MINIMAL_PACK)
    sc1 = pkg.scenes["sc_0001"]
    sc1.type = "branching"
    sc1.extensions = {"mod_author": "tangmen_mod"}
    sc1.blocks.append(
        ChoiceBlock(
            id="b_choice_guard",
            prompt="申屠龙掌风袭来：",
            options=[
                ChoiceOption(
                    id="opt_shield_master",
                    text="挺身护住师父",
                    flags=["shielded_master"],
                    set={"affinity+": 10},
                ),
                ChoiceOption(
                    id="opt_dodge",
                    text="闪身自保",
                    flags=["dodged_away"],
                ),
            ],
        )
    )
    # 后续平面块直接用前面选项的 flags 或 opt_id 作为前置条件，无需树状嵌套
    sc1.blocks.append(
        DialogueBlock(
            id="b_after_shield",
            speaker="char_runtu",
            text="多谢相护！",
            presentation="condensed",
            condition="shielded_master && affinity >= 10",
            extensions={"voice_id": "v_001"},
            source_refs=[
                SourceRef(segment="p_000001.s01", char_start=0, char_end=5, match="derived")
            ],
        )
    )
    sc1.blocks.append(
        DialogueBlock(
            id="b_after_dodge",
            speaker="char_runtu",
            text="你竟独自退开了……",
            presentation="condensed",
            condition="opt_dodge",
            source_refs=[
                SourceRef(segment="p_000001.s01", char_start=0, char_end=5, match="derived")
            ],
        )
    )

    report = validate_package(pkg, strict=True)
    assert report.ok is True, report.issues

    # 选 opt_shield_master：自动记录 opt_id 与 flags，触发 b_after_shield
    player_a = PlayerRunner(pkg)
    trace_a = player_a.autoplay(choice_decisions={"b_choice_guard": "opt_shield_master"})
    played_ids_a = [e["block_id"] for e in trace_a if e.get("event") == "text"]
    skipped_ids_a = [e["block_id"] for e in trace_a if e.get("event") == "skipped_by_condition"]
    assert "b_after_shield" in played_ids_a
    assert "b_after_dodge" in skipped_ids_a
    assert player_a.variables["opt_shield_master"] is True
    assert player_a.variables["shielded_master"] is True

    # 选 opt_dodge：触发 b_after_dodge 并跳过 b_after_shield
    player_b = PlayerRunner(pkg)
    trace_b = player_b.autoplay(choice_decisions={"b_choice_guard": "opt_dodge"})
    played_ids_b = [e["block_id"] for e in trace_b if e.get("event") == "text"]
    assert "b_after_dodge" in played_ids_b
    assert "b_after_shield" not in played_ids_b
