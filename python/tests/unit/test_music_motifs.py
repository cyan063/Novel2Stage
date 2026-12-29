"""Music follows verified narrative continuity, including the actual library variant."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.models_internal import (
    DirectedMusicCue,
    EntityCharacter,
    EntityLocation,
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.core.validate import validate_package
from n2s.ingest import ingest, ingest_text
from n2s.pipeline import build_workspace, init_workspace, runner
from n2s.pipeline.runner import build_chapter_selection
from n2s.stages.ai.direction_music import score_reprises
from n2s.stages.ai.s6_direction import LLMDirectionResponse, direct_scenes
from n2s.stages.det.s8_assemble import assemble_package
from n2s.stages.det.story_ledger import project_story


def test_direction_can_load_before_package_assembly():
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from n2s.stages.ai.s6_direction import direct_scenes\n"
            "from n2s.stages.det import assemble_package",
        ],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
    )


def _tracks(pack):
    return [
        block.asset
        for scene in pack.scenes.values()
        for block in scene.blocks
        if getattr(block, "command", None) == "music"
    ]


def test_reunion_reuses_recording_on_append_and_replays_edits(tmp_path):
    path = tmp_path / "signal.txt"
    path.write_text(
        "第一章\n凌姝说：“信标已经校准。”\n第二章\n余康说：“等到凌晨再走。”\n"
        "第三章\n凌姝说：“还是你守在这里。”",
        encoding="utf-8",
    )
    ws = init_workspace(path, tmp_path / "signal.n2s")
    doc = ingest(ws.source_file)
    ids = [c.id for c in doc.chapters]

    def append(selection):
        package, report = build_chapter_selection(
            ws, selection, expected_source_sha256=doc.normalized_sha256
        )
        assert report.ok
        return package

    opening = append(ids[:2])
    first, other = _tracks(opening)
    assert first != other
    original = next(a.sha256 for a in opening.assets if a.id == first)
    full = append(ids)
    assert _tracks(full) == [first, other, first]
    assert next(a.sha256 for a in full.assets if a.id == first) == original
    assert validate_package(full, strict=True).ok
    chapters = json.loads((ws.artifacts_dir / "story_ledger.json").read_bytes())["chapters"]
    motif = chapters[ids[-1]]["music_motifs"]["p_000005"]
    assert motif == {"source_scene": "p_000001", "tag": "calm_slow"}

    atomic_write_json(
        ws.overrides_path,
        {
            "entries": [
                {"id": "omit", "op": "suppress_memory", "anchor": {"segment": "p_000002.s02"}}
            ]
        },
    )
    edited, report = build_workspace(ws)
    assert report.ok and _tracks(edited)[-1] != first
    atomic_write_json(ws.overrides_path, {"entries": []})
    rebuilt, report = build_workspace(ws)
    assert report.ok and _tracks(rebuilt) == [first, other, first]
    with patch.object(runner, "direct_scenes", side_effect=AssertionError):
        cached, report = build_workspace(ws)
        assert report.ok and _tracks(cached) == _tracks(rebuilt)
    sparse = init_workspace(path, tmp_path / "sparse.n2s")
    partial, report = build_workspace(sparse, selected_chapters=ids[::2])
    assert [chapter.id for chapter in partial.chapters] == ids[::2]
    assert report.ok and _tracks(partial)[-1] != first


def _score(*tags):
    doc = ingest_text("\n".join(f"第{i}章\n“再过一程就是渡口。”" for i in range(1, len(tags) + 1)))
    plans, annotations, scenes = [], [], []
    for seg, chapter, tag in zip(
        [s for s in doc.segments if s.kind == "quote"], doc.chapters, tags, strict=True
    ):
        key = seg.paragraph_id
        plans.append(
            ScenePlan(
                scene_key=key,
                chapter_id=chapter.id,
                title="行程",
                start_paragraph=key,
                end_paragraph=key,
                location_id="loc_quay",
                characters_present=["char_river"],
            )
        )
        annotations.append(
            SegmentAnnotation(segment_id=seg.id, block_type="dialogue", speaker="char_river")
        )
        scenes.append(SceneDirection(scene_key=key, music_tag=tag))
    entities = EntityTable(
        characters=[EntityCharacter(id="char_river", display_name="江澜")],
        locations=[EntityLocation(id="loc_quay", display_name="白石渡")],
    )
    return (
        doc,
        entities,
        ScenePlanDocument(scenes=plans),
        SceneAnnotationsDocument(annotations=annotations),
        SceneDirectionDocument(scenes=scenes),
    )


def test_place_continuity_survives_variant_rotation_but_not_explicit_changes(tmp_path):
    doc, entities, plans, anns, score = _score(
        "warm_slow", "calm_mid", "danger_fast", "calm_slow", "silence", "warm_fast"
    )
    for ann in anns.annotations:
        ann.speaker = "char_unknown"
    score.scenes[3].music_asset = "bgm.calm_slow.v2"
    pack = assemble_package(
        doc, entities, plans, anns, tmp_path, direction_doc=score, bundled_music=True
    )
    assert _tracks(pack) == [
        "bgm.warm_slow",
        "bgm.warm_slow",
        "bgm.danger_fast",
        "bgm.calm_slow.v2",
        None,
        "bgm.warm_fast",
    ]
    assert score.scenes[1].music_asset is None and score.scenes[1].music_tag == "calm_mid"


def test_revisit_uses_original_place_and_keeps_distinct_emotional_memories():
    doc, entities, plans, anns, score = _score(
        "warm_slow", "calm_mid", "tense_mid", "calm_slow", "tense_mid"
    )
    entities.locations.append(EntityLocation(id="loc_outpost", display_name="前哨站"))
    plans.scenes[1].location_id = "loc_outpost"
    for ann in anns.annotations:
        ann.speaker = None
    ledger = project_story(doc, plans, entities, anns, [], set(), set())
    keys = [p.scene_key for p in plans.scenes]

    def links():
        return score_reprises(doc, entities, plans.scenes, anns, score, ledger)

    assert links() == {keys[3]: keys[0], keys[4]: keys[2]}
    score.scenes[0].music_cues.append(
        DirectedMusicCue(at_segment=anns.annotations[0].segment_id, action="stop")
    )
    assert links() == {keys[4]: keys[2]}
    score.asset_overrides["bgm.tense_mid"] = "bgm.silence"
    assert not links()


def test_conflicting_character_themes_do_not_depend_on_cast_order():
    doc, entities, plans, anns, score = _score("calm_slow", "warm_slow", "warm_mid")
    ledger = project_story(doc, plans, entities, anns, [], set(), set())
    keys = [p.scene_key for p in plans.scenes]
    ledger.callbacks.clear()
    for cast in (["west", "east"], ["east", "west"]):
        ledger.music = {
            keys[0]: {"characters": {"west": "a"}},
            keys[1]: {"characters": {"east": "b"}},
            keys[2]: {"characters": dict.fromkeys(cast, "c")},
        }
        assert not score_reprises(doc, entities, plans.scenes, anns, score, ledger)


@pytest.mark.parametrize(
    "invalid",
    [
        {"needs_review": True},
        {"condition": "flag"},
        {"edited_text": "改写"},
        {"presence": "offscreen"},
        {"speaker_basis": "remembered_speech"},
        {"block_type": "thought"},
        {"speaker": "char_unknown"},
        {"speaker_members": ["char_river"]},
        {"confidence": 0.5},
    ],
)
def test_uncertain_or_nonlocal_actor_never_establishes_motif(invalid):
    doc, entities, plans, anns, score = _score("warm_slow", "warm_slow")
    entities.locations[0].needs_review = True
    anns.annotations[0] = anns.annotations[0].model_copy(update=invalid)
    ledger = project_story(doc, plans, entities, anns, [], set(), set())
    assert plans.scenes[0].scene_key not in ledger.music
    assert not score_reprises(doc, entities, plans.scenes, anns, score, None)
    assert ledger.music[plans.scenes[1].scene_key]["characters"] == {"char_river": "p_000004.s01"}


def test_unrevealed_identity_and_timeline_do_not_seed_a_motif(tmp_path):
    doc, entities, plans, anns, score = _score("calm_slow", "calm_slow", "calm_slow")
    entities.locations[0].tags = ["default"]
    entities.characters[0].first_named_segment_id = anns.annotations[1].segment_id
    plans.scenes[1].timeline = "flashback"
    ledger = project_story(doc, plans, entities, anns, [], set(), set())
    assert list(ledger.music) == [plans.scenes[-1].scene_key]
    pack = assemble_package(
        doc, entities, plans, anns, tmp_path, ledger=ledger, direction_doc=score, bundled_music=True
    )
    assert len(set(_tracks(pack))) == 3


def test_model_keeps_gentle_score_across_windows_but_can_stop_and_restart():
    doc = ingest_text("\n".join(f"记录到第{i}个周期。" for i in range(42)))
    plan = ScenePlan(
        scene_key=doc.paragraphs[0].id,
        chapter_id=doc.chapters[0].id,
        title="值班",
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
    )
    replies = iter(
        [
            LLMDirectionResponse(
                music_tag="warm_slow",
                music_cues=[
                    DirectedMusicCue(at_segment=doc.segments[2].id, tag="calm_mid"),
                ],
            ),
            LLMDirectionResponse(
                music_cues=[
                    DirectedMusicCue(at_segment=doc.segments[40].id, action="stop"),
                    DirectedMusicCue(at_segment=doc.segments[41].id, tag="calm_slow"),
                ]
            ),
        ]
    )
    llm = SimpleNamespace(complete_structured=lambda **kw: SimpleNamespace(value=next(replies)))
    scene = direct_scenes(
        doc, EntityTable(), ScenePlanDocument(scenes=[plan]), SceneAnnotationsDocument(), llm=llm
    ).scenes[0]
    assert [(cue.action, cue.tag) for cue in scene.music_cues] == [
        ("stop", None),
        ("play", "calm_slow"),
    ]
