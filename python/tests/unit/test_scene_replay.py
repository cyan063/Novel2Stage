"""Offline Studio edits preserve unrelated scenes and fall back on shared changes."""

import json
import os

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package
from n2s.core.models import OverrideAnchor, OverrideEntry, OverridesFile
from n2s.core.models_internal import SceneAnnotationsDocument, SegmentAnnotation, SourceDocument
from n2s.core.validate import ValidationReport
from n2s.ingest import ingest_text
from n2s.pipeline import apply_annotation_overrides, build_workspace, init_workspace, runner
from n2s.pipeline.source import SourceArtifact
from n2s.review.service import ReviewService
from n2s.stages.det import s8_assemble
from n2s.studio import StudioService


@pytest.fixture
def studio_edit(tmp_path, monkeypatch, request):
    text = tmp_path / "story.txt"
    text.write_text(
        "第一章 星港\n\n蓝杉说：“在这里等。”\n\n秋弦说：“收到。”\n\n"
        "第二章 归航\n\n秋弦说：“收到。”\n\n蓝杉说：“按计划返程。”",
        encoding="utf-8",
    )
    ws = init_workspace(text, tmp_path / "story.n2s", encoding="utf-8")
    chapters = (
        ["ch_0001", "ch_0002"] if getattr(request, "param", "chapters") == "chapters" else None
    )
    package, report = build_workspace(ws, selected_chapters=chapters)
    assert report.ok and len(package.scenes) == 2
    first, second = package.scenes.values()
    lines = [line for line in second.blocks if line.type == "dialogue"]
    line = lines[-1]
    payload = {
        "op": "set_speaker",
        "anchor": {"segment": line.source_refs[0].segment},
        "value": lines[0].speaker,
    }
    assert line.speaker != payload["value"]
    compiled = []
    compile_scene = s8_assemble.compile_scene

    def record(writer, sid, *args):
        compiled.append(sid)
        return compile_scene(writer, sid, *args)

    monkeypatch.setattr(s8_assemble, "compile_scene", record)
    service = StudioService(tmp_path, settings_path=tmp_path / "settings.json")
    return ws, service, first, second, line, payload, compiled


def test_changed_source_cannot_publish_a_partial_replay(studio_edit):
    ws, service, _, _, _, payload, _ = studio_edit
    assert service.add_project_override("story", payload)["rebuild"]["ok"]
    pack = load_package(ws.default_pack_dir)
    old_source = ws.artifacts_dir / "00_source.json"
    before = [p.read_bytes() for p in (old_source, ws.overrides_path)]
    text = ws.source_file.read_text(encoding="utf-8")
    ws.source_file.write_text(text.replace("\n", "\n田瑜说：“检查完毕。”\n", 1), encoding="utf-8")
    with pytest.raises(ValueError, match="原文或切分设置已变更"):
        build_workspace(ws, from_stage="s4", replay_semantics=True)
    assert [p.read_bytes() for p in (old_source, ws.overrides_path)] == before
    assert load_package(ws.default_pack_dir).scenes == pack.scenes

    rebuilt, report = build_workspace(ws)
    assert report.ok
    turns = [b for s in rebuilt.scenes.values() for b in s.blocks if b.type == "dialogue"]
    assert len(turns) == 5 and turns[0].text == "“检查完毕。”"
    assert turns[-1].speaker == payload["value"]


def test_source_artifact_rechecks_bytes_even_if_size_and_time_match(tmp_path):
    path = tmp_path / "00_source.json"
    original = ingest_text("原野一片寂静。")
    replacement = ingest_text("山谷忽有回声。")
    atomic_write_json(path, original)
    before = path.stat()
    artifact = SourceArtifact()
    doc = artifact.read(path)
    assert doc == original and artifact.read(path) is doc
    saved_digest = artifact.sha256
    atomic_write_json(path, replacement)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert path.stat().st_size == before.st_size
    assert artifact.read(path) == replacement
    artifact.save(path, original, unchanged=saved_digest)
    assert SourceDocument.model_validate_json(path.read_bytes()) == original


def test_studio_speaker_edit_compiles_only_affected_scene(studio_edit, monkeypatch):
    ws, service, first, second, line, change, compiled = studio_edit
    scene_path = ws.default_pack_dir / f"story/scenes/{first.id}.json"
    unchanged = [
        scene_path,
        ws.artifacts_dir / "00_source.json",
        ws.artifacts_dir / "40_annotations.raw.json",
        ws.artifacts_dir / "60_direction.raw.json",
    ]
    before = [(p.stat().st_mtime_ns, p.read_bytes()) for p in unchanged]
    parses = []
    parse = SourceDocument.model_validate_json

    def count(data):
        parses.append(len(data))
        return parse(data)

    with monkeypatch.context() as patch:
        patch.setattr(SourceDocument, "model_validate_json", count)
        result = service.add_project_override("story", change)
    assert len(parses) == 1
    assert result["rebuild"]["ok"] and compiled == [second.id]
    assert result["rebuild"]["scenes"] == result["affected_scenes"]
    assert [(p.stat().st_mtime_ns, p.read_bytes()) for p in unchanged] == before
    pack = load_package(ws.default_pack_dir)
    assert pack.scenes[first.id] == first
    edited = next(block for block in pack.scenes[second.id].blocks if block.id == line.id)
    assert edited.speaker == change["value"]
    assert (
        json.loads(ws.overrides_path.read_bytes())["entries"][-1]["anchor"]["segment"]
        == change["anchor"]["segment"]
    )
    rebuilt, report = build_workspace(ws, from_stage="s4", replay_semantics=True)
    assert report.ok and rebuilt.scenes == pack.scenes


@pytest.mark.parametrize("speaker", ["char_unknown", "char_yi", "char_crowd"])
def test_speaker_change_unbinds_old_label_but_preserves_visibility(studio_edit, speaker):
    ws, _, _, _, _, change, _ = studio_edit
    doc = runner.ingest(ws.source_file)
    anchor = OverrideAnchor(**change["anchor"])
    raw = SegmentAnnotation(
        segment_id=anchor.segment,
        block_type="dialogue",
        speaker="char_crowd",
        speaker_members=["char_he", "char_li"],
        display_name_override="值班组",
        referred_as="同组",
        target="char_yi",
        with_character="char_yi",
        presence="offscreen",
        evidence="llm",
    )
    edits = OverridesFile(
        entries=[OverrideEntry(id="one", op="set_speaker", anchor=anchor, value=speaker)]
    )
    corrected = apply_annotation_overrides(
        SceneAnnotationsDocument(annotations=[raw]), edits, doc
    ).annotations[0]
    same = speaker == raw.speaker
    assert corrected.presence == "offscreen" and corrected.speaker == speaker
    assert corrected.speaker_members == (raw.speaker_members if same else [])
    assert corrected.display_name_override == (raw.display_name_override if same else None)
    assert corrected.referred_as == (raw.referred_as if same else None)
    assert corrected.speaker_can_anchor == (speaker == "char_yi")
    assert (
        corrected.target
        == corrected.with_character
        == (None if speaker == "char_yi" else "char_yi")
    )
    assert raw.display_name_override == "值班组"


def test_thought_and_unattributed_turn_stay_separate_through_undo(studio_edit):
    ws, service, first, second, line, change, _ = studio_edit

    def edited():
        package = load_package(ws.default_pack_dir)
        assert package.scenes[first.id] == first
        return next(
            b
            for b in package.scenes[second.id].blocks
            if b.type in ("dialogue", "thought") and b.source_refs == line.source_refs
        )

    thought = service.add_project_override(
        "story", {**change, "op": "set_block_type", "value": "thought"}
    )
    assert thought["rebuild"]["ok"] and edited().type == "thought"
    unclear = service.add_project_override("story", {**change, "value": "char_unknown"})
    assert unclear["rebuild"]["ok"]
    assert (edited().type, edited().speaker, edited().display_name_override) == (
        "thought",
        "char_unknown",
        None,
    )
    assert service.delete_project_override("story", thought["override"]["id"])["rebuild"]["ok"]
    assert (edited().type, edited().speaker) == ("dialogue", "char_unknown")
    assert service.delete_project_override("story", unclear["override"]["id"])["rebuild"]["ok"]
    assert edited() == line


@pytest.mark.parametrize("studio_edit", ["chapters", "whole"], indirect=True)
@pytest.mark.parametrize("op", ["set_speaker", "set_scene_beat", "set_block_field"])
def test_undo_replays_only_the_edited_scene_and_preserves_raw(studio_edit, op):
    ws, service, first, second, _, change, compiled = studio_edit
    if op == "set_scene_beat":
        change = {
            "op": op,
            "anchor": change["anchor"],
            "value": {"kind": "accent", "pause_sec": 0.6},
        }
    elif op == "set_block_field":
        change = {"op": op, "anchor": change["anchor"], "field": "action", "value": "nod"}
    files = [
        ws.default_pack_dir / f"story/scenes/{first.id}.json",
        *ws.artifacts_dir.glob("*.raw.json"),
    ]
    before = [(p.stat().st_mtime_ns, p.read_bytes()) for p in files]
    added = service.add_project_override("story", change)
    assert added["rebuild"]["ok"]
    assert load_package(ws.default_pack_dir).scenes[second.id] != second
    compiled.clear()
    undone = service.delete_project_override("story", added["override"]["id"])
    assert undone["rebuild"]["ok"] and compiled == [second.id]
    assert undone["rebuild"]["scenes"] == added["affected_scenes"]
    assert undone["rebuild"]["from_stage"] == added["affected_from_stage"]
    assert [(p.stat().st_mtime_ns, p.read_bytes()) for p in files] == before
    assert load_package(ws.default_pack_dir).scenes == {first.id: first, second.id: second}


def test_undo_after_deferred_edit_replays_earlier_stages(studio_edit):
    ws, service, first, second, line, change, compiled = studio_edit
    other = next(b for b in first.blocks if b.type == "dialogue")
    beat = service.add_project_override(
        "story",
        {
            "op": "set_scene_beat",
            "anchor": {"segment": other.source_refs[0].segment},
            "value": {"kind": "accent", "pause_sec": 0.6},
        },
    )
    assert beat["rebuild"]["ok"]
    ReviewService(ws).add_override(change, auto_rebuild=False)
    compiled.clear()
    undone = service.delete_project_override("story", beat["override"]["id"])
    assert undone["rebuild"]["ok"] and undone["rebuild"]["scenes"] is None
    assert first.id in compiled and second.id in compiled
    pack = load_package(ws.default_pack_dir)
    assert pack.scenes[first.id] == first
    assert (
        next(b for b in pack.scenes[second.id].blocks if b.id == line.id).speaker == change["value"]
    )


def test_unavailable_expression_requires_asset_resolution(studio_edit):
    ws, service, first, second, line, change, compiled = studio_edit
    result = service.add_project_override(
        "story",
        {
            "op": "set_block_field",
            "anchor": change["anchor"],
            "field": "expression",
            "value": "angry",
        },
    )
    assert result["rebuild"]["ok"] and first.id in compiled
    pack = load_package(ws.default_pack_dir)
    assert any(
        a.request.character == line.speaker and a.request.expression == "angry" for a in pack.assets
    )
    assert next(b for b in pack.scenes[second.id].blocks if b.id == line.id).expression == "angry"


def test_replay_preserves_live_package_if_validation_fails(studio_edit, monkeypatch):
    ws, service, first, second, line, change, compiled = studio_edit

    def reject(package, *, strict, vocab):
        assert strict and package.scenes[second.id] != second
        return ValidationReport(ok=False)

    with monkeypatch.context() as patch:
        patch.setattr(runner, "validate_package", reject)
        result = service.add_project_override("story", change)
    assert not result["rebuild"]["ok"] and compiled == [second.id]
    assert load_package(ws.default_pack_dir).scenes[second.id] == second

    # A later local correction must also publish the still-pending speaker change.
    compiled.clear()
    other = next(b for b in first.blocks if b.type == "dialogue")
    beat = {
        "op": "set_scene_beat",
        "anchor": {"segment": other.source_refs[0].segment},
        "value": {"kind": "accent", "pause_sec": 0.6},
    }
    result = service.add_project_override("story", beat)
    assert result["rebuild"]["ok"] and second.id in compiled
    current = load_package(ws.default_pack_dir)
    assert (
        next(b for b in current.scenes[second.id].blocks if b.id == line.id).speaker
        == change["value"]
    )


def test_local_beat_replay_keeps_published_assets(studio_edit):
    ws, service, _, second, _, change, compiled = studio_edit
    assets = ws.default_pack_dir / "story/assets.json"
    before = assets.stat().st_mtime_ns
    result = service.add_project_override(
        "story",
        {
            "op": "set_scene_beat",
            "anchor": change["anchor"],
            "value": {"kind": "accent", "pause_sec": 0.6},
        },
    )
    assert result["rebuild"]["ok"] and compiled == [second.id]
    assert assets.stat().st_mtime_ns == before
    assert load_package(ws.default_pack_dir).scenes[second.id] != second
