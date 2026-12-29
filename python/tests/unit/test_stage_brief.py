"""Only source-backed, stageable narration can have a shorter reading track."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package
from n2s.core.models import NarrationBlock
from n2s.core.models_internal import (
    DirectedBeat,
    DirectedBrief,
    EntityCharacter,
    EntityLocation,
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirection,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.core.stage_adaptation import ADAPTATION_MODES, reading_text, reconstruct_verbatim_text
from n2s.core.validate import validate_package
from n2s.ingest import ingest_text
from n2s.llm import LLMClient
from n2s.pipeline.chapter_cache import ChapterReuse
from n2s.pipeline.runner import apply_workspace_assets, init_workspace, load_workspace
from n2s.player.runner import PlayerRunner
from n2s.resolvers.placeholder import make_solid_png
from n2s.stages.ai.s6_direction import LLMDirectionResponse, direct_scenes
from n2s.stages.det.s8_assemble import assemble_package


def _scene(text):
    doc = ingest_text(text)
    plan = ScenePlan(
        scene_key=doc.paragraphs[0].id,
        chapter_id=doc.chapters[0].id,
        title="序",
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
    )
    annotations = SceneAnnotationsDocument(
        annotations=[SegmentAnnotation(segment_id=s.id) for s in doc.segments]
    )
    return doc, EntityTable(), ScenePlanDocument(scenes=[plan]), annotations


def _direct(scene, *briefs):
    llm = Mock(spec=LLMClient)
    llm.complete_structured.return_value = SimpleNamespace(
        value=LLMDirectionResponse(briefs=list(briefs))
    )
    result = direct_scenes(*scene, llm=llm)
    llm.complete_structured.assert_called_once()
    return result


@pytest.mark.parametrize(
    ("setting", "first", "extra", "last"),
    [
        (
            "烛火映满石壁。",
            "三年前，顾遥领到了通行牒。",
            "文牒上的印章已经褪成浅红。",
            "因此她得以过关。",
        ),
        (
            "展厅满是白光。",
            "六月，安迪申请了展位。",
            "他还记得申请表上的每一个细节。",
            "名额已满，他没能参展。",
        ),
    ],
)
def test_direction_selects_ordered_whole_sentences_and_relocates_once(setting, first, extra, last):
    scene = _scene(setting + "\n" + first + extra + last)
    opening, history = scene[0].segments
    silent = DirectedBrief(at_segment=opening.id, kind="setting", excerpts=[setting])
    note = DirectedBrief(at_segment=history.id, kind="summary", excerpts=[first, last])
    direction = _direct(scene, silent, note)
    assert direction.scenes[0].briefs == [silent, note]
    assert not direct_scenes(*scene, llm=None).scenes[0].briefs
    assert not SceneDirection(scene_key="legacy").briefs
    reuse = ChapterReuse(
        paragraphs={opening.paragraph_id: "p_000005", history.paragraph_id: "p_000006"}
    )
    copied = reuse.direction(direction).scenes[0].briefs
    assert [b.at_segment for b in copied] == ["p_000005.s01", "p_000006.s01"]
    assert direction.scenes[0].briefs == [silent, note]

    for excerpts in (
        [last, first],
        [first, first],
        [last[1:]],
        [first + "？"],
        [],
        [first, extra, last],
    ):
        bad = note.model_copy(update={"excerpts": excerpts})
        assert _direct(scene, silent, bad).scenes[0].briefs == [silent]
    partial = silent.model_copy(update={"excerpts": [setting[1:]]})
    foreign = note.model_copy(update={"at_segment": "foreign"})
    assert not _direct(scene, partial, foreign, note, note).scenes[0].briefs


@pytest.mark.parametrize(
    "fields",
    [
        {"block_type": "thought"},
        {"block_type": "dialogue"},
        {"block_type": "title"},
        {"needs_review": True},
        {"edited_text": "作者定稿"},
        {"presentation": "verbatim"},
        {"presence": "offscreen"},
        {"condition": "flag"},
    ],
)
def test_protected_text_cannot_be_silenced(fields):
    scene = _scene("林岚的神色沉了下来。")
    item = scene[0].segments[0]
    gesture = DirectedBrief(at_segment=item.id, kind="gesture", excerpts=[item.text])
    assert _direct(scene, gesture).scenes[0].briefs == [gesture]
    scene[-1].annotations[0] = SegmentAnnotation(segment_id=item.id, **fields)
    assert not _direct(scene, gesture).scenes[0].briefs


@pytest.mark.parametrize("setting", ["密雨笼罩渡口。", "薄雾弥漫着高地。"])
def test_empty_stage_can_support_narration_but_not_an_offscreen_actor(tmp_path, setting):
    scene = _scene(setting + "\n旧馆关闭了。旧馆曾有两个入口。新馆明日开放。")
    opening, history = scene[0].segments
    first, second = scene[-1].annotations
    first.presence = second.presence = "offscreen"
    silent = DirectedBrief(at_segment=opening.id, kind="setting", excerpts=[opening.text])
    note = DirectedBrief(
        at_segment=history.id,
        kind="summary",
        excerpts=[history.sentences[0].text, history.sentences[-1].text],
    )
    direction = _direct(scene, silent, note)
    assert direction.scenes[0].briefs == [silent, note]
    pkg = assemble_package(*scene, tmp_path, direction_doc=direction, adaptation_mode="stage_brief")
    lines = [b for b in next(iter(pkg.scenes.values())).blocks if isinstance(b, NarrationBlock)]
    assert "".join(reading_text(b, "stage_brief") for b in lines) == (
        setting + "旧馆关闭了。新馆明日开放。"
    )
    assert "".join(map(reconstruct_verbatim_text, lines)) == scene[0].text
    first.actor = second.actor = "char_zhou"
    assert not _direct(scene, silent, note).scenes[0].briefs


def _brief_story():
    scene = _scene(
        "密雨织成一道帘。\n三个月前，柳青报名了。那天人很多，她排了整整一个下午。今天，名单终于公布。\n柳青微微颔首。\n“到我了。”"
    )
    doc, cast, plans, annotations = scene
    plans.scenes[0].characters_present = ["a"]
    plans.scenes[0].weather = "rain"
    cast.characters = [EntityCharacter(id="a", display_name="柳青")]
    cast.locations = [EntityLocation(id="hall", display_name="公示厅")]
    setting, note, actor, _ = doc.segments
    annotations.annotations[0].presence = "offscreen"
    gesture, reply = annotations.annotations[-2:]
    gesture.actor, gesture.action, gesture.expression = "a", "nod", "happy"
    reply.block_type, reply.speaker = "dialogue", "a"
    direction = _direct(
        scene,
        DirectedBrief(at_segment=setting.id, kind="setting", excerpts=[setting.text]),
        DirectedBrief(
            at_segment=note.id,
            kind="summary",
            excerpts=[note.sentences[0].text, note.sentences[-1].text],
        ),
        DirectedBrief(at_segment=actor.id, kind="gesture", excerpts=[actor.text]),
    )
    return scene, direction


@pytest.mark.parametrize("default", ADAPTATION_MODES)
def test_every_build_keeps_three_readings_and_one_final_stage(tmp_path, default):
    scene, direction = _brief_story()
    pkg = assemble_package(*scene, tmp_path, direction_doc=direction, adaptation_mode=default)
    assert validate_package(tmp_path, strict=True).ok
    blocks = next(iter(pkg.scenes.values())).blocks
    lines = [b for b in blocks if hasattr(b, "text")]
    assert "".join(map(reconstruct_verbatim_text, lines)) == scene[0].text
    assert all(
        line.source_refs and line.extensions["n2s.verbatim_text"] == line.text
        for line in lines[:-1]
    )
    assert "n2s.brief" not in lines[-1].extensions
    condensed = "".join(reading_text(b, "stage_condensed") for b in lines)
    assert condensed == scene[0].text.replace("\n", "")
    brief = "".join(reading_text(b, "stage_brief") for b in lines)
    assert brief == "三个月前，柳青报名了。今天，名单终于公布。“到我了。”"
    states = []
    for mode in ADAPTATION_MODES:
        player = PlayerRunner(pkg, reading_track=mode)
        events = player.autoplay()
        states.append(player.stage.to_dict())
        assert "".join(e["text"] for e in player.backlog) == (
            brief if mode == "stage_brief" else condensed
        )
        timed = [e["hold_ms"] for e in events if e.get("hold_ms")]
        assert timed == ([850, 650] if mode == "stage_brief" else [])
    assert states[0] == states[1] == states[2]
    assert PlayerRunner(pkg).reading_track == default


@pytest.mark.parametrize("condition", ["edit", "hidden", "accent", "stale"])
def test_s8_declines_unplayed_or_invalidated_suggestions(tmp_path, condition):
    scene, direction = _brief_story()
    row = direction.scenes[0]
    row.effects.clear()
    note = row.briefs[1]
    if condition == "edit":
        scene[-1].annotations[1].edited_text = "作者保留。"
    elif condition == "hidden":
        scene[-1].annotations[2].presence = "offscreen"
    elif condition == "accent":
        row.beats = [DirectedBeat(at_segment=note.at_segment, kind="accent")]
    else:
        note.excerpts = ["来源不明。"]
    pkg = assemble_package(*scene, tmp_path, direction_doc=direction, adaptation_mode="stage_brief")
    blocks = next(iter(pkg.scenes.values())).blocks
    folded = {
        b.source_refs[0].segment
        for b in blocks
        if isinstance(b, NarrationBlock) and "n2s.brief" in b.extensions
    }
    assert row.briefs[0].at_segment not in folded
    assert (row.briefs[2].at_segment in folded) == (condition != "hidden")
    assert (note.at_segment in folded) == (condition == "hidden")
    assert "".join(map(reconstruct_verbatim_text, blocks)) == scene[0].text


def test_apply_background_refreshes_only_dependent_silent_beats(tmp_path):
    scene, direction = _brief_story()
    doc, entities, _, annotations = scene
    direction.scenes[0].effects.clear()
    src = tmp_path / "source.txt"
    src.write_text(doc.text, encoding="utf8")
    ws = init_workspace(src, tmp_path / "draft.n2s")
    for name, model in (
        ("00_source", doc),
        ("20_entities", entities),
        ("40_annotations", annotations),
        ("60_direction", direction),
    ):
        atomic_write_json(ws.artifacts_dir / (name + ".json"), model)
    pack = ws.default_pack_dir
    initial = assemble_package(*scene, pack, direction_doc=direction, adaptation_mode="stage_brief")
    original = next(iter(initial.scenes.values())).blocks
    bg = next(asset for asset in initial.assets if asset.kind == "background")
    assert bg.resolver == "placeholder"
    library = tmp_path / "art"
    (library / "bg").mkdir(parents=True)
    (library / "bg" / f"{bg.request.location}.png").write_bytes(
        make_solid_png(16, 9, (21, 50, 91, 255))
    )
    for enabled in (True, False):
        selected = replace(
            load_workspace(ws.root),
            library_dirs=[library] if enabled else [],
            resolver_chain=["local_library", "placeholder"] if enabled else ["placeholder"],
            pin=False,
        )
        assert apply_workspace_assets(
            selected, scope="background", target="", on_progress=lambda _: None
        ).ok
        pkg = load_package(pack)
        rows = next(iter(pkg.scenes.values())).blocks
        assert "".join(map(reconstruct_verbatim_text, rows)) == doc.text
        assert [b.id for b in rows] == [b.id for b in original]
        first = next(b for b in rows if isinstance(b, NarrationBlock))
        assert ("n2s.brief" in first.extensions) == enabled
        assert [b for b in rows if b.id != first.id] == [b for b in original if b.id != first.id]
        if not enabled:
            assert rows == original


@pytest.mark.parametrize(
    "defect",
    ["invent", "partial", "reorder", "repeat", "detached", "gap", "segment", "kind", "route"],
)
def test_strict_summary_requires_an_ordered_source_group(tmp_path, defect):
    scene = _scene("次日，小何申请复核。表格占满了整整一册。判决维持。")
    scene[1].locations = [EntityLocation(id="archive", display_name="档案室")]
    part = scene[0].segments[0]
    first, _, last = (s.text for s in part.sentences)
    direction = _direct(
        scene, DirectedBrief(at_segment=part.id, kind="summary", excerpts=[first, last])
    )
    assemble_package(*scene, tmp_path, direction_doc=direction)
    assert validate_package(tmp_path, strict=True).ok
    path = next((tmp_path / "story" / "scenes").glob("*.json"))
    raw = json.loads(path.read_bytes())
    head, mid, end = [b for b in raw["blocks"] if "n2s.brief" in b["extensions"]]
    invalid_text = {
        "invent": first + "判决撤销。",
        "partial": first[3:] + last,
        "reorder": last + first,
        "repeat": last * 2,
    }
    if defect in invalid_text:
        head["extensions"]["n2s.brief"]["text"] = invalid_text[defect]
    elif defect == "detached":
        mid["extensions"]["n2s.brief"]["group"] = "other"
    elif defect == "gap":
        mid["source_refs"][0]["char_end"] += 1
    elif defect == "segment":
        end["source_refs"][0]["segment"] = "foreign"
    elif defect == "kind":
        mid["extensions"]["n2s.brief"]["kind"] = "gesture"
    else:
        raw["type"] = "branching"
        raw["blocks"].remove(end)
        raw["blocks"].append(
            {
                "type": "choice",
                "id": "ch",
                "options": [{"text": "附录", "blocks": [end]}],
            }
        )
    atomic_write_json(path, raw)
    report = validate_package(tmp_path, strict=True)
    assert not report.ok and any(i.code == "BRIEF_INVALID" for i in report.issues)


def test_strict_validation_rejects_lost_brief_anchor(tmp_path):
    scene, direction = _brief_story()
    assemble_package(*scene, tmp_path, direction_doc=direction)
    path = next((tmp_path / "story" / "scenes").glob("*.json"))
    raw = json.loads(path.read_bytes())
    line = next(b for b in raw["blocks"] if "n2s.brief" in b["extensions"])
    del line["extensions"]["n2s.verbatim_text"]
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf8")
    report = validate_package(tmp_path, strict=True)
    assert not report.ok and any(i.code == "BRIEF_INVALID" for i in report.issues)
