"""Blind counterevidence, transfer between registers, and safe refusal cases."""

import json
import re
from types import SimpleNamespace

import pytest

from n2s.core.models import OverrideAnchor, OverrideEntry, OverridesFile
from n2s.core.models_internal import (
    EntityCharacter,
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    StageEvent,
)
from n2s.ingest import ingest_text
from n2s.llm import BudgetExceeded, ContextOverflow, PrivacyBlocked
from n2s.pipeline import runner
from n2s.pipeline.overrides import apply_annotation_overrides
from n2s.stages.ai.s4_speakers import rebind_confirmed_speakers
from n2s.stages.ai.speaker_audit import audit_speakers, prepare_audit
from n2s.stages.ai.speaker_memory import reconcile_speakers


def passage(text, cast, *guesses):
    doc = ingest_text(text, known_names=list(cast.values()))
    people = [
        EntityCharacter(id=cid, display_name=name)
        for cid, name in {**cast, "char_unknown": "？？？", "char_crowd": "众人"}.items()
    ]
    quotes = [s for s in doc.segments if s.kind == "quote"]
    result = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id,
                speaker=cid or "char_unknown",
                block_type="dialogue",
                confidence=0.93 if cid else 0.3,
                needs_review=not cid,
                evidence="grounded_exchange" if cid else "unresolved_speaker",
            )
            for s, cid in zip(quotes, guesses, strict=True)
        ]
    )
    return doc, EntityTable(characters=people), result


class Reader:
    def __init__(self, subject=None, evidence=None, reaction=None, **kw):
        self.kw = dict(role="spoken", subject=subject, evidence=evidence, reaction=reaction, **kw)
        self.calls = []
        self.duplicate = False
        self.error = None

    def complete_structured(self, *, stage, prompt, output_model, sampling):
        assert stage == "s4_context_audit" and sampling.temperature == 0
        self.calls.append(prompt.user)
        if self.error:
            raise self.error
        ids = re.findall(r"编号 (\S+)", prompt.user)
        items = [dict(segment_id=sid, **self.kw) for sid in ids]
        if self.duplicate:
            items *= 2
        return SimpleNamespace(value=output_model.model_validate({"items": items}))


def check(source, reader=None, **kwargs):
    doc, people, lines = source
    cases = prepare_audit(lines, doc, people, kwargs.get("plans"))
    memory = reconcile_speakers(lines, doc, people, disputed={c.segment_id for c in cases})
    audit_speakers(lines, doc, people, memory, llm=reader, prepared=cases, **kwargs)
    return memory


@pytest.mark.parametrize("mode", ["exit", "unsubstantiated", "return", "phone", "manual", "cut"])
def test_only_an_unexplained_onstage_voice_after_a_grounded_exit_is_disputed(mode):
    middle = "第二章\n" if mode == "cut" else "林霜回来了。\n" if mode == "return" else ""
    data = passage(f"第一章\n林霜走了。\n{middle}“等等。”", {"a": "林霜"}, "a")
    doc, _, rows = data
    line = rows.annotations[0]
    if mode == "phone":
        line.presence = "offscreen"
    if mode == "manual":
        line.evidence = "override"
    for s in doc.segments:
        if "林霜" in s.text:
            rows.annotations.append(
                SegmentAnnotation(
                    segment_id=s.id,
                    staging_events=[
                        StageEvent(
                            kind="enter" if "回来" in s.text else "exit",
                            subjects=["a"],
                            evidence_text="无此原文" if mode == "unsubstantiated" else s.text,
                        )
                    ],
                )
            )
    memory = check(data)
    assert memory.flags == ({line.segment_id: "speaker_after_exit"} if mode == "exit" else {})
    assert line.speaker == "a" and line.needs_review == (mode == "exit")


def test_vocative_in_unsigned_dialogue_cannot_confirm_the_listener_or_the_next_guess():
    data = passage("“林霜，你到了吗？”\n“等一等。”", {"a": "林霜"}, "a", "a")
    first, second = data[2].annotations
    second.speaker_anchor = first.segment_id
    memory = check(data)
    assert memory.flags == {
        first.segment_id: "listener_conflict",
        second.segment_id: "disputed_anchor",
    }
    assert first.needs_review and second.needs_review


@pytest.mark.parametrize("action", ["离开了", "没有离开", "准备离开"])
def test_exit_without_staging_requires_an_actual_departure(action):
    data = passage(f"林霜{action}。\n“还有一件事。”", {"a": "林霜"}, "a")
    data[2].annotations.append(
        SegmentAnnotation(
            segment_id=data[0].segments[0].id,
            actor="a",
            action="leave",
            presence="exit",
        )
    )
    assert bool(check(data).flags) == (action == "离开了")


def test_one_weak_tag_attested_only_in_a_future_chapter_is_not_silent():
    data = passage("第一章\n管事指道：“这边。”\n第二章\n管事告假了。", {"a": "管事"}, "a")
    data[1].characters[0].mention_paragraphs = [data[0].paragraphs[-1].id]
    line = data[2].annotations[0]
    line.speaker_basis = "explicit_cue"
    memory = check(data)
    assert memory.flags == {line.segment_id: "unverified_identity"}
    assert line.speaker == "a" and line.needs_review


@pytest.mark.parametrize(
    ("name", "other", "pronoun", "work"),
    [
        ("唐郁", "周清", "她", "走下讲台"),
        ("陆绍", "白帆", "他", "推开舱门"),
        ("小金", "浮标", "它", "移动机械臂"),
    ],
)
@pytest.mark.parametrize("reverse", [True, False])
def test_unique_actor_survives_renaming_and_order(name, other, pronoun, work, reverse):
    cast = {"u": name, "v": other}
    if reverse:
        cast = dict(reversed(cast.items()))
    antecedent = name + work
    uncertain = f"{antecedent}。{pronoun}转身道：“准备好了吗？”"
    aside = f"{other}说：“外面很冷。”"
    data = passage(
        "\n".join([aside, uncertain] if reverse else [uncertain, aside]),
        cast,
        *(["v", None] if reverse else [None, "v"]),
    )
    line = data[2].annotations[int(reverse)]
    reader = Reader(name, antecedent)
    memory = check(data, reader)
    assert line.speaker == "u" and line.speaker_reviewed and not line.speaker_can_anchor
    assert memory.changes[line.segment_id].basis == "pronoun"
    assert len(reader.calls) == 1 and "char_unknown" not in reader.calls[0]
    assert "unresolved_speaker" not in reader.calls[0] and "pronoun" not in reader.calls[0]


@pytest.mark.parametrize(
    "prior",
    ["沈棠遇见谷舟", "沈棠和谷舟坐下", "谷舟望着沈棠", "沈棠的手表坏了", "沈棠身旁有人走动"],
)
def test_competing_antecedents_or_possession_do_not_license_a_guess(prior):
    data = passage(f"{prior}。他低声说：“很晚了。”", {"u": "沈棠", "v": "谷舟"}, None)
    reader = Reader("沈棠", prior)
    assert not check(data, reader).changes and not reader.calls


@pytest.mark.parametrize(
    ("name", "recipient", "title"),
    [
        ("佟溪", "谷秋", "主任"),
        ("曲川", "穆言", "将军"),
        ("北辰", "星桥", "舰长"),
    ],
)
def test_local_title_is_not_global_identity(name, recipient, title):
    tag = name + title + "说："
    data = passage(f"{tag}“{recipient}，你先走。”", {"p": name, "q": recipient, "r": title}, "r")
    line = data[2].annotations[0]
    line.speaker_can_anchor = True
    reader = Reader(name, tag)
    memory = check(data, reader)
    assert line.speaker == "p" and memory.changes[line.segment_id].basis == "title_in_signature"
    assert not memory.characters["r"].signed_turns
    assert not data[1].id_redirects


@pytest.mark.parametrize(
    ("speaker", "targets"),
    [("雅宁", ["博远", "向南"]), ("向南", ["雅宁", "博远"]), ("博远", ["向南"])],
)
def test_listener_list_is_not_a_chorus_or_a_speaker(speaker, targets):
    tag = f"{speaker}对{'、'.join(targets)}说："
    data = passage(f"{tag}“先离开这里。”", {"p": speaker, **{n: n for n in targets}}, targets[-1])
    line = data[2].annotations[0]
    line.speaker_can_anchor = True
    memory = check(data, Reader(speaker, tag))
    assert memory.changes[line.segment_id].basis == "listener_conflict"
    assert line.speaker == "p" and not line.speaker_members


@pytest.mark.parametrize("initial", ["b", "c", None])
def test_a_complete_listener_list_needs_no_model_even_if_the_last_name_was_strong(initial):
    data = passage(
        "蓝衣客对江川、罗茵说：“等等。”", {"a": "蓝衣客", "b": "江川", "c": "罗茵"}, initial
    )
    line = data[2].annotations[0]
    line.speaker_can_anchor = bool(initial)
    reader = Reader()
    memory = check(data, reader)
    assert line.speaker == "a" and not line.speaker_members and not line.speaker_can_anchor
    assert not memory.flags and not reader.calls
    assert not memory.characters["c"].signed_turns


def test_registered_action_cannot_outvote_the_actor():
    data = passage("一位值夜的门卫，拦住问道：“去哪儿？”", {"guard": "门卫", "bad": "拦住"}, "bad")
    line = data[2].annotations[0]
    memory = check(data, Reader("门卫", "门卫，拦住问道"))
    assert line.speaker == "guard" and memory.changes[line.segment_id].basis == "action_as_person"


def test_addressed_reply_requires_signed_question_and_unique_addressee():
    data = passage("苗佳问：“尹城，出发吗？”\n“好。”", {"u": "苗佳", "v": "尹城"}, "u", None)
    first, second = data[2].annotations
    reader = Reader("尹城", "尹城，出发吗？")
    assert not check(data, reader).changes and not reader.calls
    first.speaker_can_anchor = True
    memory = check(data, reader)
    assert second.speaker == "v" and memory.changes[second.segment_id].source == first.segment_id
    assert not second.speaker_can_anchor


@pytest.mark.parametrize("separator", ["\n第二章\n", "\n"])
def test_question_never_spans_a_chapter_or_scene(separator):
    data = passage(
        f"第一章\n苗佳问：“尹城，出发吗？”{separator}“好。”", {"u": "苗佳", "v": "尹城"}, "u", None
    )
    data[2].annotations[0].speaker_can_anchor = True
    reader = Reader("尹城", "尹城，出发吗？")
    plans = None
    if separator == "\n":
        plans = ScenePlanDocument(
            scenes=[
                ScenePlan(
                    scene_key=p.id,
                    start_paragraph=p.id,
                    end_paragraph=p.id,
                    title=p.id,
                    chapter_id=p.chapter_id,
                )
                for p in data[0].paragraphs
                if not p.is_heading
            ]
        )
    assert not check(data, reader, plans=plans).changes and not reader.calls


@pytest.mark.parametrize("reaction", ["闻声回答", None, "我会去", "另一位同学应声"])
def test_audibility_requires_a_cited_reaction_from_a_second_person(reaction):
    data = passage(
        "凌青想了想说：“你去吗？”\n冯夕闻声回答：“我会去。”", {"u": "凌青", "v": "冯夕"}, "u", "v"
    )
    first = data[2].annotations[0]
    first.block_type = "thought"
    memory = check(data, Reader("凌青", "凌青想了想说", reaction))
    if reaction == "闻声回答":
        assert (
            first.block_type == "dialogue"
            and memory.changes[first.segment_id].basis == "audible_reply"
        )
    else:
        assert first.block_type == "thought" and first.needs_review
        assert first.segment_id in memory.flags


@pytest.mark.parametrize("verb", ["心想", "心里道", "默念", "心中暗想"])
def test_explicit_thought_even_when_the_next_turn_sounds_related(verb):
    data = passage(
        f"荣朔{verb}：“饿了吗？”\n穆梨回答：“不饿。”", {"u": "荣朔", "v": "穆梨"}, "u", "v"
    )
    first = data[2].annotations[0]
    first.block_type = "thought"
    reader = Reader("荣朔", "荣朔" + verb, "穆梨回答")
    assert not check(data, reader).changes and not reader.calls and first.block_type == "thought"


def conflict():
    data = passage("金宁对余华说：“请下车。”", {"u": "金宁", "v": "余华", "x": "未出场角色"}, "v")
    data[2].annotations[0].speaker_can_anchor = True
    return data


@pytest.mark.parametrize(
    "defect", ["bare", "listener", "invented", "self", "duplicated", "abstain", "inner", "privacy"]
)
def test_reject_bad_evidence_despite_an_initial_high_confidence(defect):
    data = conflict()
    line = data[2].annotations[0]
    reader = Reader("金宁", "金宁对余华说")
    if defect == "bare":
        reader.kw["evidence"] = "金宁"
    elif defect == "listener":
        reader.kw["subject"] = "余华"
    elif defect == "invented":
        reader.kw["evidence"] = "金宁点头说"
    elif defect == "self":
        reader.kw["evidence"] = "请下车"
    elif defect == "duplicated":
        reader.duplicate = True
    elif defect == "abstain":
        reader.kw["role"] = "unknown"
    elif defect == "inner":
        reader.kw["role"] = "inner"
    elif defect == "privacy":
        reader.error = PrivacyBlocked("offline")
    issues = []
    memory = check(data, reader, issues=issues)
    assert line.needs_review and line.speaker == "v" and not line.speaker_can_anchor
    assert memory.flags == {line.segment_id: "listener_conflict"}
    assert not memory.changes and len(reader.calls) == 1 and "未出场角色" not in reader.calls[0]
    assert "S4_SPEAKER_CONFLICT" in {i.code for i in issues}


def test_budget_exception_must_stop_processing():
    reader = Reader()
    reader.error = BudgetExceeded()
    with pytest.raises(BudgetExceeded):
        check(conflict(), reader)


@pytest.mark.parametrize("accept", [True, False])
def test_replay_requires_same_excerpt_and_model_and_rechecks_identity(accept):
    reader = Reader("金宁", "金宁对余华说")
    if not accept:
        reader.kw["role"] = "unknown"
    first = check(conflict(), reader, model_key="m1")
    again = check(conflict(), reader, model_key="m1", previous=first, targets=set())
    assert len(reader.calls) == 1 and first.changes == again.changes and first.flags == again.flags
    assert bool(again.changes) is accept
    changed = conflict()
    changed[0].segments[-1].text = "“今晚见。”"
    assert not check(changed, reader, model_key="m1", previous=first, targets=set()).changes
    check(conflict(), reader, model_key="m2", previous=first)
    assert len(reader.calls) == 2
    data = conflict()
    data[1].characters[0].id = "new"
    result = check(data, reader, previous=first, model_key="m1")
    assert len(reader.calls) == 2
    if accept:
        assert next(iter(result.changes.values())).speaker == "new"


def test_manual_correction_is_never_a_target():
    data = conflict()
    line = data[2].annotations[0]
    line.evidence = "override"
    before = line.model_dump()
    reader = Reader("金宁", "金宁对余华说")
    memory = check(data, reader)
    assert not memory.flags and not reader.calls and line.model_dump() == before


@pytest.mark.parametrize("reason", ["missing", "conflict", "manual"])
def test_last_pass_recovers_only_an_undisputed_unknown(reason):
    doc, people, rows = passage("宁江说：“走吧。”", {"n": "宁江"}, None)
    line = rows.annotations[0]
    if reason == "manual":
        line.evidence = line.speaker_basis = "override"
    memory = reconcile_speakers(SceneAnnotationsDocument(), doc, people)
    if reason == "conflict":
        memory.flags[line.segment_id] = "signed_conflict"
    audit_speakers(rows, doc, people, memory, prepared=[])
    rebind_confirmed_speakers(rows, doc, people)
    if reason == "missing":
        assert line.speaker == "n" and not line.needs_review
    else:
        assert line.speaker == "char_unknown" and not line.speaker_can_anchor
        if reason == "conflict":
            assert line.needs_review


def test_acting_edit_does_not_certify_the_wrong_speaker_or_replace_an_independent_actor():
    doc, people, rows = passage(
        "金宁对余华说：“请下车。”余华点头。", {"u": "金宁", "v": "余华"}, "v"
    )
    line = rows.annotations[0]
    line.speaker_can_anchor = True
    line.actor, line.action, line.action_evidence = "v", "nod", "余华点头"
    line.target = line.with_character = "u"
    edit = OverrideEntry(
        id="acting",
        op="set_block_field",
        field="expression",
        value="sad",
        anchor=OverrideAnchor(segment=line.segment_id),
    )
    effective = apply_annotation_overrides(rows, OverridesFile(entries=[edit]), doc)
    check((doc, people, effective), Reader("金宁", "金宁对余华说"))
    rebind_confirmed_speakers(effective, doc, people)
    result = effective.annotations[0]
    assert result.speaker == "u" and result.target is None and result.with_character is None
    assert (result.expression, result.actor, result.action) == ("sad", "v", "nod")
    assert line.speaker == "v"


def test_an_old_inferred_reply_cannot_anchor_another_reply():
    data = passage(
        "宁江说：“走吧。”\n“等等。”\n“怎么了？”", {"n": "宁江", "l": "方岭"}, "n", "l", "n"
    )
    first, reply, tail = data[2].annotations
    first.speaker_can_anchor = reply.speaker_can_anchor = True
    reply.speaker_anchor = first.segment_id
    tail.speaker_anchor = reply.segment_id
    reply.speaker_basis = tail.speaker_basis = "reply_to_prev"
    memory = check(data)
    assert not reply.speaker_can_anchor and not reply.needs_review
    assert tail.needs_review and memory.flags[tail.segment_id] == "disputed_anchor"


@pytest.mark.parametrize("basis", ["remembered_speech", "written_citation", "imagined_exchange"])
def test_a_reported_question_is_not_live_evidence_in_an_old_project(basis):
    doc, people, rows = passage(
        "宁江问：“方岭，你走吗？”\n“走。”", {"n": "宁江", "l": "方岭"}, "n", None
    )
    question, answer = rows.annotations
    question.speaker_can_anchor = True
    question.speaker_basis = basis
    assert not prepare_audit(rows, doc, people, None)
    check((doc, people, rows))
    assert answer.speaker == "char_unknown" and not question.speaker_can_anchor


def test_a_disputed_anchor_cannot_change_dependent_lines_by_inheritance():
    data = passage(
        "方夏对彭双说：“停。”\n“继续。”\n“等一等。”", {"u": "方夏", "v": "彭双"}, "v", "v", "v"
    )
    first, second, third = data[2].annotations
    first.speaker_can_anchor = True
    second.speaker_anchor = first.segment_id
    third.speaker_anchor = second.segment_id
    second.speaker_basis = third.speaker_basis = "continue_same"
    memory = check(data, Reader("方夏", "方夏对彭双说"))
    assert first.speaker == "u" and not memory.characters["v"].signed_turns
    assert [a.speaker for a in (second, third)] == ["v", "v"]
    assert all(a.needs_review and not a.speaker_can_anchor for a in (second, third))
    assert set(memory.flags) == {second.segment_id, third.segment_id}


def test_overflow_splits_batches_without_mixing_chapters():
    class SmallReader(Reader):
        def complete_structured(self, **kwargs):
            if kwargs["prompt"].user.count("编号 ") > 1:
                self.calls.append(kwargs["prompt"].user)
                raise ContextOverflow()
            return super().complete_structured(**kwargs)

    reader = SmallReader("金宁", "金宁对余华说")
    data = passage(
        "第一章\n金宁对余华说：“走。”\n金宁对余华说：“等等。”\n第二章\n金宁对余华说：“到了。”",
        {"u": "金宁", "v": "余华"},
        "v",
        "v",
        "v",
    )
    assert len(check(data, reader).changes) == 3
    assert (
        len(reader.calls) == 4 and "到了" not in reader.calls[0] and "等等" not in reader.calls[-1]
    )


@pytest.mark.parametrize(
    ("tag", "label", "expected"),
    [
        ("明雅和向南齐答", "明雅和向南", ["u", "v"]),
        ("向南、明雅齐声答道", "向南、明雅", ["v", "u"]),
        ("向南与明雅一同说", "向南与明雅", ["v", "u"]),
        ("明雅、向南、庄辰异口同声道", "明雅、向南、庄辰", ["u", "v", "w"]),
        ("大家齐声说", None, []),
        ("众人道", None, []),
        ("队员们纷纷说", "队员们", []),
        ("两名学生异口同声说", "两名学生", []),
        ("正忙着，门外走出明雅、庄辰问道", "明雅、庄辰", ["u", "w"]),
        ("向南、庄辰，拱手行礼，说", "向南、庄辰", ["v", "w"]),
        ("那三名学生、两名老师，一同上前，问道", "三名学生、两名老师", []),
        ("那些侍卫闻言，无不欢喜，都道", "那些侍卫", []),
        ("这些僧人一见了，吓得直发抖，都跪下道", "这些僧人", []),
        ("其中有两名带路的差役问道", "两名带路的差役", []),
    ],
)
def test_named_and_unnamed_chorus(tag, label, expected):
    data = passage(f"{tag}：“同意。”", {"u": "明雅", "v": "向南", "w": "庄辰"}, "v")
    check(data)
    a = data[2].annotations[0]
    assert (
        a.speaker == "char_crowd"
        and a.speaker_members == expected
        and a.display_name_override == label
    )


@pytest.mark.parametrize(
    "tag",
    [
        "诸葛安说",
        "余和声道",
        "许齐答",
        "谷宁请余和声说",
        "队员们中的一人说",
        "谷宁与许齐商量后说",
        "谷宁、谷宁齐声说",
        "谷宁朝许齐、余和声说",
        "谷宁叫来许齐、余和声，上前问道",
        "两名学生、三位老师的代表，行礼，问道",
        "许齐、余和声交换意见，许齐说",
        "那些侍卫闻言，许齐独自答道",
        "那些侍卫中有一人道",
        "其中有两个差役的朋友说",
    ],
)
def test_singular_names_and_listeners_are_not_collective(tag):
    data = passage(
        f"{tag}：“不行。”", {"u": "谷宁", "v": "许齐", "w": "余和声", "z": "诸葛安"}, "u"
    )
    check(data)
    assert data[2].annotations[0].speaker == "u" and not data[2].annotations[0].speaker_members


@pytest.mark.parametrize("intro", ["", "后面走来", "片刻后，门外走来"])
def test_a_unison_suffix_inside_a_listed_name_is_part_of_the_name(intro):
    data = passage(f"{intro}高原、宋齐问道：“手电呢？”", {"a": "高原", "b": "宋齐"}, "b")
    data[2].annotations[0].speaker_can_anchor = True
    check(data)
    line = data[2].annotations[0]
    assert line.speaker == "char_crowd" and line.display_name_override == "高原、宋齐"
    assert line.speaker_members == ["a", "b"]


def test_crowd_members_survive_pack_and_raw_annotations_remain_immutable(tmp_path):
    source = tmp_path / "stage.txt"
    source.write_text(
        "苏榆说：“准备好了吗？”\n温岚说：“好了。”\n苏榆、温岚齐声答道：“收到！”", encoding="utf8"
    )
    ws = runner.init_workspace(source, tmp_path / "stage.n2s", encoding="utf-8")
    pack, report = runner.build_workspace(ws)
    assert report.ok
    people = {c.display_name: c.id for c in pack.characters}
    group = next(
        b
        for scene in pack.scenes.values()
        for b in scene.blocks
        if getattr(b, "speaker", None) == "char_crowd"
    )
    assert group.extensions["n2s.speaker_members"] == [people["苏榆"], people["温岚"]]
    assert group.display_name_override == "苏榆、温岚"
    raw = json.loads((ws.artifacts_dir / "40_annotations.raw.json").read_bytes())
    assert all("speaker_members" not in a for a in raw["annotations"])


@pytest.mark.parametrize(
    ("plural", "action"), [("众校友", "不约而同地起立"), ("众旅客", "又"), ("众船员", "连忙举手")]
)
def test_a_named_group_never_swallows_the_following_action(plural, action):
    data = passage(f"{plural}{action}问道：“怎么了？”", {"g": plural}, "g")
    memory = check(data)
    a = data[2].annotations[0]
    assert a.speaker == "g" and not a.display_name_override and not memory.changes


@pytest.mark.parametrize(
    ("person", "bad", "verb"),
    [("梅虹", "梅虹报", "报道"), ("路桥", "路桥问", "问道"), ("顾研", "顾研答", "答道")],
)
def test_registered_name_and_reporting_verb_can_overlap(person, bad, verb):
    tag = person + verb + "："
    data = passage(f"天色渐暗，{tag}“还有多远？”", {"u": person, "bad": bad}, "bad")
    reader = Reader(person, tag)
    memory = check(data, reader)
    a = data[2].annotations[0]
    assert a.speaker == "u" and memory.changes[a.segment_id].basis == "verb_boundary"


def test_an_explicit_new_subject_after_a_clause_break_is_a_counterexample():
    data = passage("苏云打开窗户，王棋问道：“风大吗？”", {"u": "苏云", "v": "王棋"}, "u")
    a = data[2].annotations[0]
    a.speaker_can_anchor = True
    memory = check(data, Reader("王棋", "王棋问道"))
    assert a.speaker == "v" and memory.changes[a.segment_id].basis == "signed_conflict"


@pytest.mark.parametrize(
    ("intro", "evidence", "expected"),
    [
        ("郑华大声朗读", "郑华大声朗读", True),
        ("郑华呼喊", "郑华呼喊", True),
        ("郑华给小狗取名叫", "郑华给小狗取名叫", False),
    ],
)
def test_spoken_text_and_quoted_names(intro, evidence, expected):
    data = passage(f"{intro}：“小池”", {"p": "郑华"}, None)
    a = data[2].annotations[0]
    a.block_type = "narration"
    a.evidence = "quoted_mention"
    a.speaker = None
    memory = check(data, Reader("郑华", evidence))
    assert bool(memory.changes) == expected and a.speaker == ("p" if expected else None)


@pytest.mark.parametrize("address", ["卓君、谭乐", "卓君，谭乐", "大家", "在场的人"])
def test_a_question_to_multiple_people_does_not_establish_the_next_speaker(address):
    data = passage(
        f"李雪问：“{address}，出发吗？”\n“好。”", {"u": "李雪", "v": "卓君", "w": "谭乐"}, "u", None
    )
    data[2].annotations[0].speaker_can_anchor = True
    reader = Reader("卓君", "卓君，出发吗？")
    assert not check(data, reader).changes and not reader.calls


@pytest.mark.parametrize(("role", "name"), [("店员", "温宁"), ("跟班", "沈家昕"), ("向导", "韩语")])
@pytest.mark.parametrize("corroborated", [False, True])
def test_a_role_and_a_name_may_be_the_same_person(role, name, corroborated):
    data = passage(
        f"{name}走进屋。\n{role}道：“我到了。”\n{role}说：“早安。”",
        {"p": name, "g": role},
        "p",
        "g",
    )
    first, later = data[2].annotations
    later.speaker_can_anchor = corroborated
    reader = Reader(role, role + "道：")
    memory = check(data, reader)
    assert first.speaker == "p" and not memory.changes and not data[1].id_redirects
    assert first.needs_review and not first.speaker_can_anchor and not reader.calls


def test_anonymous_shout_cannot_be_assigned_to_whoever_is_nearby():
    data = passage("凌初经过走廊，忽然听到有人大喊“快走！”", {"a": "凌初"}, "a")
    line = data[2].annotations[0]
    reader = Reader("凌初", "凌初经过走廊")
    memory = check(data, reader)
    assert memory.flags == {line.segment_id: "unidentified_voice"} and not reader.calls
    assert line.speaker == "a" and line.needs_review


@pytest.mark.parametrize("head", ["许曼、张西推门进来", "两名学生", "一群孩子"])
def test_uncertain_group_cannot_promote_an_unmentioned_individual(head):
    data = passage(f"{head}问道：“几点了？”", {"a": "赵运"}, "a")
    memory = check(data)
    assert set(memory.flags.values()) == {"possible_group"}
    assert data[2].annotations[0].needs_review and not memory.changes


@pytest.mark.parametrize("tag", ["陈青和唐瑶对视了一眼", "陈青与唐瑶沉默片刻，点点头"])
def test_shared_gesture_requires_review_without_inventing_a_chorus(tag):
    data = passage(f"{tag}，“确定？”", {"a": "陈青", "b": "唐瑶"}, "a")
    line = data[2].annotations[0]
    reader = Reader()
    memory = check(data, reader)
    assert memory.flags == {line.segment_id: "possible_group"}
    assert line.needs_review and not line.speaker_can_anchor and not reader.calls
    assert line.speaker == "a" and not line.speaker_members and not memory.changes


@pytest.mark.parametrize("tag", ["陈青看着唐瑶点点头", "陈青和唐瑶对视一眼，陈青问道"])
def test_single_subject_is_distinct_from_a_shared_gesture(tag):
    data = passage(f"{tag}，“确定？”", {"a": "陈青", "b": "唐瑶"}, "a")
    assert not check(data).flags


@pytest.mark.parametrize("beat", ["叹了口气", "笑了一声"])
def test_matching_inline_cues_can_displace_only_a_provisional_guess(beat):
    cast = {"a": "江岚", "b": "叶文", "c": "陈青"}
    data = passage(f"“来晚了。”江岚{beat}，“赶不上车了。”", cast, "b", "a")
    first, second = data[2].annotations
    first.evidence, first.needs_review = "provisional_exchange", True
    first.target = "c"
    second.speaker_reviewed = True
    memory = check(data)
    change = memory.changes[first.segment_id]
    assert change.previous == "b" and change.support == second.segment_id
    assert change.source == data[0].segments[1].id
    assert first.speaker == "a" and not first.needs_review and first.target is None
    assert not first.speaker_can_anchor and not memory.characters["a"].signed_turns


def test_named_expression_can_continue_one_reviewed_turn():
    data = passage(
        "“等等！”叶文一脸疑惑，仿佛他是个外人，“钥匙在哪儿？”\n“这里。”",
        {"b": "叶文"},
        "b",
        None,
        None,
    )
    first, second, last = data[2].annotations
    first.speaker_reviewed = True
    memory = check(data)
    assert memory.changes[second.segment_id].support == first.segment_id
    assert second.speaker == "b" and not second.speaker_can_anchor
    assert last.speaker == "char_unknown"


@pytest.mark.parametrize(
    "text",
    [
        "“走吗？”江岚叹了口气，“好吧。”",
        "“快走。”江岚叹了口气，“江岚，等等！”",
        "“江岚，快来！”江岚一脸疑惑，“什么事？”",
        "“等等！”江岚满脸紧张，叶文转过头，“什么？”",
        "“等等！”江岚满脸紧张，\n“什么？”",
    ],
)
def test_inline_evidence_stops_at_a_reply_vocative_or_new_subject(text):
    data = passage(text, {"a": "江岚", "b": "叶文"}, "a", None)
    data[2].annotations[0].speaker_reviewed = True
    assert not check(data).changes


@pytest.mark.parametrize("evidence", ["override", "grounded_exchange", "provisional_exchange"])
def test_inline_evidence_never_uses_an_unreviewed_guess_or_changes_a_firm_reading(evidence):
    data = passage("“来晚了。”江岚叹了口气，“赶不上车了。”", {"a": "江岚", "b": "叶文"}, "b", "a")
    first, second = data[2].annotations
    first.evidence = evidence
    first.needs_review = evidence == "provisional_exchange"
    second.speaker_reviewed = not first.needs_review
    assert not check(data).changes and first.speaker == "b"


def test_longer_verbatim_evidence_can_contain_the_reporting_clause():
    data = conflict()
    data[0].segments[0].text = "车停了。金宁对余华说："
    reader = Reader("金宁", "车停了。金宁对余华说：")
    memory = check(data, reader)
    assert len(memory.changes) == 1 and data[2].annotations[0].speaker == "u"


@pytest.mark.parametrize(
    ("tag", "old_name", "subject", "reported"),
    [
        ("鹿云主任笑道", "主任", "鹿云", "鹿云主任"),
        ("周平队长开口道", "队长", "周平", "周平"),
        ("金顺答道", "金顺答", "金顺", "金顺"),
        ("一名值班的站员，拦住问道", "拦住", "站员", "站员"),
    ],
)
def test_a_late_registration_uses_only_an_unchanged_blind_reading(tag, old_name, subject, reported):
    source = f"{tag}：“这是哪儿？”"
    first = passage(source, {"old": old_name}, "old")
    reader = Reader(reported, tag)
    unresolved = check(first, reader, model_key="fixed")
    assert len(reader.calls) == 1 and unresolved.audits and not unresolved.changes
    assert first[2].annotations[0].speaker == "old" and first[2].annotations[0].needs_review
    # Only a new entity is available. This old turn is outside the model targets.
    after = passage(source, {"old": old_name, "new": subject}, "old")
    memory = check(after, reader, previous=unresolved, targets=set(), model_key="fixed")
    assert len(reader.calls) == 1 and len(memory.changes) == 1
    assert after[2].annotations[0].speaker == "new" and not memory.flags
    # Editing the source prevents the earlier model proof from being replayed.
    revised = passage(source.replace("哪儿", "哪里"), {"old": old_name, "new": subject}, "old")
    result = check(revised, reader, previous=unresolved, targets=set(), model_key="fixed")
    assert len(reader.calls) == 1 and not result.changes and result.flags


def test_multiple_professional_labels_can_confirm_the_original_speaker():
    data = passage("赵珂停下脚步，点头道：“同意。”", {"u": "赵珂", "v": "点头"}, "u")
    original = data[2].annotations[0]
    memory = check(data, Reader("赵珂", "赵珂停下脚步，点头道："))
    assert not memory.changes and not memory.flags and original.speaker == "u"


@pytest.mark.parametrize("is_manual", [True, False])
def test_literal_list_outranks_an_automatic_last_name_but_not_an_override(is_manual):
    data = passage("顾童、吴敏道：“同意。”\n“走吧。”", {"a": "顾童", "b": "吴敏"}, "b", "b")
    first, second = data[2].annotations
    first.speaker_can_anchor = True
    first.evidence = "override" if is_manual else "explicit_tag"
    first.speaker_basis = "override" if is_manual else "explicit_cue"
    second.speaker_anchor = first.segment_id
    second.speaker_basis = "continue_same"
    memory = check(data)
    if is_manual:
        assert first.speaker == "b" and not memory.changes and not memory.flags
    else:
        assert first.speaker == "char_crowd" and first.speaker_members == ["a", "b"]
        assert not memory.characters["b"].signed_turns
        assert not first.speaker_can_anchor and second.needs_review
