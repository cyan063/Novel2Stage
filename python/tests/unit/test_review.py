"""M4 可视化审核服务（``n2s.review``）与 REST API 闭环单元测试。"""

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from n2s.core import atomic_write_json
from n2s.core.models_internal import (
    DirectedBeat,
    DirectedMusicCue,
    DirectedSfxIntent,
    SceneDirectionDocument,
)
from n2s.pipeline import build_workspace, init_workspace
from n2s.resolvers.placeholder import make_synth_wav
from n2s.review import (
    AnchorConflictError,
    OverrideNotFoundError,
    ReviewService,
    create_review_server,
)

SAMPLE_NOVEL = """第一章 故乡重逢

深冬的冷风吹过河面，远处的乌篷船慢慢靠岸。

闰土站在船头，局促地搓着手说道：“老爷！……”

孔乙己在岸边叹道：“多乎哉？不多也。”

两人在寒风中沉默许久，雪花渐渐飘落下来。
"""


@pytest.fixture()
def sample_workspace(tmp_path: Path):
    src = tmp_path / "guxiang_mini.txt"
    src.write_text(SAMPLE_NOVEL, encoding="utf-8")
    ws = init_workspace(src, tmp_path / "guxiang_mini.n2s", title="故乡节选")
    build_workspace(ws)
    return ws


def test_review_loads_source_only_when_there_are_issue_inputs(tmp_path, monkeypatch) -> None:
    src = tmp_path / "document.txt"
    src.write_text("远处传来回声。", encoding="utf-8")
    ws = init_workspace(src, tmp_path / "document.n2s", encoding="utf-8")
    build_workspace(ws, to_stage="s0_ingest")
    review = ReviewService(ws, auto_init=False)
    with monkeypatch.context() as patch:
        patch.setattr(review, "_load_source_doc", lambda: pytest.fail("unexpected S0 read"))
        assert review.get_issues() == []

    issue = {"level": "warning", "code": "CHECK_INPUT", "message": "请复核原文。"}
    atomic_write_json(ws.artifacts_dir / "issues.json", {"issues": [issue]})
    assert [item["code"] for item in review.get_issues()] == ["CHECK_INPUT"]


def test_group_ambiguity_has_one_actionable_review_item(tmp_path: Path) -> None:
    source = tmp_path / "rehearsal.txt"
    source.write_text(
        "罗琳说：“该走了。”\n周言道：“再等一等。”\n罗琳和周言对视了一眼，“还没来？”",
        encoding="utf-8",
    )
    ws = init_workspace(source, tmp_path / "rehearsal.n2s", encoding="utf-8")
    _, report = build_workspace(ws)
    assert report.ok
    review = ReviewService(tmp_path / "rehearsal.n2s", auto_init=False)
    issues = [x for x in review.get_issues() if x["segment_id"] == "p_000003.s02"]
    assert len(issues) == 1
    assert issues[0]["category"] == "annotation"
    assert "多人" in issues[0]["message"] and "还没来" in issues[0]["message"]


def test_missing_speaker_has_one_review_until_corrected(sample_workspace, monkeypatch) -> None:
    from types import SimpleNamespace

    review = ReviewService(sample_workspace, auto_init=False)
    raw, effective = review._load_annotations_pair()
    line = next(a for a in effective.annotations if a.block_type == "dialogue")
    line.speaker = None
    line.needs_review = True
    issue = SimpleNamespace(code="S4_SPEAKER_MISSING", location=line.segment_id)
    monkeypatch.setattr(review, "_load_annotations_pair", lambda: (raw, effective))
    monkeypatch.setattr(review, "_load_pipeline_issues", lambda: [issue])
    assert [i["code"] for i in review.get_issues() if i["segment_id"] == line.segment_id] == [
        "S4_MISSING_SPEAKER"
    ]
    line.speaker = "char_1"
    line.speaker_basis = "override"
    line.confidence = 1.0
    line.needs_review = False
    assert not any(i["segment_id"] == line.segment_id for i in review.get_issues())


def test_music_cue_override_plays_at_sentence_and_reuses_library(tmp_path: Path) -> None:
    sentences = ["客人走进小屋。", "墙上挂着一封密信。", "客人走近了。", "灯灭了。"]
    src = tmp_path / "cue.txt"
    src.write_text("".join(sentences), encoding="utf-8")
    library = tmp_path / "music"
    library.mkdir()
    exact = make_synth_wav("bgm", "tense_mid", duration_ms=800)
    (library / "exact.wav").write_bytes(exact)
    (library / "secondary.wav").write_bytes(make_synth_wav("bgm", "warm_slow", duration_ms=900))
    atomic_write_json(
        library / "library.json",
        {
            "default_license": {"spdx": "CC0-1.0"},
            "assets": [
                {"kind": "bgm", "file": "exact.wav", "tag": "tense_mid"},
                {
                    "kind": "bgm",
                    "file": "secondary.wav",
                    "tag": "warm_slow",
                    "tags": ["tense_mid"],
                },
            ],
        },
    )
    ws = init_workspace(src, tmp_path / "cue.n2s", library_dirs=[library])
    ws.bundled_music = False
    build_workspace(ws)
    svc = ReviewService(ws, auto_init=False)
    scene_id = svc.list_scenes()["scenes"][0]["scene_id"]
    segment = svc.get_scene_detail(scene_id)["segments"][0]
    anchor = {"segment": segment["segment_id"]}
    assert segment["sentences"] == sentences

    raw_path = ws.artifacts_dir / "60_direction.raw.json"
    raw = SceneDirectionDocument.model_validate_json(raw_path.read_text(encoding="utf-8"))
    raw.scenes[0].music_cues.append(
        DirectedMusicCue(at_segment=anchor["segment"], at_sentence=2, tag="solemn_slow")
    )
    raw.scenes[0].sfx.append(
        DirectedSfxIntent(at_segment=anchor["segment"], at_sentence=2, tag="footsteps")
    )
    atomic_write_json(raw_path, raw)

    result = svc.add_override(
        {
            "op": "set_music_cue",
            "anchor": anchor,
            "value": {"at_sentence": 1, "action": "play", "tag": "tense_mid"},
        }
    )
    assert result["rebuild"]["ok"]
    stop = svc.add_override(
        {
            "op": "set_music_cue",
            "anchor": anchor,
            "value": {"at_sentence": 3, "action": "stop"},
        }
    )
    assert stop["rebuild"]["ok"]
    pkg = svc.load_story_package()
    asset = next(row for row in pkg.assets if row.id == "bgm.tense_mid")
    assert asset.resolver == "local_library"
    assert (ws.default_pack_dir / asset.file).read_bytes() == exact
    blocks = [
        block
        for block in pkg.scenes[scene_id].blocks
        if block.type == "narration" or getattr(block, "command", None) == "music"
    ]
    assert [getattr(block, "text", None) for block in blocks[1:]] == [
        sentences[0],
        None,
        sentences[1],
        None,
        sentences[2],
        None,
        sentences[3],
    ]
    assert blocks[2].asset == "bgm.tense_mid"
    assert blocks[4].asset == "bgm.solemn_slow"
    assert blocks[6].action == "stop"
    scene_blocks = pkg.scenes[scene_id].blocks
    footstep = next(
        i for i, b in enumerate(scene_blocks) if getattr(b, "asset", None) == "sfx.footsteps"
    )
    assert scene_blocks.index(blocks[3]) < footstep < scene_blocks.index(blocks[5])
    assert (
        svc.get_stage_snapshot(scene_id, block_id=blocks[5].id)["stage"]["bgm"] == "bgm.tense_mid"
    )
    assert svc.get_stage_snapshot(scene_id, block_id=blocks[7].id)["stage"]["bgm"] is None

    svc.delete_override(stop["override"]["id"])
    cues = svc.get_scene_detail(scene_id)["segments"][0]["music_cues"]
    assert [(cue["at_sentence"], cue["tag"]) for cue in cues] == [
        (2, "solemn_slow"),
        (1, "tense_mid"),
    ]


def test_manual_cg_counts_dialogue_across_narration(tmp_path):
    src = tmp_path / "turns.txt"
    src.write_text(
        "林青说：“好。”\n\n风吹进了房间。\n\n林青说：“再见。”\n\n门轻轻关上。", encoding="utf-8"
    )
    ws = init_workspace(src, tmp_path / "turns.n2s")
    build_workspace(ws)
    svc = ReviewService(ws, auto_init=False)
    sid = svc.load_story_package().manifest.entry_scene
    seg = next(s for s in svc.get_scene_detail(sid)["segments"] if s["kind"] == "quote")
    patch = {"op": "set_event_cg", "anchor": {"segment": seg["segment_id"]}}
    for turns in [2, 1, 0]:
        assert svc.add_override(dict(patch, value={"turns": turns}))["rebuild"]["ok"]
        blocks = svc.load_story_package().scenes[sid].blocks
        active = False
        lines = 0
        for b in blocks:
            if b.extensions.get("n2s.event_cg"):
                active = True
            if b.extensions.get("n2s.event_cg_end"):
                active = False
            lines += int(active and b.type == "dialogue")
        assert lines == turns


def test_stage_fx_genre_and_manual_override(tmp_path: Path) -> None:
    src = tmp_path / "source.txt"
    src.write_text("他拔剑出鞘。\n一道紫色天雷撕裂苍穹。\n并没有烟花绽放。", encoding="utf-8")
    ws = init_workspace(src, tmp_path / "fx.n2s")
    build_workspace(ws)
    svc = ReviewService(ws, auto_init=False)
    sid = svc.list_scenes()["scenes"][0]["scene_id"]
    segment = svc.get_scene_detail(sid)["segments"][0]["segment_id"]

    def effects():
        return [b for b in svc.load_story_package().scenes[sid].blocks if b.type == "effect"]

    assert [e.effect for e in effects()] == ["sword_draw", "tribulation"]
    atomic_write_json(ws.root / "work.json", {"asset_plan": {"fx_genre": "仙侠玄幻"}})
    build_workspace(ws)
    assert [e.effect for e in effects()] == ["tribulation"]
    anchor = {"segment": segment}
    params = {"duration": 1.25, "intensity": 0.8, "x": 0.31, "y": 0.55}
    change = {"op": "add_effect", "anchor": anchor, "value": {"effect": "clash", "params": params}}
    with pytest.raises(ValueError, match="range"):
        svc.add_override({**change, "value": {"effect": "clash", "params": {"x": -1}}})
    assert svc.add_override(change)["rebuild"]["ok"]
    assert [(e.effect, e.params) for e in effects() if e.effect == "clash"] == [("clash", params)]
    remove = {"op": "remove_effect", "anchor": {**anchor, "effect": "clash"}}
    assert svc.add_override(remove)["rebuild"]["ok"]
    assert [e.effect for e in effects()] == ["tribulation"]


def test_quick_fix_converts_page_offset_to_verified_sentence(tmp_path: Path) -> None:
    src = tmp_path / "timing.txt"
    src.write_text("第九站已到。第十站仍未开放。第九站已到。", encoding="utf-8")
    ws = init_workspace(src, tmp_path / "timing.n2s", encoding="utf-8")
    pkg, _ = build_workspace(ws)
    svc = ReviewService(ws, auto_init=False)
    scene = next(iter(pkg.scenes.values()))
    lines = [b for b in scene.blocks if b.type == "narration"]
    assert len(lines) == 3 and lines[0].text == lines[-1].text
    ref = lines[-1].source_refs[0]

    def apply(**offset):
        return svc.add_override(
            {
                "op": "set_scene_beat",
                "anchor": {"segment": ref.segment},
                "value": {"kind": "accent", "pause_sec": 0.6, **offset},
            }
        )

    for invalid in (
        {"at_char": False},
        {"at_char": ref.char_end},
        {"at_char": ref.char_start, "at_sentence": 0},
    ):
        with pytest.raises(AnchorConflictError):
            apply(**invalid)
    assert not svc.get_overrides()["entries"]
    result = apply(at_char=ref.char_start)
    assert result["rebuild"]["ok"]
    assert result["override"]["value"] == {"kind": "accent", "pause_sec": 0.6, "at_sentence": 2}
    blocks = svc.load_story_package().scenes[scene.id].blocks
    waits = [i for i, b in enumerate(blocks) if getattr(b, "command", None) == "wait"]
    assert len(waits) == 1 and blocks[waits[0] + 1].id == lines[-1].id


def test_review_scene_beat_can_override_and_restore_automatic_direction(tmp_path: Path) -> None:
    src = tmp_path / "source.txt"
    src.write_text("水面静了。窗纸透出晨光。天渐渐亮了。", encoding="utf-8")
    ws = init_workspace(src, tmp_path / "beat.n2s")
    build_workspace(ws)
    svc = ReviewService(ws, auto_init=False)
    sid = svc.list_scenes()["scenes"][0]["scene_id"]
    segment = svc.get_scene_detail(sid)["segments"][0]["segment_id"]
    raw_path = ws.artifacts_dir / "60_direction.raw.json"
    raw = SceneDirectionDocument.model_validate_json(raw_path.read_text("utf-8"))
    raw.scenes[0].beats = [DirectedBeat(at_segment=segment, at_sentence=1, kind="accent")]
    atomic_write_json(raw_path, raw)

    def edit(kind: str, **fields) -> str:
        result = svc.add_override(
            {
                "op": "set_scene_beat",
                "anchor": {"segment": segment},
                "value": {"kind": kind, "at_sentence": 1, **fields},
            }
        )
        assert result["rebuild"]["ok"]
        return result["override"]["id"]

    def joined() -> list[str]:
        return [
            block.id
            for block in svc.load_story_package().scenes[sid].blocks
            if block.extensions.get("n2s.direction", {}).get("join_previous")
        ]

    with pytest.raises(ValueError, match="重音停顿"):
        edit("accent", pause_sec=10)
    edit("center")
    assert [
        b.text
        for b in svc.load_story_package().scenes[sid].blocks
        if getattr(b, "layout", None) == "center"
    ] == ["窗纸透出晨光。"]
    edit("accent", pause_sec=0.6)
    assert not any(
        getattr(b, "layout", None) == "center" for b in svc.load_story_package().scenes[sid].blocks
    )
    assert any(
        getattr(b, "command", None) == "wait" and b.duration == 0.6
        for b in svc.load_story_package().scenes[sid].blocks
    )
    edit("normal")
    original_ids = joined()
    assert original_ids
    restore = edit("auto")
    assert not joined()
    assert svc.get_scene_detail(sid)["segments"][0]["beats"][0]["kind"] == "accent"
    svc.delete_override(restore)
    assert joined() == original_ids
    svc.add_override({"op": "edit_text", "anchor": {"segment": segment}, "value": "天亮了。"})
    assert svc.get_scene_detail(sid)["segments"][0]["sentences"] == []
    with pytest.raises(ValueError, match="句子编号无效"):
        edit("accent")


def test_review_service_crud_and_incremental_rebuild(sample_workspace) -> None:
    svc = ReviewService(sample_workspace, token="test-secret-token")

    # 1. 项目概览与统计
    summary = svc.get_project_summary()
    assert summary["title"] == "故乡节选"
    assert summary["stats"]["scene_count"] >= 1
    assert summary["stats"]["character_count"] >= 1
    assert "expressions" in summary["vocab"]
    assert "actions" in summary["vocab"]

    # 2. 原文与场景列表查询
    src_data = svc.get_source(from_paragraph="p_000001", to_paragraph="p_000003")
    assert len(src_data["paragraphs"]) >= 2

    scenes_data = svc.list_scenes()
    assert len(scenes_data["scenes"]) == 1
    sc0 = scenes_data["scenes"][0]
    assert sc0["scene_id"] == "sc_0001"

    detail = svc.get_scene_detail("sc_0001")
    quote_segs = [s for s in detail["segments"] if s["kind"] == "quote"]
    assert len(quote_segs) >= 1
    target_seg = quote_segs[0]
    seg_id = target_seg["segment_id"]
    orig_speaker = target_seg["ai_value"]["speaker"]

    # 3. 新增角色并修改片段说话人 -> 自动增量重建
    add_char_res = svc.add_override(
        {
            "op": "add_character",
            "value": {"id": "char_yang_er_sao", "display_name": "杨二嫂"},
            "note": "新增角色杨二嫂",
        }
    )
    assert add_char_res["affected_from_stage"] == "s2_merge"
    assert add_char_res["requires_llm"] is False

    set_spk_res = svc.add_override(
        {
            "op": "set_speaker",
            "anchor": {"segment": seg_id},
            "value": "char_yang_er_sao",
            "note": "修正说话人为杨二嫂",
        }
    )
    ovr_id = set_spk_res["override"]["id"]
    assert set_spk_res["override"]["anchor"]["text_sha1"] == target_seg["text_sha1"]
    assert set_spk_res["affected_from_stage"] == "s4_annotate"
    assert set_spk_res["rebuild"]["ok"] is True

    # 验证 AI 原值保持不变，而 effective_value 与故事包均已更新
    updated_detail = svc.get_scene_detail("sc_0001")
    updated_seg = next(s for s in updated_detail["segments"] if s["segment_id"] == seg_id)
    assert updated_seg["ai_value"]["speaker"] == orig_speaker
    assert updated_seg["effective_value"]["speaker"] == "char_yang_er_sao"
    assert updated_seg["is_overridden"] is True

    pkg = svc.load_story_package()
    dialogue_blocks = [
        b
        for b in pkg.scenes["sc_0001"].blocks
        if b.type in ("dialogue", "thought") and any(r.segment == seg_id for r in b.source_refs)
    ]
    assert dialogue_blocks
    assert dialogue_blocks[0].speaker == "char_yang_er_sao"

    # 4. 撤销说话人补丁 -> 恢复 AI 原值
    del_res = svc.delete_override(ovr_id)
    assert del_res["deleted_id"] == ovr_id
    reverted_detail = svc.get_scene_detail("sc_0001")
    reverted_seg = next(s for s in reverted_detail["segments"] if s["segment_id"] == seg_id)
    assert reverted_seg["effective_value"]["speaker"] == orig_speaker


def test_review_service_anchor_conflict_and_scene_split(sample_workspace) -> None:
    svc = ReviewService(sample_workspace)

    # 不存在的片段锚点 -> AnchorConflictError (409)
    with pytest.raises(AnchorConflictError):
        svc.add_override(
            {
                "op": "set_speaker",
                "anchor": {"segment": "p_999999.s99"},
                "value": "char_runtu",
            }
        )

    # 不存在的角色目标 -> AnchorConflictError (409)
    with pytest.raises(AnchorConflictError):
        svc.add_override(
            {
                "op": "rename_character",
                "target": "char_nonexistent",
                "value": "新名字",
            }
        )

    # 撤销不存在的补丁 -> OverrideNotFoundError (404)
    with pytest.raises(OverrideNotFoundError):
        svc.delete_override("ovr_9999")

    # 场景切分（结构性修改 requires_llm=True）
    detail = svc.get_scene_detail("sc_0001")
    splittable = [p for p in detail["paragraphs"] if p["can_split"]]
    assert splittable
    split_pid = splittable[0]["id"]
    split_res = svc.add_override(
        {
            "op": "split_scene",
            "anchor": {"paragraph": split_pid},
            "value": {"title": "岸边叹息"},
        }
    )
    assert split_res["requires_llm"] is True
    assert len(svc.list_scenes()["scenes"]) == 2


def test_review_http_server_rest_endpoints(sample_workspace) -> None:
    server, _svc = create_review_server(sample_workspace, port=0, token="http-secret-123")
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def _req(
        path: str,
        *,
        method: str = "GET",
        body: dict | None = None,
        token: str | None = "http-secret-123",
    ):
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["X-N2S-Token"] = token
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"{base_url}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    try:
        # 1. 未携带 token 访问受保护 API 返回 403
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            _req("/api/project", token=None)
        assert exc_info.value.code == 403

        # 2. 首页 HTML 与内嵌播放器页面可正常访问
        with urllib.request.urlopen(f"{base_url}/", timeout=5) as r_html:
            html_str = r_html.read().decode("utf-8")
            assert "http-secret-123" in html_str
            assert "Novel2Stage 审核工作台" in html_str

        with urllib.request.urlopen(f"{base_url}/player", timeout=5) as p_html:
            assert p_html.status == 200

        with urllib.request.urlopen(f"{base_url}/api/package", timeout=5) as pkg_resp:
            pkg_json = json.loads(pkg_resp.read().decode("utf-8"))
            assert "manifest" in pkg_json
            assert "scenes" in pkg_json

        # 3. GET /api/project, /api/scenes, /api/issues
        st, proj = _req("/api/project")
        assert st == 200
        assert proj["title"] == "故乡节选"

        st, sc_detail = _req("/api/scenes/sc_0001")
        assert st == 200
        seg_id = sc_detail["segments"][0]["segment_id"]

        # 4. POST /api/overrides 正常新增 (201) 与无效锚点 (409)
        st, created = _req(
            "/api/overrides",
            method="POST",
            body={
                "op": "set_block_field",
                "anchor": {"segment": seg_id},
                "field": "expression",
                "value": "sad",
                "note": "测试 HTTP 修改表情",
            },
        )
        assert st == 201
        ovr_id = created["override"]["id"]
        run_id = created["rebuild"]["run_id"]

        # GET /api/runs/{run_id}
        st, run_info = _req(f"/api/runs/{run_id}")
        assert st == 200
        assert run_info["status"] == "completed"

        # POST /api/play
        st, play_info = _req("/api/play", method="POST", body={"scene_id": "sc_0001"})
        assert st == 200
        assert play_info["scene_id"] == "sc_0001"

        # POST /api/overrides 锚点不存在 -> 409 Conflict
        with pytest.raises(urllib.error.HTTPError) as conflict_err:
            _req(
                "/api/overrides",
                method="POST",
                body={
                    "op": "set_speaker",
                    "anchor": {"segment": "p_404040.s01"},
                    "value": "char_runtu",
                },
            )
        assert conflict_err.value.code == 409

        # 5. DELETE /api/overrides/{id} 正常撤销 (200) 与重复撤销 (404)
        st, deleted = _req(f"/api/overrides/{ovr_id}", method="DELETE")
        assert st == 200
        assert deleted["deleted_id"] == ovr_id

        with pytest.raises(urllib.error.HTTPError) as not_found_err:
            _req(f"/api/overrides/{ovr_id}", method="DELETE")
        assert not_found_err.value.code == 404

    finally:
        server.shutdown()
        server.server_close()


def test_review_presence_presentation_and_character_reveal_overrides(sample_workspace) -> None:
    svc = ReviewService(sample_workspace, token="dir-token")
    detail = svc.get_scene_detail("sc_0001")
    first_seg = detail["segments"][0]["segment_id"]

    svc.add_override(
        {
            "op": "add_character",
            "value": {"id": "char_runtu", "display_name": "闰土"},
        }
    )
    # 1. 设置角色首次真名揭晓位置与匿名代称
    res_anon = svc.add_override(
        {
            "op": "set_character_field",
            "target": "char_runtu",
            "field": "default_anonymous_label",
            "value": "少年英雄",
        }
    )
    assert res_anon["affected_from_stage"] == "s2_merge"

    res_reveal = svc.add_override(
        {
            "op": "set_character_field",
            "target": "char_runtu",
            "field": "first_named_segment_id",
            "value": detail["segments"][-1]["segment_id"],
        }
    )
    assert res_reveal["affected_from_stage"] == "s2_merge"
    ents = svc.get_entities()["effective"]["characters"]
    runtu = next(c for c in ents if c["id"] == "char_runtu")
    assert runtu["default_anonymous_label"] == "少年英雄"

    # 2. 设置片段 presence = "offscreen" 与 presentation = "condensed"
    svc.add_override(
        {
            "op": "set_block_field",
            "anchor": {"segment": first_seg},
            "field": "presence",
            "value": "offscreen",
        }
    )
    svc.add_override(
        {
            "op": "set_presentation",
            "anchor": {"segment": first_seg},
            "value": "condensed",
        }
    )
    updated_seg = svc.get_scene_detail("sc_0001")["segments"][0]["effective_value"]
    assert updated_seg["presence"] == "offscreen"
    assert updated_seg["presentation"] == "condensed"
