"""The displayed text may change, the S0 text and its ordered provenance must not."""

import os

import pytest
from hypothesis import given, seed, settings
from hypothesis import strategies as st

from n2s.core.models import CommandBlock, DialogueBlock, NarrationBlock, SourceRef, ThoughtBlock
from n2s.core.models_internal import (
    DirectedPerformance,
    EntityCharacter,
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirection,
    ScenePlan,
    SegmentAnnotation,
    StagedScenePlan,
)
from n2s.core.stage_adaptation import reconstruct_verbatim_text
from n2s.core.vocab import load_vocab
from n2s.ingest import ingest_text
from n2s.resolvers.local_library import ResolverChain
from n2s.stages.det.assembly_assets import AssemblyAssets
from n2s.stages.det.assembly_source import SceneOptions, index_source
from n2s.stages.det.compile_scene import compile_scene
from n2s.stages.det.scene_writer import SceneWriter

VOCAB = load_vocab()


@st.composite
def paragraph(draw):
    words = st.text("甲βx𠀀🎐e\u0301。？！…——（）《》、；，: ", min_size=1, max_size=16)
    opening, closing = draw(st.sampled_from(["“”", "「」", "『』", '""']))
    name = draw(st.sampled_from(["李晴", "苏言", "周南"]))
    lead = draw(st.sampled_from(["", f"{name}说：", f"编号已经变更，{name}问："]))
    chunks = [draw(st.just("") | words), lead]
    for _ in range(draw(st.integers(1, 3))):
        quote = draw(words)
        if draw(st.booleans()):
            quote = f"‘{quote}’"
        chunks.extend([opening, quote, closing])
        chunks.append(draw(st.one_of(words, st.sampled_from(["", " ", f"{name}答。", "，"]))))
    return "".join(chunks)


def _assemble(doc, kinds, mode, limit, edit=None, reaction=False):
    annotations = []
    for i, seg in enumerate(doc.segments):
        kind = kinds[i % len(kinds)] if seg.kind == "quote" else "narration"
        annotations.append(
            SegmentAnnotation(
                segment_id=seg.id,
                block_type=kind,
                speaker="a" if kind != "narration" else None,
                edited_text="修订稿" if i == edit else None,
            )
        )
    story = index_source(
        doc,
        EntityTable(characters=[EntityCharacter(id="a", display_name="李晴")]),
        SceneAnnotationsDocument(annotations=annotations),
    )
    assets = AssemblyAssets(story.char_by_id, {}, ResolverChain(chain=("placeholder",)), ())
    options = SceneOptions(mode, limit, None, set(), False, None, VOCAB)
    scenes = []
    for index, p in enumerate(doc.paragraphs, 1):
        plan = ScenePlan(
            scene_key=p.id,
            chapter_id=doc.chapters[0].id,
            title=p.id,
            start_paragraph=p.id,
            end_paragraph=p.id,
        )
        segments = story.segments_by_para[p.id]
        direction = SceneDirection(scene_key=p.id)
        stage = StagedScenePlan(scene_key=p.id)
        if reaction and segments[0].kind == "narration":
            stage.initial_commands.append(
                CommandBlock(id="start", command="show", character="a", position="M")
            )
            direction.performances.append(
                DirectedPerformance(
                    at_segment=segments[0].id,
                    actor="a",
                    after_text=segments[0].text,
                    stage_only=True,
                    steps=[{"action": "bow"}],
                )
            )
        writer = SceneWriter(story, assets, options, set(), plan, direction, stage, segments)
        scenes.append(compile_scene(writer, p.id, index, "present", None))
    return scenes


def _check(doc, scenes):
    segments = {s.id: s for s in doc.segments}
    restored = ""
    pos = 0
    for para, scene in zip(doc.paragraphs, scenes, strict=True):
        gap = doc.text[pos : para.char_start]
        assert not gap.strip("\n")
        restored += gap
        pos = para.char_start
        for block in scene.blocks:
            if not isinstance(block, (NarrationBlock, DialogueBlock, ThoughtBlock)):
                continue
            start = pos
            refs = [
                SourceRef.model_validate(r) for r in block.extensions.get("n2s.absorbed_refs", [])
            ]
            (body,) = block.source_refs
            assert body.char_start == start + len(block.extensions.get("n2s.verbatim_lead", ""))
            assert body.match == ("derived" if block.presentation == "condensed" else "exact")
            if body.match == "exact":
                assert block.text == doc.text[body.char_start : body.char_end]
            refs.append(body)
            for ref in sorted(refs, key=lambda r: r.char_start):
                assert pos == ref.char_start < ref.char_end <= para.char_end
                segment = segments[ref.segment]
                assert segment.char_start <= ref.char_start < segment.char_end
                pos = ref.char_end
            original = reconstruct_verbatim_text(block)
            assert original == reconstruct_verbatim_text(block.model_dump(mode="json"))
            assert original == doc.text[start:pos]
            assert body.char_end + len(block.extensions.get("n2s.verbatim_tail", "")) == pos
            restored += original
        assert pos == para.char_end
    assert restored == doc.text


@pytest.mark.parametrize(
    "text, edit",
    [
        ("“A”", 0),
        ("星。", 0),
        ("“A” “B”", None),
        ("x。 「β」", None),
        ("“A”“B”", None),
    ],
)
def test_edited_text_and_whitespace(text, edit):
    doc = ingest_text(text)
    scenes = _assemble(doc, ["dialogue"], "stage_condensed", 3, edit)
    lines = [b for b in scenes[0].blocks if hasattr(b, "text")]
    assert all(b.text.strip() for b in lines)
    if edit is not None:
        assert lines[0].text == "修订稿"
    _check(doc, scenes)


@pytest.mark.parametrize("text", ["x“a”b", "甲「 」乙", "a。   b", 'ab："e"'])
def test_slice_anchors_follow_merged_narration(text):
    doc = ingest_text(text)
    _check(doc, _assemble(doc, ["narration"], "faithful", 2))


@pytest.mark.parametrize("mode", ["stage_condensed", "faithful"])
def test_continuation_crosses_scene_boundary(mode):
    doc = ingest_text("周南说：“甲……\n\n“乙，‘丙’！”周南答。")
    assert doc.segments[2].continues_from == doc.segments[1].id
    _check(doc, _assemble(doc, ["thought"], mode, 5))


@pytest.mark.parametrize("mode", ["stage_condensed", "faithful"])
def test_reaction_preserves_already_absorbed_tail(mode):
    doc = ingest_text("短句：“A”李晴答。")
    scenes = _assemble(doc, ["dialogue"], mode, 24, reaction=True)
    line = next(b for b in scenes[0].blocks if isinstance(b, DialogueBlock))
    if mode == "stage_condensed":
        assert line.extensions["n2s.verbatim_lead"] == doc.segments[0].text
        assert line.extensions["n2s.verbatim_tail"] == doc.segments[-1].text
    else:
        assert "n2s.absorbed_refs" not in line.extensions
    _check(doc, scenes)


@seed(int(os.environ.get("N2S_FUZZ_SEED", "270101")))
@settings(max_examples=250, deadline=None)
@given(
    st.lists(paragraph(), min_size=1, max_size=3),
    st.lists(st.sampled_from(["dialogue", "thought", "narration"]), min_size=1, max_size=4),
    st.sampled_from(["stage_condensed", "faithful"]),
    st.integers(2, 32),
    st.one_of(st.none(), st.integers(0, 3)),
    st.booleans(),
)
def test_verbatim_roundtrip(paragraphs, kinds, mode, limit, edit, reaction):
    doc = ingest_text("\n\n".join(paragraphs))
    _check(doc, _assemble(doc, kinds, mode, limit, edit, reaction))
