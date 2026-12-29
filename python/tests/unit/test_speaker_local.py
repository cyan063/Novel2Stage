"""Independent speaker proofs, directed replies and temporary titles in modern prose."""

from types import SimpleNamespace

import pytest

from n2s.core.models_internal import (
    EntityCharacter,
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.ingest import ingest_text
from n2s.stages.ai.dialogue import read_speakers
from n2s.stages.ai.speaker_audit import audit_speakers, prepare_audit
from n2s.stages.ai.speaker_memory import SPEAKER_MEMORY_REVISION, SpeakerMemory, reconcile_speakers


def review(text, **fields):
    cast = {"l": "林珊", "h": "何远", "p": "裴宁"}
    doc = ingest_text(text, known_names=list(cast.values()))
    turn = next(s for s in reversed(doc.segments) if s.kind == "quote")
    decision = dict(
        segment_id=turn.id,
        speaker_id="l",
        role="spoken",
        paragraphs=[turn.paragraph_id],
        basis="attribution",
    )
    decision.update(fields)

    class Reader:
        def complete_structured(self, *, stage, output_model, **kw):
            if stage == "s4_speakers":
                return SimpleNamespace(value=output_model(items=[]))
            if stage == "s4_turn_identity":
                return SimpleNamespace(
                    value=output_model(role="unknown", speaker_id=None, supporting_lines=[])
                )
            assert stage == "s4_speaker_check"
            return SimpleNamespace(value=output_model(items=[decision]))

    rows, issues = read_speakers(Reader(), doc.paragraphs, [turn], cast, nearby=doc.segments)
    return rows[turn.id], issues


@pytest.mark.parametrize(
    "extra",
    [
        {"addressee_id": "p"},
        {"addressee_id": "off_list"},
        {"addressed_as": "何经理"},
    ],
)
@pytest.mark.parametrize("tag", ["林珊说：", "林珊摇了摇头，低声说：", "林珊接过合同说："])
def test_bad_listener_cannot_erase_or_promote_a_literal_speaker(tag, extra):
    row, issues = review(tag + "“何远，开会了。”", **extra)
    assert not issues and row.speaker_id == "l" and row.reviewed
    assert row._isolated and not row._can_anchor and not row.anchor_ref


@pytest.mark.parametrize(
    ("text", "extra"),
    [
        ("林珊问：“林珊，有空吗？”", {"addressee_id": "p"}),
        ("林珊说：“何远，下车。”", {"addressee_id": "l"}),
        ("林珊说：“何远，下车。”", {"addressee_id": "p", "paragraphs": ["p_888888"]}),
        ("林珊又问：“走吗？”裴宁说：“何远，走。”", {"addressee_id": "p"}),
        (
            "林珊问：“走吗？”\n“何远，走。”",
            {"addressee_id": "p", "basis": "exchange", "paragraphs": [1, 2]},
        ),
        ("何远看着林珊说：“裴宁，走。”", {"addressee_id": "h"}),
    ],
)
def test_listener_exception_requires_this_very_turn_and_one_distinct_subject(text, extra):
    row, _ = review(text, **extra)
    assert row.speaker_id is None and not row._can_anchor


@pytest.mark.parametrize(
    ("text", "extra"),
    [
        ("他对林珊说：“林珊。”", {}),
        ("何远说：“林珊。”", {}),
        ("“领航员！林珊。”", {"addressee_id": "l"}),
        ("“领航员！林珊。”", {"addressed_as": "林珊"}),
        ("他望着林珊。\n“林珊。”", {"paragraphs": [1]}),
        ("他望着林珊。\n“何远。”", {}),
        ("“录音里只有‘林珊’。”", {}),
    ],
)
def test_self_identification_requires_local_name_and_no_conflicting_listener_or_subject(
    text, extra
):
    row, _ = review(text, basis="self_identification", **extra)
    assert row.speaker_id is None and not row._can_anchor


@pytest.mark.parametrize(
    ("text", "name", "basis", "ok"),
    [
        ("维修员点了点头，低声说：“线路通了。”", "维修员", "attribution", True),
        ("门外有人说：“我叫沈秋。刚来报到。”", "沈秋", "self_identification", True),
        ("远处有人答道：“吾乃陈越。”", "陈越", "self_identification", True),
        ("窗外有人说：“我叫沈秋来过了。”", "沈秋", "self_identification", False),
        ("窗外有人说：“原话是‘我叫沈秋。’”", "沈秋", "self_identification", False),
        ("门外有人说：“如果我叫沈秋，就好办了。”", "沈秋", "self_identification", False),
        ("林珊看着维修员问：“能修好么？”", "维修员", "attribution", False),
        ("两个维修员点了点头说：“好。”", "两个维修员", "attribution", False),
        ("维修员低声说：“维修员，到门口来。”", "维修员", "attribution", False),
    ],
)
def test_unlisted_individual_must_be_the_subject_or_introduce_themselves(text, name, basis, ok):
    row, _ = review(text, speaker_id=None, unlisted_speaker=name, basis=basis)
    assert row.unlisted_speaker == (name if ok else None)


@pytest.mark.parametrize(
    ("text", "citation", "ok"),
    [
        ("驿丞问：\n“去哪里？”", [1], True),
        ("驿丞问：\n“去哪里？”", [1, 2], True),
        ("驿丞问：\n“去哪里？”", [2], False),
        ("“请进。”驿丞说。\n“去哪里？”", [1], False),
        ("林珊对驿丞问：\n“去哪里？”", [1], False),
        ("驿丞问：\n“驿丞，去哪里？”", [1], False),
        ("驿丞问：\n“去哪里？”\n“回家。”", [1], False),
    ],
)
def test_unlisted_review_requires_the_signature_of_this_turn(text, citation, ok):
    row, _ = review(text, speaker_id=None, unlisted_speaker="驿丞", paragraphs=citation)
    assert row.unlisted_speaker == ("驿丞" if ok else None)


def run_local(text, guesses, *, manual=(), split=False, names=None, anchors=()):
    cast = names or {"a": "赵敏", "b": "徐阳", "q": "唐莉", "r": "队长"}
    doc = ingest_text(text, known_names=list(cast.values()))
    entities = EntityTable(
        characters=[EntityCharacter(id=k, display_name=v) for k, v in cast.items()]
    )
    before = entities.model_dump()
    quotes = [s for s in doc.segments if s.kind == "quote"]
    lines = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id,
                block_type="dialogue",
                speaker=cid or "char_unknown",
                evidence="override"
                if i in manual
                else "grounded_exchange"
                if cid
                else "unresolved_speaker",
                speaker_can_anchor=i in anchors,
                needs_review=cid is None,
            )
            for i, (s, cid) in enumerate(zip(quotes, guesses, strict=True))
        ]
    )
    plans = None
    if split:
        plans = ScenePlanDocument(
            scenes=[
                ScenePlan(
                    scene_key=p.id,
                    title=p.id,
                    start_paragraph=p.id,
                    end_paragraph=p.id,
                    chapter_id=p.chapter_id,
                )
                for p in doc.paragraphs
                if not p.is_heading
            ]
        )
    cases = prepare_audit(lines, doc, entities, plans)
    mem = reconcile_speakers(lines, doc, entities, disputed={c.segment_id for c in cases})
    audit_speakers(lines, doc, entities, mem, prepared=cases, plans=plans)
    assert entities.model_dump() == before
    return lines.annotations, mem


@pytest.mark.parametrize(
    ("tag", "name"),
    [
        ("抬了抬手。", "卓文"),
        ("扶了扶眼镜。", "于欣"),
        ("点点头：", "徐青"),
        ("转向他。", "方舟"),
        ("抬起头。", "林霖"),
        ("回过了头来，", "齐峰"),
        ("凑过来。", "石青"),
    ],
)
def test_beats_support_one_turn_only(tag, name):
    lines, mem = run_local(f"{name}{tag}“等一等。”\n“怎么了？”", [None, None], names={"u": name})
    assert [a.speaker for a in lines] == ["u", "char_unknown"]
    assert not lines[0].speaker_can_anchor
    assert mem.changes[lines[0].segment_id].basis == "delivery_beat"


def test_attested_speaker_can_sign_a_voice_bridge_without_certifying_other_turns():
    lines, mem = run_local(
        "“真的，”诺兰教授点头，压低了声音，“请保密。”\n"
        "诺兰教授抬头深吸一口气，“明白了。”\n诺兰教授说：“坐吧。”",
        [None, None, None, "p"],
        names={"p": "诺兰教授"},
        anchors=(3,),
    )
    assert [a.speaker for a in lines] == ["p"] * 4
    assert not any(a.speaker_can_anchor for a in lines[:3])
    assert mem.characters["p"].signed_turns == [lines[3].segment_id]


@pytest.mark.parametrize("tag", ["点头，压低了声音", "的学生压低了声音", "看着徐阳，徐阳压低声音"])
def test_vocative_and_competing_subject_cannot_sign_both_halves(tag):
    lines, _ = run_local(
        f"“赵敏，等等，”赵敏{tag}，“快走。”\n赵敏说：“好。”",
        [None, None, "a"],
        anchors=(2,),
    )
    assert lines[0].speaker == "char_unknown"


@pytest.mark.parametrize(
    "lead",
    [
        "赵敏摇了摇头。\n",
        "赵敏和徐阳点点头：",
        "赵敏的妹妹笑了。",
        "赵敏被徐阳叫住。",
        "赵敏看着徐阳，他笑了。",
        "赵敏没有笑。",
        "赵敏凑过来，徐阳却低下头。",
        "赵敏抬起头。\n",
    ],
)
def test_no_guess_from_proximity_or_competing_actor(lead):
    lines, _ = run_local(lead + "“明天见。”", [None])
    assert lines[0].speaker == "char_unknown"


@pytest.mark.parametrize("intro", ["队长是赵敏。", "赵敏是队长。", "东区的队长名叫赵敏。"])
def test_title_is_bound_locally_and_plate_follows_the_text(intro):
    text = f"第一章 集合\n{intro}\n队长说：“出发。”\n第二章 返程\n队长是徐阳。\n队长说：“到了。”"
    lines, mem = run_local(text, ["r", "r"])
    assert [a.speaker for a in lines] == ["a", "b"]
    assert all(a.display_name_override == "队长" and not a.speaker_can_anchor for a in lines)
    assert all(
        c.support and c.source != c.support and c.previous == "r" for c in mem.changes.values()
    )
    assert not mem.redirects


def test_scene_or_user_override_ends_automatic_assignment():
    text = "队长是赵敏。\n队长说：“没问题。”"
    for kw in ({"split": True}, {"manual": (0,)}):
        lines, mem = run_local(text, ["r"], **kw)
        assert lines[0].speaker == "r" and not mem.changes


@pytest.mark.parametrize(
    "counter",
    [
        "队长是徐阳。",
        "赵敏和队长同时进门。",
        "队长、赵敏都在名单上。",
        "赵敏问：“队长，你去吗？”",
        "队长问：“去吗？”\n赵敏答道：“好。”",
    ],
)
def test_interaction_and_two_owners_veto_the_local_claim(counter):
    text = f"队长是赵敏。\n{counter}\n队长说：“现在出发。”"
    lines, _ = run_local(text, [None] * counter.count("“") + ["r"])
    assert lines[-1].speaker == "r"


def test_title_needs_both_a_named_recipient_and_their_signed_reply():
    for name, expected in [("赵敏", "a"), ("徐阳", "r")]:
        text = f"唐莉问赵敏：“队长，到了吗？”\n{name}答道：“到了。”\n队长说：“上车吧。”"
        lines, _ = run_local(text, ["q", None, "r"])
        assert lines[-1].speaker == expected


def test_introduction_never_relabels_an_earlier_turn():
    lines, _ = run_local(
        "女孩说：“等等。”\n女孩说：“我叫夏晴。”\n女孩说：“一起走吧。”",
        ["g", "g", "g"],
        names={"g": "女孩", "p": "夏晴"},
    )
    assert [a.speaker for a in lines] == ["g", "p", "p"]
    assert lines[-1].display_name_override == "女孩"


@pytest.mark.parametrize("gap", ["", "又有一位老人推门进来。\n"])
def test_only_an_adjacent_narrated_identification_can_rebind_the_earlier_role(gap):
    lines, mem = run_local(
        f"老人说：“请坐。”\n{gap}那位老人名叫林远。\n林远说：“喝茶吧。”",
        ["g", "p"],
        names={"g": "老人", "p": "林远"},
    )
    assert lines[0].speaker == ("g" if gap else "p")
    if not gap:
        assert lines[0].display_name_override == "老人" and not lines[0].speaker_can_anchor
    assert not mem.redirects and not lines[1].display_name_override


def test_non_chaining_directed_answer():
    lines, _ = run_local(
        "唐莉问：“赵敏，听到了吗？”\n“听到了。”\n“你确定？”", ["q", None, None], anchors=(0,)
    )
    assert [a.speaker for a in lines] == ["q", "a", "char_unknown"]
    assert not lines[1].speaker_can_anchor


@pytest.mark.parametrize(
    "text",
    [
        "唐莉问：“赵敏，听到了吗？”\n“我叫徐阳。”",
        "唐莉问：“赵敏，听到了吗？”\n“赵敏，你说呢。”",
        "唐莉问：“赵敏，徐阳，听到了吗？”\n“听到了。”",
    ],
)
def test_counterevidence_blocks_directed_answer(text):
    lines, _ = run_local(text, ["q", None], anchors=(0,))
    assert lines[1].speaker == "char_unknown"


def test_named_object_is_not_a_second_signature():
    lines, _ = run_local("唐莉推开赵敏说：“开会。”", [None])
    assert lines[0].speaker == "char_unknown"


def test_roll_call_requires_a_single_answer_and_in_scene_action():
    text = "“赵敏到了吗？”\n一个女孩站了起来，“到！”"
    lines, memory = run_local(text, ["q", None])
    assert lines[1].speaker == "a" and not lines[1].speaker_can_anchor
    assert memory.changes[lines[1].segment_id].basis == "roll_call_reply"
    for other in ("徐阳站了起来", "两个女孩一起站起来", "徐阳替她举手", "屋里很安静"):
        lines, _ = run_local(text.replace("一个女孩站了起来", other), ["q", None])
        assert lines[1].speaker == "char_unknown"
    lines, _ = run_local(text, ["q", None], split=True)
    assert lines[1].speaker == "char_unknown"


def test_roll_call_rejects_a_different_guess_without_creating_a_new_identity():
    text = "候选人有三位，徐阳、许诺、唐莉。\n“许诺到了吗？”考官抬头。\n一个女孩站起来，“到！”"
    lines, memory = run_local(text, ["q", "a"])
    answer = lines[1]
    assert answer.speaker == "char_unknown" and answer.needs_review
    assert answer.referred_as == "许诺" and not answer.speaker_can_anchor
    assert memory.changes[answer.segment_id].previous == "a"
    assert memory.flags[answer.segment_id] == "roll_call_conflict"
    for options in ({"manual": (1,)}, {"split": True}, {"anchors": (1,)}):
        lines, _ = run_local(text, ["q", "a"], **options)
        assert lines[1].speaker == "a"


@pytest.mark.parametrize("question", ["赵敏到了么？", "大家到了吗？", "哪位到了吗？"])
def test_roll_call_keeps_the_matching_speaker_and_ignores_generic_questions(question):
    lines, _ = run_local(f"“{question}”\n“到！”", ["q", "a"])
    assert lines[1].speaker == "a" and not lines[1].needs_review


@pytest.mark.parametrize("revision", ["v2", "v3", "v4", "v5", "v6", "v7", "v13", "v17"])
def test_upgrade_reuses_only_review_receipts(tmp_path, revision):
    file = tmp_path / "memory.json"
    file.write_text(
        '{"revision":"'
        + revision
        + '","flags":{"old":"unverified_identity"},"redirects":{"x":"y"},'
        '"audits":{"s":{"key":"k","reading":{"segment_id":"s","role":"unknown","subject":null,"evidence":null,"reaction":null}}}}'
    )
    assert SpeakerMemory.read(file) is None
    m = SpeakerMemory.read(file, reuse_receipts=True)
    assert m.revision == SPEAKER_MEMORY_REVISION and m.audits["s"].key == "k"
    assert not m.redirects and not m.flags


@pytest.mark.parametrize("pair", [("楚晴", "杜秋"), ("叶澄", "乔文"), ("何岚", "卫远")])
def test_complete_follow_ups_need_two_original_signatures(pair):
    left, right = pair
    lines, memory = run_local(
        f"{left}问：“有空吗？”\n{right}答道：“晚上有。”\n"
        "“几点？”\n“七点。”\n“在哪里？”\n“车站。”\n“哪一站？”\n“终点站。”",
        ["a", "b"] + [None] * 6,
        names={"b": right, "a": left},
        anchors=(0, 1),
    )
    assert [x.speaker for x in lines] == ["a", "b"] * 3 + ["char_unknown"] * 2
    signatures = {line.segment_id for line in lines[:2]}
    for line in lines[2:6]:
        proof = memory.changes[line.segment_id]
        assert {proof.source, proof.support} == signatures
        assert line.needs_review and not line.speaker_can_anchor
        assert not line.speaker_anchor and line.speaker_basis == "follow_up"
    assert not memory.changes.keys() & signatures


@pytest.mark.parametrize("question", ["赵敏问徐阳：“修好了吗？”", "赵敏问：“徐阳，修好了吗？”"])
def test_a_named_question_can_support_one_more_complete_pair(question):
    lines, memory = run_local(
        question + "\n“修好了。”\n“电池呢？”\n“也换了。”\n“多少钱？”\n“二十。”",
        ["a"] + [None] * 5,
        anchors=(0,),
    )
    assert [a.speaker for a in lines] == ["a", "b", "a", "b", "char_unknown", "char_unknown"]
    assert not any(a.speaker_can_anchor for a in lines[1:])
    for line in lines[2:4]:
        proof = memory.changes[line.segment_id]
        assert lines[0].segment_id in (proof.source, proof.support)
        assert not {proof.source, proof.support} & memory.changes.keys()


@pytest.mark.parametrize(
    "gap",
    [
        "赵敏心想：“还是别说了。”\n",
        "唐莉插嘴道：“我知道。”\n",
        "唐莉打断道：“到此为止。”\n",
        "门开了，唐莉走进来。\n",
        "第二章 去学校\n",
    ],
)
def test_thought_cut_or_third_voice_ends_pair(gap):
    extra = gap.count("“")
    lines, _ = run_local(
        "第一章 回家\n赵敏问：“去哪儿？”\n徐阳说：“回家。”\n" + gap + "“怎么回？”\n“坐车。”",
        ["a", "b"] + ["q"] * extra + [None, None],
        anchors=(0, 1, 2),
    )
    assert [a.speaker for a in lines[-2:]] == ["char_unknown"] * 2


@pytest.mark.parametrize(
    "q,answer",
    [
        ("去哪儿？", "唐莉，你也去。"),
        ("徐阳，几号？", "我叫叶青。"),
        ("谁去？", "你说呢？"),
        ("怎么去？", "……"),
        ("唐莉，几点？", "八点。"),
        ("大家都去吗？", "去。"),
        ("我也去。", "一起走。"),
    ],
)
def test_competing_or_incomplete_follow_up_is_not_inferred(q, answer):
    lines, _ = run_local(
        "赵敏问：“还去吗？”\n徐阳答道：“去。”\n" + f"“{q}”\n“{answer}”",
        ["a", "b", None, None],
        anchors=(0, 1),
    )
    assert [a.speaker for a in lines[-2:]] == ["char_unknown"] * 2


def test_confirmed_response_is_not_displaced_or_used_to_launder_a_question():
    text = "赵敏问：“还去吗？”\n徐阳答道：“去。”\n“怎么去？”\n“走路。”"
    for kw in (
        dict(anchors=(0, 1), split=True),
        dict(anchors=(0,)),
        dict(anchors=(0, 1), manual=(0,)),
    ):
        lines, _ = run_local(text, ["a", "b", None, None], **kw)
        assert lines[-1].speaker == "char_unknown" and lines[-2].speaker == "char_unknown"
    lines, _ = run_local(text, ["a", "b", None, "q"], anchors=(0, 1), manual=(3,))
    assert lines[-2].speaker == "char_unknown" and lines[-1].speaker == "q"


def test_new_address_replaces_previous_pair_without_reusing_the_old_addressee():
    lines, _ = run_local(
        "赵敏问：“开门吗？”\n徐阳答道：“不开。”\n唐莉问：“赵敏，钥匙在吗？”\n“在。”",
        ["a", "b", "q", None],
        anchors=(0, 1, 2),
    )
    assert lines[-1].speaker == "a" and lines[-1].evidence == "addressed_reply"


@pytest.mark.parametrize(
    ("lead", "expected"),
    [
        ("她顿了顿，又补充道，", "a"),
        ("\n她继续说：", "a"),
        ("他问道：", "char_unknown"),
        ("她看着徐阳，接着说：", "char_unknown"),
        ("唐莉又说：", "q"),
        ("我接着说：", "char_unknown"),
        ("她低下了头，", "char_unknown"),
    ],
)
def test_continuation_requires_a_complete_predicate(lead, expected):
    lines, _ = run_local(f"赵敏说：“别走。”{lead}“还有一件事。”", ["a", None], anchors=(0,))
    assert lines[-1].speaker == expected and not lines[-1].speaker_can_anchor


@pytest.mark.parametrize("separator", ["徐阳的声音很低，", "徐阳的语气有些急促，"])
def test_both_halves_of_an_inline_voice_share_the_literal_evidence(separator):
    lines, m = run_local("“我还在。”" + separator + "“信号不好。”", [None, None])
    assert [a.speaker for a in lines] == ["b", "b"]
    assert len({c.source for c in m.changes.values()}) == 1
    assert all(c.basis == "inline_voice" for c in m.changes.values())


@pytest.mark.parametrize(
    "separator",
    ["徐阳的声音很低：", "他的声音很轻，", "徐阳和唐莉的声音很近，", "徐阳的声音很低，\n"],
)
def test_voice_switch_or_ambiguous_possession_does_not_sign_both_halves(separator):
    lines, _ = run_local("“我还在。”" + separator + "“信号不好。”", [None, None])
    assert [a.speaker for a in lines] == ["char_unknown"] * 2


def test_named_voice_and_later_signed_answer_support_a_short_call():
    text = (
        "门外传来赵敏的声音。\n“徐阳！”\n“在！”\n“你带了钥匙吗？”\n"
        "徐阳答道：“钥匙在我这里。”\n“太好了。”"
    )
    lines, mem = run_local(text, [None, None, None, "b", None], anchors=(3,))
    assert [a.speaker for a in lines] == ["a", "b", "a", "b", "char_unknown"]
    assert not any(a.speaker_can_anchor for a in lines[:3])
    assert lines[2].needs_review
    assert mem.changes[lines[2].segment_id].support == lines[3].segment_id
    for changed in (
        text.replace("门外传来", "录音里传来"),
        text.replace("门外传来", "仿佛传来"),
        text.replace("赵敏的", "唐莉和赵敏的"),
        text.replace("徐阳！", "赵敏！"),
        text.replace("徐阳！", "队长！"),
        text.replace("门外传来", "门外没有传来"),
    ):
        lines, _ = run_local(changed, [None, None, None, "b", None], anchors=(3,))
        assert all(a.speaker == "char_unknown" for a in lines[:3])
    for changed, cid, options in (
        (text, "b", {"manual": (3,)}),
        (text, "b", {"split": True}),
        (text.replace("徐阳答道", "唐莉答道"), "q", {}),
        (text.replace("在！", "别问我。"), "b", {}),
        (text.replace("“在！”", "门开了。\n“在！”"), "b", {}),
    ):
        lines, _ = run_local(changed, [None, None, None, cid, None], anchors=(3,), **options)
        assert lines[1].speaker == lines[2].speaker == "char_unknown"


@pytest.mark.parametrize("tag", ["连忙坐起来", "仰着脸", "抬手一挥", "站起身来"])
def test_single_subject_physical_beat_needs_a_complete_clause(tag):
    lines, _ = run_local(f"徐阳{tag}：“没错。”\n徐阳{tag}，唐莉进门：“再见。”", [None, None])
    assert [a.speaker for a in lines] == ["b", "char_unknown"]


def test_interrupted_single_voice_needs_a_pause_and_no_competing_subject():
    for beat in ("赵敏吸了吸鼻子", "赵敏清了清嗓子"):
        lines, _ = run_local(f"“昨天……”{beat}，“我还在这里。”", [None, None])
        assert [a.speaker for a in lines] == ["a", "a"]
    for first in ("赵敏，昨天……", "昨天？", "昨天。"):
        lines, _ = run_local(f"“{first}”赵敏吸了吸鼻子，“我还在这里。”", [None, None])
        assert lines[0].speaker == "char_unknown"


def test_only_a_complete_announced_list_is_a_continuation():
    lines, _ = run_local(
        "赵敏说：“我有两点。”\n“第一，带伞。”\n“第二，拿钥匙。”", ["a", None, None], anchors=(0,)
    )
    assert [a.speaker for a in lines] == ["a"] * 3
    lines, _ = run_local(
        "赵敏说：“我有两点。”\n“第一，带伞。”\n“你说吧。”", ["a", None, None], anchors=(0,)
    )
    assert [a.speaker for a in lines[1:]] == ["char_unknown"] * 2
