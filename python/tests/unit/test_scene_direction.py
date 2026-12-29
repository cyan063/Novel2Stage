"""Whole-scene choices should survive assembly on the original block anchors."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from n2s.core.entrance import EntrancePhase
from n2s.core.models import (
    ChoiceBlock,
    ChoiceOption,
    CommandBlock,
    DialogueBlock,
    EffectBlock,
    NarrationBlock,
    SourceRef,
)
from n2s.core.models_internal import (
    DirectedBeat,
    DirectedChoiceIntent,
    DirectedEntrance,
    DirectedItemPopupIntent,
    DirectedPerformance,
    DirectedSfxIntent,
    EntityCharacter,
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirection,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    StageEvent,
)
from n2s.core.performance import block_performances
from n2s.core.replay import replay_to_block
from n2s.core.stage_adaptation import reconstruct_verbatim_text
from n2s.core.vocab import load_vocab
from n2s.ingest import ingest, ingest_text
from n2s.ingest.config import IngestConfig
from n2s.llm import ContextOverflow, LLMClient
from n2s.pipeline.runner import build_chapter_selection, init_workspace
from n2s.player.runner import PlayerRunner
from n2s.stages.ai.direction_pacing import _pace_chapters
from n2s.stages.ai.s6_direction import (
    LLMDirectionResponse,
    LLMSfxItem,
    direct_scenes,
    postprocess_scene_direction,
)
from n2s.stages.det.reading import mark_reading_direction, source_beat_spans
from n2s.stages.det.s8_assemble import assemble_package


@pytest.mark.parametrize(
    ("start", "hold", "finish", "gesture"),
    [
        ("小夏从右门走进来", "停住脚往门外看", "才走到桌边", "轻轻摇了摇头"),
        ("小夏从右侧钻过门帘", "鞋尖钉在原处，脸却朝着来路", "片刻后才到案前", "下巴小幅摆向两侧"),
    ],
)
def test_entrance_timing_reaches_package_and_preserves_the_empty_shot(
    tmp_path: Path, start, hold, finish, gesture
):
    doc = ingest_text(f"天色已暗。{start}，{hold}，{finish}。\n小夏{gesture}。")
    entry, reaction = doc.segments
    plan = ScenePlan(
        scene_key="room",
        title="夜",
        chapter_id=doc.chapters[0].id,
        start_paragraph=entry.paragraph_id,
        end_paragraph=reaction.paragraph_id,
        characters_present=["xia"],
    )
    plans = ScenePlanDocument(scenes=[plan])
    cast = EntityTable(characters=[EntityCharacter(id="xia", display_name="小夏")])
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=entry.id,
                actor="xia",
                action="enter",
                stage_from_events=True,
                staging_events=[
                    StageEvent(
                        kind="enter",
                        subjects=["xia"],
                        origin="right",
                        entry_expression="afraid",
                        at_sentence=1,
                        evidence_text=start,
                        phases=[
                            EntrancePhase(kind="travel", evidence_text=start, facing="toward_goal"),
                            EntrancePhase(kind="hold", evidence_text=hold, facing="toward_entry"),
                            EntrancePhase(
                                kind="travel", evidence_text=finish, facing="toward_goal"
                            ),
                        ],
                    )
                ],
            ),
            SegmentAnnotation(
                segment_id=reaction.id,
                actor="xia",
                action="shake_head",
                action_evidence=gesture,
                action_intensity="restrained",
            ),
        ]
    )
    timing = DirectedEntrance.model_validate(
        {
            "at_segment": entry.id,
            "at_sentence": 1,
            "actor": "xia",
            "steps": [{"progress": 1, "duration_ms": 900}],
        }
    )
    llm = Mock(spec=LLMClient)
    llm.complete_structured.return_value = SimpleNamespace(
        value=LLMDirectionResponse(entrances=[timing, timing.model_copy(update={"at_sentence": 0})])
    )
    issues = []
    directed = direct_scenes(doc, cast, plans, annotations, llm=llm, issues=issues)
    assert "只能从 at_sentence=1 这一句" in llm.complete_structured.call_args.kwargs["prompt"].user
    assert any(issue.code == "S6_ENTRANCE" for issue in issues)
    pkg = assemble_package(doc, cast, plans, annotations, tmp_path / "book", direction_doc=directed)
    blocks = pkg.scenes["sc_0001"].blocks
    show = next(b for b in blocks if isinstance(b, CommandBlock) and b.command == "show")
    assert next(
        i for i, b in enumerate(blocks) if getattr(b, "text", "") == "天色已暗。"
    ) < blocks.index(show)
    motion = show.extensions["n2s.entrance"]
    assert show.expression == "afraid"
    assert motion["origin"] == "right" and [s["progress"] for s in motion["steps"]] == [0.5, 0.5, 1]
    assert [s["facing"] for s in motion["steps"]] == ["left", "right", "left"]
    assert show.transition.duration == sum(s["duration_ms"] for s in motion["steps"]) / 1000
    assert all(getattr(b, "action", None) != "enter" for b in blocks)
    cue = directed.scenes[0].performances[0]
    assert (cue.after_text, cue.steps[0].action, cue.steps[0].intensity) == (
        gesture,
        "shake_head",
        "restrained",
    )


def test_fullscreen_narration_requires_a_directed_line_and_spares_the_stage(tmp_path: Path):
    doc = ingest_text("风雪交加！\n“快！”\n他推开门。\n钟响了。自此，北境再无王旗。\n天亮了。")
    opening, quote, action, turn, ending = doc.segments
    plan = ScenePlan(
        scene_key="winter",
        title="冬夜",
        chapter_id=doc.chapters[0].id,
        start_paragraph=opening.paragraph_id,
        end_paragraph=ending.paragraph_id,
    )
    plans = ScenePlanDocument(scenes=[plan])
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=quote.id, block_type="dialogue", speaker="char_unknown"),
            SegmentAnnotation(segment_id=action.id, action="enter"),
        ]
    )
    centered = DirectedBeat(at_segment=turn.id, at_sentence=1, kind="center")
    llm = Mock(spec=LLMClient)
    llm.complete_structured.return_value = SimpleNamespace(
        value=LLMDirectionResponse(
            beats=[
                DirectedBeat(at_segment=quote.id, kind="center"),
                DirectedBeat(at_segment=action.id, kind="center"),
                centered,
                DirectedBeat(at_segment=ending.id, kind="center"),
            ]
        )
    )
    direction = direct_scenes(doc, EntityTable(), plans, anns, llm=llm)
    assert direction.scenes[0].beats == [centered]
    pkg = assemble_package(doc, EntityTable(), plans, anns, tmp_path, direction_doc=direction)
    lines = [b for b in next(iter(pkg.scenes.values())).blocks if isinstance(b, NarrationBlock)]
    assert [b.text for b in lines if b.layout == "center"] == ["自此，北境再无王旗。"]
    assert lines[0].text == opening.text and lines[-1].text == ending.text


def test_stillness_only_suppresses_the_named_actors_motion_at_that_phrase():
    doc = ingest_text("她本想猛地摇头，却硬生生忍住了。对面的人轻轻摇了摇头。她最后也点了头。")
    seg = doc.segments[0]
    still = "她本想猛地摇头，却硬生生忍住了"
    cues = [
        DirectedPerformance.model_validate(
            dict(
                at_segment=seg.id,
                actor=actor,
                after_text=anchor,
                steps=[dict(action=action, intensity=strength)],
            )
        )
        for actor, anchor, action, strength in [
            ("a", still + "。", "shake_head", "strong"),
            ("b", still, "step_back", "normal"),
            ("b", "轻轻摇了摇头", "shake_head", "normal"),
            ("a", "最后也点了头", "nod", "strong"),
        ]
    ]
    plan = ScenePlan(
        scene_key="s",
        title="场",
        chapter_id=doc.chapters[0].id,
        start_paragraph=seg.paragraph_id,
        end_paragraph=seg.paragraph_id,
    )
    out = postprocess_scene_direction(
        SceneDirection(scene_key="s", performances=cues),
        plan,
        doc.segments,
        {"a", "b"},
        annotations={
            seg.id: SegmentAnnotation(segment_id=seg.id, actor="a", stillness_evidence=still)
        },
    )
    assert out.performances == cues[1:]
    blank = postprocess_scene_direction(
        SceneDirection(scene_key="s"),
        plan,
        doc.segments,
        {"a", "b"},
        annotations={seg.id: SegmentAnnotation(segment_id=seg.id, actor="a")},
    )
    assert not blank.performances


def test_evidenced_director_route_uses_actual_entry_side_and_authored_timing():
    route = DirectedEntrance.model_validate(
        {
            "at_segment": "s",
            "at_sentence": 0,
            "actor": "xia",
            "route": [
                {
                    "kind": "travel",
                    "evidence_text": "帘子掠过肩头",
                    "progress": 0.35,
                    "arrival": "slow",
                    "duration_ms": 510,
                },
                {
                    "kind": "hold",
                    "evidence_text": "鞋底粘在地上",
                    "duration_ms": 270,
                    "arrival": "pass",
                    "facing": "toward_entry",
                },
                {
                    "kind": "travel",
                    "evidence_text": "落座",
                    "duration_ms": 690,
                    "arrival": "stop",
                    "facing": "toward_goal",
                },
            ],
        }
    )
    text = "帘子掠过肩头，鞋底粘在地上，好一会儿才落座。"
    right = route.timed_steps(text, "right")
    assert [s.arrival for s in right] == ["slow", None, "stop"]
    assert [(s.progress, s.duration_ms, s.facing) for s in right] == [
        (0.35, 510, None),
        (0.35, 270, "right"),
        (1, 690, "left"),
    ]
    assert [s.facing for s in route.timed_steps(text, "left")] == [None, "left", "right"]
    with pytest.raises(ValueError, match="按顺序"):
        route.timed_steps("鞋底粘在地上，帘子掠过肩头，最后才落座。", "left")

    # A real director response used 100% for both moves. Keep its witnessed
    # pause and turn even if its optional distances and total time conflict.
    for phase in route.route:
        phase.duration_ms = 1800
        phase.progress = 1 if phase.kind == "travel" else 0
    steps = route.timed_steps(text, "right")
    assert [(s.progress, s.facing) for s in steps] == [(0.5, None), (0.5, "right"), (1, "left")]
    assert 3498 <= sum(s.duration_ms for s in steps) <= 3500


def test_model_can_stage_a_complete_reply_lead_without_losing_the_source(tmp_path: Path):
    doc = ingest_text("“还要辩吗？”她低下头：“先算账吧。”")
    taunt, lead, reply = doc.segments
    cast = EntityTable(characters=[EntityCharacter(id=k, display_name=k) for k in ("a", "b")])
    plan = ScenePlan(
        scene_key="shop",
        chapter_id=doc.chapters[0].id,
        title="算账",
        start_paragraph=lead.paragraph_id,
        end_paragraph=reply.paragraph_id,
        characters_present=["a", "b"],
    )
    plans = ScenePlanDocument(scenes=[plan])
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=taunt.id, block_type="dialogue", speaker="a", target="b"),
            SegmentAnnotation(segment_id=lead.id, block_type="narration", actor="b"),
            SegmentAnnotation(segment_id=reply.id, block_type="dialogue", speaker="b"),
        ]
    )
    proposal = DirectedPerformance.model_validate(
        {
            "at_segment": lead.id,
            "actor": "b",
            "after_text": lead.text,
            "stage_only": True,
            "steps": [{"action": "bow", "hold_ms": 650}],
        }
    )
    llm = Mock(spec=LLMClient)
    llm.complete_structured.return_value = SimpleNamespace(
        value=LLMDirectionResponse(
            performances=[proposal],
            beats=[DirectedBeat(at_segment=reply.id, kind="accent", pause_sec=1)],
        )
    )
    direction = direct_scenes(doc, cast, plans, annotations, llm=llm)

    def blocks(mode):
        pkg = assemble_package(
            doc,
            cast,
            plans,
            annotations,
            tmp_path / mode,
            direction_doc=direction,
            adaptation_mode=mode,
        )
        return next(iter(pkg.scenes.values())).blocks

    stage = blocks("stage_condensed")
    shot = next(
        b
        for b in stage
        if isinstance(b, CommandBlock) and "n2s.stage_pause" in b.extensions and b.command == "act"
    )
    assert (shot.action, shot.character, shot.extensions["n2s.stage_pause"]) == ("bow", "b", 0.65)
    line = stage[stage.index(shot) + 1]
    assert line.text == reply.text and line.extensions["n2s.verbatim_lead"] == lead.text
    assert not any(isinstance(b, CommandBlock) and b.command == "wait" for b in stage)
    assert any(isinstance(b, NarrationBlock) and b.text == lead.text for b in blocks("faithful"))


def test_phrase_performance_survives_model_assembly_edits_and_replay(tmp_path: Path):
    doc = ingest_text("“" + "一桌好酒，" * 26 + "🍶记你账上。”\n“那就这么办。”")
    spoken, reply = doc.segments
    cast = EntityTable(characters=[EntityCharacter(id=n, display_name=n) for n in ("a", "b")])
    plan = ScenePlan(
        scene_key="inn",
        chapter_id=doc.chapters[0].id,
        title="酒钱",
        start_paragraph=spoken.paragraph_id,
        end_paragraph=reply.paragraph_id,
        characters_present=["a", "b"],
    )
    plans = ScenePlanDocument(scenes=[plan])
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=spoken.id,
                block_type="dialogue",
                speaker="a",
                target="b",
                expression="happy",
                action="nod",
                staging_events=[StageEvent(kind="place", subjects=["a", "b"])],
            ),
            SegmentAnnotation(
                segment_id=reply.id,
                block_type="dialogue",
                speaker="b",
                target="a",
                expression="neutral",
            ),
        ]
    )
    listener = DirectedPerformance.model_validate(
        {
            "at_segment": spoken.id,
            "actor": "b",
            "after_text": "你账上",
            "steps": [
                {"expression": "happy", "action": "nod", "hold_ms": 350},
                {"expression": "neutral", "hold_ms": 650},
                {"expression": "happy"},
            ],
        }
    )
    own = listener.model_copy(update={"actor": "a"})
    ambiguous = own.model_copy(update={"after_text": "好酒"})
    llm = Mock(spec=LLMClient)
    llm.complete_structured.return_value = SimpleNamespace(
        value=LLMDirectionResponse(performances=[own, listener, ambiguous])
    )
    issues = []
    direction = direct_scenes(doc, cast, plans, annotations, llm=llm, issues=issues)
    assert "🍶记你账上" in llm.complete_structured.call_args.kwargs["prompt"].user
    assert direction.scenes[0].performances == [own, listener]
    assert [issue.code for issue in issues] == ["S6_PERFORMANCE"]

    def build(name):
        return assemble_package(
            doc, cast, plans, annotations, tmp_path / name, direction_doc=direction, issues=issues
        )

    pkg = build("original")
    scene = next(iter(pkg.scenes.values()))
    first, second = [b for b in scene.blocks if isinstance(b, DialogueBlock)]
    cues = first.extensions["n2s.direction"]["performances"]
    assert [c["actor"] for c in cues] == ["a", "b"]
    assert cues[0]["after_chars"] == spoken.text.index("你账上") + 3
    assert cues[1]["steps"] == [s.model_dump(exclude_defaults=True) for s in listener.steps]
    assert first.text == spoken.text and first.expression is None and first.action is None
    assert not any(
        isinstance(b, CommandBlock)
        and b.character == "a"
        and (b.expression == "happy" or b.action == "nod")
        for b in scene.blocks[: scene.blocks.index(first)]
    )
    assert "happy" in next(c for c in pkg.characters if c.id == "b").asset_ids
    assert replay_to_block(pkg, scene.id, second.id).stage.on_stage["b"].expression == "happy"
    runner = PlayerRunner(pkg)
    trace = runner.autoplay()
    assert runner.stage.on_stage["b"].expression == "happy"
    assert next(e for e in trace if e.get("block_id") == first.id)["performances"] == cues

    annotations.annotations[0].edited_text = "账房先生说，记你账上。"
    edited = next(iter(build("edit").scenes.values()))
    line = next(b for b in edited.blocks if isinstance(b, DialogueBlock))
    assert reconstruct_verbatim_text(line) == spoken.text
    assert line.extensions["n2s.direction"]["performances"][0]["after_chars"] == 10
    annotations.annotations[0].edited_text = "此桌免单。"
    removed = next(iter(build("removed").scenes.values()))
    line = next(b for b in removed.blocks if isinstance(b, DialogueBlock))
    assert "performances" not in line.extensions.get("n2s.direction", {})
    assert (line.expression, line.action) == ("happy", "nod")
    assert sum(i.code == "S8_PERFORMANCE" for i in issues) == 2

    # StoryPackage overlays may move the same phrase without recompiling S6/S8.
    errors = []
    live = block_performances("🍶记你账上", first.extensions, {"a", "b"}, load_vocab(), errors)
    assert [c.after_chars for c in live] == [5, 5] and errors == []
    assert not block_performances(
        "你账上你账上", first.extensions, {"a", "b"}, load_vocab(), errors
    )
    assert len(errors) == 2

    annotations.annotations[0].edited_text = None
    annotations.annotations[0].action = "turn_away"
    turned = own.model_copy(deep=True)
    turned.steps[0].action = "turn_away"
    direction.scenes[0].performances = [turned]
    turning = build("turn")
    turned_scene = next(iter(turning.scenes.values()))
    initial = next(b for b in scene.blocks if isinstance(b, CommandBlock) and b.character == "a")
    before = next(b for b in turned_scene.blocks if b.id == initial.id)
    assert before.facing == initial.facing
    pose = replay_to_block(turning, turned_scene.id, first.id).stage.on_stage["a"]
    assert pose.facing != before.facing


def test_split_phrase_and_repeated_word_bind_to_canonical_branch(tmp_path: Path):
    doc = ingest_text("有客敲门。再敲门。")
    seg = doc.segments[0]
    plan = ScenePlan(
        scene_key=seg.paragraph_id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=seg.paragraph_id,
        end_paragraph=seg.paragraph_id,
        title="听门",
    )
    cast = EntityTable(characters=[EntityCharacter(id="a", display_name="客")])
    plans = ScenePlanDocument(scenes=[plan])
    anns = SceneAnnotationsDocument()
    direction = direct_scenes(doc, cast, plans, anns)
    scene = direction.scenes[0]
    scene.beats = [DirectedBeat(at_segment=seg.id, at_sentence=0, kind="accent")]
    cue = DirectedPerformance.model_validate(
        {"at_segment": seg.id, "after_text": "门。再", "actor": "a", "steps": [{"action": "nod"}]}
    )
    scene.performances = [cue, cue.model_copy(update={"after_text": "敲门", "occurrence": 2})]
    scene.choices = [
        DirectedChoiceIntent(
            id="door",
            at_segment=seg.id,
            replace_segment=True,
            options=[ChoiceOption(id="skip", text="不理会")],
        )
    ]
    pkg = assemble_package(doc, cast, plans, anns, tmp_path, direction_doc=direction)
    choice = next(b for b in next(iter(pkg.scenes.values())).blocks if isinstance(b, ChoiceBlock))
    lines = [b for b in choice.options[0].blocks if isinstance(b, NarrationBlock)]
    assert "".join(b.text for b in lines) == seg.text
    assert "performances" not in lines[0].extensions.get("n2s.direction", {})
    cues = lines[1].extensions["n2s.direction"]["performances"]
    assert [(c["after_text"], c["after_chars"]) for c in cues] == [("再", 1), ("敲门", 3)]
    assert not choice.options[1].blocks


def test_compiled_beats_preserve_source_and_highlight_the_listeners_response(tmp_path: Path):
    doc = ingest_text(
        "山下有座小屋。门前有棵树。树下放着信。纸面早已发黄。封口还完整。"
        "\n“你见过这封信吗？”\n她一言不发地点了点头。"
    )
    opening, spoken, reaction = doc.segments
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_a", display_name="甲"),
            EntityCharacter(id="char_b", display_name="乙"),
        ]
    )
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=opening.paragraph_id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=opening.paragraph_id,
                end_paragraph=reaction.paragraph_id,
                title="山中来信",
                characters_present=["char_a", "char_b"],
            )
        ]
    )
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=spoken.id,
                block_type="dialogue",
                speaker="char_a",
                target="char_b",
                staging_events=[StageEvent(kind="place", subjects=["char_a", "char_b"])],
            ),
            SegmentAnnotation(segment_id=reaction.id, actor="char_b", action="nod"),
        ]
    )
    direction = direct_scenes(doc, cast, plans, annotations)
    assert direction.scenes[0].beats == [DirectedBeat(at_segment=spoken.id, kind="listener")]
    direction.scenes[0].beats.append(
        DirectedBeat(at_segment=opening.id, at_sentence=2, kind="accent")
    )
    pkg = assemble_package(
        doc, cast, plans, annotations, tmp_path / "before", direction_doc=direction
    )
    blocks = next(iter(pkg.scenes.values())).blocks
    prose = [
        b
        for b in blocks
        if isinstance(b, NarrationBlock) and b.source_refs[0].segment == opening.id
    ]
    assert "".join(b.text for b in prose) == opening.text
    assert [b.extensions.get("n2s.direction") for b in prose] == [
        None,
        {"join_previous": prose[0].id},
        None,
        None,
        {"join_previous": prose[3].id},
    ]
    dialogue = next(b for b in blocks if isinstance(b, DialogueBlock))
    assert dialogue.extensions["n2s.direction"] == {"focus": "char_b"}
    branch_direction = direction.model_copy(deep=True)
    branch_direction.scenes[0].choices = [
        DirectedChoiceIntent(
            id="question",
            at_segment=spoken.id,
            replace_segment=True,
            options=[ChoiceOption(id="pass", text="略过", lineage="derived")],
        )
    ]
    branched = assemble_package(
        doc,
        cast,
        plans,
        annotations,
        tmp_path / "choice",
        direction_doc=branch_direction,
    )
    fork = next(
        b for b in next(iter(branched.scenes.values())).blocks if isinstance(b, ChoiceBlock)
    )
    line = next(b for b in fork.options[0].blocks if isinstance(b, DialogueBlock))
    assert line.id == dialogue.id and line.extensions["n2s.direction"] == {"focus": "char_b"}

    # A listener whose identity is revealed later may not be singled out.
    cast.characters[1].first_named_segment_id = reaction.id
    cast.characters[1].first_named_paragraph = reaction.paragraph_id
    guarded = assemble_package(
        doc, cast, plans, annotations, tmp_path / "after", direction_doc=direction
    )
    guarded_blocks = next(iter(guarded.scenes.values())).blocks
    assert [b.id for b in guarded_blocks if isinstance(b, NarrationBlock)] == [
        b.id for b in blocks if isinstance(b, NarrationBlock)
    ]
    assert not next(b for b in guarded_blocks if isinstance(b, DialogueBlock)).extensions.get(
        "n2s.direction"
    )


def test_sentence_audio_positions_are_validated_and_break_reading_groups(tmp_path: Path):
    doc = ingest_text("灯光照进屋里。谁也没有动。乐声戛然而止。有人敲门。")
    seg = doc.segments[0]
    plan = ScenePlan(
        scene_key=seg.paragraph_id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=seg.paragraph_id,
        end_paragraph=seg.paragraph_id,
        title="等待",
    )
    plans = ScenePlanDocument(scenes=[plan])
    annotations = SceneAnnotationsDocument()
    direction = direct_scenes(doc, EntityTable(), plans, annotations)
    scene = direction.scenes[0]
    assert [(cue.action, cue.at_sentence) for cue in scene.music_cues] == [("stop", 2)]
    assert [(sfx.tag, sfx.at_sentence) for sfx in scene.sfx] == [("door_knock", 3)]
    scene.sfx += [
        scene.sfx[0],
        DirectedSfxIntent(tag="door_knock", at_segment=seg.id, at_sentence=10),
    ]
    scene = postprocess_scene_direction(scene, plan, [seg], set())
    assert len(scene.sfx) == 1
    direction.scenes = [scene]
    pkg = assemble_package(
        doc, EntityTable(), plans, annotations, tmp_path, direction_doc=direction
    )
    blocks = next(iter(pkg.scenes.values())).blocks
    silent = next(
        i
        for i, b in enumerate(blocks)
        if isinstance(b, CommandBlock) and b.command == "music" and b.action == "stop"
    )
    assert blocks[silent + 1].text == "乐声戛然而止。"
    assert "n2s.direction" not in blocks[silent + 1].extensions


def test_quoted_noun_stays_in_sentence_before_later_staging_cue(tmp_path: Path):
    from n2s.core.models_internal import StagedScenePlan, StagedScenesDocument

    doc = ingest_text("他把此地称为“渡口”，碑上也这样写。风忽然停了。\n“嗯。”")
    lead, name, tail, reply = doc.segments
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=lead.paragraph_id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=lead.paragraph_id,
                end_paragraph=reply.paragraph_id,
                title="渡口",
            )
        ]
    )
    anns = SceneAnnotationsDocument(annotations=[SegmentAnnotation(segment_id=name.id)])
    stage = StagedScenesDocument(
        scenes=[
            StagedScenePlan(
                scene_key=lead.paragraph_id,
                commands_by_sentence={
                    lead.id: {},
                    tail.id: {1: [CommandBlock(id="wind", command="wait", duration=0.4)]},
                },
            )
        ]
    )
    pkg = assemble_package(doc, EntityTable(), plans, anns, tmp_path, staged_doc=stage)
    blocks = next(iter(pkg.scenes.values())).blocks
    pages = [b.text for b in blocks if isinstance(b, (NarrationBlock, DialogueBlock))]
    assert pages == ["他把此地称为“渡口”，碑上也这样写。", "风忽然停了。", "“嗯。”"]
    wait = next(i for i, b in enumerate(blocks) if isinstance(b, CommandBlock) and b.id == "wind")
    assert blocks[wait - 1].text == pages[0] and blocks[wait + 1].text == pages[1]


def test_nickname_shares_the_actors_entrance_and_performance_page():
    from n2s.stages.det.reading import repair_quote_seams

    doc = ingest_text("“小北”走出来，点头。")
    name, tail = doc.segments
    left, right = [
        NarrationBlock(
            id=seg.id,
            text=seg.text,
            source_refs=[
                SourceRef(segment=seg.id, char_start=seg.char_start, char_end=seg.char_end)
            ],
        )
        for seg in doc.segments
    ]
    right.actor = "char_bei"
    cue = {"after_text": "点头", "after_chars": tail.text.index("点头") + 2}
    right.extensions = {"n2s.direction": {"performances": [cue]}}
    show = CommandBlock(id="show", command="show", character=right.actor, from_position="SR")
    sound = CommandBlock(id="step", command="sfx", asset="sfx.footsteps")
    annotations = {name.id: SegmentAnnotation(segment_id=name.id, evidence="quoted_mention")}
    beat = DirectedBeat(at_segment=tail.id, kind="accent")
    blocks = repair_quote_seams(
        [left, show, sound, right],
        doc.segments,
        annotations,
        {tail.char_start: (tail.char_end, beat)},
        120,
    )
    assert blocks == [left, show, sound, right]
    assert left.text + right.text == doc.text and right.source_refs[0].char_start == tail.char_start
    assert right.extensions["n2s.direction"]["sentence_join"] == {
        "previous": left.id,
        "after_chars": len(left.text),
        "commands": [show.id, sound.id],
    }
    assert len(left.text) + cue["after_chars"] == doc.text.index("点头") + 2


@pytest.mark.parametrize("command", ["show", "expression"])
def test_inline_sound_stays_with_both_halves_of_the_sentence(command):
    from n2s.stages.det.reading import repair_quote_seams

    doc = ingest_text("他听见“哒”一声，抬头。")
    _, sound, tail = doc.segments
    left, term, right = [
        NarrationBlock(
            id=s.id,
            text=s.text,
            source_refs=[SourceRef(segment=s.id, char_start=s.char_start, char_end=s.char_end)],
        )
        for s in doc.segments
    ]
    right.actor = "char_guest"
    cue = {"after_text": "抬头", "after_chars": tail.text.index("抬头") + 2}
    right.extensions = {"n2s.direction": {"performances": [cue]}}
    show = CommandBlock(id=command, command=command, character=right.actor)
    blocks = repair_quote_seams(
        [left, term, show, right],
        doc.segments,
        {sound.id: SegmentAnnotation(segment_id=sound.id, evidence="quoted_mention")},
        {},
        120,
    )
    assert blocks == [left, show, right]
    assert left.text + right.text == doc.text and right.source_refs[0].char_start == tail.char_start
    assert right.extensions["n2s.direction"]["sentence_join"] == {
        "previous": left.id,
        "after_chars": len(left.text),
        "commands": [show.id],
    }
    assert len(left.text) + cue["after_chars"] == doc.text.index("抬头") + 2


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        ("星图将🛰标为“赤纬”后，领航员退回舱内。", False),
        ("榜上添了“青衣”二字，老班主转入后台。", False),
        ("领航员喊道：“赤纬！”副手退回舱内。", True),
    ],
)
def test_only_narrated_quotes_bridge_staging_at_their_source_offset(tmp_path, text, spoken):
    from n2s.core.models_internal import StagedScenePlan, StagedScenesDocument

    doc = ingest_text(text)
    lead, name, tail = doc.segments
    cast = EntityTable(characters=[EntityCharacter(id=cid, display_name=cid) for cid in ("a", "b")])
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=lead.paragraph_id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=lead.paragraph_id,
                end_paragraph=tail.paragraph_id,
                title="交接",
                characters_present=["a", "b"],
            )
        ]
    )
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=lead.id, actor="a"),
            SegmentAnnotation(
                segment_id=name.id,
                block_type="dialogue" if spoken else "narration",
                speaker="a" if spoken else None,
            ),
            SegmentAnnotation(segment_id=tail.id, actor="b"),
        ]
    )
    stage = StagedScenesDocument(
        scenes=[
            StagedScenePlan(
                scene_key=lead.paragraph_id,
                commands_after_segment={
                    name.id: [CommandBlock(id="out", command="hide", character="a")]
                },
                commands_by_segment={
                    tail.id: [
                        CommandBlock(id="step", command="move", character="b", to_position="L")
                    ]
                },
            )
        ]
    )
    pkg = assemble_package(doc, cast, plans, annotations, tmp_path, staged_doc=stage)
    blocks = next(iter(pkg.scenes.values())).blocks
    assert "".join(map(reconstruct_verbatim_text, blocks)) == doc.text
    i = next(i for i, b in enumerate(blocks) if b.id == "out")
    left, hide, move, right = blocks[i - 1 : i + 3]
    assert (hide.id, move.id) == ("out", "step")
    assert right.text == tail.text and right.actor == "b"
    join = right.extensions.get("n2s.direction", {}).get("sentence_join")
    if spoken:
        assert isinstance(left, DialogueBlock) and join is None
    else:
        assert isinstance(left, NarrationBlock)
        assert join == {
            "previous": left.id,
            "commands": ["out", "step"],
            "after_chars": len(left.text),
        }
        assert left.source_refs[0].char_start + join["after_chars"] == tail.char_start


@pytest.mark.parametrize(
    ("lead", "tail", "limit", "expected"),
    [
        ("批注（别本[甲]。", "乙本存疑）到此为止。", 120, True),
        ("批注（别本[甲]。", "乙本存疑。", 120, False),
        ("批注（别本[甲]。", "乙本存疑）到此为止。", 12, False),
        ("批注（别本[甲]）。", "乙本存疑。", 120, False),
    ],
)
def test_matched_parentheses_can_span_an_internal_stop(lead, tail, limit, expected):
    from n2s.stages.det.reading import repair_quote_seams

    doc = ingest_text(lead + tail)
    seg = doc.segments[0]
    left, right = [
        NarrationBlock(
            id=f"part{i}",
            text=text,
            source_refs=[SourceRef(segment=seg.id, char_start=i, char_end=i + len(text))],
        )
        for i, text in [(0, lead), (len(lead), tail)]
    ]
    flash = EffectBlock(id="flash", effect="flash", action="trigger")
    blocks = repair_quote_seams([left, flash, right], doc.segments, {}, {}, limit)
    assert blocks == [left, flash, right]
    join = right.extensions.get("n2s.direction", {}).get("sentence_join")
    assert join == (
        {"previous": left.id, "commands": [flash.id], "after_chars": len(lead)}
        if expected
        else None
    )


def test_quote_page_merge_reanchors_a_repeated_performance_phrase():
    from n2s.stages.det.reading import repair_quote_seams

    doc = ingest_text("灯上刻着“北门”，他指了指北门。")
    lead, name, tail = doc.segments
    left = NarrationBlock(
        id="left",
        text=lead.text + name.text,
        source_refs=[
            SourceRef(segment=lead.id, char_start=lead.char_start, char_end=name.char_end)
        ],
    )
    right = NarrationBlock(
        id="right",
        text=tail.text,
        source_refs=[
            SourceRef(segment=tail.id, char_start=tail.char_start, char_end=tail.char_end)
        ],
        extensions={
            "n2s.direction": {
                "performances": [
                    {
                        "actor": "char_guide",
                        "after_text": "北门",
                        "after_chars": tail.text.index("北门") + 2,
                        "steps": [{"action": "nod"}],
                    }
                ]
            }
        },
    )
    blocks = repair_quote_seams(
        [left, right],
        doc.segments,
        {name.id: SegmentAnnotation(segment_id=name.id, evidence="quoted_mention")},
        {},
        120,
    )
    assert len(blocks) == 1 and left.text == doc.text
    cue = left.extensions["n2s.direction"]["performances"][0]
    assert cue["after_chars"] == doc.text.rindex("北门") + 2 and cue["occurrence"] == 2


def test_accent_boundaries_in_merged_inline_narration_preserve_other_block_ids(tmp_path: Path):
    doc = ingest_text(
        "木牌上写着“归途”两字，风过后又落下一行墨迹。山路还很长。",
        IngestConfig(sentence_max_chars=5),
    )
    _, title, body = doc.segments
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=body.paragraph_id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=body.paragraph_id,
                end_paragraph=body.paragraph_id,
                title="山路",
            )
        ]
    )
    anns = SceneAnnotationsDocument(annotations=[SegmentAnnotation(segment_id=title.id)])
    direction = direct_scenes(doc, EntityTable(), plans, anns)
    scene = direction.scenes[0]

    def read(folder, length=120):
        pkg = assemble_package(
            doc,
            EntityTable(),
            plans,
            anns,
            tmp_path / folder,
            direction_doc=direction,
            sentence_max_chars=length,
        )
        return next(iter(pkg.scenes.values())).blocks

    ordinary = [b for b in read("ordinary") if isinstance(b, NarrationBlock)]
    assert ordinary[0].text.startswith("木牌上写着“归途”两字")
    scene.beats = [
        DirectedBeat(at_segment=title.id, kind="accent"),
        DirectedBeat(at_segment=body.id, at_sentence=1, kind="accent", pause_sec=0.6),
    ]
    for page_chars in (120, 7, 3):
        staged = read(str(page_chars), page_chars)
        blocks = [b for b in staged if isinstance(b, NarrationBlock)]
        waits = [i for i, b in enumerate(staged) if getattr(b, "command", None) == "wait"]
        assert len(waits) == 1 and staged[waits[0]].duration == 0.6
        assert staged[waits[0] + 1].source_refs[0].char_start == body.sentences[1].char_start
        assert "".join(b.text for b in blocks) == doc.segments[0].text + title.text + body.text
        for unit, segment_id in [(title, title.id), (body.sentences[1], body.id)]:
            inside = [
                b
                for b in blocks
                if b.source_refs[0].char_start >= unit.char_start
                and b.source_refs[0].char_end <= unit.char_end
            ]
            assert "".join(b.text for b in inside) == unit.text
            assert all(b.source_refs[0].segment == segment_id for b in inside)
            if len(unit.text) <= page_chars:
                assert len(inside) == 1
            assert all(
                b.extensions.get("n2s.direction", {}).keys() <= {"sentence_join"} for b in inside
            )
            if unit is title and page_chars == 120:
                assert (
                    inside[0].extensions["n2s.direction"]["sentence_join"]["previous"]
                    == blocks[0].id
                )
            after = blocks.index(inside[-1]) + 1
            if after < len(blocks):
                assert "join_previous" not in blocks[after].extensions.get("n2s.direction", {})
    assert [b for b in read("ids") if isinstance(b, NarrationBlock)][-1].id == ordinary[-1].id


def test_legacy_inline_narration_cannot_merge_through_conditions_or_choices(tmp_path: Path):
    doc = ingest_text("他把“信物”收好，将“旧信”放回原处。")
    _, conditional, middle, replacement, end = doc.segments
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=end.paragraph_id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=end.paragraph_id,
                end_paragraph=end.paragraph_id,
                title="信物",
            )
        ]
    )
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=conditional.id, condition="seen"),
            SegmentAnnotation(segment_id=replacement.id),
        ]
    )
    direction = direct_scenes(doc, EntityTable(), plans, anns)
    direction.scenes[0].choices = [
        DirectedChoiceIntent(
            id="branch",
            at_segment=replacement.id,
            replace_segment=True,
            options=[ChoiceOption(id="alternative", text="放弃", lineage="derived")],
        )
    ]
    pkg = assemble_package(doc, EntityTable(), plans, anns, tmp_path, direction_doc=direction)
    blocks = next(iter(pkg.scenes.values())).blocks
    prose = [b for b in blocks if isinstance(b, NarrationBlock)]
    assert [b.text for b in prose] == [
        doc.segments[0].text,
        conditional.text,
        middle.text,
        end.text,
    ]
    assert [b.text for b in prose if b.condition] == [conditional.text]
    branch = next(b for b in blocks if isinstance(b, ChoiceBlock))
    assert [b.text for b in branch.options[0].blocks] == [replacement.text]


def test_listener_identity_follows_legacy_nameplates_and_actual_stage_presence() -> None:
    doc = ingest_text("\n".join(f"“第{i}句。”" for i in range(6)))
    blocks = [
        CommandBlock(
            id="enter",
            command="show",
            character="char_b",
            position="M",
            extensions={"n2s.anonymous": True},
        )
    ]
    beats = []
    for i, seg in enumerate(doc.segments):
        if i == 5:
            blocks.append(
                CommandBlock(id="exit", command="move", character="char_b", to_position="SR")
            )
        speaker = "char_b" if i in (1, 3) else "char_a"
        blocks.append(
            DialogueBlock(
                id=f"b{i}",
                speaker=speaker,
                target="char_b" if speaker == "char_a" else "char_a",
                text=seg.text,
                display_name_override={1: "？？？", 3: "店主"}.get(i),
                source_refs=[
                    SourceRef(segment=seg.id, char_start=seg.char_start, char_end=seg.char_end)
                ],
            )
        )
        if speaker == "char_a":
            beats.append(DirectedBeat(at_segment=seg.id, kind="listener"))
    mark_reading_direction(blocks, source_beat_spans(doc.segments, beats, {}), 120)
    assert [b.id for b in blocks if b.extensions.get("n2s.direction", {}).get("focus")] == ["b4"]


def test_small_context_keeps_scene_outline_and_segment_only_cues() -> None:
    doc = ingest_text("天黑了。有人敲门。\n人从房里出来。\n风起了。谁也没说话。")
    a, _, c = doc.segments
    plan = ScenePlan(
        scene_key=a.paragraph_id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=a.paragraph_id,
        end_paragraph=c.paragraph_id,
        title="夜",
    )
    plans = ScenePlanDocument(scenes=[plan])
    annotations = SceneAnnotationsDocument(
        annotations=[SegmentAnnotation(segment_id=c.id, block_type="thought")]
    )
    llm = Mock(spec=LLMClient)
    llm.complete_structured.side_effect = [
        ContextOverflow("test endpoint context limit"),
        SimpleNamespace(
            value=LLMDirectionResponse(sfx=[LLMSfxItem(at_segment=a.id, tag="door_knock")])
        ),
        SimpleNamespace(
            value=LLMDirectionResponse(
                sfx=[
                    LLMSfxItem(at_segment=c.id, at_sentence=1, tag="sigh"),
                    LLMSfxItem(at_segment=c.id, tag="footsteps"),
                ]
            )
        ),
    ]
    scene = direct_scenes(doc, EntityTable(), plans, annotations, llm=llm).scenes[0]
    assert llm.complete_structured.call_count == 3
    last_prompt = llm.complete_structured.call_args_list[-1].kwargs["prompt"].user
    assert "全幕共 3 个片段，本窗从第 2 个开始" in last_prompt
    # The legacy cue has a unique source sentence. Neither cue in the thought is audible.
    assert [(s.tag, s.at_sentence) for s in scene.sfx] == [("door_knock", 1)]


def test_short_chapters_share_item_budget_without_overwriting_the_score_from_a_greeting():
    keys = ["a", "b", "c"]
    plans, scenes, paragraphs, segments, annotations = [], [], [], {}, {}
    for key, speaker in zip(keys, ["lin", "char_unknown", "lin"], strict=True):
        paragraphs.append(SimpleNamespace(id=key, is_heading=False))
        plans.append(
            ScenePlan(
                scene_key=key, chapter_id=key, start_paragraph=key, end_paragraph=key, title=key
            )
        )
        segments[key] = [
            SimpleNamespace(id=key, kind="quote", text="再见" if key == "a" else "好久不见")
        ]
        annotations[key] = SegmentAnnotation(segment_id=key, block_type="dialogue", speaker=speaker)
        scenes.append(
            SceneDirection(
                scene_key=key,
                music_tag="warm_slow" if key == "a" else "tense",
                item_popups=[DirectedItemPopupIntent(at_segment=key, item_id=key, label=key)],
            )
        )
    _pace_chapters(
        SimpleNamespace(scenes=plans),
        {k: i for i, k in enumerate(keys)},
        SimpleNamespace(paragraphs=paragraphs, chapters=paragraphs),
        segments,
        scenes,
        None,
        annotations,
    )
    assert [len(s.item_popups) for s in scenes] == [1, 0, 0]
    assert [s.music_tag for s in scenes] == ["warm_slow", "tense", "tense"]


def test_old_chapter_selection_upgrades_once_and_keeps_its_music(tmp_path: Path):
    path = tmp_path / "source.txt"
    path.write_text("第一章 归去\n灯熄了。谁也没动。有人敲门。", encoding="utf-8")
    ws = init_workspace(path, tmp_path / "work.n2s")
    doc = ingest(ws.source_file)
    ids = [c.id for c in doc.chapters]
    build_chapter_selection(ws, ids, expected_source_sha256=doc.normalized_sha256)
    raw_file = ws.artifacts_dir / "60_direction.raw.json"
    raw = json.loads(raw_file.read_text("utf-8"))
    for scene in raw["scenes"]:
        scene.pop("beats")
        scene["music_tag"] = "warm_slow"
        for sfx in scene["sfx"]:
            sfx.pop("at_sentence")
    raw_file.write_text(json.dumps(raw), encoding="utf-8")
    cache_file = ws.artifacts_dir / ".stage_cache.json"
    cache = json.loads(cache_file.read_text("utf-8"))
    cache["s6_direction"].pop("revision")
    cache["s6_direction"]["raw_key"] = "legacy"
    cache_file.write_text(json.dumps(cache), encoding="utf-8")

    pkg, report = build_chapter_selection(ws, ids, expected_source_sha256=doc.normalized_sha256)
    assert pkg is not None and report.ok
    upgraded = json.loads(raw_file.read_text("utf-8"))["scenes"]
    assert all(s["music_tag"] == "warm_slow" and "beats" in s for s in upgraded)
    assert any(
        sfx["tag"] == "door_knock" and sfx["at_sentence"] == 2 for s in upgraded for sfx in s["sfx"]
    )
    runs = list(ws.runs_dir.iterdir())
    build_chapter_selection(ws, ids, expected_source_sha256=doc.normalized_sha256)
    assert list(ws.runs_dir.iterdir()) == runs


def test_cup_sound_requires_a_narrated_contact() -> None:
    doc = ingest_text(
        "内中一个破碗，空的。碗碟还放在墙角。她吃了一碗冷饭。她没有放下茶杯。\n"
        "“等会儿将杯子放在桌上。”\n她点了点头。她把茶碗轻轻搁在桌上。"
    )
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=doc.paragraphs[0].id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=doc.paragraphs[0].id,
                end_paragraph=doc.paragraphs[-1].id,
                title="茶室",
            )
        ]
    )
    scene = direct_scenes(doc, EntityTable(), plans, SceneAnnotationsDocument()).scenes[0]
    assert [(s.tag, s.at_segment, s.at_sentence) for s in scene.sfx] == [
        ("cup_place", doc.segments[-1].id, 1)
    ]


def test_direction_context_omits_redundant_prose_but_preserves_anchors():
    doc = ingest_text("许宁从左门进来。\n“有人吗？”")
    first, second = doc.segments
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="hall",
                chapter_id=doc.chapters[0].id,
                title="大厅",
                start_paragraph=first.paragraph_id,
                end_paragraph=second.paragraph_id,
                characters_present=["a", "b", "c"],
            )
        ]
    )
    entities = EntityTable(
        characters=[
            EntityCharacter(id="a", display_name="许宁", persona="仔细"),
            EntityCharacter(id="b", display_name="罗安", persona="沉稳"),
            EntityCharacter(id="c", display_name="顾扬", persona="寡言"),
        ]
    )
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=first.id,
                block_type="narration",
                actor="a",
                action="enter",
                event_summary="许宁从左门进来",
                expression="neutral",
                staging_events=[
                    StageEvent(
                        kind="enter", subjects=["a"], at_sentence=0, evidence_text="许宁从左门进来"
                    )
                ],
            ),
            SegmentAnnotation(
                segment_id=second.id,
                block_type="dialogue",
                speaker="a",
                target="b",
                expression="surprised",
            ),
        ]
    )
    llm = Mock(spec=LLMClient)
    llm.complete_structured.return_value = SimpleNamespace(value=LLMDirectionResponse())
    direct_scenes(doc, entities, plans, anns, llm=llm)
    body = llm.complete_structured.call_args.kwargs["prompt"].user
    assert body.count("许宁从左门进来") == 1
    assert "人物当前表情：neutral" not in body and "surprised" in body
    assert first.id in body and second.id in body and "已确认入场" in body
    assert "spk=a" in body and "target=b" in body
    assert "仔细" in body and "沉稳" in body and "寡言" not in body
