"""Offline Studio edits must survive replay, cache hits and clean reconstruction."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from hypothesis import given, seed, settings
from hypothesis import strategies as st
from typer.testing import CliRunner

from n2s.cli.main import app
from n2s.core import OverrideAnchor, OverrideEntry, OverridesFile, atomic_write_json
from n2s.core.models_internal import SceneAnnotationsDocument, SegmentAnnotation
from n2s.ingest import ingest_text
from n2s.pipeline import apply_annotation_overrides, build_workspace, init_workspace

SEED = int(os.environ.get("N2S_FUZZ_SEED", "270301"))


def _edited_annotation(actions):
    doc = ingest_text("“行。”")
    anchor = OverrideAnchor(segment=doc.segments[0].id)
    ann = SegmentAnnotation(segment_id=anchor.segment, block_type="dialogue")
    entries = [
        OverrideEntry(id=f"ov_{i}", op=op, field=field, value=value, anchor=anchor)
        for i, (op, field, value) in enumerate(actions)
    ]
    result = apply_annotation_overrides(
        SceneAnnotationsDocument(annotations=[ann]), OverridesFile(entries=entries), doc
    )
    return result.annotations[0]


@pytest.mark.parametrize("presentation", ["verbatim", "excerpt"])
def test_exact_mode_is_only_available_without_a_manual_edit(presentation):
    mode = ("set_presentation", None, presentation)
    assert _edited_annotation([mode]).presentation == presentation
    changed = _edited_annotation([("edit_text", None, "新稿"), mode])
    assert (changed.edited_text, changed.presentation) == ("新稿", "condensed")


@seed(SEED)
@settings(max_examples=100, deadline=None)
@given(
    st.lists(
        st.one_of(
            st.tuples(st.just("edit_text"), st.none(), st.sampled_from(["改稿", "修订。"])),
            st.tuples(
                st.just("set_presentation"),
                st.none(),
                st.sampled_from(["verbatim", "excerpt", "condensed"]),
            ),
            st.tuples(
                st.just("set_block_field"),
                st.just("presentation"),
                st.sampled_from(["excerpt", "verbatim"]),
            ),
        ),
        min_size=1,
        max_size=8,
    )
)
def test_edited_text_always_has_derived_presentation(actions):
    ann = _edited_annotation(actions)
    edits = [value for op, _, value in actions if op == "edit_text"]
    if edits:
        assert ann.edited_text == edits[-1]
        assert ann.presentation == "condensed"
    else:
        assert ann.edited_text is None
        assert ann.presentation == actions[-1][-1]


def _workspace(source, root):
    ws = init_workspace(source, root, encoding="utf-8")
    ws.resolver_chain = ["placeholder"]
    ws.bundled_music = False
    return ws


def _build(ws, **kwargs):
    pkg, report = build_workspace(ws, llm=None, **kwargs)
    assert pkg and report and report.ok, report
    check = CliRunner().invoke(app, ["validate", str(ws.default_pack_dir), "--strict"])
    assert check.exit_code == 0, check.output
    return pkg


def _scenes(ws):
    return {p.stem: p.read_bytes() for p in (ws.default_pack_dir / "story/scenes").glob("*.json")}


def _raw(ws):
    return {p.name: p.read_bytes() for p in ws.artifacts_dir.glob("*.raw.json")}


@seed(SEED)
@settings(max_examples=12, deadline=None)
@given(
    names=st.sampled_from([("林溪", "叶舟"), ("秦羽", "沈言")]),
    identity=st.sampled_from(["separate", "merge", "split"]),
    reverse=st.booleans(),
    line=st.integers(0, 2),
    event=st.sampled_from(["place", "move", "enter", "offscreen", "exit"]),
    x=st.integers(5, 95),
    replay=st.booleans(),
    rewrite=st.booleans(),
)
def test_local_edits_match_cold_build_and_leave_other_chapters_intact(
    names, identity, reverse, line, event, x, replay, rewrite
):
    first, second = names
    text = (
        "第一章 序\n\n蓝杉说：“坐标七。”\n\n秋弦说：“收到。”\n\n"
        f"第二章 测试\n\n{first}说：“准备好了吗？”\n\n"
        f"{second}说：“可以。”\n\n{first}说：“出发。”\n\n"
        "第三章 终点\n\n记录已经归档。"
    )
    with TemporaryDirectory() as tmp:
        source = Path(tmp) / "novel.txt"
        source.write_text(text, encoding="utf-8")
        ws = _workspace(source, Path(tmp) / "warm.n2s")
        initial = _build(ws)
        original = _scenes(ws)
        raw = _raw(ws)
        cast = {c.display_name: c.id for c in initial.characters}
        target, other = names[::-1] if reverse else names
        entries = []
        if identity != "separate":
            entries.append(
                OverrideEntry(
                    id="join", op="merge_characters", target=cast[target], sources=[cast[other]]
                )
            )
        if identity == "split":
            atomic_write_json(ws.overrides_path, OverridesFile(entries=entries))
            merged = _build(ws, from_stage="s2_merge", replay_semantics=True)
            assert cast[other] not in {c.id for c in merged.characters}
            entries.append(
                OverrideEntry(id="split", op="split_character", target=cast[target], value=other)
            )
        dialogue = [b for b in initial.scenes["sc_0002"].blocks if b.type == "dialogue"][line]
        anchor = OverrideAnchor(segment=dialogue.source_refs[0].segment, text=dialogue.text)
        speaker = cast[other]
        cue = {"kind": event, "subjects": [speaker]}
        if event in ("place", "move", "enter"):
            cue["x"] = x / 100
        entries.extend(
            [
                OverrideEntry(id="speaker", op="set_speaker", anchor=anchor, value=speaker),
                OverrideEntry(
                    id="cue",
                    op="set_block_field",
                    anchor=anchor,
                    field="staging_events",
                    value=[cue],
                ),
            ]
        )
        if rewrite:
            entries.extend(
                [
                    OverrideEntry(id="edit", op="edit_text", anchor=anchor, value="替换稿"),
                    OverrideEntry(id="mode", op="set_presentation", anchor=anchor, value="excerpt"),
                ]
            )
        edits = OverridesFile(entries=entries)
        atomic_write_json(ws.overrides_path, edits)
        local = _build(
            ws,
            from_stage="s4_annotate" if identity == "separate" else "s2_merge",
            scenes=["sc_0002"],
            replay_semantics=replay,
        )
        if replay:
            assert _raw(ws) == raw
        changed = _scenes(ws)
        assert changed.keys() == original.keys() == {"sc_0001", "sc_0002", "sc_0003"}
        for scene in ("sc_0001", "sc_0003"):
            assert changed[scene] == original[scene]
        expected = cast[target] if identity == "merge" else speaker
        block = [b for b in local.scenes["sc_0002"].blocks if b.type == "dialogue"][line]
        assert block.speaker == expected
        if rewrite:
            assert block.text == "替换稿"
            assert block.source_refs[0].match == "derived"
            assert block.extensions["n2s.verbatim_text"] == dialogue.text
        annotations = SceneAnnotationsDocument.model_validate_json(
            (ws.artifacts_dir / "40_annotations.json").read_bytes()
        )
        ann = next(a for a in annotations.annotations if a.segment_id == anchor.segment)
        assert [e.kind for e in ann.staging_events] == [event]
        assert ann.staging_events[0].subjects == [expected]
        assert ann.staging_events[0].x == cue.get("x")
        if replay:
            # Replay preserves old raw keys. A normal build can refresh affected dependencies.
            _build(ws)
            assert _scenes(ws) == changed
        cached = _build(ws)
        assert _scenes(ws) == changed
        hits = {s.stage: s.cache_hit_rate for s in cached.runs.runs[-1].stages}
        for stage in (
            "s0_ingest",
            "s1_entities",
            "s2_merge",
            "s3_scenes",
            "s4_annotate",
            "s5_staging",
            "s6_direction",
        ):
            assert hits[stage] == 1.0, hits
        cold = _workspace(source, Path(tmp) / "cold.n2s")
        atomic_write_json(cold.overrides_path, edits)
        _build(cold)
        assert _scenes(cold) == changed
