import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from n2s.core.models_internal import (
    EntityCharacter,
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    StageEvent,
)
from n2s.eval.models import PredictionDocument
from n2s.ingest import ingest_text
from n2s.llm import LLMResult, LLMTransportError
from n2s.stages.ai.s4_annotate import (
    AnnotateResponse,
    AnnotationItem,
    S4Annotator,
    S4Config,
    annotate_segments,
)
from n2s.stages.det.s5_staging import stage_all_scenes
from n2s.stages.det.s8_assemble import assemble_package


class FakeClient:
    """替换 LLMClient：按预设返回，或用 ``fail=True`` 模拟整篇失败。"""

    def __init__(self, items=None, fail: bool = False) -> None:
        self.endpoint = SimpleNamespace(model="fake-model", name="fake")
        self._items = items or []
        self.fail = fail
        self.calls = 0
        self.prompts: list[str] = []
        self.speaker_prompts: list[str] = []

    def complete_structured(self, *, stage, prompt, output_model, sampling=None):
        self.calls += 1
        if self.fail:
            raise LLMTransportError("simulated outage")
        if stage == "s4_turn_identity":
            self.speaker_prompts.append(prompt.user)
            return LLMResult(
                value=output_model(role="spoken", speaker_id=None, supporting_lines=[]),
                raw_text="",
                attempts=1,
            )
        if stage in ("s4_speakers", "s4_speaker_check"):
            self.speaker_prompts.append(prompt.user)
            return LLMResult(value=output_model(items=[]), raw_text="", attempts=1)
        self.prompts.append(prompt.user)
        if stage == "s4_quote_role":
            return LLMResult(value=output_model(items=[]), raw_text="", attempts=1)
        return LLMResult(value=AnnotateResponse(segments=self._items), raw_text="", attempts=1)


def test_quote_role_review_keeps_a_short_reply_and_removes_stage_cues_from_a_citation() -> None:
    doc = ingest_text("他们把这里叫作“茶港”，两个字刻在门上。\n阿榆答：“好”")
    term, reply = [s for s in doc.segments if s.kind == "quote"]

    class Reader(FakeClient):
        def complete_structured(self, *, stage, prompt, output_model, sampling=None):
            if stage != "s4_quote_role":
                return super().complete_structured(
                    stage=stage, prompt=prompt, output_model=output_model, sampling=sampling
                )
            assert "叫作⟦“茶港”⟧，" in prompt.user and "答：⟦“好”⟧" in prompt.user
            return SimpleNamespace(
                value=output_model(
                    items=[
                        {"index": 0, "text": term.text, "role": "mention"},
                        {"index": 1, "text": reply.text, "role": "spoken"},
                    ]
                )
            )

    client = Reader(
        [
            AnnotationItem(segment_id=s.id, block_type="dialogue", speaker="阿榆", action="nod")
            for s in (term, reply)
        ]
    )
    result = {
        a.segment_id: a for a in annotate_segments(doc, EntityTable(), llm=client).annotations
    }
    assert result[term.id].block_type == "narration" and result[term.id].actor is None
    assert result[reply.id].block_type == "dialogue"


@pytest.mark.parametrize(
    ("speaker", "target", "confidence", "expected"),
    [
        ("林岚", "郭宁", 0.94, "close"),
        ("郭宁", "郭宁", 0.94, None),
        ("林岚", "林岚", 0.94, None),
        ("林岚", "郭宁", 0.4, None),
    ],
)
def test_bond_change_belongs_to_the_confirmed_speaker_and_target(
    speaker, target, confidence, expected
):
    doc = ingest_text("林岚对郭宁说：“从今天起我们就是伙伴了。”", known_names=["林岚", "郭宁"])
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_lin", display_name="林岚"),
            EntityCharacter(id="char_guo", display_name="郭宁"),
        ]
    )
    lead, quote = doc.segments
    client = FakeClient(
        [
            AnnotationItem(segment_id=lead.id, block_type="narration"),
            AnnotationItem(
                segment_id=quote.id,
                block_type="dialogue",
                speaker=speaker,
                target=target,
                bond_change="close",
                self_confidence=confidence,
            ),
        ]
    )
    _, line = annotate_segments(
        doc, cast, llm=client, confirmed_speakers={quote.id: "char_lin"}
    ).annotations
    assert line.speaker == "char_lin"
    assert line.bond_change == expected
    assert "bond_change" in client.prompts[0]


def test_time_changes_require_a_unique_complete_sentence_in_this_narration():
    doc = ingest_text(
        "天边微明。钟敲过十二下。亮起灯来。亮起灯来。星光灿烂。街上无人。潮汐涨落。\n天色已晚。\n“天色已晚。”"
    )
    scene, later, quote = doc.segments
    client = FakeClient(
        [
            AnnotationItem(
                segment_id=scene.id,
                block_type="narration",
                time_changes=[
                    {"evidence_text": "天边微明。", "period": "dawn"},
                    {"evidence_text": "钟敲过十二下。", "period": "noon"},
                    {"evidence_text": "亮起灯来。", "period": "dusk"},
                    {"evidence_text": "星光", "period": "night"},
                    {"evidence_text": "街上无人。", "period": "unknown"},
                    {"evidence_text": later.text, "period": "night"},
                    {"evidence_text": "潮汐涨落。", "period": "dawn"},
                    {"evidence_text": "潮汐涨落。", "period": "night"},
                ],
            ),
            AnnotationItem(
                segment_id=later.id,
                block_type="narration",
                time_changes=[{"evidence_text": later.text, "period": "invalid"}],
            ),
            AnnotationItem(
                segment_id=quote.id,
                block_type="dialogue",
                speaker="林岚",
                time_changes=[{"evidence_text": quote.text, "period": "night"}],
            ),
        ]
    )
    cast = EntityTable(characters=[EntityCharacter(id="char_lin", display_name="林岚")])
    rows = annotate_segments(doc, cast, llm=client, confirmed_speakers={quote.id: "char_lin"})
    assert [a.time_changes for a in rows.annotations] == [{0: "dawn", 1: "noon"}, {}, {}]
    assert "time_changes" in client.prompts[0]
    assert SceneAnnotationsDocument.model_validate_json(rows.model_dump_json()) == rows
    assert "time_changes" not in rows.annotations[1].model_dump()


def test_indirect_predicate_does_not_become_a_dialogue_page() -> None:
    from n2s.stages.ai.s4_speakers import _quoted_sentence_constituent

    assert _quoted_sentence_constituent("邻居夸她", "“精神”", "，她摆摆手。")
    assert _quoted_sentence_constituent("我忘不了他的", "“改日”", "与那一声叹息。")
    assert not _quoted_sentence_constituent("邻居回答：", "“好”", "，又挥了挥手。")


@pytest.mark.parametrize(
    ("text", "subject", "position"),
    [
        ("天黑了。她推门进来。", "阿雪", 1),
        ("她推门进来。她推门进来。", "阿雪", None),
        ("天黑了。她推门进来。", "阿兰", None),
    ],
)
def test_unlocated_entry_requires_a_unique_action_by_the_same_actor(text, subject, position):
    doc = ingest_text(text)
    cast = EntityTable(
        characters=[
            EntityCharacter(id="a", display_name="阿雪"),
            EntityCharacter(id="b", display_name="阿兰"),
        ]
    )
    item = AnnotationItem(
        segment_id=doc.segments[0].id,
        block_type="narration",
        actor="阿雪",
        action="enter",
        action_evidence="推门进来",
        presence="on_stage",
        staging_events=[StageEvent(kind="enter", subjects=[subject])],
    )
    ann = annotate_segments(doc, cast, llm=FakeClient([item])).annotations[0]
    (event,) = ann.staging_events
    assert event.at_sentence == position
    assert event.evidence_text == ("推门进来" if position is not None else None)


@pytest.mark.parametrize(
    ("text", "name", "action", "presence", "proof", "given", "expected"),
    [
        ("乔安离舰。信号灯熄灭。", "乔安", "leave", None, "离舰", None, 0),
        ("铜锣响了。伍凌逃出赛场。", "伍凌", "flee", "exit", "逃出赛场", 1, 1),
        ("换班了。柯东退到幕后。大幕落下。", "柯东", "none", "exit", "退到幕后", None, 1),
    ],
)
def test_unique_exit_borrows_only_the_verified_action_sentence(
    text, name, action, presence, proof, given, expected
):
    doc = ingest_text(text)
    cast = EntityTable(characters=[EntityCharacter(id="a", display_name=name)])
    event = StageEvent(kind="exit", subjects=[name], at_sentence=given)
    item = AnnotationItem(
        segment_id=doc.segments[0].id,
        block_type="narration",
        actor="a",
        action=action,
        action_evidence=proof,
        presence=presence,
        staging_events=[event],
    )
    ann = annotate_segments(doc, cast, llm=FakeClient([item])).annotations[0]
    assert ann.staging_events == [
        StageEvent(kind="exit", subjects=["a"], at_sentence=expected, evidence_text=proof)
    ]
    assert event.at_sentence == given and event.evidence_text is None


@pytest.mark.parametrize(
    ("changes", "event_fields", "expected"),
    [
        ({"action_evidence": "离舰"}, {}, [(None, None)]),
        ({"action_evidence": "杜撰"}, {}, [(None, None)]),
        ({"action_evidence": "离舰。随后"}, {}, [(None, None)]),
        ({"actor": "b"}, {}, [(None, None)]),
        ({"action": "enter", "presence": "on_stage"}, {}, [(None, None)]),
        ({"action": "look", "presence": "exit"}, {}, [(None, None)]),
        ({"presence": "offscreen"}, {}, [(None, None)]),
        ({"stillness_evidence": "率先离舰"}, {}, [(None, None)]),
        ({}, {"subjects": ["a", "b"]}, [(None, None)]),
        (
            {"staging_events": [StageEvent(kind="exit", subjects=[cid]) for cid in ("a", "b")]},
            {},
            [(None, None), (None, None)],
        ),
        ({}, {"at_sentence": 1}, []),
        ({}, {"at_sentence": 7}, []),
        ({}, {"at_sentence": 0, "evidence_text": "杜撰"}, []),
        ({}, {"at_sentence": 1, "evidence_text": "随后"}, [(1, "随后")]),
    ],
)
def test_exit_does_not_replace_ambiguous_or_conflicting_evidence(changes, event_fields, expected):
    doc = ingest_text("乔安率先离舰。随后舟宁离舰。")
    cast = EntityTable(
        characters=[
            EntityCharacter(id="a", display_name="乔安"),
            EntityCharacter(id="b", display_name="舟宁"),
        ]
    )
    event = StageEvent(kind="exit", **{"subjects": ["a"], **event_fields})
    item = AnnotationItem(
        segment_id=doc.segments[0].id,
        block_type="narration",
        actor="a",
        action="leave",
        action_evidence="率先离舰",
        staging_events=[event],
    ).model_copy(update=changes)
    ann = annotate_segments(doc, cast, llm=FakeClient([item])).annotations[0]
    assert [(e.at_sentence, e.evidence_text) for e in ann.staging_events] == expected


def test_staging_events_resolve_participants_independently_from_speaker_and_actor() -> None:
    document = ingest_text("小岚站到阿明和小夏之间，阿明回头看向小夏。")
    entities = EntityTable(
        characters=[
            EntityCharacter(id="char_lan", display_name="小岚"),
            EntityCharacter(id="char_ming", display_name="李明", aliases=["阿明"]),
            EntityCharacter(id="char_xia", display_name="小夏"),
        ]
    )
    item = AnnotationItem(
        segment_id=document.segments[0].id,
        block_type="narration",
        actor="小岚",
        staging_events=[
            StageEvent(
                kind="move", subjects=["小岚"], anchors=["阿明", "小夏"], relation="between"
            ),
            StageEvent(kind="look", subjects=["阿明"], anchors=["小夏"]),
            StageEvent(kind="enter", subjects=["无此人"]),
        ],
    )

    annotation = annotate_segments(document, entities, llm=FakeClient([item])).annotations[0]

    assert annotation.staging_events == [
        StageEvent(
            kind="move",
            subjects=["char_lan"],
            anchors=["char_ming", "char_xia"],
            relation="between",
        ),
        StageEvent(kind="look", subjects=["char_ming"], anchors=["char_xia"]),
    ]


def test_sentence_motion_keeps_grounded_events_only() -> None:
    doc = ingest_text("甲方看向乙方。甲方走到乙方旁边，随后两人交换位置。")
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_a", display_name="甲方"),
            EntityCharacter(id="char_b", display_name="乙方"),
        ]
    )
    item = AnnotationItem(
        segment_id=doc.segments[0].id,
        block_type="narration",
        staging_events=[
            StageEvent(
                kind="look",
                subjects=["甲方"],
                anchors=["乙方"],
                at_sentence=0,
                evidence_text="看向",
            ),
            StageEvent(
                kind="move",
                subjects=["甲方"],
                anchors=["乙方"],
                relation="beside",
                at_sentence=1,
                evidence_text="走到乙方旁边",
            ),
            StageEvent(
                kind="swap", subjects=["甲方", "乙方"], at_sentence=1, evidence_text="交换位置"
            ),
            StageEvent(
                kind="look",
                subjects=["甲方"],
                anchors=["乙方"],
                at_sentence=1,
                evidence_text="看向",
            ),
        ],
    )
    events = annotate_segments(doc, cast, llm=FakeClient([item])).annotations[0].staging_events
    assert [(e.kind, e.at_sentence) for e in events] == [("look", 0), ("move", 1), ("swap", 1)]


def test_directed_position_and_shared_portal_survive_a_cut_and_replay(tmp_path: Path):
    from n2s.core.stage_state import StageSnapshot
    from n2s.core.validate import validate_package

    doc = ingest_text("小岚从右侧的廊桥走来。\n小岚慢慢退入后排。\n小岚又从廊桥离开。")
    cast = EntityTable(
        characters=[EntityCharacter(id="char_lan", display_name="小岚")],
        locations=[{"id": "loc_bridge", "display_name": "廊桥"}],
    )
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=doc.paragraphs[lo].id,
                chapter_id="ch_0001",
                title="桥边",
                start_paragraph=doc.paragraphs[lo].id,
                end_paragraph=doc.paragraphs[hi].id,
                characters_present=["char_lan"],
                continuity="continuous",
                location_id="loc_bridge",
            )
            for lo, hi in [(0, 1), (2, 2)]
        ]
    )
    events = [
        dict(kind="enter", origin="right", portal="廊桥"),
        dict(kind="move", x=0.43, depth=0.7, duration_ms=1250),
        dict(kind="exit", portal="廊桥"),
    ]
    items = [
        AnnotationItem(
            segment_id=s.id,
            block_type="narration",
            staging_events=[
                StageEvent(subjects=["小岚"], at_sentence=0, evidence_text=s.text, **event)
            ],
        )
        for s, event in zip(doc.segments, events, strict=True)
    ]
    annotations = annotate_segments(doc, cast, llm=FakeClient(items))
    pkg = assemble_package(doc, cast, plans, annotations, tmp_path / "book")
    first, second = pkg.scenes.values()
    move = next(b for b in first.blocks if getattr(b, "command", "") == "move")
    point = {"x": 0.43, "depth": 0.7}
    assert move.duration == 1.25 and move.extensions["n2s.position"] == point
    restored = next(b for b in second.blocks if getattr(b, "command", "") == "show")
    assert restored.extensions["n2s.position"] == point
    hide = next(b for b in second.blocks if getattr(b, "command", "") == "hide")
    assert hide.to_position == "SR" and hide.extensions["n2s.exit"]["destination"] == "right"
    snapshot = StageSnapshot()
    for b in first.blocks:
        if getattr(b, "command", ""):
            snapshot.apply_command(b, set())
    person = StageSnapshot.from_dict(snapshot.to_dict()).on_stage["char_lan"]
    assert (person.x, person.depth) == (0.43, 0.7)
    snapshot.apply_command(hide, set())
    assert not snapshot.on_stage
    assert validate_package(pkg.root, strict=True).ok
    items[2].staging_events[0].portal = "石阶"
    assert (
        annotate_segments(doc, cast, llm=FakeClient(items)).annotations[2].staging_events[0].portal
        is None
    )


def test_approach_uses_the_visible_partners_actual_position_and_needs_evidence():
    from n2s.stages.det.stage_tracker import StageTracker

    doc = ingest_text("小岚和阿泽站在桥头。\n小岚走近阿泽。")
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_lan", display_name="小岚"),
            EntityCharacter(id="char_ze", display_name="阿泽"),
        ]
    )
    plan = ScenePlan(
        scene_key="bridge",
        chapter_id="ch_0001",
        title="桥头",
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[1].id,
        characters_present=["char_lan", "char_ze"],
    )
    first, second = doc.segments
    items = [
        AnnotationItem(
            segment_id=first.id,
            block_type="narration",
            staging_events=[
                StageEvent(
                    kind="place", subjects=[name], x=x, at_sentence=0, evidence_text=first.text
                )
                for name, x in [("小岚", 0.16), ("阿泽", 0.61)]
            ],
        ),
        AnnotationItem(
            segment_id=second.id,
            block_type="narration",
            staging_events=[
                StageEvent(
                    kind="move",
                    subjects=["小岚"],
                    anchors=["阿泽"],
                    distance=0.08,
                    at_sentence=0,
                    evidence_text=second.text,
                )
            ],
        ),
    ]
    here, near = annotate_segments(doc, cast, llm=FakeClient(items)).annotations
    tracker = StageTracker(scene_plan=plan, entities=cast)
    assert not tracker.commands_before_segment(near)
    tracker.commands_before_segment(here)
    moves = tracker.commands_before_segment(near)
    assert [(c.command, c.character, c.facing) for c in moves] == [("move", "char_lan", "right")]
    assert moves[0].extensions["n2s.position"]["x"] == 0.53
    items[1].staging_events[0].evidence_text = None
    items[1].staging_events[0].at_sentence = None
    assert (
        annotate_segments(doc, cast, llm=FakeClient(items))
        .annotations[1]
        .staging_events[0]
        .distance
        is None
    )


def test_departure_holds_its_waypoint_and_requires_source_evidence(tmp_path: Path) -> None:
    document = ingest_text("小岚坐在屋里。小岚朝左门走，停住回望，然后出了门。")
    seg = document.segments[0]
    cast = EntityTable(characters=[EntityCharacter(id="char_lan", display_name="小岚")])
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="room",
                chapter_id="ch_0001",
                title="左门",
                start_paragraph=seg.paragraph_id,
                end_paragraph=seg.paragraph_id,
                characters_present=["char_lan"],
            )
        ]
    )
    depart = {
        "kind": "exit",
        "subjects": ["小岚"],
        "at_sentence": 1,
        "evidence_text": seg.sentences[1].text,
        "departure": {
            "destination": "left",
            "phases": [
                {"kind": "travel", "evidence_text": "朝左门走", "duration_ms": 500},
                {
                    "kind": "hold",
                    "evidence_text": "停住回望",
                    "duration_ms": 400,
                    "facing": "toward_entry",
                    "progress": 0.8,
                },
                {
                    "kind": "travel",
                    "evidence_text": "出了门",
                    "duration_ms": 600,
                    "facing": "toward_goal",
                },
            ],
        },
    }

    def annotate():
        item = AnnotationItem.model_validate(
            {
                "segment_id": seg.id,
                "block_type": "narration",
                "staging_events": [
                    {
                        "kind": "place",
                        "subjects": ["小岚"],
                        "at_sentence": 0,
                        "evidence_text": "坐在屋里",
                    },
                    depart,
                ],
            }
        )
        return annotate_segments(document, cast, llm=FakeClient([item]), scene_plans=plans)

    pkg = assemble_package(document, cast, plans, annotate(), tmp_path / "book")
    hide = next(b for b in pkg.scenes["sc_0001"].blocks if getattr(b, "command", "") == "hide")
    assert hide.character == "char_lan" and hide.to_position == "SL"
    steps = hide.extensions["n2s.exit"]["steps"]
    assert [s["progress"] for s in steps] == [0.5, 0.5, 1]
    assert steps[1]["facing"] == "right" and steps[2]["facing"] == "left"
    depart["departure"]["phases"][1]["evidence_text"] = "跳上桌面"
    exit_event = next(e for e in annotate().annotations[0].staging_events if e.kind == "exit")
    assert exit_event.departure is None


def test_offline_presence_uses_the_actors_sentence() -> None:
    doc = ingest_text("院外传来一阵钟声。小岚放下书。\n小岚在院外喊话。屋里没有回应。")
    cast = EntityTable(characters=[EntityCharacter(id="char_lan", display_name="小岚")])
    rows = annotate_segments(doc, cast).annotations
    assert [(a.actor, a.presence) for a in rows] == [
        ("char_lan", "on_stage"),
        ("char_lan", "offscreen"),
    ]


def test_sentence_entrances_survive_annotation_staging_and_assembly(tmp_path: Path) -> None:
    document = ingest_text("窗外下着雨。小岚推开门。小夏从屋角站起来。路旁是小满的宅子。")
    seg = document.segments[0]
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_lan", display_name="小岚"),
            EntityCharacter(id="char_xia", display_name="小夏"),
            EntityCharacter(id="char_man", display_name="小满"),
        ]
    )
    plan = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=seg.paragraph_id,
                chapter_id="ch_0001",
                start_paragraph=seg.paragraph_id,
                end_paragraph=seg.paragraph_id,
                title="雨",
                characters_present=["char_lan", "char_xia"],
            )
        ]
    )
    events = [
        StageEvent(kind="place", subjects=["小岚"], at_sentence=0, evidence_text="窗外下着雨"),
        StageEvent(kind="place", subjects=["小夏"], at_sentence=2, evidence_text="从屋角站起来"),
        StageEvent(kind="enter", subjects=["小岚"], at_sentence=1, evidence_text="小岚推开门"),
        StageEvent(kind="place", subjects=["小夏"], at_sentence=0, evidence_text="小夏开门"),
        StageEvent(kind="place", subjects=["小夏"], at_sentence=99, evidence_text="小夏"),
        StageEvent(kind="place", subjects=["小满"], at_sentence=3, evidence_text="小满的宅子"),
    ]
    client = FakeClient(
        [
            AnnotationItem(
                segment_id=seg.id, block_type="narration", actor="小夏", staging_events=events
            )
        ]
    )
    annotations = annotate_segments(document, cast, llm=client, scene_plans=plan)
    assert "at_sentence=1 小岚推开门。" in client.prompts[0]
    assert client.calls == 1
    assert [e.at_sentence for e in annotations.annotations[0].staging_events] == [2, 1]
    staged = stage_all_scenes(document, cast, plan, annotations)
    package = assemble_package(
        document, cast, plan, annotations, tmp_path / "book", staged_doc=staged
    )
    visible = set()
    pages = []
    for block in package.scenes["sc_0001"].blocks:
        if getattr(block, "command", None) == "show":
            if block.character == "char_lan":
                assert block.transition.type == "slide"
                assert block.extensions["n2s.entrance"]["steps"][-1]["progress"] == 1
            else:
                assert block.transition.type == "fade" and block.transition.duration == 0.35
                assert "n2s.entrance" not in block.extensions
            visible.add(block.character)
        if block.type == "narration":
            pages.append((block.text, set(visible)))
            ref = block.source_refs[0]
            assert document.text[ref.char_start : ref.char_end] == block.text
    assert pages == [
        ("窗外下着雨。", set()),
        ("小岚推开门。", {"char_lan"}),
        ("小夏从屋角站起来。", {"char_lan", "char_xia"}),
        ("路旁是小满的宅子。", {"char_lan", "char_xia"}),
    ]


@pytest.mark.parametrize(
    ("book", "display_name", "character_id", "first_visible"),
    [
        ("zhufu", "我", "char_narrator_self", 2),
        ("guxiang", "我", "char_narrator_self", 0),
        ("kongyiji", "孔乙己", "char_kongyiji", 2),
    ],
)
def test_recorded_api_openings(tmp_path: Path, book, display_name, character_id, first_visible):
    """Replay the first S4 annotations captured from gpt-4.1-mini on the three public texts."""
    tests = Path(__file__).resolve().parents[1]
    fixture = tests / "integration" / "fixtures" / "opening_annotations.json"
    items = [AnnotationItem.model_validate(x) for x in json.loads(fixture.read_text("utf-8"))[book]]
    source = (tests.parents[1] / "eval" / "gold" / book / "source.txt").read_text("utf-8-sig")
    paragraphs = [p for p in source.splitlines() if p.strip()][: len(items)]
    doc = ingest_text("\n".join(paragraphs))
    cast = EntityTable(
        characters=[
            EntityCharacter(
                id=character_id, display_name=display_name, is_narrator=display_name == "我"
            ),
            EntityCharacter(id="char_sishu", display_name="鲁四老爷"),
        ]
    )
    plan = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=doc.paragraphs[0].id,
                chapter_id="ch_0001",
                start_paragraph=doc.paragraphs[0].id,
                end_paragraph=doc.paragraphs[-1].id,
                title=book,
                characters_present=[c.id for c in cast.characters],
            )
        ]
    )
    annotations = annotate_segments(doc, cast, llm=FakeClient(items), scene_plans=plan)
    staged = stage_all_scenes(doc, cast, plan, annotations)
    pack = assemble_package(doc, cast, plan, annotations, tmp_path / book, staged_doc=staged)
    visible = set()
    pages = []
    for block in pack.scenes["sc_0001"].blocks:
        if getattr(block, "command", None) == "show" and not block.backstage:
            visible.add(block.character)
        if block.type == "narration":
            pages.append(set(visible))
    assert pages[: first_visible + 1] == [set() for _ in range(first_visible)] + [{character_id}]


def annotate(
    text: str, items: list[AnnotationItem], **cfg
) -> tuple[PredictionDocument, S4Annotator]:
    document = ingest_text(text, known_names=("闰土", "母亲"))
    client = FakeClient(items)
    annotator = S4Annotator(client, S4Config(**cfg))
    return annotator.annotate(document), annotator


TEXT = "闰土说：“好。”\n“我来了。”母亲说。\n他点点头，没有说话。"


def test_maps_names_to_character_ids_and_narration_to_null() -> None:
    prediction, _ = annotate(
        TEXT,
        [
            AnnotationItem(
                segment_id="p_000001.s02",
                block_type="dialogue",
                speaker="闰土",
                self_confidence=0.9,
            ),
            AnnotationItem(
                segment_id="p_000002.s01",
                block_type="dialogue",
                speaker="母亲",
                self_confidence=0.9,
            ),
            AnnotationItem(segment_id="p_000003.s01", block_type="narration", speaker="闰土"),
        ],
    )
    by_id = {segment.segment_id: segment for segment in prediction.segments}
    assert by_id["p_000001.s02"].speaker == "char_runtu"
    assert by_id["p_000002.s01"].speaker == "char_muqin"
    assert by_id["p_000003.s01"].speaker is None
    assert prediction.endpoint == "s4:fake-model"
    assert {character.id for character in prediction.characters} == {"char_runtu", "char_muqin"}


def test_explicit_tag_gets_high_confidence() -> None:
    prediction, _ = annotate(
        TEXT,
        [
            AnnotationItem(
                segment_id="p_000001.s02",
                block_type="dialogue",
                speaker="闰土",
                self_confidence=0.5,
            ),
            AnnotationItem(
                segment_id="p_000002.s01",
                block_type="dialogue",
                speaker="母亲",
                self_confidence=0.5,
            ),
            AnnotationItem(segment_id="p_000003.s01", block_type="narration"),
        ],
    )
    by_id = {segment.segment_id: segment for segment in prediction.segments}
    assert by_id["p_000001.s02"].confidence == 0.95
    assert by_id["p_000002.s01"].confidence == 0.95


def test_conflict_with_rule_cue_is_low_confidence() -> None:
    # “闰土说”明确指向闰土，模型却说是别人。
    prediction, annotator = annotate(
        TEXT,
        [
            AnnotationItem(
                segment_id="p_000001.s02",
                block_type="dialogue",
                speaker="母亲",
                self_confidence=0.9,
            ),
            AnnotationItem(
                segment_id="p_000002.s01",
                block_type="dialogue",
                speaker="母亲",
                self_confidence=0.9,
            ),
            AnnotationItem(segment_id="p_000003.s01", block_type="narration"),
        ],
    )
    by_id = {segment.segment_id: segment for segment in prediction.segments}
    assert by_id["p_000001.s02"].speaker == "char_muqin"
    assert by_id["p_000001.s02"].confidence == 0.4
    assert any(issue.code == "S4_REVIEW_EXPLICIT_CONFLICT" for issue in annotator.issues)


def test_missing_segment_falls_back_to_rules() -> None:
    prediction, annotator = annotate(
        TEXT,
        [
            AnnotationItem(segment_id="p_000001.s02", block_type="dialogue", speaker="闰土"),
            AnnotationItem(segment_id="p_000002.s01", block_type="dialogue", speaker="母亲"),
        ],
    )
    by_id = {segment.segment_id: segment for segment in prediction.segments}
    assert by_id["p_000003.s01"].confidence == 0.2
    assert any(issue.code == "S4_SEGMENT_MISSING" for issue in annotator.issues)
    assert len(prediction.segments) == len(ingest_text(TEXT).segments)


def test_window_failure_falls_back_for_whole_document() -> None:
    document = ingest_text(TEXT)
    annotator = S4Annotator(FakeClient(fail=True), S4Config())
    prediction = annotator.annotate(document)
    assert len(prediction.segments) == len(document.segments)
    assert all(segment.confidence == 0.2 for segment in prediction.segments)
    assert any(issue.code == "S4_WINDOW_FAILED" for issue in annotator.issues)


def test_thought_without_speaker_becomes_narrator() -> None:
    prediction, _ = annotate(
        "“我想他不会再来了。”\n他说：“走吧。”",
        [
            AnnotationItem(segment_id="p_000001.s01", block_type="thought", speaker=None),
            AnnotationItem(segment_id="p_000002.s01", block_type="narration"),
            AnnotationItem(segment_id="p_000002.s02", block_type="dialogue", speaker="他"),
        ],
    )
    by_id = {segment.segment_id: segment for segment in prediction.segments}
    assert by_id["p_000001.s01"].speaker == "char_narrator"


def test_continuation_inherits_speaker_confidence() -> None:
    document = ingest_text("“第一段，\n“第二段。”闰土说。")
    segments = document.segments
    assert segments[1].continues_from == segments[0].id
    items = [
        AnnotationItem(segment_id=segments[0].id, block_type="dialogue", speaker="闰土"),
        AnnotationItem(segment_id=segments[1].id, block_type="dialogue", speaker="闰土"),
        AnnotationItem(segment_id=segments[2].id, block_type="narration"),
    ]
    prediction = S4Annotator(FakeClient(items), S4Config()).annotate(document)
    by_id = {segment.segment_id: segment for segment in prediction.segments}
    assert by_id[segments[1].id].speaker == "char_runtu"


def test_turn_taking_gets_mid_confidence() -> None:
    text = "“甲。”\n“乙。”\n“丙。”"
    prediction, _ = annotate(
        text,
        [
            AnnotationItem(
                segment_id="p_000001.s01", block_type="dialogue", speaker="甲", self_confidence=0.9
            ),
            AnnotationItem(
                segment_id="p_000002.s01", block_type="dialogue", speaker="乙", self_confidence=0.9
            ),
            AnnotationItem(
                segment_id="p_000003.s01", block_type="dialogue", speaker="甲", self_confidence=0.9
            ),
        ],
    )
    by_id = {segment.segment_id: segment for segment in prediction.segments}
    assert by_id["p_000003.s01"].confidence == 0.8


def test_only_disputed_speakers_get_a_second_reading() -> None:
    from n2s.stages.ai.dialogue import read_speakers

    doc = ingest_text(
        "雨声中，林晚在通话器另一头低语：“知道了。”\n“换人。”河堤上传来许宁压低的声音。\n林晚和许宁异口同声：“好！”"
    )
    turns = [s for s in doc.segments if s.kind == "quote"]
    calls = []

    class Reader:
        def complete_structured(self, *, stage, output_model, prompt, sampling):
            calls.append(stage)
            if stage == "s4_speakers":
                items = [
                    dict(
                        segment_id=t.id,
                        role="spoken",
                        speaker_id=cid,
                        turn_basis="explicit_cue",
                        evidence_paragraph=p.id,
                        evidence=p.text,
                    )
                    for t, p, cid in zip(turns, doc.paragraphs, ("a", "b", "a"), strict=True)
                ]
            else:
                assert stage == "s4_speaker_check"
                assert turns[2].id in prompt.user
                assert all(t.id not in prompt.user for t in turns[:2])
                items = [
                    dict(
                        segment_id=turns[2].id,
                        role="spoken",
                        speaker_id="char_crowd",
                        basis="attribution",
                        paragraphs=[turns[2].paragraph_id],
                    )
                ]
            return SimpleNamespace(value=output_model(items=items))

    rows, _ = read_speakers(
        Reader(),
        doc.paragraphs,
        turns,
        {"a": "林晚", "b": "许宁", "char_crowd": "众人"},
        nearby=doc.segments,
    )
    assert calls == ["s4_speakers", "s4_speaker_check"]
    assert [rows[t.id].speaker_id for t in turns[:2]] == ["a", "b"]
    assert not any(rows[t.id].reviewed or rows[t.id]._can_anchor for t in turns[:2])


def test_continuous_shots_share_requests_but_keep_local_cast_and_evidence() -> None:
    doc = ingest_text("他眨眼。\n来客点点头。\n天亮了。\n桥上飘雪。")
    cast = EntityTable(
        characters=[
            EntityCharacter(id="a", display_name="林晚"),
            EntityCharacter(id="b", display_name="许宁"),
        ]
    )
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=p.id,
                scope="shot",
                chapter_id="ch_0001",
                start_paragraph=p.id,
                end_paragraph=p.id,
                title="镜头",
                location_id="bridge" if i == 3 else "gate",
                continuity="time_jump" if i == 2 else "continuous",
                characters_present=["b" if i == 1 else "a"],
            )
            for i, p in enumerate(doc.paragraphs)
        ]
    )
    client = FakeClient(
        [
            AnnotationItem(
                segment_id=s.id,
                block_type="narration",
                actor="b" if i else "a",
                target="b",
                referred_as="来客",
            )
            for i, s in enumerate(doc.segments)
        ]
    )
    result = annotate_segments(
        doc, cast, llm=client, cfg=S4Config(concurrency=1), scene_plans=plans
    )
    assert len(client.prompts) == 3
    assert all(x in client.prompts[0] for x in ("林晚", "许宁", "他眨眼", "来客点点头"))
    first, second, *_ = result.annotations
    assert first.actor == "a" and first.target is None and first.referred_as is None
    assert second.actor == "b" and second.referred_as == "来客"


@pytest.mark.parametrize("place", ["码头", "车站"])
def test_performance_resumes_context_only_on_return_to_the_same_place(place):
    doc = ingest_text("她接起对讲机。\n十年前他们同班。\n对方又问了一遍。")
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=p.id,
                start_paragraph=p.id,
                end_paragraph=p.id,
                chapter_id=p.chapter_id,
                title=title,
                location_id=location,
                timeline="flashback" if i == 1 else "present",
                continuity="timeline_shift" if i else "location_change",
                boundary_evidence=p.text,
            )
            for i, (p, title, location) in enumerate(
                zip(
                    doc.paragraphs,
                    ["呼叫", "往事", "继续问答"],
                    ["码头", "学校", place],
                    strict=True,
                )
            )
        ]
    )
    client = FakeClient(
        [AnnotationItem(segment_id=s.id, block_type="narration") for s in doc.segments]
    )
    annotate_segments(
        doc, EntityTable(), llm=client, cfg=S4Config(concurrency=1), scene_plans=plans
    )
    assert ("对讲机" in client.prompts[-1]) == (place == "码头")
    assert "十年前" not in client.prompts[-1]
    assert "p_000001.s01" not in client.prompts[-1]


def test_windows_split_by_paragraphs_with_context() -> None:
    from n2s.stages.ai.s4_annotate import build_windows

    document = ingest_text("\n".join(f"第{i}段。" for i in range(1, 26)))
    windows = build_windows(document, S4Config(window_paragraphs=10, context_paragraphs=2))
    assert [len(window.paragraph_ids) for window in windows] == [10, 10, 5]
    assert windows[1].context_ids == ["p_000009", "p_000010"]
    assert windows[0].context_ids == []


def test_accepts_paragraph_id_for_single_segment_paragraph() -> None:
    prediction, annotator = annotate(
        "“好。”\n他说：“走。”",
        [
            AnnotationItem(segment_id="p_000001", block_type="dialogue", speaker="闰土"),
            AnnotationItem(segment_id="p_000002.s01", block_type="narration"),
            AnnotationItem(segment_id="p_000002.s02", block_type="dialogue", speaker="闰土"),
        ],
    )
    by_id = {segment.segment_id: segment for segment in prediction.segments}
    assert by_id["p_000001.s01"].speaker == "char_runtu"
    assert not any(issue.code == "S4_SEGMENT_MISSING" for issue in annotator.issues)


def test_v5_multidimensional_annotate_segments() -> None:
    document = ingest_text(
        "门口站着一个中年汉子。“老爷！……”\n他恭敬地垂下双手。\n闰土轻声说道：“水生，给老爷磕头。”",
        known_names=("闰土", "水生"),
    )
    entities = EntityTable(
        characters=[
            EntityCharacter(
                id="char_narrator_self",
                display_name="我",
                is_narrator=True,
                first_named_paragraph="p_000001",
            ),
            EntityCharacter(
                id="char_runtu",
                display_name="闰土",
                aliases=["闰土哥"],
                default_anonymous_label="中年汉子",
                first_named_paragraph="p_000003",
            ),
            EntityCharacter(
                id="char_shuisheng",
                display_name="水生",
                first_named_paragraph="p_000003",
            ),
        ]
    )
    items = [
        AnnotationItem(
            segment_id="p_000001.s02",
            block_type="dialogue",
            speaker="闰土",
            target="我",
            expression="bitter",
            action="bow",
            delivery="hesitant",
            self_confidence=0.92,
        ),
        AnnotationItem(
            segment_id="p_000002.s01",
            block_type="narration",
            speaker=None,
            actor="闰土",
            target="我",
            expression="awkward",
            action="stand",
            delivery="normal",
            event_summary="闰土恭敬垂手站立",
            self_confidence=0.88,
        ),
        AnnotationItem(
            segment_id="p_000003.s01",
            block_type="narration",
            speaker=None,
            actor="闰土",
            target="水生",
            expression="serious",
            action="look",
            delivery="normal",
            self_confidence=0.90,
        ),
        AnnotationItem(
            segment_id="p_000003.s02",
            block_type="dialogue",
            speaker="闰土",
            target="水生",
            expression="serious",
            action="nod",
            delivery="whisper",
            self_confidence=0.95,
        ),
    ]

    class Reader(FakeClient):
        def complete_structured(self, *, stage, prompt, output_model, sampling=None):
            if stage == "s4_speakers":
                return SimpleNamespace(
                    value=output_model(
                        items=[
                            dict(
                                segment_id="p_000001.s02",
                                role="spoken",
                                speaker_id="char_runtu",
                                evidence_paragraph="p_000003",
                                evidence="闰土轻声说道",
                            )
                        ]
                    )
                )
            if stage == "s4_speaker_check":
                return SimpleNamespace(
                    value=output_model(
                        items=[
                            dict(
                                segment_id="p_000001.s02",
                                role="spoken",
                                speaker_id="char_runtu",
                                basis="exchange",
                                paragraphs=["p_000002", "p_000003"],
                            )
                        ]
                    )
                )
            return super().complete_structured(
                stage=stage, prompt=prompt, output_model=output_model, sampling=sampling
            )

    client = Reader(items)
    doc_anns = annotate_segments(document, entities, llm=client)
    ann_map = {a.segment_id: a for a in doc_anns.annotations}

    # p_000001 早于闰土 first_named_paragraph (p_000003)，应自动填充防剧透覆写名
    s1 = ann_map["p_000001.s02"]
    assert s1.speaker == "char_runtu"
    assert s1.target == "char_narrator_self"
    assert s1.expression == "bitter"
    assert s1.action == "bow"
    assert s1.delivery == "hesitant"
    assert s1.display_name_override == "中年汉子"

    # p_000002 旁白块保留 LLM 输出的 actor / target / expression / action / event_summary
    s2 = ann_map["p_000002.s01"]
    assert s2.block_type == "narration"
    assert s2.actor == "char_runtu"
    assert s2.target == "char_narrator_self"
    assert s2.expression == "awkward"
    assert s2.action == "stand"
    assert s2.event_summary == "闰土恭敬垂手站立"

    # p_000003 真名已揭晓，不再覆写角色显示名，且采用 LLM 标注的 target=水生、delivery=whisper
    s4 = ann_map["p_000003.s02"]
    assert s4.speaker == "char_runtu"
    assert s4.target == "char_shuisheng"
    assert s4.delivery == "whisper"
    assert s4.action == "nod"
    assert s4.display_name_override is None


def test_v5_presence_and_exit_action_normalization() -> None:
    from n2s.core.models_internal import EntityCharacter, EntityTable
    from n2s.llm.prompts import load_prompt
    from n2s.stages.ai.s4_annotate import annotate_segments

    # Verify v5 prompt schema requires 'presence' and renders cleanly
    prompt = load_prompt(
        "s4_annotate",
        "v5",
        work_title="故乡",
        known_names=["杨二嫂", "我"],
        unit_text="[p_000001]\np_000001.s01 [引号] “阿呀呀，你放了道台了！”",
        context_text="",
    )
    assert prompt.json_schema is not None
    seg_props = prompt.json_schema["properties"]["segments"]["items"]
    assert "presence" in seg_props["required"]
    assert seg_props["properties"]["presence"]["enum"] == [
        "on_stage",
        "silhouette",
        "offscreen",
        "exit",
    ]
    assert "with_character" in seg_props["properties"]
    assert "referred_as" in seg_props["properties"]

    document = ingest_text(
        "门外一个尖利的怪声叫道：“阿呀呀，你放了道台了！”\n杨二嫂拿了狗气杀，飞也似地走了。",
        known_names=("杨二嫂",),
    )
    entities = EntityTable(
        characters=[
            EntityCharacter(id="char_narrator_self", display_name="我", is_narrator=True),
            EntityCharacter(id="char_yangersao", display_name="杨二嫂"),
        ]
    )
    items = [
        AnnotationItem(
            segment_id="p_000001.s01",
            block_type="narration",
            actor="杨二嫂",
            expression="surprised",
            action="none",
            presence="offscreen",
            self_confidence=0.9,
        ),
        AnnotationItem(
            segment_id="p_000001.s02",
            block_type="dialogue",
            speaker="杨二嫂",
            target="我",
            expression="happy",
            action="none",
            presence="offscreen",
            delivery="shout",
            self_confidence=0.95,
        ),
        AnnotationItem(
            segment_id="p_000002.s01",
            block_type="narration",
            actor="杨二嫂",
            expression="proud",
            action="leave",
            presence="on_stage",  # Should be normalized to 'exit' because action=='leave'
            event_summary="杨二嫂拿走狗气杀匆忙离开",
            self_confidence=0.93,
        ),
    ]
    doc_anns = annotate_segments(document, entities, llm=FakeClient(items))
    ann_map = {a.segment_id: a for a in doc_anns.annotations}
    assert ann_map["p_000001.s02"].presence == "offscreen"
    assert ann_map["p_000001.s02"].delivery == "shout"
    assert ann_map["p_000002.s01"].action == "leave"
    assert ann_map["p_000002.s01"].presence == "exit"


def test_workspace_s4_keeps_shared_alias_ambiguous_without_explicit_cue() -> None:
    document = ingest_text(
        "周峻说：“先走吧。”\n师兄说：“等等我。”\n“你们去吧。”李川说道。",
        known_names=("周峻", "李川", "师兄"),
    )
    entities = EntityTable(
        characters=[
            EntityCharacter(id="char_zhou", display_name="周峻", aliases=["师兄"]),
            EntityCharacter(id="char_li", display_name="李川", aliases=["师兄"]),
        ],
    )
    scene = ScenePlan(
        scene_key="p_000001",
        chapter_id="ch_0001",
        start_paragraph="p_000001",
        end_paragraph="p_000003",
        title="同行",
        characters_present=["char_zhou", "char_li"],
    )
    quotes = [segment for segment in document.segments if segment.kind == "quote"]
    client = FakeClient(
        [
            AnnotationItem(segment_id=segment.id, block_type="dialogue", speaker="师兄")
            for segment in quotes
        ]
    )

    result = annotate_segments(
        document, entities, llm=client, scene_plans=ScenePlanDocument(scenes=[scene])
    )

    by_id = {ann.segment_id: ann for ann in result.annotations}
    assert [by_id[segment.id].speaker for segment in quotes] == [
        "char_zhou",
        "char_unknown",
        "char_li",
    ]
    assert by_id[quotes[1].id].needs_review
    assert by_id[quotes[1].id].display_name_override == "师兄"
    assert "这些称呼在全书对应多个人物" in client.prompts[0]

    lone_title = ingest_text("师兄说：“等等我。”", known_names=("师兄",))
    chosen = AnnotationItem(
        segment_id=next(segment.id for segment in lone_title.segments if segment.kind == "quote"),
        block_type="dialogue",
        speaker="char_zhou",
    )
    result = annotate_segments(
        lone_title,
        entities,
        llm=FakeClient([chosen]),
        scene_plans=ScenePlanDocument(
            scenes=[scene.model_copy(update={"end_paragraph": "p_000001"})]
        ),
    )
    assert result.annotations[-1].speaker == "char_unknown"
    assert result.annotations[-1].display_name_override == "师兄"


def test_split_quote_is_locked_before_performance_and_cannot_be_reassigned() -> None:
    doc = ingest_text("沈林说：“天要黑了。\n“等天亮再走。\n“路上小心。”", known_names=["沈林"])
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_shen", display_name="沈林"),
            EntityCharacter(id="char_wang", display_name="王珍"),
        ]
    )
    client = FakeClient(
        [
            AnnotationItem(segment_id=s.id, block_type="thought", speaker="王珍")
            for s in doc.segments
        ]
    )
    result = annotate_segments(doc, cast, llm=client)
    assert not client.speaker_prompts
    assert len(client.prompts) == 1
    assert client.prompts[0].count("〈已锁定发言: char_shen 沈林 (spoken)〉") == 3
    first, second, third = result.annotations[1:]
    assert all(
        a.speaker == "char_shen" and a.block_type == "dialogue" for a in (first, second, third)
    )
    assert [a.speaker_anchor for a in (second, third)] == [first.segment_id, second.segment_id]
    assert second.evidence == third.evidence == "continuation"


def test_split_quote_waits_for_one_inferred_identity_and_preserves_uncertainty(monkeypatch):
    from n2s.stages.ai import s4_speakers
    from n2s.stages.ai.dialogue import SpeakerReading

    doc = ingest_text("“天要黑了。\n“等天亮再走。”")
    first, tail = doc.segments
    cast = EntityTable(characters=[EntityCharacter(id="char_shen", display_name="沈林")])
    requested = []

    def read(client, paragraphs, targets, candidates, **kwargs):
        requested.extend(s.id for s in targets)
        head = SpeakerReading(
            segment_id=first.id,
            role="inner",
            speaker_id="char_shen",
            provisional=True,
            evidence_paragraph=first.paragraph_id,
            evidence=first.text,
        )
        return {first.id: head}, []

    monkeypatch.setattr(s4_speakers, "read_speakers", read)
    client = FakeClient(
        [AnnotationItem(segment_id=s.id, block_type="dialogue") for s in doc.segments]
    )
    result = annotate_segments(doc, cast, llm=client)
    assert requested == [first.id]
    assert client.prompts[0].count("〈已锁定发言: char_shen 沈林 (inner)〉") == 2
    assert [a.segment_id for a in result.annotations] == [first.id, tail.id]
    assert all(a.block_type == "thought" and a.needs_review for a in result.annotations)
    assert result.annotations[1].speaker_anchor == first.id


def test_continuation_uses_readable_manual_anchor_even_when_only_tail_is_output() -> None:
    doc = ingest_text("“天要黑了。\n“等天亮再走。”")
    first, tail = doc.segments
    cast = EntityTable(characters=[EntityCharacter(id="char_shen", display_name="沈林")])
    confirmed = {first.id: "char_shen"}
    result = annotate_segments(
        doc, cast, confirmed_speakers=confirmed, output_segment_ids={tail.id}
    )
    assert [(a.segment_id, a.speaker) for a in result.annotations] == [(tail.id, "char_shen")]
    hidden = annotate_segments(
        doc, cast, confirmed_speakers=confirmed, readable_paragraph_ids={tail.paragraph_id}
    )
    assert hidden.annotations[0].speaker == "char_unknown"
    assert hidden.annotations[0].speaker_anchor is None


def test_output_scope_limits_performance_and_repairs_to_requested_segments() -> None:
    doc = ingest_text("天色已晚。\n灯亮了。\n雨停了。")
    first, target, last = doc.segments
    client = FakeClient([AnnotationItem(segment_id=target.id, block_type="narration")])
    issues = []
    result = annotate_segments(
        doc,
        EntityTable(),
        llm=client,
        only_segment_ids={first.id, target.id},
        output_segment_ids={target.id, last.id},
        issues=issues,
    )
    assert not issues
    assert len(client.prompts) == 1
    assert target.id in client.prompts[0].splitlines()
    assert [a.segment_id for a in result.annotations] == [target.id, last.id]


def test_workspace_s4_sends_only_target_windows_and_ignores_unrequested_outputs() -> None:
    document = ingest_text(
        "陆衡正在望窗外。\n“第一处对白！”\n陆衡说完转身。\n"
        "这段隔在两个目标中间。\n窗边光线发暗。\n“第二处对白！”\n王珍皱起眉。\n"
        "第三场独有的书页声。",
        known_names=("陆衡", "王珍"),
    )
    entities = EntityTable(
        characters=[
            EntityCharacter(id="char_lu", display_name="陆衡"),
            EntityCharacter(id="char_wang", display_name="王珍"),
            EntityCharacter(id="char_other", display_name="毫不相关的人物"),
        ]
    )
    scenes = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="one",
                chapter_id="ch_0001",
                start_paragraph="p_000001",
                end_paragraph="p_000007",
                title="同场",
            ),
            ScenePlan(
                scene_key="two",
                chapter_id="ch_0001",
                start_paragraph="p_000008",
                end_paragraph="p_000008",
                title="别处",
            ),
        ]
    )
    quotes = [segment for segment in document.segments if segment.kind == "quote"]
    previous = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=segment.id, actor="char_other", action="bow")
            for segment in document.segments
            if segment.kind == "narration"
        ]
    )
    client = FakeClient(
        [
            AnnotationItem(segment_id=quotes[0].id, block_type="dialogue", speaker="char_lu"),
            AnnotationItem(segment_id=quotes[1].id, block_type="dialogue", speaker="陆衡"),
            AnnotationItem(
                segment_id=previous.annotations[0].segment_id,
                block_type="narration",
                actor="char_lu",
            ),
        ]
    )
    issues = []

    speakers, performance = [], []
    result = annotate_segments(
        document,
        entities,
        llm=client,
        cfg=S4Config(
            context_paragraphs=1,
            concurrency=1,
            on_speakers=lambda done, total: speakers.append((done, total)),
            on_performance=lambda done, total: performance.append((done, total)),
        ),
        scene_plans=scenes,
        only_segment_ids={segment.id for segment in quotes},
        previous=previous,
        issues=issues,
    )

    assert speakers == [(i, len(speakers) - 1) for i in range(len(speakers))] and speakers
    assert performance == [(0, 2), (1, 2), (2, 2)]
    assert client.calls == 2 + len(client.speaker_prompts)
    first, second = client.prompts
    assert "第一处对白" in first and "陆衡说完转身" in first
    assert "第二处对白" in second and "王珍皱起眉" in second
    assert "第二处对白" not in first and "第一处对白" not in second
    assert all("这段隔在两个目标中间" not in prompt for prompt in client.prompts)
    assert all("第三场独有的书页声" not in prompt for prompt in client.prompts)
    assert all("毫不相关的人物" not in prompt for prompt in client.prompts)
    assert client.speaker_prompts
    assert any("这段隔在两个目标中间" in prompt for prompt in client.speaker_prompts)
    assert all(
        "第三场独有的书页声" not in prompt and "毫不相关的人物" not in prompt
        for prompt in client.speaker_prompts
    )
    by_id = {ann.segment_id: ann for ann in result.annotations}
    # Neither target obtained a grounded identity. The staging model cannot fill one in.
    assert by_id[quotes[0].id].speaker == "char_unknown"
    assert by_id[quotes[1].id].speaker == "char_unknown"
    assert [by_id[ann.segment_id] for ann in previous.annotations] == previous.annotations
    assert not any(issue.code == "S4_SEGMENT_MISSING" for issue in issues)


def test_shared_cue_reads_earlier_evidence_without_sending_future_passages() -> None:
    document = ingest_text(
        "周峻曾被师弟们称为师兄。\n师兄说：“随我来。”\n师兄转身认出了李川。",
        known_names=("周峻", "李川", "师兄"),
    )
    prior, current, future = document.paragraphs
    quote = next(segment for segment in document.segments if segment.kind == "quote")
    entities = EntityTable(
        characters=[
            EntityCharacter(
                id="char_zhou", display_name="周峻", aliases=["师兄"], mention_paragraphs=[prior.id]
            ),
            EntityCharacter(
                id="char_li", display_name="李川", aliases=["师兄"], mention_paragraphs=[future.id]
            ),
        ]
    )
    scene = ScenePlan(
        scene_key=current.id,
        chapter_id=current.chapter_id or "ch_0001",
        start_paragraph=current.id,
        end_paragraph=current.id,
        title="再会",
    )
    client = FakeClient(
        [AnnotationItem(segment_id=quote.id, block_type="dialogue", speaker="char_zhou")]
    )
    annotate_segments(
        document,
        entities,
        llm=client,
        scene_plans=ScenePlanDocument(scenes=[scene]),
        only_segment_ids={quote.id},
    )
    assert client.calls == 1 + len(client.speaker_prompts)
    assert "较早的原文线索" in client.prompts[0] and prior.text in client.prompts[0]
    assert future.text not in client.prompts[0]
    assert all(future.text not in prompt for prompt in client.speaker_prompts)


def test_read_conversation_repairs_missing_speaker_and_unlisted_form_without_turn_swapping():
    source = (
        "车站里，检票员拦住钟游。\n"
        "“我来问。”检票员说。\n"
        "“还要几张？”\n钟游翻了翻包，低声回答。\n"
        "“两张。”\n“都是单程。”\n"
        "验票的又问：“你带了证件吗？”"
    )
    document = ingest_text(source, known_names=("钟游", "检票员"))
    turns = [s for s in document.segments if s.kind == "quote"]
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_clerk", display_name="检票员"),
            EntityCharacter(id="char_zhong", display_name="钟游"),
        ]
    )

    class Reader(FakeClient):
        def complete_structured(self, *, stage, prompt, output_model, sampling=None):
            if stage == "s4_speaker_check":
                requested = prompt.user.split("待判片段")[1]
                turn = next(t for t in turns if t.id in requested)
                who = "char_clerk" if turn in (turns[1], turns[4]) else "char_zhong"
                return SimpleNamespace(
                    value=output_model(
                        items=[
                            dict(
                                segment_id=turn.id,
                                role="spoken",
                                speaker_id=who,
                                basis="exchange",
                                paragraphs=[document.paragraphs[0].id, document.paragraphs[3].id],
                            )
                        ]
                    )
                )
            if stage != "s4_speakers":
                return super().complete_structured(
                    stage=stage, prompt=prompt, output_model=output_model, sampling=sampling
                )
            self.speaker_prompts.append(prompt.user)
            requested = prompt.user.split("待判片段")[1]
            assert "检票员拦住钟游" in prompt.user and "char_clerk" in prompt.user
            rows = []
            for turn, who, para, evidence in [
                (turns[1], "char_clerk", 2, "检票员说"),
                (turns[2], "char_zhong", 4, "钟游翻了翻包，低声回答"),
                (turns[3], "char_zhong", 4, "钟游翻了翻包，低声回答"),
                (turns[4], "char_clerk", 7, "验票的又问"),
            ]:
                if turn.id not in requested:
                    continue
                # Exercise an omission and an invalid evidence span in the same response.
                if len(self.speaker_prompts) == 1 and turn == turns[2]:
                    continue
                if len(self.speaker_prompts) == 1 and turn == turns[3]:
                    evidence = "没有出现在原文中"
                if len(self.speaker_prompts) > 1 and turn == turns[1]:
                    evidence, para = "检票员拦住钟游", 1
                rows.append(
                    dict(
                        segment_id=turn.id,
                        role="spoken",
                        speaker_id=who,
                        evidence_paragraph=document.paragraphs[para - 1].id,
                        evidence=evidence,
                    )
                )
            return SimpleNamespace(value=output_model(items=rows))

    reader = Reader(
        [
            AnnotationItem(segment_id=turns[0].id, block_type="dialogue", speaker="检票员"),
            AnnotationItem(segment_id=turns[4].id, block_type="dialogue", speaker="验票的"),
        ]
    )
    notes = []
    result = annotate_segments(
        document, cast, llm=reader, issues=notes, cfg=S4Config(window_paragraphs=2, concurrency=1)
    )
    by_id = {a.segment_id: a for a in result.annotations}
    assert [by_id[t.id].speaker for t in turns] == [
        "char_clerk",
        "char_clerk",
        "char_zhong",
        "char_zhong",
        "char_clerk",
    ]
    retry = reader.speaker_prompts[-1].split("待判片段")[1]
    assert all(t.id in retry for t in turns[1:4])
    assert "漏项" in retry and "摘录无法定位" in retry and "上一段闭合" in retry
    assert not any(note.code == "S4_SPEAKER_MISSING" for note in notes)


def test_consecutive_paragraph_citation_survives_page_break_without_allowing_spliced_words():
    from n2s.stages.ai.dialogue import _Passage

    passage = _Passage({"p1": "林岑答道：", "p2": "“还没有。”", "p3": "她转身。"})
    assert passage.locate("答道：\r\n“还没有。”", "p1") == "p1"
    assert passage.locate("答道：“还没有。”", "p2") == "p1"
    assert passage.locate("答道：她转身。", "p1") is None
    repeated = _Passage({"p1": "他转身。", "p2": "他转身。"})
    assert repeated.locate("他转身。", None) is None
    assert repeated.locate("他转身。", "p2") == "p2"


@pytest.mark.parametrize("external_anchor", [True, False])
def test_repeating_the_line_cannot_confirm_an_unrelated_speaker(external_anchor):
    from n2s.stages.ai.dialogue import read_speakers

    doc = ingest_text("小翎替弟弟数票，老余问她够不够。\n“还差一张。”")
    turn = doc.segments[-1]
    phases = []

    class Reader:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            phases.append(stage)
            if stage == "s4_speaker_check":
                pid = doc.paragraphs[0 if external_anchor else 1].id
                row = dict(
                    segment_id=turn.id,
                    role="spoken",
                    speaker_id="char_ling",
                    basis="exchange",
                    paragraphs=[pid],
                )
            else:
                row = dict(
                    segment_id=turn.id,
                    role="spoken",
                    speaker_id="char_yu",
                    evidence=turn.text,
                    evidence_paragraph=turn.paragraph_id,
                )
            return SimpleNamespace(value=output_model(items=[row]))

    readings, issues = read_speakers(
        Reader(), doc.paragraphs, [turn], {"char_ling": "小翎", "char_yu": "老余"}
    )
    assert phases == ["s4_speakers", "s4_speakers", "s4_speaker_check"]
    assert readings[turn.id].speaker_id == ("char_ling" if external_anchor else None)
    assert bool(issues) == (not external_anchor)


def test_conflicting_named_speakers_get_an_independent_source_check():
    from n2s.stages.ai.dialogue import read_speakers

    doc = ingest_text("辛雨握着合同，陶青问她签好了没有。\n“还没呢。”")
    turn = doc.segments[-1]
    context = doc.paragraphs[0]
    calls = []

    class Reader:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            calls.append(stage)
            row = dict(segment_id=turn.id, role="spoken", speaker_id="char_xin")
            if stage == "s4_speakers":
                row.update(evidence_paragraph=context.id, evidence="陶青问她签好了没有")
            else:
                assert stage == "s4_speaker_check"
                assert "辛雨握着合同" in prompt.user
                row.update(
                    basis="exchange",
                    paragraphs=[context.id, doc.segments[0].id],
                    addressee_id="char_tao",
                )
            return SimpleNamespace(value=output_model(items=[row]))

    readings, notes = read_speakers(
        Reader(),
        doc.paragraphs,
        [turn],
        {"char_xin": "辛雨", "char_tao": "陶青"},
        first_pass={turn.id: "char_tao"},
        segment_paragraphs={s.id: s.paragraph_id for s in doc.segments},
    )
    assert calls == ["s4_speakers", "s4_speaker_check"]
    assert readings[turn.id].speaker_id == "char_xin" and not notes


def test_short_review_carries_over_a_scoped_speaker_and_their_earlier_mention():
    doc = ingest_text("沈宁在码头等船。\n汽笛响了三声。\n风越来越紧。\n她走上跳板。\n“终于到了！”")
    quote = doc.segments[-1]
    cast = EntityTable(characters=[EntityCharacter(id="char_shen", display_name="沈宁")])
    scene = ScenePlan(
        scene_key="dock",
        title="码头",
        chapter_id="ch_0001",
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
    )
    client = FakeClient(
        [AnnotationItem(segment_id=quote.id, block_type="dialogue", speaker="char_shen")]
    )
    annotate_segments(doc, cast, llm=client, scene_plans=ScenePlanDocument(scenes=[scene]))
    assert any(
        "char_shen" in prompt and "沈宁在码头等船" in prompt for prompt in client.speaker_prompts
    )


def test_conflicting_grounded_readings_trigger_a_wider_independent_read():
    from n2s.stages.ai.dialogue import read_speakers

    doc = ingest_text("凌川等她的答复。\n林素把车票放在桌上。\n“我去。”")
    turn = doc.segments[-1]
    cast = {"char_lin": "林素", "char_ling": "凌川"}
    calls = []

    class Reader:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            calls.append(stage)
            if stage == "s4_turn_identity":
                return SimpleNamespace(
                    value=output_model(
                        role="spoken", speaker_id="char_lin", supporting_lines=[1, 2]
                    )
                )
            row = dict(segment_id=turn.id, role="spoken")
            if stage == "s4_speakers":
                row.update(
                    speaker_id="char_lin",
                    evidence="林素把车票放在桌上",
                    evidence_paragraph=doc.paragraphs[1].id,
                )
            else:
                row.update(
                    speaker_id="char_ling",
                    basis="exchange",
                    paragraphs=[doc.paragraphs[0].id],
                    addressee_id="char_lin",
                )
            return SimpleNamespace(value=output_model(items=[row]))

    readings, _ = read_speakers(
        Reader(),
        doc.paragraphs,
        [turn],
        cast,
        first_pass={turn.id: "char_ling"},
        nearby=doc.segments,
    )
    assert calls == ["s4_speakers", "s4_speaker_check", "s4_turn_identity"]
    assert readings[turn.id].speaker_id == "char_lin"


def test_pronoun_does_not_replace_a_known_dialogue_nameplate():
    doc = ingest_text("“我听到了。”许岚说，她又点点头。", known_names=("许岚",))
    quote = next(s for s in doc.segments if s.kind == "quote")
    cast = EntityTable(characters=[EntityCharacter(id="char_xu", display_name="许岚")])
    client = FakeClient(
        [
            AnnotationItem(
                segment_id=quote.id, block_type="dialogue", speaker="许岚", referred_as="她"
            )
        ]
    )
    ann = next(
        a for a in annotate_segments(doc, cast, llm=client).annotations if a.segment_id == quote.id
    )
    assert ann.speaker == "char_xu" and ann.display_name_override is None


def test_recovery_uses_source_line_numbers_without_passing_a_previous_answer():
    from n2s.stages.ai.dialogue import _reread_turn

    doc = ingest_text("余音给站长递了名册。\n站长让她数一数。\n“还有八个。”")
    target = doc.segments[-1]

    class Reader:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            assert stage == "s4_turn_identity"
            assert "站长让她数一数" in prompt.user and "还有八个" in prompt.user
            return SimpleNamespace(
                value=output_model(role="spoken", speaker_id="char_yu", supporting_lines=[1, 2])
            )

    result = _reread_turn(Reader(), target, doc.segments, {"char_yu": "余音", "char_chief": "站长"})
    assert result.speaker_id == "char_yu" and "让她数一数" in result.evidence


def test_reporting_clause_can_be_verified_when_the_model_reordered_the_quote():
    from n2s.stages.ai.dialogue import _local_reporting_clause

    doc = ingest_text("“还有？”蒋鸣轻声说，“还有一把。”", known_names=("蒋鸣",))
    turn = doc.segments[0]
    assert (
        _local_reporting_clause(turn, "蒋鸣轻声说，“还有？”", doc.segments, "蒋鸣")
        == "蒋鸣轻声说，"
    )
    assert _local_reporting_clause(turn, "蒋鸣轻声说，“还有？”", doc.segments, "罗丹") is None
    reply = ingest_text("“还有？”蒋鸣回答：“还有一把。”", known_names=("蒋鸣",))
    assert (
        _local_reporting_clause(reply.segments[0], "蒋鸣回答：“还有？”", reply.segments, "蒋鸣")
        is None
    )
