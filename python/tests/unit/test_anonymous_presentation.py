from pathlib import Path

import pytest

from n2s.core.models import CommandBlock, DialogueBlock, NarrationBlock
from n2s.core.models_internal import (
    DirectedCgIntent,
    EntitiesRawDocument,
    EntityCharacter,
    EntityLocation,
    EntityTable,
    RawCharacterCandidate,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.ingest import ingest_text
from n2s.stages.ai.s2_merge import merge_entities
from n2s.stages.ai.s4_speakers import rebind_confirmed_speakers
from n2s.stages.det.assembly_source import index_source
from n2s.stages.det.s8_assemble import assemble_package


@pytest.mark.parametrize("same_window", [True, False])
def test_mentioned_name_does_not_identify_an_anonymous_speaker(tmp_path, same_window):
    doc = ingest_text(
        "领队说：“陶宁博士要晚些到。”\n一位来客走近。\n“这里可以登记吗？”\n"
        "“陶宁博士，负责观测。”\n“先看记录吧。”"
    )
    prior, before, intro, after = [s for s in doc.segments if s.kind == "quote"]
    candidate = RawCharacterCandidate(
        name="陶宁博士",
        aliases=["陶宁"],
        mention_count=2 if same_window else 1,
        mention_paragraphs=([prior.paragraph_id] if same_window else []) + [intro.paragraph_id],
        first_named_quote="陶宁博士，负责观测" if same_window else None,
    )
    cast = merge_entities(EntitiesRawDocument(characters=[candidate]), doc)
    char = next(c for c in cast.characters if c.display_name == candidate.name)
    assert (char.first_named_paragraph, char.first_named_segment_id) == (
        intro.paragraph_id,
        intro.id,
    )
    plan = ScenePlan(
        scene_key=before.paragraph_id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=before.paragraph_id,
        end_paragraph=after.paragraph_id,
        title="陶宁博士到访",
        characters_present=[char.id],
    )
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id,
                speaker=char.id,
                block_type="dialogue",
                evidence="grounded_exchange",
                speaker_basis="self_identification" if s == intro else None,
            )
            for s in (before, intro, after)
        ]
    )
    rebind_confirmed_speakers(rows, doc, cast)
    assert [a.display_name_override for a in rows.annotations] == ["？？？", "？？？", None]
    direction = SceneDirection(
        scene_key=plan.scene_key,
        event_cgs=[
            DirectedCgIntent(at_segment=intro.id, cg_id="arrival", title=plan.title, turns=1)
        ],
    )
    pack = assemble_package(
        doc,
        cast,
        ScenePlanDocument(scenes=[plan]),
        rows,
        tmp_path / "pack",
        direction_doc=SceneDirectionDocument(scenes=[direction]),
    )
    scene = pack.scenes[pack.manifest.entry_scene]
    assert scene.title == "？？？到访"
    assert plan.title == "陶宁博士到访"
    assert [
        b.extensions["n2s.cg_title"] for b in scene.blocks if "n2s.cg_title" in b.extensions
    ] == [scene.title]
    lines = [b for b in scene.blocks if isinstance(b, DialogueBlock)]
    assert [b.display_name_override for b in lines] == ["？？？", "？？？", None]
    assert [bool(b.extensions.get("n2s.anonymous")) for b in lines] == [True, True, False]
    shows = [b for b in scene.blocks if isinstance(b, CommandBlock) and b.command == "show"]
    assert shows[0].extensions.get("n2s.anonymous")
    assert "n2s.anonymous" not in shows[-1].extensions
    assert (
        scene.blocks.index(lines[1]) < scene.blocks.index(shows[-1]) < scene.blocks.index(lines[2])
    )


def test_title_masks_only_concealed_names_and_keeps_already_public_labels():
    doc = ingest_text("风声渐弱。\n白衣客到了。\n顾青和周岚宁同行。\n“我是周岚博士。”\n人群散去。")
    start, _, direct, reveal, after = doc.segments
    hidden = EntityCharacter(
        id="char_a",
        display_name="周岚博士",
        aliases=["周岚", "白衣客"],
        default_anonymous_label="白衣客",
        first_named_segment_id=reveal.id,
    )
    cast = EntityTable(
        characters=[
            hidden,
            EntityCharacter(id="char_b", display_name="周岚宁", first_named_segment_id=direct.id),
            EntityCharacter(id="char_c", display_name="顾青", first_named_segment_id=direct.id),
        ]
    )
    source = index_source(doc, cast, SceneAnnotationsDocument(annotations=[]))
    title = "周岚博士与顾青、周岚宁"
    assert source.public_title(title, start.id) == "？？？与顾青、周岚宁"
    assert source.public_title(title, direct.id) == "白衣客与顾青、周岚宁"
    assert source.public_title("周岚", reveal.id) == "白衣客"
    assert source.public_title(title, after.id) == title


@pytest.mark.parametrize("quote", [None, "并不存在的顾青"])
def test_direct_named_entrance_is_not_delayed_by_later_dialogue(quote):
    doc = ingest_text("顾青走上讲台。\n“我叫顾青。”")
    candidate = RawCharacterCandidate(
        name="顾青",
        mention_count=2,
        first_named_quote=quote,
        mention_paragraphs=[p.id for p in doc.paragraphs],
    )
    cast = merge_entities(EntitiesRawDocument(characters=[candidate]), doc)
    owner = next(c for c in cast.characters if c.display_name == candidate.name)
    assert owner.first_named_segment_id == doc.segments[0].id


def test_assembled_scene_keeps_public_identity_and_portrait_at_reveal_boundary(tmp_path: Path):
    document = ingest_text(
        "灰衣人停了一会儿。‘门开着。’他指了指城门。‘我是陆沉。’他又说：‘进去吧。’"
    )
    anonymous, revealed, next_turn = [
        segment for segment in document.segments if segment.kind == "quote"
    ]
    char_id = "char_lu"
    entities = EntityTable(
        characters=[
            EntityCharacter(
                id=char_id,
                display_name="陆沉",
                default_anonymous_label="灰衣人",
                first_named_segment_id=revealed.id,
                variants=["default", "youth"],
            ),
        ],
        locations=[EntityLocation(id="loc_gate", display_name="城门")],
    )
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=document.paragraphs[0].id,
                chapter_id=document.chapters[0].id,
                start_paragraph=document.paragraphs[0].id,
                end_paragraph=document.paragraphs[-1].id,
                title="城门",
                location_id="loc_gate",
                characters_present=[char_id],
                character_variants={char_id: "youth"},
            )
        ]
    )
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=anonymous.id, block_type="dialogue", speaker=char_id),
            SegmentAnnotation(segment_id=revealed.id, block_type="dialogue", speaker=char_id),
            SegmentAnnotation(segment_id=next_turn.id, block_type="dialogue", speaker=char_id),
        ]
    )

    pkg = assemble_package(document, entities, plans, annotations, tmp_path / "pack")
    blocks = pkg.scenes[pkg.manifest.entry_scene].blocks
    before, introduction, after = [block for block in blocks if isinstance(block, DialogueBlock)]
    shows = [
        block for block in blocks if isinstance(block, CommandBlock) and block.command == "show"
    ]
    masked, named = shows
    preceding_narration = next(
        block for block in blocks if isinstance(block, NarrationBlock) and "指了指" in block.text
    )

    assert before.speaker == after.speaker == char_id
    assert before.display_name_override == "灰衣人"
    assert before.extensions["n2s.anonymous"] is True
    assert introduction.display_name_override == "灰衣人"
    assert introduction.extensions["n2s.anonymous"] is True
    assert after.display_name_override is None
    assert "n2s.anonymous" not in after.extensions
    assert not masked.backstage and masked.variant is None
    assert masked.extensions["n2s.anonymous"] is True
    assert named.backstage is False and named.variant == "youth"
    assert blocks.index(masked) < blocks.index(before)
    assert blocks.index(preceding_narration) < blocks.index(introduction) < blocks.index(named)
    assert blocks.index(named) < blocks.index(after)
