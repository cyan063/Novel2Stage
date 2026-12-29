"""Real S5 placements and deliberate single-boundary faults. No provider or old cache."""

import json
import sys

import pytest
from eval.tools.reconcile_stages import main, reconcile

from n2s.core.io import atomic_write_json
from n2s.core.models_internal import (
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
    StageEvent,
    StoryNote,
)
from n2s.core.validate import validate_package
from n2s.ingest import ingest_text
from n2s.ingest.cues import extract_attribution_cues
from n2s.player.runner import PlayerRunner
from n2s.stages.det.s5_staging import stage_all_scenes
from n2s.stages.det.s8_assemble import assemble_package
from n2s.stages.det.story_ledger import project_story

A, B = "char_a", "char_b"


def _case(text, cuts):
    doc = ingest_text(text)
    cast = EntityTable(
        characters=[
            EntityCharacter(id=A, display_name="宋棠"),
            EntityCharacter(id=B, display_name="米卓"),
        ],
        locations=[EntityLocation(id="loc_deck", display_name="浮台")],
    )
    plans = ScenePlanDocument()
    for lo, hi, continuity in cuts:
        start, end = doc.paragraphs[lo], doc.paragraphs[hi]
        plans.scenes.append(
            ScenePlan(
                scene_key=start.id,
                chapter_id=start.chapter_id,
                title="浮台",
                location_id="loc_deck",
                start_paragraph=start.id,
                end_paragraph=end.id,
                continuity=continuity,
                characters_present=[A, B],
            )
        )
    rows = SceneAnnotationsDocument(
        annotations=[SegmentAnnotation(segment_id=s.id) for s in doc.segments]
    )
    return doc, cast, plans, rows


def _crossing(side="right"):
    args = _case(
        "钟罩结霜。积水映出一线白光。\n"
        "空架子轻晃。宋棠穿过侧廊。米卓也从侧廊过来。\n宋棠移到后排。\n"
        "浮台微振。宋棠从侧廊离去。汽笛停了。宋棠又从侧廊折回。\n"
        "米卓沿侧廊离去。\n几日后，积水已经干了。\n宋棠从侧廊赶来。",
        [(0, 2, "location_change"), (3, 4, "continuous"), (5, 6, "time_jump")],
    )
    doc, _, _, rows = args

    def cue(i, line, kind, cid, **kw):
        row = rows.annotations[i]
        row.stage_from_events = True
        row.staging_events.append(
            StageEvent(
                kind=kind,
                subjects=[cid],
                at_sentence=line,
                evidence_text=doc.segments[i].sentences[line].text,
                **kw,
            )
        )

    cue(1, 1, "enter", A, portal="side", origin=side)
    cue(1, 2, "enter", B, portal="side")
    cue(2, 0, "move", A, x=0.24, depth=0.6)
    cue(3, 1, "exit", A, portal="side")
    cue(3, 3, "enter", A, portal="side")
    cue(4, 0, "exit", B, portal="side")
    cue(6, 0, "enter", A, portal="side", origin="left" if side == "right" else "right")
    return *args, stage_all_scenes(*args)


@pytest.mark.parametrize("side", ["left", "right"])
def test_staggered_entries_cut_and_jump_survive_assembly_and_replay(tmp_path, side):
    doc, cast, plans, rows, staged = args = _crossing(side)
    result = reconcile(*args)
    assert result["ok"], result
    counts = result["counts"]
    assert (counts["entrances"], counts["exits"], counts["portal_routes"]) == (4, 2, 6)
    assert counts["time_jumps"] == counts["continuous_cuts"] == 1
    first, cut, jump = staged.scenes
    assert not first.initial_commands and not jump.initial_commands
    assert {c.character for c in cut.initial_commands} == {A, B}
    assert next(c for c in cut.initial_commands if c.character == A).extensions["n2s.position"] == {
        "x": 0.24,
        "depth": 0.6,
    }
    direction = SceneDirectionDocument(
        scenes=[SceneDirection(scene_key=p.scene_key) for p in plans.scenes]
    )
    pkg = assemble_package(
        doc, cast, plans, rows, tmp_path / "pack", staged_doc=staged, direction_doc=direction
    )
    assert validate_package(pkg.root, strict=True).ok
    scenes = list(pkg.scenes.values())
    hides = [b for b in scenes[1].blocks if getattr(b, "command", "") == "hide"]
    assert [b.extensions["n2s.exit"]["destination"] for b in hides] == [side, side]
    trace = PlayerRunner(pkg).autoplay()
    per_scene = [
        [
            e
            for e in trace
            if e.get("scene_id") == s.id
            and (e["event"] == "text" or e.get("command") in ("show", "hide"))
        ]
        for s in scenes
    ]
    before, middle, later = per_scene
    first_show = next(i for i, e in enumerate(before) if e.get("command") == "show")
    assert first_show >= 2 and all(e["scenic_breath"] for e in before[:first_show])
    assert [e["character"] for e in before if e.get("command") == "show"] == [A, B]
    assert [e.get("command", "text") for e in middle] == [
        "show",
        "show",
        "text",
        "text",
        "hide",
        "text",
        "show",
        "text",
        "text",
        "hide",
    ]
    assert [e.get("command", "text") for e in later] == ["text", "show", "text"]


def test_premature_entry_with_same_segment_end_state():
    doc, _, _, _, staged = args = _crossing()
    entrances = staged.scenes[0].commands_by_sentence[doc.segments[1].id]
    entrances[0] = entrances.pop(1)
    result = reconcile(*args)
    assert not result["ok"]
    assert result["premature_shows"] == [
        dict(scene=doc.paragraphs[0].id, segment=doc.segments[1].id, sentence=0, character=A)
    ]
    assert result["missed_entrances"][0]["sentence"] == 1


def test_repeated_show_at_the_right_cue_cannot_hide_an_early_second_actor():
    doc, _, _, _, staged = args = _crossing()
    sid = doc.segments[1].id
    entrances = staged.scenes[0].commands_by_sentence[sid]
    entrances[1].extend(entrances[2])
    result = reconcile(*args)
    assert not result["ok"] and not result["missed_entrances"]
    assert result["premature_shows"] == [
        dict(scene=doc.paragraphs[0].id, segment=sid, sentence=1, character=B)
    ]


@pytest.mark.parametrize("fault", ["wrong_source", "changed_pose", "missing_actor"])
def test_cut_requires_source_and_last_visible_pose(fault):
    *_, staged = args = _crossing()
    initial = staged.scenes[1].initial_commands
    a = next(c for c in initial if c.character == A)
    if fault == "missing_actor":
        initial.remove(a)
    elif fault == "changed_pose":
        a.extensions["n2s.position"]["depth"] = 0.1
    else:
        a.extensions.pop("n2s.continues_from")
    result = reconcile(*args)
    assert not result["ok"]
    assert result["continuity_breaks"] == [
        dict(scene=staged.scenes[1].scene_key, character=A, reason=fault)
    ]


@pytest.mark.parametrize("marked", [True, False])
def test_time_jump_rejects_previous_actor_even_without_marker(marked):
    *_, staged = args = _crossing()
    _, cut, jump = staged.scenes
    old = next(c for c in cut.initial_commands if c.character == A).model_copy(deep=True)
    if not marked:
        old.extensions.pop("n2s.continues_from")
    jump.initial_commands.append(old)
    assert reconcile(*args)["time_jump_leaks"] == [
        dict(
            scene=jump.scene_key,
            character=A,
            reason="unexpected_carry" if marked else "unanchored_actor",
        )
    ]


@pytest.mark.parametrize("fault", ["side", "wing", "late", "missing"])
def test_portal_and_exact_exit_boundary(fault):
    doc, _, _, _, staged = args = _crossing()
    cut = staged.scenes[1]
    sid = doc.segments[3].id
    cmds = cut.commands_by_sentence[sid][2]
    if fault == "side":
        cmds[0].extensions["n2s.exit"]["destination"] = "left"
        cmds[0].to_position = "SL"
    elif fault == "wing":
        cmds[0].to_position = "SL"
    elif fault == "late":
        cut.commands_after_segment[sid] = [cmds.pop()]
    else:
        cmds.clear()
    result = reconcile(*args)
    assert not result["ok"]
    assert result["exits_without_hide"] == ([sid] if fault == "missing" else [])
    assert result["mistimed_exits"] == ([sid] if fault == "late" else [])
    if fault in ("side", "wing"):
        (error,) = result["portal_mismatches"]
        assert (error["character"], error["expected"], error["sentence"]) == (A, "right", 1)


@pytest.mark.parametrize("empty", [True, False])
def test_fresh_evidence_can_reintroduce_same_actor_after_jump(empty):
    args = _case(
        "宋棠守在码头。\n" + ("堤下潮水正涨。\n" if empty else "") + "宋棠仍守在码头。",
        [(0, 0, "location_change"), (1, 1 + int(empty), "time_jump")],
    )
    rows = args[3].annotations
    rows[0].actor = rows[-1].actor = A
    staged = stage_all_scenes(*args)
    assert bool(staged.scenes[1].initial_commands) == (not empty)
    assert reconcile(*args, staged)["ok"]
    if empty:
        scene = staged.scenes[1]
        scene.initial_commands = scene.commands_by_segment.pop(rows[-1].segment_id)
        assert reconcile(*args, staged)["premature_shows"][0]["character"] == A


def _return_probe(timeline, continuity):
    opening = "翌年，潮痕没过了石栏。" if continuity == "time_jump" else "眼前的潮痕渐退。"
    args = _case(
        f"郁临独坐在观潮台上。\n云舒在石栏旁。\n{opening}\n云舒站在台阶上。",
        [(0, 0, "location_change"), (1, 1, "timeline_shift"), (2, 3, continuity)],
    )
    _, cast, plans, rows = args
    cast.characters[0].display_name, cast.characters[1].display_name = "郁临", "云舒"
    plans.scenes[1].timeline = timeline
    for plan, cid in zip(plans.scenes, (A, B, B), strict=True):
        plan.characters_present = [cid]
    for row, cid in zip(rows.annotations, (A, B, None, B), strict=True):
        row.actor = cid
    return args


@pytest.mark.parametrize("timeline", ["flashback", "imagined"])
@pytest.mark.parametrize("boundary", [False, True])
def test_jump_clears_the_suspended_real_frame_on_return(timeline, boundary):
    immediate = _return_probe(timeline, "timeline_shift")
    restored = stage_all_scenes(*immediate)
    assert reconcile(*immediate, restored)["ok"]
    assert [c.character for c in restored.scenes[-1].initial_commands] == [A]

    jumped = _return_probe(timeline, "time_jump")
    doc, _, plans, _ = jumped
    if boundary:
        plans.scenes[-1].boundary_evidence = doc.paragraphs[2].text
    fresh = stage_all_scenes(*jumped)
    assert not fresh.scenes[-1].initial_commands and reconcile(*jumped, fresh)["ok"]
    fresh.scenes[-1].initial_commands = restored.scenes[-1].initial_commands
    error = reconcile(*jumped, fresh)
    assert error["time_jump_leaks"] == [
        dict(scene=plans.scenes[-1].scene_key, character=A, reason="unanchored_actor")
    ]
    assert error["premature_shows"][0]["character"] == A


@pytest.mark.parametrize("boundary", [False, True])
def test_jump_reseeds_returning_actor_at_current_anchor(boundary):
    args = _case(
        "方宁在工位值班。\n陈戈登上飞船。\n十年过去了。\n方宁重新坐下。",
        [(0, 0, "location_change"), (1, 1, "timeline_shift"), (2, 3, "time_jump")],
    )
    doc, _, plans, rows = args
    plans.scenes[1].timeline = "imagined"
    rows.annotations[0].actor, rows.annotations[1].actor = A, B
    plans.scenes[-1].characters_present = [A]
    if boundary:
        plans.scenes[-1].boundary_evidence = doc.paragraphs[2].text
    rows.annotations[-1].actor = A
    staged = stage_all_scenes(*args)
    last = staged.scenes[-1]
    assert not last.initial_commands
    assert [
        c.character for c in last.commands_by_segment[doc.segments[-1].id] if c.command == "show"
    ] == [A]
    assert reconcile(*args, staged)["ok"]


def test_whole_segment_exit_follows_last_sentence_and_uses_its_own_portal():
    args = _case(
        "余秋从舷梯登舱。\n舱内一片寂静。余秋沿栈道下了船。",
        [(0, 1, "location_change")],
    )
    doc, cast, _, rows = args
    cast.characters[0].display_name = "余秋"
    cast.locations[0].display_name = "客轮"
    arrival, leave = rows.annotations
    arrival.staging_events = [
        StageEvent(kind="enter", subjects=[A], portal="upper", origin="right")
    ]
    leave.staging_events = [StageEvent(kind="exit", subjects=[A], portal="lower")]
    staged = stage_all_scenes(*args)
    (hide,) = staged.scenes[0].commands_after_segment[doc.segments[1].id]
    assert hide.extensions["n2s.exit"]["destination"] == "left"
    result = reconcile(*args, staged)
    assert result["ok"] and result["counts"]["portal_routes"] == 2
    leave.staging_events[0].portal = "upper"
    assert reconcile(*args, staged)["portal_mismatches"][0]["expected"] == "right"


def test_plain_delayed_actor_and_preattribution_are_distinct():
    args = _case(
        "月光落在瓦上。\n陶一系好斗篷。\n陶一说：“我还在这里。”",
        [(0, 1, "location_change"), (2, 2, "time_jump")],
    )
    doc, cast, _, annotations = args
    cast.characters[0].display_name = "陶一"
    cast.locations[0].display_name = "驿馆"
    _, arrival, _, reply = annotations.annotations
    arrival.actor = reply.speaker = A
    reply.block_type = "dialogue"
    weak = stage_all_scenes(*args)
    opening = weak.scenes[1]
    assert not opening.initial_commands and reconcile(*args, weak)["ok"]
    opening.initial_commands = opening.commands_by_segment.pop(reply.segment_id)
    assert reconcile(*args, weak)["premature_shows"][0]["character"] == A

    extract_attribution_cues(doc.segments, known_names=[cast.characters[0].display_name])
    staged = stage_all_scenes(*args)
    first, second = staged.scenes
    assert not first.initial_commands and second.initial_commands
    assert reconcile(*args, staged)["ok"]
    (show,) = first.commands_by_segment.pop(arrival.segment_id)
    assert show.transition.type == "fade" and show.transition.duration > 0
    assert reconcile(*args, staged)["missed_entrances"][0]["segment"] == arrival.segment_id


def test_non_visual_speech_and_a_manual_presence_override():
    args = _case("“雾散了吗？”\n“散了。”", [(0, 1, "location_change")])
    rows = args[3].annotations
    for row in rows:
        row.block_type, row.speaker, row.speaker_basis = "dialogue", A, "remembered_speech"
    rows[1].evidence = "override"
    staged = stage_all_scenes(*args)
    assert reconcile(*args, staged)["ok"]
    (scene,) = staged.scenes
    scene.commands_by_segment[rows[0].segment_id] = scene.commands_by_segment.pop(
        rows[1].segment_id
    )
    assert reconcile(*args, staged)["visible_offscreen"] == [rows[0].segment_id]
    assert rows[0].presence == "on_stage"


def _interlude(timeline):
    args = _case(
        "宋棠从盐仓东廊入内。\n米卓沿盐仓东廊走来。\n宋棠穿过盐仓东廊离去。",
        [(0, 0, "location_change"), (1, 1, "timeline_shift"), (2, 2, "timeline_shift")],
    )
    doc, cast, plans, rows = args
    plans.scenes[1].timeline = timeline
    notes = []
    people = []
    for i, (cid, expression, origin) in enumerate(
        [(A, "happy", "right"), (B, "sad", "left"), (A, None, None)]
    ):
        seg = doc.segments[i]
        row = rows.annotations[i]
        row.actor, row.expression = cid, expression
        row.staging_events = [
            StageEvent(
                kind="enter" if origin else "exit",
                origin=origin,
                subjects=[cid],
                portal="east",
                at_sentence=0,
                evidence_text=seg.text,
            )
        ]
        notes.append(
            StoryNote(
                paragraph_id=seg.paragraph_id, kind="location", subject="盐仓", evidence=seg.text
            )
        )
    for char, seg in zip(cast.characters, doc.segments[:2], strict=True):
        people.append(
            RawCharacterCandidate(
                name=char.display_name, persona="沉着", mention_paragraphs=[seg.paragraph_id]
            )
        )
    memory = project_story(doc, plans, cast, rows, notes, set(), set(), candidates=people)
    ledger = {"chapters": memory.chapters, "profiles": memory.profiles, "suppressed": []}
    return (*args, stage_all_scenes(*args)), ledger


@pytest.mark.parametrize("timeline", ["flashback", "imagined"])
def test_memory_and_portal_are_isolated_inside_one_chapter(timeline):
    args, ledger = _interlude(timeline)
    doc, _, _, _, staged = args
    first, other, last = doc.segments
    entry = ledger["chapters"][doc.chapters[0].id]
    assert [item["segment"] for item in entry["facts"]] == [first.id, last.id]
    assert entry["emotions"] == {A: {"expression": "happy", "segment": first.id}}
    assert set(ledger["profiles"]) == {A}
    assert staged.scenes[-1].commands_after_segment[last.id][0].to_position == "SR"
    ledger["suppressed"] = [other.id]
    ledger["profiles"][B] = [{"through": "", "persona": "作者固定"}]
    result = reconcile(*args, ledger)
    assert result["ok"] and result["ledger_checked"], result
    assert result["counts"]["ledger_refs"] == 4
    assert result["counts"]["non_present_scenes"] == 1

    entry["facts"][0]["segment"] = other.id
    entry["relations"] = [{"segment": other.id}]
    entry["emotions"][B] = {"expression": "sad", "segment": other.id}
    entry["prior_dialogue"] = {last.paragraph_id: other.id}
    entry["callbacks"] = {
        last.paragraph_id: [
            dict(scene=other.paragraph_id, paragraph=other.paragraph_id, target=last.paragraph_id)
        ]
    }
    ledger["profiles"][B].append({"through": other.id})
    result = reconcile(*args, ledger)
    assert not result["ok"] and not result["unmapped_ledger_refs"]
    leaks = result["ledger_leaks"]
    assert len(leaks) == 7 and {r["timeline"] for r in leaks} == {timeline}
    assert {r["ref"] for r in leaks} == {other.id, other.paragraph_id}
    assert {r["kind"] for r in leaks} == {"segment", "scene", "paragraph"}


@pytest.mark.parametrize("timeline", ["flashback", "imagined", "present"])
def test_only_real_exchanges_replace_the_recalled_line_across_chapters(timeline):
    cut = "continuous" if timeline == "present" else "timeline_shift"
    args = _case(
        "第一章 校音\n闻夏对贺言说：“底鼓还得再往左挪一点。”\n"
        "第二章 排演\n闻夏对贺言说：“把底鼓挪到右边的窗下吧。”\n"
        "第三章 返场\n贺言对闻夏说：“现在这个位置行吗？”",
        [(0, 1, "location_change"), (2, 3, cut), (4, 5, cut)],
    )
    doc, cast, plans, rows = args
    cast.characters[0].display_name, cast.characters[1].display_name = "闻夏", "贺言"
    extract_attribution_cues(doc.segments, known_names=[c.display_name for c in cast.characters])
    plans.scenes[1].timeline = timeline
    last = plans.scenes[-1]
    quotes = []
    for seg, row in zip(doc.segments, rows.annotations, strict=True):
        if seg.kind == "quote":
            row.block_type, row.evidence = "dialogue", "explicit_tag"
            row.speaker, row.target = (B, A) if seg.paragraph_id == last.end_paragraph else (A, B)
            quotes.append(seg)

    memory = project_story(doc, plans, cast, rows, [], set(), set())
    ledger = {"chapters": memory.chapters, "profiles": memory.profiles}
    expected = quotes[1] if timeline == "present" else quotes[0]
    prior = memory.chapters[last.chapter_id]["prior_dialogue"]
    assert prior == {last.scene_key: expected.id}
    (context,) = memory.before[last.scene_key]
    assert expected.text in context
    staged = stage_all_scenes(*args)
    assert reconcile(*args, staged, ledger)["ok"]
    if timeline != "present":
        assert quotes[1].text not in context
        prior[last.scene_key] = quotes[1].id
        (error,) = reconcile(*args, staged, ledger)["ledger_leaks"]
        assert error["ref"] == quotes[1].id and error["timeline"] == timeline


def _write_workspace(tmp_path, args):
    art = tmp_path / "artifacts"
    names = ["00_source", "20_entities", "30_scenes", "40_annotations", "50_staging"]
    for name, doc in zip(names, args, strict=True):
        atomic_write_json(art / f"{name}.json", doc)
    return art


def test_read_only_cli_reports_missing_ledger_and_dangling_evidence(tmp_path, monkeypatch, capsys):
    args, ledger = _interlude("imagined")
    art = _write_workspace(tmp_path, args)
    command = ["reconcile", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", command)
    main()
    assert not json.loads(capsys.readouterr().out)["ledger_checked"]
    command.append("--strict")
    with pytest.raises(SystemExit) as missing:
        main()
    assert missing.value.code == 1
    capsys.readouterr()
    atomic_write_json(art / "story_ledger.json", ledger)
    main()
    assert json.loads(capsys.readouterr().out)["ok"]
    first = args[0].segments[0]
    chapter = ledger["chapters"][args[0].chapters[0].id]
    chapter["facts"][0]["segment"] = first.paragraph_id
    atomic_write_json(art / "story_ledger.json", ledger)
    before = {p: p.read_bytes() for p in art.iterdir()}
    with pytest.raises(SystemExit) as bad:
        main()
    assert bad.value.code == 1
    (error,) = json.loads(capsys.readouterr().out)["unmapped_ledger_refs"]
    assert error["kind"] == "segment" and error["ref"] == first.paragraph_id
    assert {p: p.read_bytes() for p in art.iterdir()} == before


def test_trace_requires_the_right_visible_cast_and_a_complete_run(tmp_path, monkeypatch, capsys):
    args, ledger = _interlude("flashback")
    doc, cast, plans, rows, staged = args
    art = _write_workspace(tmp_path, args)
    atomic_write_json(art / "story_ledger.json", ledger)
    direction = SceneDirectionDocument(
        scenes=[SceneDirection(scene_key=p.scene_key) for p in plans.scenes]
    )
    pkg = assemble_package(
        doc,
        cast,
        plans,
        rows,
        tmp_path / "build" / "test.storypack",
        staged_doc=staged,
        direction_doc=direction,
    )
    events = []
    for scene, cid in zip(pkg.scenes.values(), (A, B, A), strict=True):
        (line,) = [b for b in scene.blocks if b.type == "narration"]
        events.append(
            dict(
                event="block",
                scene_id=scene.id,
                block_id=line.id,
                type=line.type,
                speaker=cid,
                focus=cid,
                scenic_breath=False,
                os_mask=False,
                visible_characters=[cid],
            )
        )
    events.append(dict(event="playback_ended", scenes_played=3, backlog_entries=3))
    path = tmp_path / "trace.jsonl"
    monkeypatch.setattr(sys, "argv", ["reconcile", str(tmp_path), "--trace", str(path), "--strict"])

    def write_trace():
        path.write_text("\n".join(map(json.dumps, events)), encoding="utf-8")

    write_trace()
    main()
    assert json.loads(capsys.readouterr().out)["playback"]["ok"]
    events[1]["visible_characters"] = [B, A]
    write_trace()
    with pytest.raises(SystemExit) as wrong_cast:
        main()
    assert wrong_cast.value.code == 1
    bad = json.loads(capsys.readouterr().out)
    assert not bad["ok"] and bad["playback"]["completed"]
    first = bad["playback"]["first_mismatch"]
    assert first["block"] == events[1]["block_id"]
    assert first["actual"] == {"visible_characters": [A, B]}

    events[1]["visible_characters"] = [B]
    events.pop()
    write_trace()
    with pytest.raises(SystemExit) as truncated:
        main()
    assert truncated.value.code == 1
    playback = json.loads(capsys.readouterr().out)["playback"]
    assert not playback["completed"] and playback["first_mismatch"] is None
