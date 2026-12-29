"""《活侠传》式 S5 舞台调度与 S8 组装单元测试。"""

from pathlib import Path

import pytest

from n2s.core.models import CommandBlock, DialogueBlock, NarrationBlock
from n2s.core.models_internal import (
    DirectedSfxIntent,
    EntityCharacter,
    EntityLocation,
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    StageEvent,
)
from n2s.core.scene_lighting import TIME_CUE
from n2s.core.stage_state import StageSnapshot
from n2s.core.validate import validate_package
from n2s.ingest import ingest_text
from n2s.stages.ai.s3_scenes import plan_scenes
from n2s.stages.ai.s4_annotate import annotate_segments
from n2s.stages.det.s5_staging import S5Config, StageTracker, stage_all_scenes
from n2s.stages.det.s8_assemble import assemble_package


def _make_entities() -> EntityTable:
    return EntityTable(
        characters=[
            EntityCharacter(id="char_zhao", display_name="赵活"),
            EntityCharacter(id="char_xia", display_name="夏侯兰"),
            EntityCharacter(id="char_ruisheng", display_name="瑞笙"),
            EntityCharacter(
                id="char_mystery",
                display_name="申屠龙",
                first_named_segment_id="p_000002.s02",
                default_anonymous_label="黑衣人",
            ),
        ],
        locations=[
            EntityLocation(id="loc_tangmen", display_name="唐门外堡"),
            EntityLocation(id="loc_snow_mountain", display_name="大雪山"),
        ],
    )


def test_scene_ranges_do_not_rescan_the_book_or_include_skipped_paragraphs(monkeypatch):
    class Segments(list):
        scans = 0

        def __iter__(self):
            self.scans += 1
            return super().__iter__()

    doc = ingest_text("“早。”白鹭停了停。“听得见吗？”\n“收到。”\n“收到。”\n“很清楚。”")
    a, b, _, d = doc.paragraphs
    rows = SceneAnnotationsDocument()
    seen = []

    def record(segments, annotations, tracker):
        seen.append([s.id for s in segments])
        return {}, {}, {}

    monkeypatch.setattr("n2s.stages.det.s5_staging._segment_commands", record)
    plans = [
        ScenePlan(
            scene_key=start.id,
            chapter_id=doc.chapters[0].id,
            start_paragraph=start.id,
            end_paragraph=end.id,
            title=start.id,
        )
        for start, end in [(a, b), (d, d)]
    ]
    segments = Segments(doc.segments)
    doc.segments = segments
    stage_all_scenes(doc, _make_entities(), ScenePlanDocument(scenes=plans[:1]), rows)
    scans = segments.scans
    segments.scans = 0
    seen.clear()
    stage_all_scenes(doc, _make_entities(), ScenePlanDocument(scenes=plans), rows)
    assert segments.scans == scans
    assert seen == [[f"{a.id}.s01", f"{a.id}.s02", f"{a.id}.s03", f"{b.id}.s01"], [f"{d.id}.s01"]]


@pytest.mark.parametrize("state", ["estranged", "hostile", "close"])
def test_positions_use_the_relation_at_the_start_of_the_scene(state):
    ids = ("char_xia", "char_zhao")
    plan = ScenePlan(
        scene_key="p_000001",
        chapter_id="ch_0001",
        start_paragraph="p_000001",
        end_paragraph="p_000003",
        title="清点物资",
        characters_present=["char_ruisheng", *ids],
    )
    tracker = StageTracker(plan, _make_entities(), relations={ids: state})
    for i, speaker in enumerate(plan.characters_present, 1):
        tracker.commands_before_segment(
            SegmentAnnotation(segment_id=f"p_{i:06d}.s01", block_type="dialogue", speaker=speaker)
        )
    sides = [tracker._find_slot(cid).position[0] for cid in ids]
    assert (sides[0] == sides[1]) == (state == "close")


@pytest.mark.parametrize(
    ("prompt", "expression", "expected"),
    [
        ("神采飞扬的旧照片", None, "serious"),
        ("神采飞扬的旧照片", "sad", "sad"),
        ("浅色外套", "happy", "happy"),
    ],
)
def test_variant_prompt_cannot_direct_the_actor(tmp_path, prompt, expression, expected):
    doc = ingest_text("“准备好了。”")
    (seg,) = doc.segments
    actor = EntityCharacter(
        id="char_lin",
        display_name="林岚",
        default_expression="serious",
        variants=["default", "uniform"],
        variant_prompts={"uniform": prompt},
    )
    plan = ScenePlan(
        scene_key=seg.paragraph_id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=seg.paragraph_id,
        end_paragraph=seg.paragraph_id,
        title="演播室",
        characters_present=[actor.id],
        character_variants={actor.id: "uniform"},
    )
    row = SegmentAnnotation(
        segment_id=seg.id,
        block_type="dialogue",
        speaker=actor.id,
        expression=expression,
    )
    args = (
        doc,
        EntityTable(characters=[actor]),
        ScenePlanDocument(scenes=[plan]),
        SceneAnnotationsDocument(annotations=[row]),
    )
    staged = stage_all_scenes(*args)
    (show,) = staged.scenes[0].initial_commands
    assert (show.variant, show.expression) == ("uniform", expected)
    pkg = assemble_package(*args, tmp_path / "pack", staged_doc=staged)
    (line,) = [b for b in pkg.scenes["sc_0001"].blocks if b.type == "dialogue"]
    assert line.expression == expected


def test_fixed_7_slots_no_reshuffle_and_no_idle_eviction() -> None:
    """规则 1 & 2：7 槽固定锁槽不重排 + 常驻不因闲置被踢下台。"""
    entities = _make_entities()
    plan = ScenePlan(
        scene_key="p_000001",
        chapter_id="ch_0001",
        start_paragraph="p_000001",
        end_paragraph="p_000030",
        title="外堡议事",
        location_id="loc_tangmen",
        characters_present=["char_zhao", "char_xia", "char_ruisheng"],
    )
    tracker = StageTracker(scene_plan=plan, entities=entities, cfg=S5Config())

    # 1. 赵活上台 -> L1
    cmds1 = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000001.s01",
            block_type="dialogue",
            speaker="char_zhao",
            expression="neutral",
        )
    )
    assert [c.position for c in cmds1 if c.command == "show"] == ["L1"]

    # 2. 夏侯兰对赵活说话 -> 分配右翼 R1 朝左，赵活保留 L1 不发生 move
    cmds2 = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000002.s01",
            block_type="dialogue",
            speaker="char_xia",
            target="char_zhao",
            expression="serious",
        )
    )
    assert [c.position for c in cmds2 if c.command == "show"] == ["R1"]
    assert not any(c.command == "move" for c in cmds2)

    # 3. 瑞笙进场对赵活说话 -> 分配右翼 R2，赵活(L1)与夏侯兰(R1)均不发生位置重排
    cmds3 = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000003.s01",
            block_type="dialogue",
            speaker="char_ruisheng",
            target="char_zhao",
            expression="happy",
        )
    )
    assert [c.position for c in cmds3 if c.command == "show"] == ["R2"]
    assert not any(c.command == "move" for c in cmds3)

    # 4. 连续 20 段纯旁白或仅赵活独角说话，夏侯兰和瑞笙绝不因闲置被 hide
    for i in range(4, 25):
        cmds = tracker.commands_before_segment(
            SegmentAnnotation(
                segment_id=f"p_{i:06d}.s01",
                block_type="narration",
                expression=None,
            )
        )
        assert not any(c.command == "hide" for c in cmds)

    assert [s.character_id for s in tracker.on_stage] == [
        "char_zhao",
        "char_xia",
        "char_ruisheng",
    ]
    assert [s.position for s in tracker.on_stage] == ["L1", "R1", "R2"]


def _staging_inputs(text, annotations):
    entities = _make_entities()
    doc = ingest_text(text, known_names=[c.display_name for c in entities.characters])
    scene = ScenePlan(
        scene_key=doc.paragraphs[0].id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
        title="门厅",
        characters_present=[c.id for c in entities.characters],
    )
    plans = ScenePlanDocument(scenes=[scene])
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=doc.segments[index].id, **fields)
            for index, fields in annotations.items()
        ]
    )
    return doc, entities, plans, rows


def _stage_text(text, annotations):
    doc, entities, plans, rows = _staging_inputs(text, annotations)
    before = rows.model_dump()
    staged = stage_all_scenes(doc, entities, plans, rows).scenes[0]
    assert rows.model_dump() == before
    shows = [("opening", c.character) for c in staged.initial_commands if c.command == "show"]
    for seg in doc.segments:
        commands = staged.commands_by_segment.get(seg.id, []) + [
            c for seq in staged.commands_by_sentence.get(seg.id, {}).values() for c in seq
        ]
        shows.extend((seg.id, c.character) for c in commands if c.command == "show")
    return shows


@pytest.mark.parametrize("lead", ["", "雨停了。\n"])
def test_addressing_a_person_is_not_evidence_for_an_early_entrance(lead):
    shows = _stage_text(
        lead + "“夏侯兰，你在吗？”\n“听得见吗？”\n夏侯兰走进来。",
        {
            -3: dict(block_type="dialogue", speaker="char_zhao", target="char_xia"),
            -2: dict(block_type="dialogue", speaker="char_zhao", target="char_xia"),
            -1: dict(actor="char_xia", action="enter"),
        },
    )
    assert [p for p, c in shows if c == "char_xia"] == ["p_000004.s01" if lead else "p_000003.s01"]


@pytest.mark.parametrize("remote", ["电话那头，", "听筒里传来回答，", "远处传来声音，"])
def test_remote_reply_stays_offstage_across_turns_until_entry(remote):
    shows = _stage_text(
        f"赵活问：“你在哪？”\n{remote}夏侯兰答道：“车站。”\n赵活说：“路上小心。”\n"
        "夏侯兰说：“好。”\n夏侯兰推门进来。",
        {
            1: dict(block_type="dialogue", speaker="char_zhao"),
            2: dict(staging_events=[StageEvent(kind="offscreen", subjects=["char_xia"])]),
            3: dict(block_type="dialogue", speaker="char_xia", presence="offscreen"),
            5: dict(block_type="dialogue", speaker="char_zhao", target="char_xia"),
            7: dict(block_type="dialogue", speaker="char_xia"),
            8: dict(actor="char_xia", action="enter"),
        },
    )
    assert [p for p, c in shows if c == "char_xia"] == ["p_000005.s01"]
    assert any(c == "char_zhao" for _, c in shows)


@pytest.mark.parametrize(
    ("lead", "speaker", "anchor"),
    [
        ("瑞笙低声问，", "char_ruisheng", "opening"),
        ("夏侯兰答道：", "char_xia", "opening"),
        ("报时声停了，", "char_xia", "p_000001.s02"),
        ("许久以后，夏侯兰答道：", "char_xia", "p_000001.s02"),
        ("灯暗了。瑞笙低声问，", "char_ruisheng", "p_000001.s02"),
    ],
)
def test_only_an_attribution_can_share_the_opening(lead, speaker, anchor):
    shows = _stage_text(
        lead + "“现在吗？”",
        {0: {}, 1: dict(block_type="dialogue", speaker=speaker, evidence="llm")},
    )
    assert shows == [(anchor, speaker)]


@pytest.mark.parametrize(
    ("lead", "speaker", "fields", "reveal", "before_lead"),
    [
        ("夏侯兰答道：", "char_xia", {}, False, True),
        ("瑞笙低声问，", "char_ruisheng", {}, False, True),
        ("广播忽然中断：", "char_xia", {}, False, False),
        ("许久以后，夏侯兰答道：", "char_xia", {}, False, False),
        ("夏侯兰答道：", "char_xia", {"edited_text": "片刻后。"}, False, False),
        ("夏侯兰答道：", "char_xia", {"stage_from_events": True}, False, False),
        ("夏侯兰答道：", "char_xia", {}, True, False),
    ],
)
def test_assembly_hoists_the_turn_only_to_its_own_lead(
    tmp_path, lead, speaker, fields, reveal, before_lead
):
    args = _staging_inputs(
        f"测试开始。\n{lead}“还有多久？”",
        {
            0: {},
            1: fields,
            2: dict(block_type="dialogue", speaker=speaker, action="rush_in"),
        },
    )
    doc, cast, plans, _ = args
    (person,) = [c for c in cast.characters if c.id == speaker]
    person.first_named_segment_id = doc.segments[-1].id if reveal else None
    cast.characters = [person]
    plans.scenes[0].characters_present = [speaker]
    staged = stage_all_scenes(*args)
    pkg = assemble_package(*args, tmp_path / "pack", staged_doc=staged)
    blocks = pkg.scenes["sc_0001"].blocks
    first, lead_idx = [i for i, b in enumerate(blocks) if isinstance(b, NarrationBlock)]
    show, *reveals = [
        i for i, b in enumerate(blocks) if isinstance(b, CommandBlock) and b.command == "show"
    ]
    (line,) = [i for i, b in enumerate(blocks) if isinstance(b, DialogueBlock)]
    assert first < show < line
    assert (show < lead_idx) == before_lead
    if reveal:
        assert blocks[show].extensions["n2s.anonymous"]
        assert blocks[line].extensions["n2s.anonymous"]
        (named,) = reveals
        assert named > line and not blocks[named].extensions.get("n2s.anonymous")
    else:
        assert not reveals


@pytest.mark.parametrize(
    "fields",
    [
        {"edited_text": "已替换。"},
        {"condition": "later"},
        {"presentation": "condensed"},
        {"time_changes": {-1: "dawn", 4: "dusk", 0: "unknown", 1: "other"}},
    ],
)
def test_assembly_never_applies_stale_or_unaddressable_periods(tmp_path, fields):
    args = _staging_inputs(
        "暂时休整。转眼已到深夜。",
        {0: {"time_changes": {1: "night"}, **fields}},
    )
    pkg = assemble_package(*args, tmp_path / "pack")
    assert all(TIME_CUE not in b.extensions for b in pkg.scenes["sc_0001"].blocks)


def test_time_change_and_entrance_share_a_sentence_without_mutating_staging(tmp_path):
    args = _staging_inputs(
        "音乐停了。远山泛白。人群渐渐散开。",
        {
            0: dict(
                time_changes={1: "dawn"},
                staging_events=[StageEvent(kind="enter", subjects=["char_xia"], at_sentence=1)],
            )
        },
    )
    staged = stage_all_scenes(*args)
    snapshot = staged.model_dump()
    pkg = assemble_package(
        *args, tmp_path / "pack", staged_doc=staged, adaptation_mode="stage_condensed"
    )
    assert staged.model_dump() == snapshot
    blocks = pkg.scenes["sc_0001"].blocks
    (i,) = [i for i, block in enumerate(blocks) if TIME_CUE in block.extensions]
    (show,) = [
        j for j, b in enumerate(blocks) if isinstance(b, CommandBlock) and b.command == "show"
    ]
    assert any(isinstance(b, NarrationBlock) for b in blocks[:show])
    assert show < i and blocks[show].character == "char_xia"
    assert blocks[i].text.startswith("远山泛白。")
    assert blocks[i].extensions[TIME_CUE] == "dawn"


@pytest.mark.parametrize(
    "row", [{"edited_text": "试验结束。"}, {"condition": "later"}, {"time_changes": {0: "morning"}}]
)
def test_independent_lead_keeps_its_own_timing_at_scene_start(row):
    shows = _stage_text(
        "夏侯兰说：“现在吗？”", {0: row, 1: dict(block_type="dialogue", speaker="char_xia")}
    )
    assert shows == [("p_000001.s02", "char_xia")]


def test_out_of_bounds_cue_cannot_promote_a_turn_to_the_opening():
    args = _staging_inputs(
        "夏侯兰说：“现在吗？”",
        {0: {}, 1: dict(block_type="dialogue", speaker="char_xia")},
    )
    lead, quote = args[0].segments
    (cue,) = quote.attribution_cues
    cue.char_end = lead.char_end + 1
    stage = stage_all_scenes(*args).scenes[0]
    assert not stage.initial_commands
    assert [c.character for c in stage.commands_by_segment[quote.id] if c.command == "show"] == [
        "char_xia"
    ]


def test_mentioned_people_and_silent_listeners_are_distinct():
    shows = _stage_text(
        "天黑了。\n我想起了夏侯兰。\n屋里只有赵活和瑞笙。\n赵活说：“走吧。”",
        {
            1: dict(actor="char_xia", stage_from_events=True),
            2: dict(
                stage_from_events=True,
                staging_events=[StageEvent(kind="place", subjects=["char_zhao", "char_ruisheng"])],
            ),
            4: dict(block_type="dialogue", speaker="char_zhao"),
        },
    )
    assert {cid for _, cid in shows} == {"char_zhao", "char_ruisheng"}
    assert all(p == "p_000003.s01" for p, _ in shows)


@pytest.mark.parametrize(
    ("line", "quote"),
    [
        ("“听得见。”电话那头，夏侯兰答道。", 0),
        ("夏侯兰在远处喊道：“站住！”", 1),
        ("我想起夏侯兰走进来的模样。", None),
        ("夏侯兰的照片挂在墙上。", None),
    ],
)
def test_remote_tag_or_recalled_action_cannot_place_the_person(line, quote):
    if quote is None:
        annotations = {0: dict(actor="char_xia", stage_from_events=True)}
    else:
        annotations = {
            quote: dict(block_type="dialogue", speaker="char_xia", presence="offscreen"),
            1 - quote: dict(actor="char_xia", presence="offscreen"),
        }
    assert not _stage_text(line, annotations)


def test_fallback_cannot_erase_a_witnessed_place_or_bring_a_screen_actor_onstage():
    from unittest.mock import patch

    from n2s.stages.ai.s4_annotate import S4Annotator
    from n2s.stages.ai.s4_performance import AnnotationItem, PerformanceSuggestion

    doc = ingest_text("我想起了旧约。夏侯兰站在台前。\n屏幕里，赵活推门进来。")
    local, remote = doc.segments
    cast = _make_entities()
    plans = plan_scenes(doc, cast)
    place = StageEvent(
        kind="place", subjects=["char_xia"], at_sentence=1, evidence_text="夏侯兰站在台前"
    )
    items = [
        AnnotationItem(
            segment_id=local.id, block_type="narration", actor="char_xia", staging_events=[place]
        ),
        AnnotationItem(
            segment_id=remote.id, block_type="narration", actor="char_zhao", presence="offscreen"
        ),
    ]
    suggestions = {item.segment_id: PerformanceSuggestion(item) for item in items}
    with patch.object(S4Annotator, "collect_performance", return_value=suggestions):
        rows = annotate_segments(doc, cast, scene_plans=plans, llm=object())
    stage = stage_all_scenes(doc, cast, plans, rows).scenes[0]
    assert [c.character for c in stage.commands_by_sentence[local.id][1]] == ["char_xia"]
    assert not stage.commands_by_segment.get(remote.id)


def test_local_action_and_unrelated_sound_are_not_remote_speech():
    assert _stage_text(
        "夏侯兰说：“别动。”远处传来一声巨响。",
        {1: dict(block_type="dialogue", speaker="char_xia"), 2: {}},
    ) == [("opening", "char_xia")]
    assert _stage_text(
        "天黑了。\n赵活拨通夏侯兰的电话。",
        {0: {}, 1: dict(actor="char_zhao", target="char_xia")},
    ) == [("p_000002.s01", "char_zhao")]


def test_waiting_outside_hides_candidate_until_the_return_and_preserves_overrides():
    doc = ingest_text("夏侯兰点头。\n外面的人在等待夏侯兰出来。\n夏侯兰走了出来。")
    nod, wait, back = doc.segments
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=start.paragraph_id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=start.paragraph_id,
                end_paragraph=end.paragraph_id,
                title="候场",
                location_id="loc_tangmen",
                continuity="continuous",
                characters_present=["char_xia", "char_zhao"],
            )
            for start, end in [(nod, wait), (back, back)]
        ]
    )
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=nod.id,
                actor="char_xia",
                action="nod",
                staging_events=[StageEvent(kind="exit", subjects=["char_xia"])],
            ),
            SegmentAnnotation(segment_id=wait.id, actor="char_zhao"),
            SegmentAnnotation(segment_id=back.id, actor="char_xia", action="enter"),
        ]
    )
    first, second = stage_all_scenes(doc, _make_entities(), plans, rows).scenes
    assert [(c.command, c.character) for c in first.commands_after_segment[nod.id]] == [
        ("hide", "char_xia")
    ]
    assert any(
        c.command == "show" and c.character == "char_xia"
        for c in second.initial_commands + second.commands_by_segment.get(back.id, [])
    )
    rows.annotations[0].evidence = "override"
    rows.annotations[0].staging_events = []
    first = stage_all_scenes(doc, _make_entities(), plans, rows).scenes[0]
    assert not first.commands_after_segment.get(nod.id)


@pytest.mark.parametrize("continuity", ["continuous", "time_jump"])
@pytest.mark.parametrize("lead", ["", "过了半拍，灯亮了。\n"])
def test_closing_pair_stays_visible_until_their_exit_across_a_cut(tmp_path, continuity, lead):
    doc = ingest_text(
        f"夏侯兰和赵活在渡口等船。\n{lead}赵活跟着夏侯兰上了船。\n"
        f"{lead}夏侯兰又在岸边招手。赵活走了出来。"
    )
    wait, leave, back = doc.segments[:: 2 if lead else 1]
    pair = ["char_xia", "char_zhao"]
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=start.paragraph_id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=start.paragraph_id,
                end_paragraph=s.paragraph_id,
                title="渡口",
                location_id="loc_tangmen",
                continuity=continuity if s is leave else "continuous",
                characters_present=["char_ruisheng"] if s is leave else pair,
                boundary_evidence=start.text,
            )
            for start, s in [
                (wait, wait),
                (doc.segments[1], leave),
                (doc.segments[-2] if lead else back, back),
            ]
        ]
    )
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=wait.id, staging_events=[StageEvent(kind="place", subjects=pair)]
            ),
            SegmentAnnotation(
                segment_id=leave.id,
                actor=pair[1],
                with_character=pair[0],
                presence="exit",
                action="leave",
                staging_events=[
                    StageEvent(
                        kind="exit", subjects=pair[::-1], at_sentence=0, evidence_text=leave.text
                    )
                ],
            ),
            SegmentAnnotation(
                segment_id=back.id,
                stage_from_events=True,
                staging_events=[
                    StageEvent(
                        kind="place",
                        subjects=pair[:1],
                        at_sentence=0,
                        evidence_text="夏侯兰又在岸边招手。",
                    ),
                    StageEvent(
                        kind="enter",
                        subjects=pair[1:],
                        at_sentence=1,
                        evidence_text="赵活走了出来。",
                    ),
                ],
            ),
        ]
    )
    pkg = assemble_package(doc, _make_entities(), plans, rows, tmp_path / "pack")
    _, middle, last = pkg.scenes.values()
    shots = [b for b in middle.blocks if getattr(b, "command", None) in ("show", "hide")]
    assert [b.command for b in shots] == ["show", "show", "hide", "hide"]
    assert {b.character for b in shots[2:]} == set(pair)
    if continuity == "time_jump":
        # 跳时不继承上一镜的人物，但新镜头自身的退场句仍有独立证据。
        assert all("n2s.continues_from" not in b.extensions for b in shots[:2])
        assert middle.blocks[middle.blocks.index(shots[1]) + 1].text == leave.text
        return
    assert all(b.extensions.get("n2s.continues_from") == wait.paragraph_id for b in shots[:2])
    assert {b.extensions["n2s.exit"]["destination"] for b in shots[2:]} == {"left"}
    assert shots[2].transition.duration == shots[3].transition.duration > 0.55
    assert (
        middle.blocks.index(shots[1])
        < next(i for i, b in enumerate(middle.blocks) if isinstance(b, NarrationBlock))
        < middle.blocks.index(shots[2])
    )
    guide, candidate = [b for b in last.blocks if getattr(b, "command", None) == "show"]
    assert (guide.character, guide.position) == (pair[0], "L1")
    assert (candidate.character, candidate.position) == (pair[1], "R1")
    assert candidate.extensions["n2s.entrance"]["origin"] == "left"
    assert validate_package(pkg.root, strict=True).ok


@pytest.mark.parametrize("origin,guide,follower", [("left", "R1", "L1"), ("right", "L1", "R1")])
def test_group_entry_keeps_guide_in_front(origin, guide, follower):
    pair = ["char_xia", "char_zhao"]
    entities = _make_entities()
    entities.id_redirects["char_guide"] = pair[0]
    tracker = StageTracker(
        scene_plan=ScenePlan(
            scene_key="p_000001",
            chapter_id="ch_0001",
            start_paragraph="p_000001",
            end_paragraph="p_000001",
            title="渡口",
            characters_present=pair,
        ),
        entities=entities,
    )
    commands = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000001.s01",
            actor=pair[1],
            with_character="char_guide",
            action="enter",
            staging_events=[StageEvent(kind="enter", subjects=pair, origin=origin)],
        )
    )
    assert {b.character: b.position for b in commands if b.command == "show"} == {
        pair[0]: guide,
        pair[1]: follower,
    }


@pytest.mark.parametrize("boundary", ["", "赵活站在岗亭。"])
def test_sentence_exit_precedes_idle_line_and_reentry_in_package(tmp_path, boundary):
    doc = ingest_text("赵活站在岗亭。赵活去巡逻了。铜铃响了。赵活归队。")
    seg = doc.segments[0]
    cast = _make_entities()
    plans = plan_scenes(doc, cast)
    plans.scenes[0].characters_present = ["char_xia"]
    plans.scenes[0].boundary_evidence = boundary
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=seg.id,
                actor="char_zhao",
                presence="exit",
                action="leave",
                stage_from_events=True,
                staging_events=[
                    StageEvent(
                        kind=kind,
                        subjects=["char_zhao"],
                        at_sentence=i,
                        evidence_text=seg.sentences[i].text,
                    )
                    for i, kind in [(0, "place"), (1, "exit"), (3, "enter")]
                ],
            )
        ]
    )
    pkg = assemble_package(doc, cast, plans, rows, tmp_path / "pack")
    blocks = pkg.scenes["sc_0001"].blocks
    assert [
        b.text if isinstance(b, NarrationBlock) else b.command
        for b in blocks
        if isinstance(b, NarrationBlock) or getattr(b, "command", None) in ("show", "hide")
    ] == ["show", "赵活站在岗亭。", "赵活去巡逻了。", "hide", "铜铃响了。", "show", "赵活归队。"]
    assert [b.actor for b in blocks if isinstance(b, NarrationBlock)] == [
        "char_zhao",
        "char_zhao",
        None,
        "char_zhao",
    ]
    assert not any(b.action for b in blocks if isinstance(b, NarrationBlock))
    assert validate_package(pkg.root, strict=True).ok


@pytest.mark.parametrize("presence", ["on_stage", "offscreen"])
def test_boundary_quote_does_not_decide_speaker_presence(tmp_path, presence):
    doc = ingest_text("夏侯兰在岗亭。\n“换班了。”")
    cast = _make_entities()
    plans = plan_scenes(doc, cast)
    plans.scenes[0].characters_present = ["char_xia"]
    plans.scenes[0].boundary_evidence = doc.segments[0].text
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=doc.segments[1].id,
                block_type="dialogue",
                speaker="char_zhao",
                presence=presence,
                evidence="llm",
            )
        ]
    )
    pkg = assemble_package(doc, cast, plans, rows, tmp_path / "pack")
    blocks = pkg.scenes["sc_0001"].blocks
    cue = next(i for i, b in enumerate(blocks) if isinstance(b, DialogueBlock))
    assert any(
        b.command == "show" and b.character == "char_zhao" and not b.backstage
        for b in blocks[:cue]
        if isinstance(b, CommandBlock)
    ) == (presence == "on_stage")


@pytest.mark.parametrize("prior", [None, "offscreen", "exit", "not_in_cast", "unverified"])
def test_exit_only_witness_appears_at_the_sentence_unless_already_absent(tmp_path, prior):
    doc = ingest_text("夜深了。\n钟响了。赵活去巡逻了。灯灭了。")
    first, cue = doc.segments
    cast = _make_entities()
    plans = plan_scenes(doc, cast)
    plans.scenes[0].characters_present = ["char_xia" if prior == "not_in_cast" else "char_zhao"]
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=first.id,
                staging_events=[StageEvent(kind=prior, subjects=["char_zhao"])]
                if prior in ("offscreen", "exit")
                else [],
            ),
            SegmentAnnotation(
                segment_id=cue.id,
                actor="char_zhao" if prior else None,
                staging_events=[
                    StageEvent(
                        kind="exit",
                        subjects=["char_zhao"],
                        at_sentence=1,
                        evidence_text=None if prior == "unverified" else "赵活去巡逻了",
                    )
                ],
            ),
        ]
    )
    pkg = assemble_package(doc, cast, plans, rows, tmp_path / "pack")
    blocks = pkg.scenes["sc_0001"].blocks
    assert [
        b.text if isinstance(b, NarrationBlock) else b.command
        for b in blocks
        if isinstance(b, NarrationBlock) or getattr(b, "character", None) == "char_zhao"
    ] == (
        ["夜深了。", "钟响了。", "赵活去巡逻了。", "灯灭了。"]
        if prior in ("offscreen", "exit", "unverified")
        else ["夜深了。", "钟响了。", "show", "赵活去巡逻了。", "hide", "灯灭了。"]
    )


@pytest.mark.parametrize("presence", ["on_stage", "offscreen"])
def test_present_speaker_at_new_boundary_can_return_after_exiting(presence):
    doc = ingest_text("赵活点头。\n赵活走了。\n“下一个。”赵活说。")
    nod, leave, call, tag = doc.segments
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=start.paragraph_id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=start.paragraph_id,
                end_paragraph=end.paragraph_id,
                title="候场",
                location_id="loc_tangmen",
                continuity="continuous",
                characters_present=["char_zhao"],
                boundary_evidence=evidence,
            )
            for start, end, evidence in [(nod, leave, ""), (call, tag, "赵活说")]
        ]
    )
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=nod.id, actor="char_zhao", action="nod"),
            SegmentAnnotation(segment_id=leave.id, actor="char_zhao", presence="exit"),
            SegmentAnnotation(
                segment_id=call.id, block_type="dialogue", speaker="char_zhao", presence=presence
            ),
        ]
    )
    first, second = stage_all_scenes(doc, _make_entities(), plans, rows).scenes
    assert first.commands_after_segment[leave.id][0].command == "hide"
    shown = any(
        c.command == "show" and c.character == "char_zhao"
        for c in second.initial_commands + second.commands_by_segment.get(call.id, [])
    )
    assert shown == (presence == "on_stage")


@pytest.mark.parametrize(
    ("text", "line"),
    [("门被推开了，赵活挥了挥手。夏侯兰走出来。", 0), ("夏侯兰出来了。赵活在她身后笑。", 1)],
)
def test_second_person_at_doorway_returns_on_their_own_line(text, line):
    doc = ingest_text("赵活走了。\n" + text)
    left, back = doc.segments
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=left.id, actor="char_zhao", presence="exit"),
            SegmentAnnotation(
                segment_id=back.id,
                actor="char_xia",
                action="enter",
                staging_events=[
                    StageEvent(kind="enter", subjects=["char_xia"], at_sentence=1 - line),
                    StageEvent(kind="enter", subjects=["char_zhao"], at_sentence=line),
                ],
            ),
        ]
    )
    entities = _make_entities()
    stage = stage_all_scenes(doc, entities, plan_scenes(doc, entities), rows).scenes[0]
    commands = stage.commands_by_sentence[back.id]
    assert [
        (i, c.character)
        for i, seq in commands.items()
        for c in seq
        if c.command == "show" and c.character == "char_zhao"
    ] == [(line, "char_zhao")]


@pytest.mark.parametrize("kind", ["enter", "exit"])
def test_same_call_can_be_seen_from_inside_or_outside(kind):
    doc = ingest_text("瑞笙站起来。\n赵活叫了瑞笙进去。\n瑞笙走了出来。")
    stand, call, back = doc.segments
    plans = plan_scenes(doc, _make_entities())
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=stand.id, actor="char_ruisheng", action="stand"),
            SegmentAnnotation(
                segment_id=call.id,
                actor="char_zhao",
                staging_events=[
                    StageEvent(
                        kind=kind,
                        subjects=["char_ruisheng"],
                        at_sentence=0,
                        evidence_text=call.text,
                    )
                ],
            ),
            SegmentAnnotation(
                segment_id=back.id,
                actor="char_ruisheng",
                action="enter",
                staging_events=[
                    StageEvent(kind="enter", subjects=["char_ruisheng"], evidence_text=back.text)
                ],
            ),
        ]
    )
    stage = stage_all_scenes(doc, _make_entities(), plans, rows).scenes[0]
    assert any(
        c.character == "char_ruisheng" and c.command == "hide"
        for c in stage.commands_after_segment.get(call.id, [])
    ) == (kind == "exit")
    assert rows.annotations[1].staging_events[0].kind == kind


def test_explicit_live_speaker_returns_on_the_line_before_a_later_entrance():
    shows = _stage_text(
        "夏侯兰说：“我走了。”\n夏侯兰走出了房门。\n夏侯兰说：“好。”\n夏侯兰推门进来。",
        {
            1: dict(block_type="dialogue", speaker="char_xia", evidence="explicit_tag"),
            2: dict(staging_events=[StageEvent(kind="exit", subjects=["char_xia"])]),
            4: dict(block_type="dialogue", speaker="char_xia", evidence="explicit_tag"),
            5: dict(actor="char_xia", action="enter"),
        },
    )
    assert shows == [("opening", "char_xia"), ("p_000003.s02", "char_xia")]


@pytest.mark.parametrize(
    "unverified",
    [
        {"needs_review": True},
        {"condition": "hypothetical"},
        {"presence": "offscreen"},
        {"presence": "silhouette"},
        {"speaker_basis": "remembered_speech"},
        {"speaker_basis": "imagined_exchange"},
        {"speaker_basis": "written_citation"},
        {"speaker_basis": "unspoken"},
        {"evidence": "provisional_exchange"},
        {"evidence": "deterministic"},
        {"block_type": "thought"},
    ],
)
def test_only_grounded_live_line_can_reclaim_an_exit_route(unverified):
    plan = ScenePlan(
        scene_key="p_000001",
        chapter_id="ch_0001",
        start_paragraph="p_000001",
        end_paragraph="p_000004",
        title="复核",
    )
    cid = "char_ruisheng"
    tracker = StageTracker(plan, _make_entities(), exited_in_scene={cid: ("right", "R2")})
    line = SegmentAnnotation(
        segment_id="p_000002.s01", speaker=cid, block_type="dialogue", evidence="grounded_exchange"
    )
    before = tracker.commands_before_segment(line.model_copy(update=unverified))
    assert not any(c.command == "show" for c in before)
    assert tracker.exited_in_scene[cid] == ("right", "R2")
    live = line.model_copy(update={"segment_id": "p_000003.s01"})
    (show,) = (c for c in tracker.commands_before_segment(live) if c.command == "show")
    assert (show.character, show.from_position, show.position) == (cid, "SR", "R2")
    assert cid not in tracker.exited_in_scene
    again = line.model_copy(update={"segment_id": "p_000004.s01"})
    assert not any(c.command == "show" for c in tracker.commands_before_segment(again))


def test_dialed_listener_and_remote_reply_across_paragraphs():
    shows = _stage_text(
        "屋内只有赵活一人。\n赵活给夏侯兰打电话。\n赵活对夏侯兰说：“在吗？”\n"
        "电话那头传来回答：\n“在。”\n夏侯兰说：“我马上到。”\n夏侯兰走进来。",
        {
            0: dict(
                stage_from_events=True,
                staging_events=[StageEvent(kind="place", subjects=["char_zhao"])],
            ),
            1: dict(staging_events=[StageEvent(kind="offscreen", subjects=["char_xia"])]),
            3: dict(block_type="dialogue", speaker="char_zhao", target="char_xia"),
            5: dict(
                block_type="dialogue",
                speaker="char_xia",
                speaker_basis="override",
                evidence="override",
                presence="offscreen",
            ),
            7: dict(block_type="dialogue", speaker="char_xia"),
            8: dict(actor="char_xia", action="enter"),
        },
    )
    assert shows == [("p_000001.s01", "char_zhao"), ("p_000007.s01", "char_xia")]


def test_group_placement_shows_both_subjects_at_the_same_beat():
    event = StageEvent(kind="place", subjects=["char_zhao", "char_xia"], at_sentence=0)
    shows = _stage_text("赵活和夏侯兰坐在屋内。", {0: dict(staging_events=[event])})
    assert sorted(shows) == [("p_000001.s01", "char_xia"), ("p_000001.s01", "char_zhao")]


@pytest.mark.parametrize("departure", ["exit", "offscreen"])
@pytest.mark.parametrize("continuity", ["continuous", "location_change"])
def test_absence_only_persists_in_the_same_scene(departure, continuity):
    doc = ingest_text("“回头见。”\n“你好。”")
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=p.id,
                chapter_id=p.chapter_id,
                title="门口",
                location_id="loc_tangmen",
                start_paragraph=p.id,
                end_paragraph=p.id,
                continuity=continuity,
                characters_present=["char_xia"],
            )
            for p in doc.paragraphs
        ]
    )
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id,
                block_type="dialogue",
                speaker="char_xia",
                staging_events=[StageEvent(kind=departure, subjects=["char_xia"])]
                if i == 0
                else [],
            )
            for i, s in enumerate(doc.segments)
        ]
    )
    _, second = stage_all_scenes(doc, _make_entities(), plans, rows).scenes
    commands = second.initial_commands + second.commands_by_segment.get(doc.segments[-1].id, [])
    assert any(c.command == "show" for c in commands) == (continuity == "location_change")


def test_offscreen_line_clears_a_visible_portrait_until_the_speaker_returns(tmp_path):
    doc = ingest_text("“我先走。”\n“听得见吗？”\n“我回来了。”")
    cast = _make_entities()
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id, block_type="dialogue", speaker="char_xia", presence=presence
            )
            for s, presence in zip(doc.segments, ["on_stage", "offscreen", "on_stage"], strict=True)
        ]
    )
    pkg = assemble_package(doc, cast, plan_scenes(doc, cast), rows, tmp_path / "pack")
    assert [
        b.command if b.type == "command" else b.text
        for b in pkg.scenes["sc_0001"].blocks
        if b.type == "dialogue" or getattr(b, "command", None) in ("show", "hide")
    ] == ["show", "“我先走。”", "hide", "“听得见吗？”", "show", "“我回来了。”"]


def test_offscreen_voice_slide_entry_and_drop_exit() -> None:
    """规则 3：门外画外音停在 SL/SR 不出立绘，进门时滑入，离场滑出，倒地用 drop 退场。"""
    entities = _make_entities()
    plan = ScenePlan(
        scene_key="p_000001",
        chapter_id="ch_0001",
        start_paragraph="p_000001",
        end_paragraph="p_000005",
        title="破门而入",
        location_id="loc_tangmen",
        characters_present=["char_zhao", "char_xia", "char_ruisheng"],
    )
    tracker = StageTracker(scene_plan=plan, entities=entities)

    # 赵活在屋内
    tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000001.s01",
            block_type="dialogue",
            speaker="char_zhao",
        )
    )

    # 瑞笙在门外发声（presence="offscreen"）-> 不生成 show 命令，记录在 SR 候场
    off_cmds = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000002.s01",
            block_type="dialogue",
            speaker="char_ruisheng",
            target="char_zhao",
            presence="offscreen",
        )
    )
    assert off_cmds == []
    assert tracker.offscreen_waiting.get("char_ruisheng") == "SR"

    # 瑞笙随后进屋说话（presence="on_stage"）-> 自动从 SR 以 slide 滑入 R1
    enter_cmds = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000003.s01",
            block_type="dialogue",
            speaker="char_ruisheng",
            target="char_zhao",
            presence="on_stage",
        )
    )
    show_cmd = next(c for c in enter_cmds if c.command == "show")
    assert show_cmd.character == "char_ruisheng"
    assert show_cmd.position == "R1"
    assert show_cmd.from_position == "SR"
    assert show_cmd.transition is not None and show_cmd.transition.type == "slide"

    # 瑞笙负伤倒地退场（action="fall" + presence="exit"）-> commands_after_segment 生成 drop hide
    fall_ann = SegmentAnnotation(
        segment_id="p_000004.s01",
        block_type="narration",
        actor="char_ruisheng",
        action="fall",
        presence="exit",
    )
    tracker.commands_before_segment(fall_ann)
    after_fall = tracker.commands_after_segment(fall_ann)
    assert len(after_fall) == 1
    assert after_fall[0].command == "hide"
    assert after_fall[0].character == "char_ruisheng"
    assert after_fall[0].transition is not None and after_fall[0].transition.type == "drop"

    # 赵活转身离开（action="leave"）-> commands_after_segment 生成向 SL 滑出的 hide
    leave_ann = SegmentAnnotation(
        segment_id="p_000005.s01",
        block_type="narration",
        actor="char_zhao",
        action="leave",
    )
    tracker.commands_before_segment(leave_ann)
    after_leave = tracker.commands_after_segment(leave_ann)
    assert len(after_leave) == 1
    assert after_leave[0].command == "hide"
    assert after_leave[0].to_position == "SL"
    assert after_leave[0].transition is not None and after_leave[0].transition.type == "slide"


def test_visible_stranger_and_true_name_reveal() -> None:
    entities = _make_entities()
    seg_order = {
        "p_000001.s01": 0,
        "p_000001.s02": 1,
        "p_000002.s01": 2,
        "p_000002.s02": 3,
    }
    plan = ScenePlan(
        scene_key="p_000001",
        chapter_id="ch_0001",
        start_paragraph="p_000001",
        end_paragraph="p_000002",
        title="黑衣人现身",
        location_id="loc_tangmen",
        characters_present=["char_mystery"],
    )
    tracker = StageTracker(scene_plan=plan, entities=entities, seg_order=seg_order)

    cmds_before_reveal = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000001.s02",
            block_type="dialogue",
            speaker="char_mystery",
            expression="serious",
        )
    )
    show1 = next(c for c in cmds_before_reveal if c.command == "show")
    assert not show1.backstage and show1.extensions["n2s.anonymous"]

    reveal = SegmentAnnotation(
        segment_id="p_000002.s02",
        block_type="dialogue",
        speaker="char_mystery",
        expression="proud",
    )
    assert not any(c.command == "show" for c in tracker.commands_before_segment(reveal))
    cmds_at_reveal = tracker.commands_after_segment(reveal)
    show2 = next(c for c in cmds_at_reveal if c.command == "show")
    assert show2.backstage is False
    assert show2.expression == "proud"


def test_stage_context_stack_and_s8_assembly(tmp_path: Path) -> None:
    """规则 5：跨场景 StageStack 压栈与 0s 原槽位恢复 + S8 组装顺序与 wipe_lr/dissolve 转场。"""
    text = "\n".join(
        [
            "赵活对夏侯兰说：“师父，弟子回来了。”",
            "夏侯兰看着赵活说：“嗯，过来坐。”",
            "赵活心中忽然忆起当年在大雪山练功的往事：“那日风雪极大。”",
            "回过神来，赵活对夏侯兰说：“弟子明白。”",
            "随后赵活走出了房门。",
        ]
    )
    doc = ingest_text(text, known_names=["赵活", "夏侯兰"])
    entities = _make_entities()
    scene_plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="p_000001",
                chapter_id="ch_0001",
                start_paragraph="p_000001",
                end_paragraph="p_000002",
                title="外堡重逢",
                location_id="loc_tangmen",
                timeline="present",
                characters_present=["char_zhao", "char_xia"],
            ),
            ScenePlan(
                scene_key="p_000003",
                chapter_id="ch_0001",
                start_paragraph="p_000003",
                end_paragraph="p_000003",
                title="雪山回忆",
                location_id="loc_snow_mountain",
                timeline="flashback",
                characters_present=["char_zhao"],
            ),
            ScenePlan(
                scene_key="p_000004",
                chapter_id="ch_0001",
                start_paragraph="p_000004",
                end_paragraph="p_000005",
                title="回到外堡",
                location_id="loc_tangmen",
                timeline="present",
                characters_present=["char_zhao", "char_xia"],
            ),
        ]
    )

    p1_quotes = [s for s in doc.segments if s.paragraph_id == "p_000001" and s.kind == "quote"]
    p2_quotes = [s for s in doc.segments if s.paragraph_id == "p_000002" and s.kind == "quote"]
    p3_quotes = [s for s in doc.segments if s.paragraph_id == "p_000003" and s.kind == "quote"]
    p4_quotes = [s for s in doc.segments if s.paragraph_id == "p_000004" and s.kind == "quote"]
    p5_segs = [s for s in doc.segments if s.paragraph_id == "p_000005"]

    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=p1_quotes[0].id,
                block_type="dialogue",
                speaker="char_zhao",
                target="char_xia",
                staging_events=[StageEvent(kind="place", subjects=["char_zhao", "char_xia"])],
                expression="happy",
            ),
            SegmentAnnotation(
                segment_id=p2_quotes[0].id,
                block_type="dialogue",
                speaker="char_xia",
                target="char_zhao",
                expression="neutral",
            ),
            SegmentAnnotation(
                segment_id=p3_quotes[0].id,
                block_type="dialogue",
                speaker="char_zhao",
                expression="sad",
            ),
            SegmentAnnotation(
                segment_id=p4_quotes[0].id,
                block_type="dialogue",
                speaker="char_zhao",
                target="char_xia",
                expression="serious",
            ),
            SegmentAnnotation(
                segment_id=p5_segs[0].id,
                block_type="narration",
                actor="char_zhao",
                action="leave",
                presence="exit",
            ),
        ]
    )

    staged = stage_all_scenes(doc, entities, scene_plans, anns)
    assert len(staged.scenes) == 3

    # 场景 1 首段赵活与夏侯兰已在屋内 -> initial_commands 生成 0s instant 的 L1 和 R1
    sc1_init = staged.scenes[0].initial_commands
    assert [(c.character, c.position, c.transition.type) for c in sc1_init] == [
        ("char_zhao", "L1", "instant"),
        ("char_xia", "R1", "instant"),
    ]

    # 场景 3 从 flashback 回到同地点 present -> 弹栈恢复赵活(L1)与夏侯兰(R1)
    sc3_init = staged.scenes[2].initial_commands
    assert [(c.character, c.position, c.facing, c.transition.type) for c in sc3_init] == [
        ("char_zhao", "L1", "right", "instant"),
        ("char_xia", "R1", "left", "instant"),
    ]

    # S8 组装校验：initial_commands 紧随 background，commands_after_segment 紧随文本块之后
    out_dir = tmp_path / "pkg"
    pkg = assemble_package(doc, entities, scene_plans, anns, out_dir, staged_doc=staged)
    report = validate_package(out_dir, strict=True)
    assert report.ok is True, report.issues

    sc3_blocks = pkg.scenes["sc_0003"].blocks
    assert isinstance(sc3_blocks[0], CommandBlock) and sc3_blocks[0].command == "background"
    assert sc3_blocks[0].transition is not None and sc3_blocks[0].transition.type == "dissolve"
    assert isinstance(sc3_blocks[1], CommandBlock) and sc3_blocks[1].command == "show"
    assert sc3_blocks[1].character == "char_zhao" and sc3_blocks[1].position == "L1"
    assert isinstance(sc3_blocks[2], CommandBlock) and sc3_blocks[2].command == "show"
    assert sc3_blocks[2].character == "char_xia" and sc3_blocks[2].position == "R1"

    # 读完“随后赵活走出了房门”再执行退场。
    narr_idx = max(
        i for i, b in enumerate(sc3_blocks) if isinstance(b, (NarrationBlock, DialogueBlock))
    )
    hide_idx = max(
        i for i, b in enumerate(sc3_blocks) if isinstance(b, CommandBlock) and b.command == "hide"
    )
    assert hide_idx == narr_idx + 1


def test_7_slots_full_no_eviction_falls_back_to_offscreen() -> None:
    """7 槽满员时绝不自动踢出已在台角色，第 8 名角色以画外音候场；待有人显式离场后再滑入空槽。"""
    chars = [EntityCharacter(id=f"char_{i}", display_name=f"角色{i}") for i in range(1, 9)]
    entities = EntityTable(
        characters=chars,
        locations=[EntityLocation(id="loc_hall", display_name="议事大厅")],
    )
    plan = ScenePlan(
        scene_key="p_000001",
        chapter_id="ch_0001",
        start_paragraph="p_000001",
        end_paragraph="p_000015",
        title="群雄聚首",
        location_id="loc_hall",
        characters_present=[c.id for c in chars],
    )
    tracker = StageTracker(scene_plan=plan, entities=entities, cfg=S5Config())

    for i in range(1, 8):
        cmds = tracker.commands_before_segment(
            SegmentAnnotation(
                segment_id=f"p_{i:06d}.s01",
                block_type="dialogue",
                speaker=f"char_{i}",
            )
        )
        assert any(c.command == "show" and c.character == f"char_{i}" for c in cmds)

    assert len(tracker.on_stage) == 7

    # 第 8 名角色发言：不生成 hide 踢人命令，也不生成 show，记录在 offscreen_waiting
    cmds_8 = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000008.s01",
            block_type="dialogue",
            speaker="char_8",
        )
    )
    assert cmds_8 == []
    assert len(tracker.on_stage) == 7
    assert "char_8" in tracker.offscreen_waiting

    # 当 char_1 显式离场后，空出槽位，char_8 再次发言即可从台外滑入该空槽
    exit_ann = SegmentAnnotation(
        segment_id="p_000009.s01",
        block_type="dialogue",
        speaker="char_1",
        presence="exit",
    )
    tracker.commands_before_segment(exit_ann)
    after_cmds = tracker.commands_after_segment(exit_ann)
    assert any(c.command == "hide" and c.character == "char_1" for c in after_cmds)
    assert len(tracker.on_stage) == 6

    cmds_8_enter = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000010.s01",
            block_type="dialogue",
            speaker="char_8",
        )
    )
    assert len(cmds_8_enter) == 1
    assert cmds_8_enter[0].command == "show"
    assert cmds_8_enter[0].character == "char_8"
    assert cmds_8_enter[0].transition is not None and cmds_8_enter[0].transition.type == "slide"


def test_v05_reflections_variant_assets_hoisting_and_incremental_stack(tmp_path: Path) -> None:
    """验证 5 项架构衔接修复：
    1. 多时期变体立绘在 characters.json asset_ids 中按 variant.expr 独立映射不互盖；
    2. 场景首段为纯景物旁白时空台，随后在同段动作引导句淡入首对人物；
    3. 同段内按标注在旁白（s01）入场，音效仍跟随对白（s02）；
    4. S4 标注的在场说话人即使未出现在 S3 粗略 characters_present 中也不被静默丢弃；
    5. 单场景增量重跑（only_scenes）时完整维护跨场景 Stage Context Stack。
    """
    text = "\n".join(
        [
            "山雨欲来，狂风吹得唐门正心堂外的檐铃叮当作响。",
            "赵活对夏侯兰说：“师父，弟子回来了！”",
            "神秘高手破门冲入，对赵活喝道：“接招吧！”",
            "赵活忽然忆起昔年在大雪山苦练的往事：“那时师父教我的雪山剑法，正好破他！”",
            "回过神来，赵活对申屠龙喝道：“看招！”",
        ]
    )
    doc = ingest_text(text, known_names=["赵活", "夏侯兰", "申屠龙"])
    entities = EntityTable(
        characters=[
            EntityCharacter(
                id="char_zhao",
                display_name="赵活",
                variants=["default", "youth"],
            ),
            EntityCharacter(id="char_xia", display_name="夏侯兰"),
            EntityCharacter(
                id="char_shentu",
                display_name="申屠龙",
                first_named_segment_id="p_000005.s01",
                default_anonymous_label="神秘高手",
            ),
        ],
        locations=[
            EntityLocation(id="loc_tangmen", display_name="唐门正心堂"),
            EntityLocation(id="loc_snow", display_name="大雪山绝顶"),
        ],
    )
    # 故意在场景 1 的 characters_present 中漏掉 char_shentu，检验 S4 对白角色自动并入
    scene_plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="p_000001",
                chapter_id="ch_0001",
                start_paragraph="p_000001",
                end_paragraph="p_000003",
                title="正心堂夜战",
                location_id="loc_tangmen",
                timeline="present",
                characters_present=["char_zhao", "char_xia"],
            ),
            ScenePlan(
                scene_key="p_000004",
                chapter_id="ch_0001",
                start_paragraph="p_000004",
                end_paragraph="p_000004",
                title="雪山回忆",
                location_id="loc_snow",
                timeline="flashback",
                characters_present=["char_zhao"],
                character_variants={"char_zhao": "youth"},
            ),
            ScenePlan(
                scene_key="p_000005",
                chapter_id="ch_0001",
                start_paragraph="p_000005",
                end_paragraph="p_000005",
                title="重返正心堂",
                location_id="loc_tangmen",
                timeline="present",
                characters_present=["char_zhao", "char_xia", "char_shentu"],
            ),
        ]
    )
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id="p_000001.s01", block_type="narration"),
            SegmentAnnotation(
                segment_id="p_000002.s02",
                block_type="dialogue",
                speaker="char_zhao",
                target="char_xia",
                staging_events=[StageEvent(kind="place", subjects=["char_zhao", "char_xia"])],
                expression="happy",
            ),
            SegmentAnnotation(segment_id="p_000003.s01", actor="char_shentu", action="rush_in"),
            SegmentAnnotation(
                segment_id="p_000003.s02",
                block_type="dialogue",
                speaker="char_shentu",
                target="char_zhao",
                expression="angry",
            ),
            SegmentAnnotation(
                segment_id="p_000004.s02",
                block_type="dialogue",
                speaker="char_zhao",
                expression="happy",
            ),
            SegmentAnnotation(
                segment_id="p_000005.s02",
                block_type="dialogue",
                speaker="char_zhao",
                target="char_shentu",
                expression="angry",
            ),
        ]
    )

    full_staged = stage_all_scenes(doc, entities, scene_plans, anns)
    # 检验单场景增量重跑（only_scenes={"p_000005"}）时 Stage Context Stack 仍能恢复 3 名在台角色
    inc_staged = stage_all_scenes(
        doc,
        entities,
        scene_plans,
        anns,
        only_scenes={"p_000005"},
        previous=full_staged,
    )
    assert [c.character for c in inc_staged.scenes[2].initial_commands] == [
        "char_zhao",
        "char_xia",
        "char_shentu",
    ]

    pkg = assemble_package(
        doc,
        entities,
        scene_plans,
        anns,
        tmp_path / "pkg",
        staged_doc=inc_staged,
        direction_doc=SceneDirectionDocument(
            scenes=[
                SceneDirection(
                    scene_key="p_000001",
                    sfx=[DirectedSfxIntent(at_segment="p_000003.s02", tag="footsteps")],
                )
            ]
        ),
    )
    zhao = next(c for c in pkg.characters if c.id == "char_zhao")
    assert zhao.asset_ids.get("happy") == "ch.char_zhao.happy"
    assert zhao.asset_ids.get("youth.happy") == "ch.char_zhao.youth.happy"

    sc1_blocks = pkg.scenes["sc_0001"].blocks
    first_narr_idx = next(i for i, b in enumerate(sc1_blocks) if isinstance(b, NarrationBlock))
    init_shows = [
        (b.character, b.position, b.transition.type)
        for b in sc1_blocks[:first_narr_idx]
        if isinstance(b, CommandBlock) and b.command == "show" and b.transition is not None
    ]
    assert init_shows == []
    first_exchange = next(i for i, b in enumerate(sc1_blocks) if isinstance(b, DialogueBlock))
    arrivals = {
        (b.character, b.position, b.transition.type)
        for b in sc1_blocks[first_narr_idx:first_exchange]
        if isinstance(b, CommandBlock) and b.command == "show" and b.transition
    }
    assert {("char_zhao", "L1", "fade"), ("char_xia", "R1", "fade")} <= arrivals

    rush_narr_idx = next(
        i
        for i, b in enumerate(sc1_blocks)
        if isinstance(b, NarrationBlock) and "破门冲入" in b.text
    )
    rush_show_idx = next(
        i
        for i, b in enumerate(sc1_blocks)
        if isinstance(b, CommandBlock)
        and b.command == "show"
        and b.character == "char_shentu"
        and not b.backstage
        and b.extensions.get("n2s.anonymous")
    )
    assert rush_show_idx < rush_narr_idx
    quote_idx = next(
        i
        for i, b in enumerate(sc1_blocks)
        if isinstance(b, DialogueBlock) and b.speaker == "char_shentu"
    )
    sfx_idx = next(
        i
        for i, b in enumerate(sc1_blocks)
        if isinstance(b, CommandBlock) and b.asset == "sfx.footsteps"
    )
    assert rush_narr_idx < sfx_idx < quote_idx


def test_first_person_narrator_three_state_staging() -> None:
    """第一人称“我”三态出场：亲历对话上 L1、独处内省渐显、转述往事不上台。"""
    doc = ingest_text(
        "河边偶遇。\n“你回来了？”祥林嫂问。\n“是的。”我答道。\n"
        "雪夜书房。\n我独自坐在灯下，心里觉得格外凄凉。\n"
        "十年前往事。\n卫老婆子带祥林嫂来见四婶。\n四婶说：“留下试用罢。”"
    )
    entities = EntityTable(
        characters=[
            EntityCharacter(id="char_narrator_self", display_name="我", is_narrator=True),
            EntityCharacter(id="char_xianglinsao", display_name="祥林嫂"),
            EntityCharacter(id="char_sishen", display_name="四婶"),
            EntityCharacter(id="char_weilaopozi", display_name="卫老婆子"),
        ],
        locations=[
            EntityLocation(id="loc_river", display_name="河边"),
            EntityLocation(id="loc_study", display_name="书房"),
            EntityLocation(id="loc_house", display_name="四叔家"),
        ],
    )
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="p_000001",
                chapter_id="ch_0001",
                start_paragraph="p_000001",
                end_paragraph="p_000003",
                title="河边问答",
                location_id="loc_river",
                timeline="present",
                characters_present=["char_narrator_self", "char_xianglinsao"],
            ),
            ScenePlan(
                scene_key="p_000004",
                chapter_id="ch_0001",
                start_paragraph="p_000004",
                end_paragraph="p_000005",
                title="雪夜独坐",
                location_id="loc_study",
                timeline="present",
                characters_present=["char_narrator_self"],
            ),
            ScenePlan(
                scene_key="p_000006",
                chapter_id="ch_0001",
                start_paragraph="p_000006",
                end_paragraph="p_000008",
                title="初到鲁镇",
                location_id="loc_house",
                timeline="flashback",
                characters_present=[
                    "char_narrator_self",
                    "char_xianglinsao",
                    "char_sishen",
                    "char_weilaopozi",
                ],
            ),
        ]
    )
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id="p_000001.s01", block_type="narration"),
            SegmentAnnotation(
                segment_id="p_000002.s01",
                block_type="dialogue",
                speaker="char_xianglinsao",
                target="char_narrator_self",
                expression="sad",
            ),
            SegmentAnnotation(
                segment_id="p_000003.s01",
                block_type="dialogue",
                speaker="char_narrator_self",
                target="char_xianglinsao",
                expression="awkward",
            ),
            SegmentAnnotation(segment_id="p_000004.s01", block_type="narration"),
            SegmentAnnotation(
                segment_id="p_000005.s01",
                block_type="narration",
                actor="char_narrator_self",
                expression="sad",
            ),
            SegmentAnnotation(
                segment_id="p_000006.s01",
                block_type="narration",
            ),
            SegmentAnnotation(
                segment_id="p_000007.s01",
                block_type="narration",
                actor="char_weilaopozi",
                action="enter",
            ),
            SegmentAnnotation(
                segment_id="p_000008.s02",
                block_type="dialogue",
                speaker="char_sishen",
                target="char_weilaopozi",
                expression="serious",
            ),
        ]
    )

    staged = stage_all_scenes(doc, entities, plans, anns)
    # 1. 空镜后祥林嫂先开口，直到“我”回应才有在场依据。
    assert staged.scenes[0].initial_commands == []
    sc1_init = {
        (c.character, c.position, c.facing)
        for c in staged.scenes[0].commands_by_segment["p_000002.s01"]
        if c.command == "show"
    }
    assert sc1_init == {("char_xianglinsao", "L1", "right")}
    assert any(
        c.command == "show" and c.character == "char_narrator_self" and c.position == "R1"
        for c in staged.scenes[0].commands_by_segment["p_000003.s01"]
    )

    # 2. 场景 2（introspective）：开场纯景物留空，到 p_000005.s01 内省句时“我”渐显登场
    assert staged.scenes[1].initial_commands == []
    sc2_seg_cmds = staged.scenes[1].commands_by_segment.get("p_000005.s01", [])
    assert any(c.command == "show" and c.character == "char_narrator_self" for c in sc2_seg_cmds)

    # 3. 场景 3（offstage 转述往事）：“我”绝不登场
    sc3_all_cmds = [
        *staged.scenes[2].initial_commands,
        *[c for cmds in staged.scenes[2].commands_by_segment.values() for c in cmds],
    ]
    assert not any(c.character == "char_narrator_self" for c in sc3_all_cmds)


def test_four_universal_primitives_silhouette_referred_as_cluster_and_continuity() -> None:
    """验证四大通用原语：presence=silhouette、referred_as、with_character 空间簇与 continuity。"""
    doc = ingest_text(
        "午后，我坐在堂前喝茶。\n"
        "闰土走进屋来，身后跟着水生。\n"
        "水生躲在闰土背后，害羞地看着我。\n"
        "过了几日，窗外闪过一道黑影。"
    )
    entities = EntityTable(
        characters=[
            EntityCharacter(id="char_narrator_self", display_name="我", is_narrator=True),
            EntityCharacter(id="char_runtu", display_name="闰土"),
            EntityCharacter(id="char_shuisheng", display_name="水生"),
            EntityCharacter(id="char_assassin", display_name="刺客"),
        ],
        locations=[EntityLocation(id="loc_hall", display_name="堂前")],
    )
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="p_000001",
                chapter_id="ch_0001",
                start_paragraph="p_000001",
                end_paragraph="p_000003",
                title="父子来访",
                location_id="loc_hall",
                timeline="present",
                continuity="location_change",
                characters_present=["char_narrator_self", "char_runtu", "char_shuisheng"],
            ),
            ScenePlan(
                scene_key="p_000004",
                chapter_id="ch_0001",
                start_paragraph="p_000004",
                end_paragraph="p_000004",
                title="数日后黑影",
                location_id="loc_hall",
                timeline="present",
                continuity="time_jump",
                characters_present=["char_assassin"],
            ),
        ]
    )
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id="p_000001.s01",
                block_type="narration",
                actor="char_narrator_self",
                expression="neutral",
            ),
            SegmentAnnotation(
                segment_id="p_000002.s01",
                block_type="narration",
                actor="char_runtu",
                target="char_narrator_self",
                action="enter",
            ),
            SegmentAnnotation(
                segment_id="p_000003.s01",
                block_type="narration",
                actor="char_shuisheng",
                target="char_narrator_self",
                with_character="char_runtu",
                referred_as="躲在背后的孩子",
                expression="shy",
            ),
            SegmentAnnotation(
                segment_id="p_000004.s01",
                block_type="narration",
                actor="char_assassin",
                action="enter",
                presence="silhouette",
            ),
        ]
    )

    staged = stage_all_scenes(doc, entities, plans, anns)
    # 场景 1：“我”在 L1，闰土在 R1，水生因 with_character="char_runtu" 分配在 R2 且非黑影
    runtu_show = next(
        c for c in staged.scenes[0].commands_by_segment["p_000002.s01"] if c.command == "show"
    )
    shui_show = next(
        c for c in staged.scenes[0].commands_by_segment["p_000003.s01"] if c.command == "show"
    )
    assert (
        runtu_show.position == "R1"
        and runtu_show.facing == "left"
        and runtu_show.backstage is False
    )
    assert (
        shui_show.position == "R2" and shui_show.facing == "left" and shui_show.backstage is False
    )

    # 场景 2：因 continuity=="time_jump" 不继承旧角色；刺客因 presence=="silhouette" 为黑影
    assert staged.scenes[1].initial_commands == []
    ass_show = next(
        c for c in staged.scenes[1].commands_by_segment["p_000004.s01"] if c.command == "show"
    )
    assert ass_show.backstage is True


def test_s5_exited_in_scene_blocks_ghost_return_and_with_character_co_exit() -> None:
    """同幕已退场角色被对话提及为 target 时不得幽灵重返；主角色退场时随行同伴应联动退场。"""
    raw_text = "\n\n".join(
        [
            "我坐在客栈窗边。",
            "苏暮雪带着侍女阿朱推门而入。",
            "阿朱低头站在苏暮雪身后。",
            "苏暮雪转身离开客栈。",
            "“苏暮雪这一走，不知何时再见。”",
        ]
    )
    doc = ingest_text(raw_text)
    entities = EntityTable(
        characters=[
            EntityCharacter(id="char_narrator_self", display_name="我", aliases=["我"]),
            EntityCharacter(id="char_su", display_name="苏暮雪", aliases=["苏暮雪"]),
            EntityCharacter(id="char_azhu", display_name="阿朱", aliases=["阿朱"]),
        ],
        locations=[EntityLocation(id="loc_inn", display_name="客栈")],
    )
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="p_000001",
                chapter_id="ch_0001",
                start_paragraph="p_000001",
                end_paragraph="p_000005",
                title="客栈夜雨",
                location_id="loc_inn",
                timeline="present",
                characters_present=["char_narrator_self", "char_su", "char_azhu"],
            )
        ]
    )
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id="p_000001.s01",
                block_type="narration",
                actor="char_narrator_self",
                expression="neutral",
            ),
            SegmentAnnotation(
                segment_id="p_000002.s01",
                block_type="narration",
                actor="char_su",
                target="char_narrator_self",
                action="enter",
                presence="on_stage",
            ),
            SegmentAnnotation(
                segment_id="p_000003.s01",
                block_type="narration",
                actor="char_azhu",
                with_character="char_su",
                expression="shy",
            ),
            SegmentAnnotation(
                segment_id="p_000004.s01",
                block_type="narration",
                actor="char_su",
                action="leave",
                presence="exit",
            ),
            SegmentAnnotation(
                segment_id="p_000005.s01",
                block_type="dialogue",
                speaker="char_narrator_self",
                target="char_su",
                expression="sad",
            ),
        ]
    )

    staged = stage_all_scenes(doc, entities, plans, anns)
    sc = staged.scenes[0]
    after_04 = sc.commands_after_segment.get("p_000004.s01", [])
    hidden_chars = [c.character for c in after_04 if c.command == "hide"]
    assert "char_su" in hidden_chars
    assert "char_azhu" in hidden_chars

    before_05 = sc.commands_by_segment.get("p_000005.s01", [])
    assert not any(c.command == "show" and c.character == "char_su" for c in before_05)


def test_full_eval_showcase_package_valid_and_playable() -> None:
    """验证 examples/full-eval-showcase 全特性评估案例通过严格校验且双分支无头播放零错误。"""
    from n2s.core.loader import load_package
    from n2s.player.runner import PlayerRunner

    showcase_dir = Path(__file__).resolve().parents[3] / "examples" / "full-eval-showcase"
    pkg = load_package(showcase_dir)
    report = validate_package(pkg, strict=True)
    assert report.ok, f"Validation failed: {report.issues}"

    runner = PlayerRunner(pkg)
    trace_a = runner.autoplay()
    assert trace_a[-1]["event"] == "playback_ended"
    assert trace_a[-1]["errors"] == 0
    assert trace_a[-1]["scenes_played"] >= 4


def test_group_entry_and_swap_preserve_spacing_timing_and_preview_facing() -> None:
    ids = ["char_shen", "char_su"]
    times = []
    for action in ("rush_in", "enter"):
        tracker = StageTracker(
            scene_plan=ScenePlan(
                scene_key="p_000001",
                chapter_id="ch_0001",
                start_paragraph="p_000001",
                end_paragraph="p_000002",
                title="茶楼",
                characters_present=ids,
            ),
            entities=EntityTable(
                characters=[EntityCharacter(id=cid, display_name=cid) for cid in ids]
            ),
        )
        enter = tracker.commands_before_segment(
            SegmentAnnotation(
                segment_id="p_000001.s01",
                action=action,
                staging_events=[StageEvent(kind="enter", subjects=ids, origin="right")],
            )
        )
        durations = [c.extensions["n2s.entrance"]["steps"][0]["duration_ms"] for c in enter]
        assert len(durations) == 2 and durations[0] == durations[1]
        times.append(durations[0])
        swap = tracker.commands_before_segment(
            SegmentAnnotation(
                segment_id="p_000002.s01",
                staging_events=[StageEvent(kind="swap", subjects=ids)],
            )
        )
        preview = StageSnapshot()
        for command in enter + swap:
            preview.apply_command(command, set())
        assert [(c.position, c.facing) for c in preview.on_stage.values()] == [
            ("R1", "left"),
            ("L1", "right"),
        ]
    assert times[0] < times[1]


def test_scene_events_stage_sides_and_group_motion_independently_of_affiliation() -> None:
    names = ["host", "guest", "observer", "mediator", "attendant"]
    ids = [f"char_{name}" for name in names]
    host, guest, observer, mediator, attendant = ids
    tracker = StageTracker(
        scene_plan=ScenePlan(
            scene_key="p_000001",
            chapter_id="ch_0001",
            start_paragraph="p_000001",
            end_paragraph="p_000007",
            title="宴席",
            characters_present=ids,
        ),
        entities=EntityTable(
            characters=[
                EntityCharacter(id=cid, display_name=name, group="house")
                for name, cid in zip(names, ids, strict=True)
            ]
        ),
    )

    def positions() -> dict[str, str]:
        return {slot.character_id: slot.position for slot in tracker.on_stage}

    tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000001.s01",
            block_type="dialogue",
            speaker=host,
            target=guest,
            staging_events=[StageEvent(kind="place", subjects=[host, guest])],
        )
    )
    assert positions() == {host: "L1", guest: "R1"}

    tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000002.s01",
            staging_events=[
                StageEvent(kind="place", subjects=[observer], relation="apart", anchors=[guest]),
                StageEvent(kind="look", subjects=[observer], anchors=[host, guest]),
            ],
        )
    )
    assert positions()[observer] == "L3"

    tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000003.s01",
            staging_events=[
                StageEvent(
                    kind="enter", subjects=[mediator], relation="between", anchors=[host, guest]
                )
            ],
        )
    )
    assert positions()[mediator] == "M"
    assert not any(
        command.command in ("hide", "move")
        for command in tracker.commands_before_segment(
            SegmentAnnotation(
                segment_id="p_000004.s01", actor=guest, target=host, action="step_forward"
            )
        )
    )

    swap = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000005.s01",
            staging_events=[
                StageEvent(
                    kind="move", subjects=[host, guest], relation="around", anchors=[mediator]
                ),
                StageEvent(kind="swap", subjects=[host, guest]),
            ],
        )
    )
    assert positions() == {host: "R1", guest: "L1", observer: "L3", mediator: "M"}
    assert [(c.character, c.facing) for c in swap] == [(host, "left"), (guest, "right")]
    assert swap[0].duration == swap[1].duration and swap[0].duration > 0.5

    tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000006.s01",
            staging_events=[
                StageEvent(kind="enter", subjects=[attendant], relation="right_of", anchors=[host])
            ],
        )
    )
    assert positions()[attendant] == "R2"
    cmds = tracker.commands_after_segment(
        SegmentAnnotation(
            segment_id="p_000007.s01",
            staging_events=[StageEvent(kind="exit", subjects=[host, mediator])],
        )
    )
    assert [(c.command, c.character) for c in cmds] == [("hide", host), ("hide", mediator)]
    assert {c.to_position for c in cmds} == {"SR"}
    assert all(c.extensions["n2s.exit"]["destination"] == "right" for c in cmds)
    assert positions() == {guest: "L1", observer: "L3", attendant: "R2"}


@pytest.mark.parametrize(
    ("sentence", "subjects"),
    [
        ("赵活和夏侯兰一起进去了。", ["char_zhao", "char_xia"]),
        ("两人的背影一同消失。", ["char_zhao", "char_xia"]),
        ("赵活和夏侯兰一起进去了。", []),
        ("赵活和夏侯兰道别后独自离开。", ["char_zhao"]),
        ("赵活看着夏侯兰和瑞笙一起离开。", ["char_xia", "char_ruisheng"]),
    ],
)
def test_only_the_annotated_group_exits_together(sentence, subjects):
    everyone = ["char_zhao", "char_xia", "char_ruisheng"]
    events = [StageEvent(kind="exit", subjects=subjects)] if subjects else []
    args = _staging_inputs(
        "三人到齐。\n" + sentence,
        {
            0: dict(staging_events=[StageEvent(kind="place", subjects=everyone)]),
            1: dict(staging_events=events),
        },
    )
    stage = stage_all_scenes(*args).scenes[0]
    commands = stage.commands_after_segment.get(args[0].segments[-1].id, [])
    hides = [c for c in commands if c.command == "hide"]
    assert {c.character for c in hides} == set(subjects)
    if subjects:
        assert len({c.to_position for c in hides}) == 1


def test_spatial_events_stage_the_first_line_of_a_local_exchange() -> None:
    doc = ingest_text(
        "赵活站在门厅里。\n\n"
        "瑞笙沿着台阶缓步走来。\n\n"
        "瑞笙看了赵活一眼，然后收回视线，朝院内走去，赵活的视线却跟随着他的背影。\n\n"
        "“你在看什么？”一个熟悉的声音在他身旁响了起来，“你认识他吗？”"
    )
    scene = ScenePlan(
        scene_key=doc.paragraphs[0].id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
        title="门厅",
        characters_present=["char_zhao", "char_xia", "char_ruisheng"],
    )
    first, arrival, walk_away, question, nearby, followup = doc.segments
    assert nearby.kind != "quote"
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=first.id, actor="char_zhao", action="stand"),
            SegmentAnnotation(segment_id=arrival.id, actor="char_ruisheng", action="enter"),
            SegmentAnnotation(
                segment_id=walk_away.id,
                actor="char_ruisheng",
                target="char_zhao",
                action="look",
                staging_events=[
                    StageEvent(
                        kind="move",
                        subjects=["char_ruisheng"],
                        anchors=["char_zhao"],
                        relation="apart",
                    )
                ],
            ),
            *(
                SegmentAnnotation(
                    segment_id=quote.id,
                    block_type="dialogue",
                    speaker="char_xia",
                    target="char_zhao",
                    staging_events=[
                        StageEvent(
                            kind="place",
                            subjects=["char_xia"],
                            anchors=["char_zhao"],
                            relation="beside",
                        )
                    ]
                    if quote is question
                    else [],
                )
                for quote in (question, followup)
            ),
        ]
    )
    staged = stage_all_scenes(
        doc, _make_entities(), ScenePlanDocument(scenes=[scene]), annotations
    ).scenes[0]

    assert [
        (c.character, c.to_position)
        for c in staged.commands_by_segment[walk_away.id]
        if c.command == "move"
    ] == [("char_ruisheng", "R3")]
    assert [
        (c.character, c.position)
        for c in staged.commands_by_segment[question.id]
        if c.command == "show"
    ] == [("char_xia", "L2")]


def test_explicit_offscreen_cue_blocks_automatic_portraits_until_entry() -> None:
    entities = _make_entities()
    tracker = StageTracker(
        scene_plan=ScenePlan(
            scene_key="p_000001",
            chapter_id="ch_0001",
            start_paragraph="p_000001",
            end_paragraph="p_000003",
            title="室内通话",
            characters_present=["char_zhao", "char_xia"],
        ),
        entities=entities,
    )
    commands = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000001.s01",
            block_type="dialogue",
            speaker="char_zhao",
            target="char_xia",
            staging_events=[StageEvent(kind="offscreen", subjects=["char_xia"])],
        )
    )
    assert [c.character for c in commands if c.command == "show"] == ["char_zhao"]
    commands = tracker.commands_before_segment(
        SegmentAnnotation(segment_id="p_000002.s01", block_type="dialogue", speaker="char_xia")
    )
    assert commands == []
    commands = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000003.s01",
            staging_events=[
                StageEvent(
                    kind="enter", subjects=["char_xia"], relation="across", anchors=["char_zhao"]
                )
            ],
        )
    )
    assert [(c.command, c.character, c.position) for c in commands] == [("show", "char_xia", "R1")]


def test_s5_reenter_on_marked_dialogue_and_neutral_narration_presence() -> None:
    """关键人物在平静旁白白描时应及时登场；中途离场后按明确标注的返场时点重新登场。"""
    doc = ingest_text(
        "少年闰土正在厨房里，紫色的圆脸，头戴一顶小毡帽。\n\n"
        "母亲站起身走出门外。\n\n"
        "“她去买木器那边看看。”我心想。\n\n"
        "“他多年出门，统忘却了。”母亲走进来笑着说。"
    )
    entities = EntityTable(
        characters=[
            EntityCharacter(id="char_narrator_self", display_name="我", is_narrator=True),
            EntityCharacter(id="char_runtu", display_name="闰土"),
            EntityCharacter(id="char_muqin", display_name="母亲"),
        ],
        locations=[EntityLocation(id="loc_home", display_name="老屋")],
    )
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="p_000001",
                chapter_id="ch_0001",
                start_paragraph="p_000001",
                end_paragraph="p_000004",
                title="老屋叙旧",
                location_id="loc_home",
                timeline="present",
                characters_present=["char_narrator_self", "char_runtu", "char_muqin"],
            )
        ]
    )
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id="p_000001.s01",
                block_type="narration",
                actor="char_runtu",
                expression="neutral",
                action="none",
                presence="on_stage",
            ),
            SegmentAnnotation(
                segment_id="p_000002.s01",
                block_type="narration",
                actor="char_muqin",
                action="leave",
                presence="exit",
            ),
            SegmentAnnotation(
                segment_id="p_000003.s01",
                block_type="thought",
                speaker="char_narrator_self",
                target="char_muqin",
                presence="on_stage",
            ),
            SegmentAnnotation(
                segment_id="p_000004.s01",
                block_type="dialogue",
                speaker="char_muqin",
                target="char_narrator_self",
                expression="happy",
                action="enter",
                presence="on_stage",
            ),
        ]
    )
    staged = stage_all_scenes(doc, entities, plans, anns)
    sc_out = staged.scenes[0]
    # 1. 开场平静白描的闰土已被预置上台
    init_chars = [c.character for c in sc_out.initial_commands if c.command == "show"]
    assert "char_runtu" in init_chars

    # 2. p2 离场；p3 被心思想起不幽灵返场；p4 重返现场开口说话重新登场
    cmds_p3 = sc_out.commands_by_segment.get("p_000003.s01", [])
    assert not any(c.command == "show" and c.character == "char_muqin" for c in cmds_p3)

    cmds_p4 = sc_out.commands_by_segment.get("p_000004.s01", [])
    assert any(c.command == "show" and c.character == "char_muqin" for c in cmds_p4)


def test_establishing_empty_stage_deferred_fade_in_and_dramatic_pauses(tmp_path: Path) -> None:
    """Phase 1.1：多句/多段纯景物开场保持纯净空镜，人物在首个涉人节拍柔和淡入，
    不提前泄露后句愤怒表情，并在停曲留白与关键高潮节拍处注入受控戏剧留白。"""
    from n2s.core.models_internal import DirectedBeat, DirectedMusicCue
    from n2s.player.runner import PlayerRunner

    text = "\n".join(
        [
            (
                "旧历的年底毕竟最像年底，村镇上不必说，就在天空中也显出将到新年的气象来。"
                "灰白色的沉重的晚云中间时时发出闪光，接着一声钝响，是送灶的爆竹。"
                "我是正在这一夜回到我的故乡鲁镇的。虽说故乡，然而已没有家，所以只得暂寓在鲁四老爷的宅子里。"
                "他是我的本家，应该称之曰“四叔”，是一个讲理学的老监生。一见面是寒暄，寒暄之后即大骂其新党。"
            ),
            "“你回来了？”祥林嫂忽然低声问。",
            "“魂灵究竟有没有？”她死死盯着我追问。",
        ]
    )
    doc = ingest_text(text, known_names=["四叔", "祥林嫂"])
    entities = EntityTable(
        characters=[
            EntityCharacter(id="char_narrator_self", display_name="我", is_narrator=True),
            EntityCharacter(id="char_sishu", display_name="四叔", default_expression="neutral"),
            EntityCharacter(id="char_xianglinsao", display_name="祥林嫂", default_expression="sad"),
        ],
        locations=[EntityLocation(id="loc_study", display_name="鲁四老爷书房")],
    )
    p1_segs = [s for s in doc.segments if s.paragraph_id == "p_000001"]
    # p1_segs: s01(长景物前导+称之曰), s02(“四叔”), s03(，是一个讲理学的老监生……大骂其新党。)
    assert len(p1_segs) >= 3
    p2_quote = next(s for s in doc.segments if s.paragraph_id == "p_000002" and s.kind == "quote")
    p3_quote = next(s for s in doc.segments if s.paragraph_id == "p_000003" and s.kind == "quote")

    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="p_000001",
                chapter_id="ch_0001",
                start_paragraph="p_000001",
                end_paragraph="p_000003",
                title="鲁镇除夕",
                location_id="loc_study",
                weather="snow",
                characters_present=["char_narrator_self", "char_sishu", "char_xianglinsao"],
            )
        ]
    )
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=p1_segs[0].id, block_type="narration"),
            SegmentAnnotation(segment_id=p1_segs[1].id, block_type="narration"),
            SegmentAnnotation(
                segment_id=p1_segs[2].id,
                block_type="narration",
                actor="char_sishu",
                target="char_narrator_self",
                staging_events=[
                    StageEvent(kind="place", subjects=["char_narrator_self", "char_sishu"])
                ],
                expression="neutral",
            ),
            SegmentAnnotation(
                segment_id=p2_quote.id,
                block_type="dialogue",
                speaker="char_xianglinsao",
                target="char_narrator_self",
                expression="sad",
            ),
            SegmentAnnotation(
                segment_id=p3_quote.id,
                block_type="dialogue",
                speaker="char_xianglinsao",
                target="char_narrator_self",
                expression="afraid",
            ),
        ]
    )
    staged = stage_all_scenes(doc, entities, plans, anns)
    # 1. 开场前导有 4 句纯景物与归途叙述 -> 第 0 帧绝不预先站桩任何人物
    assert staged.scenes[0].initial_commands == []
    # 2. 到达首个涉人片段 p1_segs[2] 时，“我”与“四叔”才以柔和 fade(0.35s) 登场，且为基线 neutral
    deferred_shows = [
        c
        for c in staged.scenes[0].commands_by_segment.get(p1_segs[2].id, [])
        if c.command == "show"
    ]
    assert [(c.character, c.position, c.expression, c.transition.type) for c in deferred_shows] == [
        ("char_narrator_self", "L1", "neutral", "fade"),
        ("char_sishu", "R1", "neutral", "fade"),
    ]

    direction = SceneDirectionDocument(
        scenes=[
            SceneDirection(
                scene_key="p_000001",
                music_cues=[DirectedMusicCue(at_segment=p2_quote.id, action="stop")],
                beats=[DirectedBeat(at_segment=p3_quote.id, kind="accent")],
            )
        ]
    )
    out_dir = tmp_path / "zhufu_establishing"
    pkg = assemble_package(
        doc, entities, plans, anns, out_dir, staged_doc=staged, direction_doc=direction
    )
    assert validate_package(out_dir, strict=True).ok is True

    runner = PlayerRunner(pkg)
    trace = runner.autoplay()
    # 验证前 4 句空镜旁白播放期间台上 0 角色（scenic_breath=True，Idle Pre-Appearance Blocks == 0）
    first_show_idx = next(
        i
        for i, ev in enumerate(trace)
        if ev.get("event") == "command" and ev.get("command") == "show"
    )
    empty_stage_lines = [ev for ev in trace[:first_show_idx] if ev.get("event") == "text"]
    assert len(empty_stage_lines) >= 4
    assert all(ev.get("scenic_breath") is True for ev in empty_stage_lines)
    assert "旧历的年底" in runner.backlog[0]["text"]

    # 停曲留白，普通重音仅拆页。
    music_stops = [
        ev
        for ev in trace
        if ev.get("event") == "command"
        and ev.get("command") == "music"
        and ev.get("stage_pause") == 0.55
    ]
    assert len(music_stops) == 1
    wait_cmds = [
        ev
        for ev in trace
        if ev.get("event") == "command"
        and ev.get("command") == "wait"
        and ev.get("duration") == 0.45
    ]
    assert not wait_cmds


@pytest.mark.parametrize(
    ("name", "line", "presence", "basis", "evidence", "visible"),
    [
        ("林岚", "林岚指着手机里的照片说：“是这一张。”", "on_stage", None, "llm", True),
        ("姚航", "姚航复述耳机里的指令：“向左。”", "on_stage", None, "llm", True),
        ("林岚", "手机里传来林岚的声音：“是这一张。”", "offscreen", None, "llm", False),
        ("姚航", "姚航答道：“向左。”", "offscreen", None, "llm", False),
        ("姚航", "姚航答道：“向左。”", "on_stage", "remembered_speech", "llm", False),
        ("林岚", "林岚指着手机里的照片说：“是这一张。”", "on_stage", "override", "override", True),
    ],
)
def test_speaker_visibility_follows_annotation(
    tmp_path, name, line, presence, basis, evidence, visible
):
    doc = ingest_text(line, known_names=[name])
    tag, quote = doc.segments
    cid = "char_guide"
    cast = EntityTable(
        characters=[EntityCharacter(id=cid, display_name=name)],
        locations=[EntityLocation(id="loc_room", display_name="室内")],
    )
    plan = ScenePlan(
        scene_key=tag.paragraph_id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=tag.paragraph_id,
        end_paragraph=quote.paragraph_id,
        title="片段",
        location_id="loc_room",
        characters_present=[cid],
    )
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=tag.id, evidence=evidence),
            SegmentAnnotation(
                segment_id=quote.id,
                block_type="dialogue",
                speaker=cid,
                presence=presence,
                speaker_basis=basis,
                evidence=evidence,
            ),
        ]
    )
    pkg = assemble_package(doc, cast, ScenePlanDocument(scenes=[plan]), rows, tmp_path / "pack")
    assert validate_package(pkg, strict=True).ok
    stage = StageSnapshot()
    for block in pkg.scenes["sc_0001"].blocks:
        if isinstance(block, CommandBlock):
            stage.apply_command(block, set())
        elif isinstance(block, DialogueBlock):
            assert block.speaker == cid
            assert (cid in stage.on_stage and stage.on_stage[cid].visible) == visible
            break
    else:
        pytest.fail("missing dialogue")
    assert rows.annotations[-1].presence == presence
