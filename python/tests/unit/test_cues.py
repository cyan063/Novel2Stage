import pytest

from n2s.ingest import ingest_text
from n2s.ingest.cues import extract_attribution_cues, extract_open_speech_subjects


def cues_of(text: str, known_names: tuple[str, ...] = ("闰土", "母亲", "杨二嫂", "孔乙己")):
    document = ingest_text(text, known_names=known_names)
    return {
        segment.text: [
            (cue.type, cue.mention_text, cue.verb, document.text[cue.char_start : cue.char_end])
            for cue in segment.attribution_cues
        ]
        for segment in document.segments
        if segment.kind == "quote"
    }


@pytest.mark.parametrize(
    ("text", "quote", "expected"),
    [
        ("闰土说：“好。”", "“好。”", [("pre", "闰土", "说", "闰土说")]),
        ("母亲便说道：“来了。”", "“来了。”", [("pre", "母亲", "说道", "母亲便说道")]),
        ("“好。”闰土说。", "“好。”", [("post", "闰土", "说", "闰土说")]),
        ("“好。”他低声道。", "“好。”", [("post", "他", "低声道", "他低声道")]),
        ("“哈哈！”杨二嫂笑道。", "“哈哈！”", [("post", "杨二嫂", "笑道", "杨二嫂笑道")]),
        ("“嗯。”", "“嗯。”", []),
        ("我知道这件事。“嗯。”", "“嗯。”", []),
        ("他看着我，没有说话的意思，只是坐着。“嗯。”", "“嗯。”", []),
    ],
)
def test_cue_patterns(text: str, quote: str, expected: list) -> None:
    assert cues_of(text)[quote] == expected


def test_unknown_name_only_records_verb_without_guessing() -> None:
    assert cues_of("闰土说：“好。”", known_names=())["“好。”"] == [("pre", None, "说", "说")]


def test_inner_cue_between_two_quotes() -> None:
    cues = cues_of("“你好，”他笑道，“好久不见。”")
    assert cues["“你好，”"] == [("post", "他", "笑道", "他笑道")]
    assert cues["“好久不见。”"] == [("inner", "他", "笑道", "他笑道")]


def test_cue_without_mention() -> None:
    assert cues_of("……说：“好。”")["“好。”"] == [("pre", None, "说", "说")]


def test_verb_outside_window_is_ignored() -> None:
    text = "他说完了这件事以后在院子里来回走了很久很久很久很久，最后停了下来：“好。”"
    assert cues_of(text)["“好。”"] == []


def test_cues_do_not_cross_paragraphs() -> None:
    assert cues_of("闰土说\n“好。”")["“好。”"] == []


def test_only_an_open_reporting_colon_can_bind_a_quote_in_the_next_paragraph():
    doc = ingest_text(
        "船夫又对我说：\n“开船了！”\n我问他可会泅水。\n“好玩吗？”", known_names=["船夫"]
    )
    reply, other = (s for s in doc.segments if s.kind == "quote")
    (cue,) = reply.attribution_cues
    assert (cue.type, cue.mention_text, cue.narration_segment_id) == (
        "pre",
        "船夫",
        doc.segments[0].id,
    )
    assert extract_open_speech_subjects(ingest_text("短工问：\n“怎么了？”")) == {
        "短工": {"p_000001"}
    }
    assert not other.attribution_cues


def test_cues_stay_in_adjacent_sentence() -> None:
    cues = cues_of("“甲。”他走了。他们说：“乙。”")
    assert cues["“甲。”"] == []
    assert cues["“乙。”"] == [("pre", "他们", "说", "他们说")]


def test_negated_verb_is_not_a_cue() -> None:
    assert cues_of("“好吗？”他不回答。")["“好吗？”"] == []


def test_subject_at_clause_start() -> None:
    cues = cues_of("他们又故意的高声嚷道，“你一定又偷了人家的东西了！”")
    assert cues["“你一定又偷了人家的东西了！”"] == [("pre", "他们", "嚷道", "他们又故意的高声嚷道")]


def test_post_cue_only_looks_at_first_clause() -> None:
    cues = cues_of("“好吗？”他不回答，对柜里说，“温酒。”")
    assert cues["“好吗？”"] == []
    assert [(cue[0], cue[1], cue[2]) for cue in cues["“温酒。”"]] == [("pre", "他", "说")]


def test_prepositional_clause_has_no_mention() -> None:
    assert cues_of("对柜里说，“温两碗酒。”")["“温两碗酒。”"] == [("pre", None, "说", "说")]


def test_known_names_matched_in_earlier_clause_of_same_sentence() -> None:
    document = ingest_text("孔乙己便涨红了脸，额上的青筋条条绽出，争辩道，“窃书不能算偷！”")
    extract_attribution_cues(document.segments, known_names=["孔乙己"])
    cue = document.segments[1].attribution_cues[0]
    assert (cue.mention_text, cue.mention_source, cue.verb) == ("孔乙己", "known_name", "道")


@pytest.mark.parametrize("first", ["她么？", "是么？……", "她要走……", "我明白了。"])
def test_medial_tag_records_the_same_narration_for_both_halves(first):
    doc = ingest_text(f"“{first}”卫老婆子高兴的说，“现在好啦。”", known_names=["卫老婆子"])
    left, tag, right = doc.segments
    assert [
        (s.attribution_cues[0].type, s.attribution_cues[0].narration_segment_id)
        for s in (left, right)
    ] == [("post", tag.id), ("inner", tag.id)]


@pytest.mark.parametrize("tag", ["忽被师父看见，叫林清尘道", "弟子们皆怨林清尘道"])
def test_listener_cannot_become_the_speaker_by_a_shorter_alias(tag):
    doc = ingest_text(f"{tag}：“你怎么不听？”", known_names=["清尘", "林清尘", "师父"])
    cue = doc.segments[-1].attribution_cues[0]
    assert cue.addressee_hint == "林清尘"
    assert cue.mention_text not in {"清尘", "林清尘"}


def test_a_later_mention_cannot_cancel_a_direct_signature_but_a_second_signature_can():
    for tail, names in [("不知林川会怎么说。", ["简宁"]), ("林川说。", ["简宁", "林川"])]:
        doc = ingest_text("简宁说：“今天休息。”" + tail, known_names=["简宁", "林川"])
        assert [c.mention_text for c in doc.segments[1].attribution_cues] == names


def test_listener_and_objection_do_not_become_a_medial_speaker():
    doc = ingest_text("“统忘却了，”便向着我说，“这是她。”", known_names=["我"])
    assert all(c.mention_text is None for s in doc.segments for c in s.attribution_cues)
    doc = ingest_text(
        "“什么清白？”孔乙己便涨红了脸，争辩道，“读书人的事。”", known_names=["孔乙己"]
    )
    first, _, answer = doc.segments
    assert not first.attribution_cues
    assert [(c.type, c.mention_text) for c in answer.attribution_cues] == [("pre", "孔乙己")]


def test_possessor_of_the_reporting_subject_is_not_the_speaker():
    for owner, name in (("我", "母亲"), ("他们", "轿夫")):
        doc = ingest_text(f"{owner}的{name}问：“谁来了？”", known_names=[owner, name])
        cue = doc.segments[-1].attribution_cues[0]
        assert cue.mention_text == name and doc.text[cue.char_start : cue.char_end] == name + "问"


def test_open_subjects_require_an_individual_agent_in_the_reporting_clause():
    doc = ingest_text(
        "“没有。”那短工简捷的说。\n有的叫道：“好！”\n我对车夫说：“快！”\n"
        "掌柜的儿子说：“是。”\n他们的轿夫问：“走么？”\n她暗忖：“怎么会呢？”"
    )
    assert extract_open_speech_subjects(doc) == {"短工": {"p_000001"}, "轿夫": {"p_000005"}}
    assert doc.segments[-1].attribution_cues[0].is_inner_monologue


def test_hesitant_answer_split_by_first_person_reporting_clause():
    quotes = [
        s
        for s in ingest_text("“啊！当真？”我很吃惊，只得支吾著，“我也未必知道。”").segments
        if s.kind == "quote"
    ]
    assert [[(c.type, c.verb, c.mention_text) for c in q.attribution_cues] for q in quotes] == [
        [("post", "支吾", "我")],
        [("inner", "支吾", "我")],
    ]


def test_anonymous_member_reporting_differs_from_a_named_occupation():
    doc = ingest_text(
        "“听说了。”一个说。\n“是啊。”另一个看着街边，应和道。\n“上车吧。”一个车夫说。"
    )
    quotes = [s for s in doc.segments if s.kind == "quote"]
    assert [q.attribution_cues[0].mention_text for q in quotes] == ["一个", "另一个", None]
    assert extract_open_speech_subjects(doc) == {"车夫": {quotes[-1].paragraph_id}}


def test_roll_call_can_attest_an_earlier_roster_name_only_within_the_chapter():
    roster = "名单上有张禾、唐晓虹、许琳。"
    call = "“唐晓虹在吗？”"
    assert "唐晓虹" in extract_open_speech_subjects(ingest_text(roster + "\n" + call))
    assert "唐晓虹" not in extract_open_speech_subjects(
        ingest_text("第一章\n" + roster + "\n第二章\n" + call)
    )
