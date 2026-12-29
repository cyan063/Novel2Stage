"""Regression cases for identity evidence, cast ordering and chapter reuse."""

import json
from itertools import product
from types import SimpleNamespace

import httpx
import pytest

from n2s.core.models_internal import (
    EntitiesRawDocument,
    EntityCharacter,
    EntityTable,
    RawCharacterCandidate,
    SceneAnnotationsDocument,
    SegmentAnnotation,
)
from n2s.ingest import ingest_text
from n2s.ingest.cues import extract_attribution_cues
from n2s.llm import LLMClient, LLMEndpoint
from n2s.pipeline import runner
from n2s.stages.ai.s1_entities import extract_entities
from n2s.stages.ai.s2_merge import merge_entities
from n2s.stages.ai.s3_scenes import plan_scenes, refresh_scene_cast
from n2s.stages.ai.s4_annotate import annotate_segments, rebind_confirmed_speakers
from n2s.stages.ai.s4_context import CharacterRefs, S4Config, Window, annotation_scope
from n2s.stages.ai.s4_speakers import _Conversation, lock_quotes
from n2s.stages.ai.speaker_evidence import _unlisted_subject
from n2s.stages.ai.speaker_models import SpeakerReading
from n2s.stages.ai.speaker_review import _cited_exchange


def _table(doc, *names):
    candidates = [
        RawCharacterCandidate(
            name=name,
            mention_count=doc.text.count(name),
            mention_paragraphs=[p.id for p in doc.paragraphs if name in p.text],
        )
        for name in names
    ]
    return merge_entities(EntitiesRawDocument(characters=candidates), doc)


@pytest.mark.parametrize("detail", ["沾满颜料的手", "结霜的眼睛", "戴手套的手指"])
def test_description_needs_an_independent_voice(detail):
    doc = ingest_text(f"门后露出一只{detail}。\n“谁来过？”\n守门人答道：“不知道。”")
    table = _table(doc, detail, "守门人")
    assert detail not in table.id_registry
    assert "守门人" in table.id_registry
    speaking = ingest_text(f"门后露出一只{detail}。\n{detail}突然开口说道：“谁来过？”")
    assert detail in _table(speaking, detail).id_registry


def test_personified_objects_and_occupations_are_preserved():
    doc = ingest_text("断手说：“我能自己走。”\n水手答：“请进。”\n歌手点了点头。")
    assert {"断手", "水手", "歌手"} <= _table(doc, "断手", "水手", "歌手").id_registry.keys()


@pytest.mark.parametrize("actor,emotion", product(["顾云", "贺明", "荀将军"], ["惊", "喜", "怒"]))
def test_a_reporting_modifier_cannot_create_a_second_identity(actor, emotion):
    doc = ingest_text(f"{actor}问道：“要去哪儿？”\n{actor}{emotion}问道：“去那里？”")
    table = _table(doc, actor, actor + emotion)
    assert actor in table.id_registry and actor + emotion not in table.id_registry
    named = ingest_text(
        f"{actor}说：“请进。”\n我叫{actor}{emotion}。\n{actor}{emotion}问道：“找我？”"
    )
    assert actor + emotion in _table(named, actor, actor + emotion).id_registry


def test_action_phrases_are_not_inferred_as_spoken_names():
    doc = ingest_text("他上前问道：“谁在那里？”\n她有些害怕道：“快走！”\n高呼道：“等等！”")
    assert not {"他上前", "害怕", "高呼"} & {c.name for c in extract_entities(doc).characters}


@pytest.mark.parametrize("verb", ["望着", "望向", "看著", "注视着", "问那位"])
def test_reporting_recipient_cannot_claim_the_turn(verb):
    doc = ingest_text(f"季宁{verb}陶先生，问道：“几时到？”", known_names=["季宁", "陶先生"])
    cue = next(s for s in doc.segments if s.kind == "quote").attribution_cues[0]
    assert cue.mention_text == "季宁" and cue.addressee_hint == "陶先生"


@pytest.mark.parametrize("actor,short", [("周问雪", "雪"), ("向北辰", "北辰"), ("顾向南", "南")])
def test_direction_particle_inside_a_name_does_not_create_a_recipient(actor, short):
    doc = ingest_text(f"{actor}说道：“出发。”", known_names=[actor, short])
    cue = next(s for s in doc.segments if s.kind == "quote").attribution_cues[0]
    assert (cue.mention_text, cue.addressee_hint, cue.strength) == (actor, None, "strong")


@pytest.mark.parametrize("actor,listener", [("季宁", "向导"), ("领航员", "医生"), ("书生", "小童")])
def test_a_question_verb_and_its_object_do_not_form_an_extra_speaker(actor, listener):
    fragment = f"问{listener}"
    doc = ingest_text(f"{actor}停下来，{fragment}道：“你还好吗？”{listener}答道：“很好。”")
    table = _table(doc, actor, listener, fragment)
    assert fragment not in table.id_registry
    extract_attribution_cues(doc.segments, known_names=[actor, listener])
    turn = next(s for s in doc.segments if s.kind == "quote")
    assert turn.attribution_cues[0].addressee_hint == listener
    assert not _unlisted_subject(fragment, turn, doc.segments)
    assert (
        next(a for a in annotate_segments(doc, table).annotations if a.speaker).speaker
        == table.id_registry[actor]
    )


def test_question_verb_inside_independently_introduced_name_is_preserved():
    doc = ingest_text("她说：“我叫问青山。”\n青山回头，问青山道：“你好。”")
    assert "问青山" in _table(doc, "青山", "问青山").id_registry


def test_self_introduction_keeps_the_prior_name_until_the_next_turn():
    doc = ingest_text("红帽子说：“我叫裴林。”\n裴林说：“你呢？”", known_names=["红帽子", "裴林"])
    first, last = [s for s in doc.segments if s.kind == "quote"]
    ch = EntityCharacter(
        id="char_guest", display_name="裴林", aliases=["红帽子"], first_named_segment_id=first.id
    )
    table = EntityTable(characters=[ch])
    for initial in (None, "红帽子"):
        rows = SceneAnnotationsDocument(
            annotations=[
                SegmentAnnotation(
                    segment_id=seg.id,
                    block_type="dialogue",
                    speaker=ch.id,
                    display_name_override=initial if seg == first else None,
                )
                for seg in (first, last)
            ]
        )
        rebind_confirmed_speakers(rows, doc, table)
        assert [a.display_name_override for a in rows.annotations] == ["红帽子", None]
        rows.annotations[0].evidence = "override"
        rows.annotations[0].display_name_override = "红帽子"
        rebind_confirmed_speakers(rows, doc, table)
        assert rows.annotations[0].display_name_override == "红帽子"


def test_self_introduction_cannot_borrow_a_later_nickname():
    doc = ingest_text("“我叫裴林。”\n大伙后来都叫他红帽子。")
    first = doc.segments[0]
    ch = EntityCharacter(
        id="guest", display_name="裴林", aliases=["红帽子"], first_named_segment_id=first.id
    )
    rows = SceneAnnotationsDocument(
        annotations=[SegmentAnnotation(segment_id=first.id, block_type="dialogue", speaker=ch.id)]
    )
    rebind_confirmed_speakers(rows, doc, EntityTable(characters=[ch]))
    assert rows.annotations[0].display_name_override == "？？？"


@pytest.mark.parametrize(
    "left,right,action", [("两位船长", "三名水手", "一齐上前，"), ("明月", "红云", "齐声")]
)
def test_the_subject_of_an_enumeration_is_the_whole_group(left, right, action):
    doc = ingest_text(f"{left}、{right}{action}道：“来得及吗？”")
    table = _table(doc, left, right)
    extract_attribution_cues(doc.segments, known_names=[left, right])
    turn = next(a for a in annotate_segments(doc, table).annotations if a.speaker)
    assert turn.speaker == "char_crowd"
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = lock_quotes(scope, table, S4Config(), object(), None, [])
    assert locked[turn.segment_id].speaker == "char_crowd"


def test_candidate_order_is_stable_even_with_more_than_sixteen_scene_members():
    doc = ingest_text("“有人吗？”")
    chars = [EntityCharacter(id=f"c_{i:02}", display_name=f"访客{i}") for i in range(22)]
    scenes = plan_scenes(doc, EntityTable(characters=chars))
    scope = annotation_scope(doc, scenes, None, None, None, None)
    results = []
    for order in (chars, chars[::-1]):
        refs = CharacterRefs(order, doc.paragraphs, doc.segments)
        scenes.scenes[0].characters_present = [c.id for c in order]
        window = Window([doc.paragraphs[0].id], scene=scenes.scenes[0])
        rows, _ = refs.candidates(scope.grouped, window, 100)
        results.append((list(_Conversation(scope, refs, {}).cast_names), rows))
    assert results[0] == results[1]


def test_late_signature_can_recover_an_unknown_without_editing_a_manual_decision():
    doc = ingest_text("船长答道：“上船吧。”\n船长说道：“坐稳了。”", known_names=["船长"])
    table = _table(doc, "船长", "水手")
    quotes = [s for s in doc.segments if s.kind == "quote"]
    pending = SegmentAnnotation(
        segment_id=quotes[0].id,
        block_type="dialogue",
        speaker="char_unknown",
        evidence="unresolved_speaker",
        needs_review=True,
    )
    manual = pending.model_copy(update={"segment_id": quotes[1].id, "evidence": "override"})
    anns = SceneAnnotationsDocument(annotations=[pending, manual])
    rebind_confirmed_speakers(anns, doc, table)
    assert pending.speaker == table.id_registry["船长"] and not pending.needs_review
    assert manual.speaker == "char_unknown"


def test_unselected_or_future_description_is_not_a_visible_nameplate():
    doc = ingest_text("第一章\n有位老人。\n第二章\n“到了。”\n老人取下眼镜。\n“我叫安辰。”")
    opening, reveal = [s for s in doc.segments if s.kind == "quote"]
    person = EntityCharacter(
        id="p",
        display_name="安辰",
        default_anonymous_label="老人",
        first_named_segment_id=reveal.id,
    )
    table = EntityTable(characters=[person])
    selected = annotation_scope(
        doc, None, set(doc.chapters[1].paragraph_ids), None, None, None
    ).document
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=s.id, speaker="p", block_type="dialogue")
            for s in (opening, reveal)
        ]
    )
    rebind_confirmed_speakers(rows, selected, table)
    assert [a.display_name_override for a in rows.annotations] == ["？？？", "老人"]


def test_late_registration_keeps_only_a_cited_nomination_for_review():
    doc = ingest_text("第一章\n“我先走。”洛林教授脸色苍白。\n第二章\n洛林教授说：“晚安。”")
    early, later = [s for s in doc.segments if s.kind == "quote"]
    table = EntityTable(characters=[])

    class Reader:
        def complete_structured(self, *, stage, prompt, output_model, **kwargs):
            if stage == "s4_turn_identity":
                return SimpleNamespace(
                    value=output_model(role="unknown", speaker_id=None, supporting_lines=[])
                )
            if stage != "s4_speakers":
                return SimpleNamespace(value=output_model(items=[]))
            turn = early if early.id in prompt.user.split("待判片段")[-1] else later
            return SimpleNamespace(
                value=output_model(
                    items=[
                        dict(
                            segment_id=turn.id,
                            role="spoken",
                            speaker_id=None,
                            unlisted_speaker="洛林教授",
                            evidence_paragraph=turn.paragraph_id,
                            evidence="洛林教授脸色苍白" if turn == early else "洛林教授说",
                        )
                    ]
                )
            )

    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = lock_quotes(scope, table, S4Config(), Reader(), None, [])
    pending = locked[early.id]
    assert pending.speaker == "char_unknown" and pending.needs_review
    assert pending.referred_as == "洛林教授" and not pending.display_name_override
    assert not pending.speaker_can_anchor and locked[later.id].speaker == table.characters[0].id
    assert table.characters[0].first_named_segment_id == doc.segments[2].id


@pytest.mark.parametrize("confirmed", [False, True])
def test_unconfirmed_proposals_cannot_register_or_corroborate_a_speaker(monkeypatch, confirmed):
    doc = ingest_text("“来吧。”洛林教授说。\n“再见。”洛林教授说。")
    first, last = [s for s in doc.segments if s.kind == "quote"]
    table = EntityTable(characters=[])

    def infer(*args):
        for turn in (first, last):
            row = SpeakerReading(
                segment_id=turn.id,
                role="spoken",
                speaker_id=None,
                unlisted_speaker="洛林教授",
                evidence_paragraph=turn.paragraph_id,
                evidence="洛林教授说",
                provisional=turn == first or not confirmed,
            )
            yield [turn], {turn.id: row}, []

    monkeypatch.setattr(_Conversation, "infer", infer)
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = lock_quotes(scope, table, S4Config(), object(), None, [])
    assert locked[first.id].speaker == "char_unknown" and locked[first.id].needs_review
    assert not locked[first.id].speaker_can_anchor
    if confirmed:
        assert locked[first.id].referred_as == "洛林教授"
        assert table.characters[0].mention_paragraphs == [last.paragraph_id]
    else:
        assert not table.characters and not table.id_registry


@pytest.mark.parametrize("name", ["许峰闻言", "满心欢喜", "若有所思"])
def test_model_cannot_register_a_reporting_phrase_before_locking_quotes(monkeypatch, name):
    doc = ingest_text(f"{name}道：“走吧。”\n{name}，点了点头。")
    turn = doc.segments[1]
    table = EntityTable()

    def infer(*args):
        row = SpeakerReading(
            segment_id=turn.id,
            role="spoken",
            speaker_id=None,
            unlisted_speaker=name,
            evidence_paragraph=turn.paragraph_id,
            evidence=name + "道",
        )
        yield [turn], {turn.id: row}, []

    monkeypatch.setattr(_Conversation, "infer", infer)
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = lock_quotes(scope, table, S4Config(), object(), None, [])
    assert not table.characters and not table.id_registry
    assert locked[turn.id].speaker == "char_unknown" and locked[turn.id].needs_review
    assert not locked[turn.id].speaker_can_anchor


def test_reused_scene_finds_a_variant_available_only_after_append():
    doc = ingest_text("裴霖年少时在桥边等人。")
    scene = plan_scenes(doc, EntityTable()).scenes[0]
    scene.timeline = "flashback"
    role = EntityCharacter(id="char_a", display_name="裴霖", variants=["default", "youth"])
    refresh_scene_cast([scene], doc, EntityTable(characters=[role]))
    assert scene.character_variants == {"char_a": "youth"}


def test_reused_cast_checks_outfits_against_the_redirected_owner():
    doc = ingest_text("一行人出发了。")
    role = EntityCharacter(id="char_a", display_name="周芸", variants=["default", "outfit_甲"])
    entities = EntityTable(characters=[role], id_redirects={"char_old": role.id})
    scene = plan_scenes(doc, entities).scenes[0]
    scene.cast_from_mentions = False
    scene.characters_present = ["char_old"]
    scene.character_variants = {"char_old": "outfit_乙"}
    valid = scene.model_copy(update={"character_variants": {"char_old": "outfit_甲"}})
    refresh_scene_cast([scene, valid], doc, entities)
    assert scene.characters_present == ["char_old"]
    assert scene.character_variants == {}
    assert valid.character_variants == {"char_old": "outfit_甲"}


def test_reused_scene_refresh_preserves_authored_cast_and_filters_stale_variants():
    doc = ingest_text("裴兄在桥边等人。")
    role = EntityCharacter(id="char_a", display_name="裴霖", aliases=["裴兄"])
    entities = EntityTable(characters=[role])
    inferred = plan_scenes(doc, EntityTable()).scenes[0]
    inferred.characters_present = ["char_old"]
    inferred.character_variants = {"char_old": "winter"}
    authored = inferred.model_copy(update={"cast_from_mentions": False})
    refresh_scene_cast([inferred, authored], doc, entities)
    assert inferred.characters_present == [role.id]
    assert inferred.character_variants == {}
    assert authored.characters_present == ["char_old"]
    assert authored.character_variants == {"char_old": "winter"}


@pytest.mark.parametrize(
    ("actor", "other", "listener"),
    [
        ("医生", "护士", "护士"),
        ("领队", "小雨", "小雨"),
        ("舵手", "船长", "船长"),
    ],
)
def test_copied_vocative_requires_a_signed_exchange_in_the_citations(actor, other, listener):
    doc = ingest_text(
        f"{actor}问：“{listener}，找谁？”\n“找你。”\n“我们认识吗？”",
        known_names=[actor, other],
    )
    first, reply, followup = [s for s in doc.segments if s.kind == "quote"]
    cast = {"a": actor, "b": other, "c": "访客"}
    row = SimpleNamespace(basis="exchange", speaker_id="b", addressee_id="a", addressed_as=other)
    assert _cited_exchange(reply, row, [first.paragraph_id], doc.segments, cast)
    row.speaker_id, row.addressee_id = "a", "b"
    assert not _cited_exchange(reply, row, [first.paragraph_id], doc.segments, cast)
    assert _cited_exchange(followup, row, [first.paragraph_id], doc.segments, cast)
    row.speaker_id, row.addressee_id = "b", "a"
    assert not _cited_exchange(reply, row, [followup.paragraph_id], doc.segments, cast)
    row.speaker_id = "c"
    assert not _cited_exchange(reply, row, [first.paragraph_id], doc.segments, cast)
    row.speaker_id = "b"
    first.attribution_cues.clear()
    assert not _cited_exchange(reply, row, [first.paragraph_id], doc.segments, cast)


@pytest.mark.parametrize(("confirmed", "review"), [(False, False), (True, True), (True, False)])
def test_confidence_alone_never_certifies_another_turn(confirmed, review, monkeypatch):
    doc = ingest_text("秦舟在码头等我。\n“尚早。”\n“几点出发？”")
    first, last = [s for s in doc.segments if s.kind == "quote"]
    cast = _table(doc, "秦舟")
    cid = cast.id_registry["秦舟"]
    prev = SegmentAnnotation(
        segment_id=first.id,
        block_type="dialogue",
        speaker=cid,
        confidence=0.98,
        evidence="grounded_exchange",
        speaker_can_anchor=confirmed,
        needs_review=review,
    )
    prior = SceneAnnotationsDocument(annotations=[prev])
    scope = annotation_scope(doc, None, None, {last.id}, {last.id}, prior)
    seen = {}

    def infer(self, llm, config, pending, fixed):
        assert pending == {last.id}
        seen.update(fixed)
        return []

    monkeypatch.setattr(_Conversation, "infer", infer)
    lock_quotes(scope, cast, S4Config(), object(), None, [])
    assert (first.id in seen) == (confirmed and not review)


def test_a_model_cannot_certify_its_own_unsigned_guess():
    guess = SpeakerReading.model_validate(
        dict(
            role="spoken",
            segment_id="q",
            speaker_id="a",
            evidence="... ",
            evidence_paragraph="p_000001",
            _can_anchor=True,
            speaker_can_anchor=True,
        )
    )
    assert not guess._can_anchor


def test_speakers_only_runs_real_pipeline_without_sending_old_or_performance_targets(tmp_path):
    path = tmp_path / "bridge.txt"
    initial = "第一章\n叶安说：“我叫叶安。”\n"
    path.write_text(initial, encoding="utf-8")
    ws = runner.init_workspace(path, tmp_path / "bridge.n2s", encoding="utf-8")
    endpoint = LLMEndpoint(
        name="test", model="local", locality="local", base_url="http://127.0.0.1:9/v1"
    )
    sent = []

    def handle(request):
        msg = json.loads(request.content)["messages"][-1]["content"]
        target = msg.partition("待判片段")[2].strip().splitlines()[0].split(" ")[0]
        sent.append(target)
        item = dict(
            segment_id=target,
            role="spoken",
            speaker_id="char_yean",
            evidence_paragraph=target.split(".")[0],
            evidence="我就是叶安",
            turn_basis="self_identification",
        )
        content = json.dumps({"items": [item]})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    with LLMClient(endpoint, transport=httpx.MockTransport(handle)) as llm:
        for i in range(2):
            if i:
                ws.source_file.write_text(initial + "第二章\n“我就是叶安。”", encoding="utf-8")
            source = runner.ingest(ws.source_file)
            pack, report = runner.build_chapter_selection(
                ws,
                [source.chapters[i].id],
                speakers_only=True,
                llm=llm,
                expected_source_sha256=source.normalized_sha256,
            )
            assert pack and report.ok
            raw = json.loads((ws.artifacts_dir / "40_annotations.raw.json").read_bytes())
            spoken = [a for a in raw["annotations"] if a["block_type"] == "dialogue"]
            if not i:
                previous = spoken[0]
                split = len(sent)
        assert previous == spoken[0] and previous["segment_id"] not in sent[split:]
        assert spoken[1]["speaker"] == previous["speaker"] == "char_yean"
        assert previous["speaker_basis"] == "self_identification"
        assert sent[split:] == [spoken[1]["segment_id"]]
        assert {item["stage"] for item in llm.request_log()} == {"s4_speakers"}
