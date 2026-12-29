"""Chapter-local speaker evidence, reversible repairs, and targeted model checks."""

import json
from types import SimpleNamespace

import httpx
import pytest

from n2s.core.models_internal import (
    EntityCharacter,
    EntityTable,
    MergeDecision,
    SceneAnnotationsDocument,
    SegmentAnnotation,
)
from n2s.ingest import ingest_text
from n2s.llm import (
    BudgetExceeded,
    LLMClient,
    LLMEndpoint,
    LLMTransportError,
    RequestCache,
    Sampling,
)
from n2s.llm.prompts import load_prompt
from n2s.pipeline import runner
from n2s.pipeline.selection import _chapter_source_view
from n2s.stages.ai.speaker_crosscheck import SpeakerProof
from n2s.stages.ai.speaker_memory import reconcile_speakers
from n2s.stages.ai.speaker_prompts import speaker_prompt


def story(text, names, guesses):
    doc = ingest_text(text, known_names=list(names.values()))
    cast = [
        EntityCharacter(
            id=cid,
            display_name=name,
            mention_paragraphs=[p.id for p in doc.paragraphs if name in p.text],
        )
        for cid, name in names.items()
    ]
    cast.extend(
        [
            EntityCharacter(id="char_unknown", display_name="？？？"),
            EntityCharacter(id="char_crowd", display_name="众人"),
        ]
    )
    turns = [s for s in doc.segments if s.kind == "quote"]
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id,
                block_type="dialogue",
                speaker=cid or "char_unknown",
                evidence="grounded_exchange" if cid else "unresolved_speaker",
                confidence=0.85 if cid else 0.4,
                needs_review=not bool(cid),
            )
            for s, cid in zip(turns, guesses, strict=True)
        ]
    )
    return doc, EntityTable(characters=cast), annotations


@pytest.mark.parametrize("role", ["鲁向导", "贺舟", "梁医生"])
def test_confirmed_voice_can_repair_prior_action_and_records_its_proof(role):
    doc, cast, anns = story(
        f"第一章\n{role}闻言，低声问道：“什么？”\n第二章\n{role}说：“是我。”",
        {"a": role},
        [None, "a"],
    )
    first, second = anns.annotations
    second.evidence = "explicit_tag"
    second.speaker_can_anchor = True
    mem = reconcile_speakers(anns, doc, cast)
    assert first.speaker == "a" and not first.speaker_can_anchor
    assert mem.characters["a"].first_seen == doc.paragraphs[1].id
    assert mem.changes[first.segment_id].support == second.segment_id
    assert mem.changes[first.segment_id].previous == "char_unknown"
    assert mem.characters["a"].signed_turns == [second.segment_id]


@pytest.mark.parametrize("name", ["喻铃", "石星"])
@pytest.mark.parametrize("gap", [True, False])
def test_a_signed_turn_cannot_repair_across_a_selection_gap(name, gap):
    doc, cast, anns = story(
        f"第一章\n{name}闻言，低声问道：“哪班车？”\n第二章\n灯灭了。\n第三章\n{name}说：“下一班。”",
        {"a": name},
        [None, "a"],
    )
    first, last = anns.annotations
    last.speaker_can_anchor = True
    if gap:
        doc = _chapter_source_view(doc, ["ch_0001", "ch_0003"], consecutive=False)
    memory = reconcile_speakers(anns, doc, cast)
    assert memory.characters["a"].signed_turns == [last.segment_id]
    assert first.speaker == ("char_unknown" if gap else "a")
    assert (first.segment_id in memory.changes) != gap


@pytest.mark.parametrize("name,alias", [("闻笛", "新月"), ("施辰", "松针")])
@pytest.mark.parametrize(
    "case",
    ["valid", "other", "partial", "copied", "wrapped", "unseen", "pending", "gap", "conditional"],
)
def test_identity_proof_supports_only_the_attested_alias_and_complete_passages(name, alias, case):
    claim = "晚星" if case == "other" else alias
    first = f"{name}的代号为{claim}。"
    second = first if case == "copied" else f"{claim}的档案登记为{name}。"
    if case in ("wrapped", "valid"):
        second = "旅店登记。" + (first if case == "wrapped" else second)
        first = "码头名册。" + first
    doc, cast, anns = story(
        f"第一章\n{alias}闻言，低声问道：“如何？”\n第二章\n{name}说：“完成了。”\n"
        f"第三章\n记录中断。\n第四章\n{first}\n{second}",
        {"a": name},
        [None, "a"],
    )
    cast.characters[0].aliases = [alias, "晚星"]
    pids = [p.id for p in doc.paragraphs[-2:]]
    if case == "partial":
        pids.pop()
    elif case == "unseen":
        pids[-1] = "p_999999"
    cast.id_redirects = {"former": "a"}
    cast.merge_decisions = [
        MergeDecision(
            canonical_id="a",
            canonical_name=name,
            candidate_id="former",
            merged_names=[name, claim],
            evidence_paragraphs=pids,
            needs_review=case == "pending",
        )
    ]
    turn, anchor = anns.annotations
    anchor.speaker_can_anchor = True
    if case == "gap":
        doc = _chapter_source_view(doc, ["ch_0001", "ch_0002", "ch_0004"], consecutive=False)
    if case == "conditional":
        anns.annotations.append(
            SegmentAnnotation(segment_id=doc.segments[-1].id, condition="optional")
        )
    memory = reconcile_speakers(anns, doc, cast)
    assert turn.speaker == ("a" if case == "valid" else "char_unknown")
    assert (turn.segment_id in memory.changes) == (case == "valid")
    assert memory.characters["a"].identity_evidence == (
        pids if case in ("valid", "other", "gap") else []
    )


@pytest.mark.parametrize(
    "role,registered_here", [("经理", True), ("小店员", False), ("蓝衣客", False)]
)
def test_later_title_alone_cannot_link_two_chapters(role, registered_here):
    doc, cast, anns = story(
        f"第一章\n{role}闻言，低声问道：“什么？”\n第二章\n{role}说：“是我。”",
        {"a": role},
        [None, "a"],
    )
    if not registered_here:
        cast.characters[0].mention_paragraphs = [doc.paragraphs[-1].id]
    anns.annotations[1].speaker_can_anchor = True
    mem = reconcile_speakers(anns, doc, cast)
    assert not mem.changes and anns.annotations[0].speaker == "char_unknown"


def test_two_interrupted_signatures_are_two_sources_and_repair_a_post_tag():
    doc, table, anns = story(
        "第一章\n“等一下。”艾维森教授坚定地说。\n"
        "第二章\n“来了，”艾维森教授说，“别等了。”\n“请，”艾维森教授大声说，“坐吧。”",
        {"p": "艾维森教授"},
        [None, "p", "p", "p", "p"],
    )
    first, head, tail, other, _ = anns.annotations
    mem = reconcile_speakers(anns, doc, table, targets={other.segment_id})
    assert mem.characters["p"].signed_turns == [head.segment_id, other.segment_id]
    assert first.speaker == "p" and not first.needs_review and not first.speaker_can_anchor
    assert mem.changes[first.segment_id].support == head.segment_id
    assert not tail.speaker_can_anchor


def test_unsupported_or_disputed_quotation_is_not_an_independent_voice():
    doc, table, anns = story(
        "“等等，”艾维森教授说，“我在。”\n“好。”艾维森教授说。",
        {"p": "艾维森教授"},
        ["p", "p", "p"],
    )
    head, _, other = anns.annotations
    head.needs_review = True
    mem = reconcile_speakers(anns, doc, table, disputed={other.segment_id})
    assert not mem.characters["p"].signed_turns


@pytest.mark.parametrize(
    "fields",
    [
        {"condition": "optional"},
        {"edited_text": "改写后的对白。"},
        {"edited_text": ""},
        {"speaker_basis": "imagined_exchange"},
        {"speaker_basis": "remembered_speech"},
        {},
    ],
)
def test_only_original_independent_turns_can_correct_another_chapter(fields):
    doc, cast, anns = story(
        "第一章\n闻笛闻言，低声问道：“下一班呢？”\n第二章\n闻笛说：“明早。”",
        {"a": "闻笛"},
        [None, "a"],
    )
    first, anchor = anns.annotations
    anns.annotations[1] = anchor.model_copy(update={"speaker_can_anchor": True, **fields})
    memory = reconcile_speakers(anns, doc, cast)
    assert bool(memory.characters["a"].signed_turns) == (not fields)
    assert bool(memory.changes) == (not fields)
    assert first.speaker == ("char_unknown" if fields else "a")


def test_continued_quote_does_not_certify_a_distinct_signature():
    doc, cast, anns = story(
        "贺舟说道：“几时？\n“下一班。”\n贺舟低声问道：“还有吗？”", {"a": "贺舟"}, ["a", "a", None]
    )
    _, continuation, last = anns.annotations
    continuation.speaker_can_anchor = True
    memory = reconcile_speakers(anns, doc, cast)
    assert not memory.characters["a"].signed_turns
    assert not continuation.speaker_can_anchor
    assert last.speaker == "char_unknown"


def test_explicit_intro_corrects_an_unsupported_guess_but_never_a_manual_annotation():
    doc, table, anns = story(
        "“我叫白川千夏。”\n“我叫白川千夏。”", {"p": "白川千夏", "g": "女孩"}, ["g", "g"]
    )
    first, manual = anns.annotations
    manual.evidence = "override"
    mem = reconcile_speakers(anns, doc, table)
    assert first.speaker == "p" and not first.speaker_can_anchor
    assert mem.changes[first.segment_id].previous == "g"
    assert manual.speaker == "g" and manual.segment_id not in mem.changes


@pytest.mark.parametrize(
    "lead", ["顾然的手", "顾然的同伴", "顾然被人叫住", "顾然看着林先生，林先生", "顾然和林先生"]
)
def test_proximity_is_not_signed_speech(lead):
    doc, cast, anns = story(
        f"{lead}说道：“客人到了。”\n顾然说：“嗯。”", {"a": "顾然", "b": "林先生"}, [None, "a"]
    )
    anns.annotations[-1].speaker_can_anchor = True
    reconcile_speakers(anns, doc, cast)
    assert anns.annotations[0].speaker != "a"


def test_explicit_names_do_not_globalize_a_shared_title():
    doc, cast, anns = story(
        "林沅队长问道：“走吗？”\n陈元队长问道：“几时走？”\n队长说道：“等等。”\n林沅说：“去吧。”\n陈元答：“好。”",
        {"a": "林沅", "b": "陈元", "t": "队长"},
        ["t", "t", "t", "a", "b"],
    )
    for ann in anns.annotations[-2:]:
        ann.speaker_can_anchor = True
    reconcile_speakers(anns, doc, cast)
    assert [a.speaker for a in anns.annotations] == ["a", "b", "t", "a", "b"]
    assert not cast.id_redirects


@pytest.mark.parametrize("signed", [False, True])
def test_name_and_title_require_an_independent_signature_when_only_title_was_extracted(signed):
    doc, cast, anns = story(
        "第一章\n陆平主任说：“进来。”\n周航起身，陆平主任上前说：“请坐。”\n"
        "主任说：“好。”\n第二章\n陆平说：“谢谢。”",
        {"a": "陆平", "t": "主任", "b": "周航"},
        ["t", "b", "t", "a"],
    )
    cast.characters[0].mention_paragraphs = [doc.paragraphs[-1].id]
    anns.annotations[-1].speaker_can_anchor = signed
    mem = reconcile_speakers(anns, doc, cast, targets={anns.annotations[-1].segment_id})
    assert [a.speaker for a in anns.annotations] == (
        ["a", "a", "t", "a"] if signed else ["t", "b", "t", "a"]
    )
    assert not cast.id_redirects
    if signed:
        assert all(c.support == anns.annotations[-1].segment_id for c in mem.changes.values())


def test_summoned_list_cannot_sign_the_next_clause_by_proximity():
    doc, cast, anns = story(
        "周航召集林峰、陆平，集合后说道：“出发。”\n"
        "周航召集林峰、陆平，陆平说：“我来。”\n周航召集林峰、陆平，集合后说道：“走吧。”",
        {"a": "周航", "b": "林峰", "c": "陆平"},
        ["c", "c", "c"],
    )
    first, explicit, manual = anns.annotations
    manual.evidence = "override"
    mem = reconcile_speakers(anns, doc, cast)
    assert first.speaker == "char_unknown" and not first.speaker_can_anchor
    assert mem.flags == {first.segment_id: "listener_conflict"}
    assert manual.speaker == explicit.speaker == "c"


def test_manual_listener_and_thought_are_never_rewritten():
    doc, cast, anns = story(
        "夏雨问：“夏雨，你在吗？”\n夏雨说：“错了。”\n夏雨道：“还好。”\n夏雨说：“停。”",
        {"a": "夏雨", "b": "林川"},
        [None, "b", "b", "a"],
    )
    q, manual, inner, anchor = anns.annotations
    manual.evidence = "override"
    inner.block_type = "thought"
    anchor.speaker_can_anchor = True
    reconcile_speakers(anns, doc, cast)
    assert q.speaker == "char_unknown" and manual.speaker == inner.speaker == "b"


def test_addressed_pair_is_scoped_and_does_not_self_certify():
    doc, cast, anns = story(
        "凌兰问：“船长，等谁？”\n“等你。”", {"a": "凌兰", "b": "船长"}, ["a", None]
    )
    first, last = anns.annotations
    first.speaker_can_anchor = True
    mem = reconcile_speakers(anns, doc, cast)
    assert mem.characters["a"].addressees == {"b": [first.segment_id]}
    assert last.speaker == "char_unknown"


@pytest.mark.parametrize("intro", ["《海港志》曰：", "通知上写着：", "信中写道："])
def test_a_written_citation_is_not_a_new_voice(intro):
    doc, cast, anns = story(intro + "“明日开航。”", {}, [None])
    reconcile_speakers(anns, doc, cast)
    line = anns.annotations[0]
    assert line.block_type == "narration" and not line.speaker and not line.needs_review


def test_manual_and_spoken_recitations_stay_spoken():
    doc, cast, anns = story(
        "来客朗读《夜行记》道：“归去。”\n公告上写着：“停。”", {"a": "来客"}, ["a", "a"]
    )
    anns.annotations[-1].evidence = "override"
    reconcile_speakers(anns, doc, cast)
    assert all(x.block_type == "dialogue" for x in anns.annotations)


def test_two_coordinated_agents_do_not_collapse_to_the_last_name():
    doc, cast, anns = story(
        "忽见桑木、白石道：“请进。”\n桑木对林辰、白石道：“到了。”",
        {"a": "桑木", "b": "白石", "c": "林辰"},
        ["b", "a"],
    )
    reconcile_speakers(anns, doc, cast)
    assert [x.speaker for x in anns.annotations] == ["char_crowd", "a"]
    assert anns.annotations[0].display_name_override == "桑木、白石"


@pytest.mark.parametrize("lead", ["林辰问白石道", "天亮了，林辰向白石说道"])
def test_object_of_reporting_verb_is_listener(lead):
    doc, cast, anns = story(
        f"{lead}：“你听清了吗？”\n林辰说：“你好。”", {"a": "林辰", "b": "白石"}, [None, "a"]
    )
    anns.annotations[-1].speaker_can_anchor = True
    reconcile_speakers(anns, doc, cast)
    assert anns.annotations[0].speaker == "a"


def test_observer_does_not_turn_the_object_into_a_speaker():
    doc, cast, anns = story(
        "走到门前，又见青竹，问道：“找谁？”\n青竹说：“你好。”", {"a": "青竹"}, [None, "a"]
    )
    anns.annotations[-1].speaker_can_anchor = True
    client = Reader("青竹", "又见青竹，问道：")
    reconcile_speakers(anns, doc, cast, llm=client)
    assert not client.calls and anns.annotations[0].speaker == "char_unknown"


def test_one_directional_action_is_checked_but_changed_subject_is_not_guessed():
    doc, cast, anns = story(
        "沈筠走出大厅，转向小童说道：“早。”\n沈筠看着小童，小童问道：“去哪儿？”\n沈筠说：“回去。”",
        {"a": "沈筠", "b": "小童"},
        [None, None, "a"],
    )
    anns.annotations[-1].speaker_can_anchor = True
    client = Reader(evidence="沈筠走出大厅，转向小童说道：")
    reconcile_speakers(anns, doc, cast, llm=client)
    assert len(client.calls) == 1
    assert [a.speaker for a in anns.annotations] == ["a", "char_unknown", "a"]


def test_partial_pipeline_memory_never_contains_the_unselected_chapter(tmp_path):
    source = tmp_path / "novel.txt"
    source.write_text(
        "第一章\n青衣人说道：“早。”\n第二章\n青衣人说：“我叫苏岚。”\n苏岚说：“走。”",
        encoding="utf-8",
    )
    ws = runner.init_workspace(source, tmp_path / "book.n2s", encoding="utf-8")
    doc = runner.ingest(source)

    def build(cid):
        pack, report = runner.build_chapter_selection(
            ws, [cid], expected_source_sha256=doc.normalized_sha256
        )
        assert pack and report.ok
        return json.loads((ws.artifacts_dir / "41_speaker_memory.json").read_bytes())

    first = build("ch_0001")
    assert "苏岚" not in json.dumps(first, ensure_ascii=False)
    previous = json.loads((ws.artifacts_dir / "40_annotations.raw.json").read_bytes())[
        "annotations"
    ]
    final = build("ch_0002")
    raw = json.loads((ws.artifacts_dir / "40_annotations.raw.json").read_bytes())["annotations"]
    assert previous == raw[: len(previous)]
    hero = next(c for c in final["characters"].values() if c["name"] == "苏岚")
    assert "青衣人" in hero["aliases"] and hero["revealed_at"]
    assert hero["first_seen"] == doc.paragraphs[1].id
    turns = [
        a
        for a in json.loads((ws.artifacts_dir / "40_annotations.json").read_bytes())["annotations"]
        if a["speaker"]
    ]
    assert len({a["speaker"] for a in turns}) == 1
    assert [a["display_name_override"] for a in turns] == ["青衣人", "青衣人", None]

    # Existing chapter projects can regenerate a deleted or obsolete index locally.
    path = ws.artifacts_dir / "41_speaker_memory.json"
    path.write_text('{"revision":"v0"}', encoding="utf8")
    assert build("ch_0002") == final

    cache_path = ws.artifacts_dir / ".stage_cache.json"
    stage_path = ws.artifacts_dir / "50_staging.json"
    cache = json.loads(cache_path.read_bytes())
    cache["s5_staging"] = {"raw_key": "old"}
    cache_path.write_text(json.dumps(cache), encoding="utf8")
    expected = stage_path.read_bytes()
    stage_path.write_text('{"scenes":[]}', encoding="utf8")
    originals = {p: p.read_bytes() for p in ws.artifacts_dir.glob("*.raw.json")}
    assert build("ch_0002") == final
    assert stage_path.read_bytes() == expected
    assert all(p.read_bytes() == data for p, data in originals.items())


SENTENCE = "沈筠走过长廊，停下脚步，低声说道："


class Reader:
    def __init__(self, subject="沈筠", evidence=SENTENCE):
        self.proof = SpeakerProof(subject=subject, evidence=evidence)
        self.calls = []

    def complete_structured(self, **kwargs):
        assert kwargs["stage"] == "s4_speaker_evidence"
        self.calls.append(kwargs["prompt"].user)
        return SimpleNamespace(value=self.proof)


def action_story(line="“谁在外面？”"):
    doc, cast, anns = story(
        f"第一章\n{SENTENCE}{line}\n第二章\n沈筠说：“我在。”",
        {"a": "沈筠", "b": "小童"},
        [None, "a"],
    )
    anns.annotations[-1].speaker_can_anchor = True
    return doc, cast, anns


def test_independent_check_reused_and_revalidated_against_current_evidence():
    doc, cast, anns = action_story()
    client = Reader()
    first, later = anns.annotations

    def run(previous=None, model="one", targets=None):
        copy = anns.model_copy(deep=True)
        memory = reconcile_speakers(
            copy, doc, cast, llm=client, previous=previous, targets=targets, model_key=model
        )
        return copy.annotations[0], memory

    assert run(targets=set())[0].speaker == "char_unknown" and not client.calls
    assert run(targets={later.segment_id})[0].speaker == "char_unknown" and not client.calls
    turn, previous = run()
    assert turn.speaker == "a" and turn.speaker_reviewed and not turn.speaker_can_anchor
    assert previous.changes[first.segment_id].support == later.segment_id
    assert first.speaker == "char_unknown" and "小童" not in client.calls[0]
    assert run(previous, targets=set())[0] == turn and len(client.calls) == 1
    assert run(previous, model="two", targets=set())[0].speaker == "char_unknown"
    assert run(previous, model="two")[0] == turn and len(client.calls) == 2
    later.speaker_can_anchor = False
    assert run(previous)[0].speaker == "char_unknown"
    later.speaker_can_anchor = True
    first.evidence = "override"
    assert run(previous)[0].speaker == "char_unknown" and len(client.calls) == 2


@pytest.mark.parametrize("reviewed,expected", [(True, "a"), (False, "b")])
def test_signed_review_can_challenge_an_apparently_certain_model_choice(reviewed, expected):
    doc, cast, anns = story(
        f"{SENTENCE}“谁在外面？”\n沈筠皱眉道：“我在。”", {"a": "沈筠", "b": "小童"}, ["b", "a"]
    )
    first, later = anns.annotations
    first.speaker_reviewed = True
    later.speaker_reviewed = reviewed
    client = Reader()
    result = reconcile_speakers(anns, doc, cast, llm=client)
    assert first.speaker == expected and len(client.calls) == int(reviewed)
    if reviewed:
        assert result.changes[first.segment_id].support == later.segment_id
        assert result.characters["a"].signed_turns == [later.segment_id]


@pytest.mark.parametrize(
    "authored,signed,expected", [(False, False, {"b"}), (True, False, set()), (False, True, set())]
)
def test_only_unconfirmed_future_scene_candidates_are_deferred(
    monkeypatch, authored, signed, expected
):
    from n2s.core.models_internal import ScenePlan, ScenePlanDocument
    from n2s.stages.ai import s4_speakers
    from n2s.stages.ai.cast_refs import CharacterRefs
    from n2s.stages.ai.s4_context import annotation_scope

    doc, cast, _ = story(
        "第一章\n雨停了。“还有谁？”\n第二章\n客人说：“我。”", {"b": "客人"}, [None, "b"]
    )
    first = doc.paragraphs[1]
    cast.characters[0].mention_paragraphs = [doc.paragraphs[-1].id]
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=first.id,
                chapter_id=first.chapter_id,
                start_paragraph=first.id,
                end_paragraph=first.id,
                title="等待",
                characters_present=["b"],
                cast_from_mentions=not authored,
            )
        ]
    )
    scope = annotation_scope(doc, plans, None, None, None, None)
    conversation = s4_speakers._Conversation(
        scope, CharacterRefs(cast.characters, doc.paragraphs, doc.segments), {}
    )
    turn = next(s for s in doc.segments if s.kind == "quote")

    def capture(_llm, _context, _turns, cast, **kwargs):
        assert "b" in cast and "b" in kwargs["review_cast"]
        assert kwargs["deferred"] == expected
        return {}, []

    monkeypatch.setattr(s4_speakers, "read_speakers", capture)
    conversation.solve_batch(Reader(), [first], [turn], {turn.id: "b"} if signed else {}, {}, 400)


@pytest.mark.parametrize(
    ("name", "proof"),
    [
        ("小童", SENTENCE),
        ("沈筠", "沈筠说道："),
        ("沈筠", "沈筠走过长廊"),
        (None, None),
        ("沈筠", None),
    ],
)
def test_incomplete_or_disagreeing_proof_cannot_establish_identity(name, proof):
    doc, cast, anns = action_story()
    reader = Reader(name, proof)
    mem = reconcile_speakers(anns, doc, cast, llm=reader)
    assert len(reader.calls) == 1 and not mem.changes
    assert anns.annotations[0].speaker == "char_unknown" and anns.annotations[0].needs_review
    assert bool(mem.reviews) == (name is None and proof is None)


def test_model_does_not_override_a_listener_or_new_text_from_a_cached_answer():
    doc, cast, anns = action_story()
    client = Reader()
    prev = reconcile_speakers(anns, doc, cast, llm=client)
    for quote in ["“沈筠，你在哪里？”", "“好的。”"]:
        doc, cast, anns = action_story(quote)
        reconcile_speakers(
            anns, doc, cast, llm=client, previous=prev, targets=None if "沈筠" in quote else set()
        )
        assert anns.annotations[0].speaker == "char_unknown"
    assert len(client.calls) == 1


def test_failed_crosscheck_reports_transport_but_never_swallows_budget():
    doc, cast, anns = action_story()
    issues = []

    class Rejected:
        def complete_structured(self, **kwargs):
            raise self.error

    client = Rejected()
    client.error = LLMTransportError("offline")
    reconcile_speakers(anns, doc, cast, llm=client, issues=issues)
    assert [i.code for i in issues] == ["S4_SPEAKER_REQUEST"]
    assert anns.annotations[0].speaker == "char_unknown"
    client.error = BudgetExceeded("stop")
    with pytest.raises(BudgetExceeded):
        reconcile_speakers(anns, doc, cast, llm=client)


def test_scoped_crowd_requests_share_only_exactly_matching_prompts(tmp_path):
    sent = []

    def handle(request):
        sent.append(json.loads(request.content)["messages"][-1]["content"])
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"subject":null,"evidence":null}'}}]}
        )

    client = LLMClient(
        LLMEndpoint(name="test", base_url="http://localhost/v1", model="test", locality="local"),
        cache=RequestCache(tmp_path),
        transport=httpx.MockTransport(handle),
    )
    template = load_prompt("s4_speakers", "v2")
    sampling = Sampling(temperature=0.0)
    source = {"p1": "有人说：“到！”"}

    def run(group, name="沐远", *, old=False):
        variables = dict(
            cast={"char_crowd": group, "a": name},
            source=source,
            targets={"x": "“到！”"},
            feedback={},
            anchors={},
        )
        prompt = (
            template.render(**variables)
            if old
            else speaker_prompt(client, template, sampling, source.values(), **variables)
        )
        client.complete_structured(
            stage="test", prompt=prompt, sampling=sampling, output_model=SpeakerProof
        )
        return prompt

    one = run("众人 / 有人 / 一位")
    two = run("众人 / 有人 / 两位")
    assert one == two and len(sent) == 1
    assert "一位" not in sent[0] and "众人 / 有人" in sent[0]
    assert run("众人 / 一位") != one and len(sent) == 2
    # Replay the exact previous variant only for its own payload. A changed
    # named participant still invalidates the earlier entry.
    legacy = run("众人 / 有人 / 众宾客", "小许", old=True)
    assert run("众人 / 有人 / 众宾客", "小许") == legacy and len(sent) == 3
    scoped = run("众人 / 有人 / 其他人", "小许")
    assert scoped != legacy and len(sent) == 4
    assert run("众人 / 有人 / 众宾客", "小许") == scoped and len(sent) == 4
