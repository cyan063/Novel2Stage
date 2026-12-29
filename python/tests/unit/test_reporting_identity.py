"""Reporting grammar and identity evidence across full and incremental builds."""

import json
from itertools import product

import pytest

from n2s.core.ids import sha1_text
from n2s.core.io import atomic_write_json
from n2s.core.models import DialogueBlock, OverrideAnchor, OverrideEntry, OverridesFile
from n2s.core.models_internal import EntitiesRawDocument, RawCharacterCandidate
from n2s.core.validate import validate_package
from n2s.ingest import ingest, ingest_text
from n2s.ingest.cues import extract_attribution_cues
from n2s.pipeline import runner
from n2s.pipeline.steps.entities import _limit_single_source_cues
from n2s.stages.ai import s2_merge
from n2s.stages.ai.cast_refs import CharacterRefs
from n2s.stages.ai.cast_review import refresh_pending_links
from n2s.stages.ai.s1_entities import extract_entities
from n2s.stages.ai.s2_merge import merge_entities
from n2s.stages.ai.s3_scenes import plan_scenes
from n2s.stages.ai.s4_annotate import annotate_segments


def _read(text):
    source = ingest_text(text)
    raw = extract_entities(source)
    table = merge_entities(raw, source)
    names = [n for c in table.characters for n in (c.display_name, *c.aliases)]
    extract_attribution_cues(source.segments, known_names=names)
    _limit_single_source_cues(source, raw, {"我"})
    turns = [a for a in annotate_segments(source, table).annotations if a.block_type == "dialogue"]
    return table, turns


@pytest.mark.parametrize("name", ["林教授", "白川教授", "马尔维诺教授", "阿尔维斯", "莉奥娜·贝尔"])
def test_full_speaking_name_is_preserved_across_signatures(name):
    table, turns = _read(f"“早。”{name}说。\n{name}问道：“到齐了吗？”")
    assert [a.speaker for a in turns] == [table.id_registry[name]] * 2


@pytest.mark.parametrize("name", ["李安", "沈筠", "陆小川", "张念"])
def test_reading_aloud_keeps_the_complete_reporting_verb(name):
    table, turns = _read(f"{name}说：“听好。”\n{name}念道：“春风。”\n“细雨。”{name}念道。")
    assert name + "念" not in table.id_registry
    assert [a.speaker for a in turns] == [table.id_registry[name]] * 3


@pytest.mark.parametrize("name", ["沈念", "李思念"])
def test_known_name_can_end_in_the_first_character_of_a_reporting_verb(name):
    doc = ingest_text(f"{name}道：“到齐了吗？”", known_names=[name])
    (cue,) = doc.segments[-1].attribution_cues
    assert (cue.mention_text, cue.verb) == (name, "道")
    table, turns = _read(f"{name}问：“早。”\n{name}道：“进来。”")
    assert all(a.speaker == table.id_registry[name] for a in turns)
    assert name[:-1] not in table.id_registry


def test_reading_aloud_has_a_subject_boundary_even_without_a_cast():
    table, (reader, other) = _read("沈筠念道：“春风。”\n顾念道：“好。”")
    assert reader.speaker == table.id_registry["沈筠"]
    assert other.speaker == table.id_registry["顾念"]


def test_speech_modifiers_and_clipped_family_titles_do_not_create_characters():
    text = "穿着套裙的漂亮姐姐走来。门被推开了。\n我住叔叔家，因为叔叔在。\n怒气冲冲地喊：“别走！”"
    names = {c.name for c in extract_entities(ingest_text(text)).characters}
    assert not names & {"漂亮姐", "漂亮", "门被", "因为叔", "我住叔", "怒气", "怒气冲冲地"}


def test_generic_speaking_roles_belong_to_their_local_episode():
    text = (
        "第一回 风声\n和尚大怒，骂道：“走开！”\n小和尚指道：“这边。”\n"
        "那夜叉听说，忙回府中禀报道：“客人到了。”\n"
        "第二回 过河\n两人连夜赶路。\n第三回 云中\n"
        "和尚道：“请坐。”\n小和尚道：“有茶。”\n夜叉报道：“有人来访。”"
    )
    table, turns = _read(text)
    ids = [a.speaker for a in turns]
    names = {c.id: c.display_name for c in table.characters}
    assert [names.get(i) for i in ids] == ["和尚", "小和尚", "夜叉"] * 2
    assert len(set(ids)) == 6
    first, early = _read(text.split("第二回")[0])
    assert ids[:3] == [a.speaker for a in early]
    assert set(ids[:3]) <= {c.id for c in first.characters}
    doc = ingest_text(text)
    again = merge_entities(extract_entities(doc), doc, existing_registry=table.id_registry)
    assert table.id_registry == again.id_registry
    extended = ingest_text(text + "\n第四回 雪\n山门外有一个巡山的夜叉。夜叉道：“留步。”")
    raw = extract_entities(extended)
    assert (
        merge_entities(raw, extended).id_registry
        == merge_entities(raw, extended, existing_registry=table.id_registry).id_registry
    )
    carried, _ = _read(text.replace("两人连夜赶路", "先前那和尚也跟着赶路"))
    assert len([c for c in carried.characters if c.display_name == "和尚"]) == 1


def test_role_subjects_do_not_promote_actions_or_listeners():
    table, _ = _read("有人挡住问道：“你是谁？”\n和尚大怒，李明骂道：“走！”\n对小和尚指道：“这里。”")
    assert not {"挡住", "和尚", "小和尚"} & {c.display_name for c in table.characters}


def test_blocking_action_preserves_the_actor_not_a_later_title():
    text = (
        "只见一个巡街的差役，挡住问道：“去哪里？”\n"
        "赵林说：“止步。”\n被赵林将军拦住，大喝一声道：“回去！”\n"
        "两位将军，一齐率众挡住道：“不可。”\n将军问道：“怎么了？”"
    )
    table, turns = _read(text)
    assert turns[0].speaker == table.id_registry["差役"]
    assert turns[2].speaker == table.id_registry["赵林"]
    assert turns[3].speaker == "char_crowd"
    assert not {"挡住", "拦住"} & {c.display_name for c in table.characters}


@pytest.mark.parametrize("modifier", ["满脸笑容", "神色严肃", "站起身来", "急匆匆", "怒气冲冲"])
def test_repetition_does_not_turn_a_modifier_into_a_long_name(modifier):
    doc = ingest_text(f"{modifier}说：“到了。”\n“停下。”{modifier}说。")
    assert modifier not in {c.name for c in extract_entities(doc).characters}


@pytest.mark.parametrize(
    "verb,kind",
    [
        ("心中暗想", "thought"),
        ("心中暗想道", "thought"),
        ("心里暗想道", "thought"),
        ("暗忖道", "thought"),
        ("想道", "thought"),
        ("想了想说道", "dialogue"),
        ("沉思片刻，开口道", "dialogue"),
        ("心中暗想了一阵，开口道", "dialogue"),
    ],
)
def test_last_complete_reporting_verb_controls_the_quote(verb, kind):
    doc = ingest_text(f"沈舟{verb}：“不对。”\n陆宁答道：“哪里不对？”", known_names=["沈舟"])
    (cue,) = doc.segments[1].attribution_cues
    assert verb.endswith(cue.verb) and cue.is_inner_monologue == (kind == "thought")
    assert doc.text[cue.char_end - len(cue.verb) : cue.char_end] == cue.verb
    table = merge_entities(extract_entities(doc), doc)
    first = annotate_segments(doc, table).annotations[1]
    assert first.block_type == kind and first.speaker == table.id_registry["沈舟"]
    if kind == "thought":
        assert not first.speaker_can_anchor


@pytest.mark.parametrize("reaction", ["闻言", "若有所思", "大怒", "满心欢喜"])
def test_a_reaction_is_neither_a_name_nor_its_own_corroboration(reaction):
    tag = "沈舟" + reaction
    text = f"{tag}道：“走吧。”\n{tag}道：“慢点。”\n{tag}，点了点头。"
    table, turns = _read(text)
    assert [a.speaker for a in turns] == [table.id_registry["沈舟"]] * 2
    assert not {tag, "沈舟大", reaction} & table.id_registry.keys()
    doc = ingest_text(text, known_names=[tag])
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=tag, mention_count=3, mention_paragraphs=[p.id for p in doc.paragraphs]
            ),
        ]
    )
    _limit_single_source_cues(doc, raw, set())
    assert all(c.strength != "strong" for s in doc.segments for c in s.attribution_cues)
    assert tag not in merge_entities(raw, doc).id_registry


@pytest.mark.parametrize("modifier", ["满心欢喜", "心中暗喜", "若有所思", "心中暗想"])
def test_repeated_state_without_a_subject_is_not_a_character(modifier):
    table, _ = _read(f"{modifier}道：“来吧。”\n{modifier}道：“回去。”")
    assert modifier not in table.id_registry


@pytest.mark.parametrize("name,lead", [("欧阳青岚", ""), ("若有所思", "这位客人名叫若有所思。\n")])
def test_a_compound_surname_or_attested_unusual_name_can_sign_a_line(name, lead):
    table, turns = _read(f"{lead}{name}说道：“我明白了。”")
    assert turns[0].speaker == table.id_registry[name]


def test_unsigned_introduction_and_later_short_signature_have_one_owner():
    table, lines = _read(
        "“我叫白川千夏，也是新同学。”女孩站起来。\n"
        "“到。”白川千夏说。\n千夏问：“还有人吗？”\n“我是考官程默，请进。”"
    )
    cid = table.id_registry["白川千夏"]
    assert not any(c.display_name == "千夏" for c in table.characters)
    assert [a.speaker for a in lines] == [cid, cid, cid, table.id_registry["程默"]]
    assert lines[0].speaker_can_anchor and lines[-1].speaker_can_anchor


def test_titled_and_self_reported_full_name_share_an_identity():
    table, lines = _read("“我叫马尔维诺。”\n马尔维诺教授说：“请坐。”")
    assert table.id_registry["马尔维诺教授"] == table.id_registry["马尔维诺"]
    assert lines[0].speaker == lines[1].speaker != "char_unknown"


def test_a_title_after_a_direction_is_not_the_subject_or_a_collective_name():
    table, lines = _read("两位教授走来。\n沈宁向白川教授说：“请。”\n白川教授说：“好。”")
    assert [a.speaker for a in lines] == [table.id_registry[n] for n in ("沈宁", "白川教授")]
    assert not {"沈宁向白川教授", "两位教授"} & table.id_registry.keys()


@pytest.mark.parametrize("opposition", ["山田千夏说：“到。”", "白川千夏对千夏说：“你好。”"])
def test_two_owners_or_interaction_prevent_short_name_link(opposition):
    table, _ = _read(f"“我叫白川千夏。”\n白川千夏说：“走吧。”\n{opposition}\n千夏说：“好。”")
    assert table.id_registry["白川千夏"] != table.id_registry["千夏"]


@pytest.mark.parametrize(
    "line",
    [
        "“我叫你过来。”",
        "“我叫林清吗？”",
        "她谎称：“我叫陆宁。”",
        "他复述：“我叫顾然。”",
        "“我是考官的弟弟。”",
    ],
)
def test_unreliable_introduction_cannot_discover_a_name(line):
    table, _ = _read(line)
    assert not {"你过来", "林清吗", "林清", "陆宁", "顾然", "的弟弟"} & table.id_registry.keys()


@pytest.mark.parametrize(
    ("actor", "reaction", "modifier"),
    [
        ("温掌柜", "听罢", "半晌才"),
        ("乔北", "闻言", "好半天才"),
        ("沈教授", "听完", "过了好一会儿才"),
        ("余澄", "转身", "咬指"),
        ("苏离", "摇头", "擦着眼泪"),
        ("裴将军", "看罢", "良久方"),
    ],
)
def test_omitted_subject_is_recovered_from_adjacent_reaction(actor, reaction, modifier):
    table, turns = _read(f"{actor}{reaction}，{modifier}问：“还在吗？”")
    assert modifier not in table.id_registry
    assert turns[0].speaker == table.id_registry[actor]


def test_actions_and_durations_do_not_become_speakers_even_when_repeated():
    text = "即命展开卷轴。咬指道：“错了。”\n半天才问：“明白吗？”\n那人高喊道：“来了。”"
    raw = extract_entities(ingest_text(text + "\n" + text))
    assert not {c.name for c in raw.characters} & {"即命", "咬指", "半天才", "人高", "那人高"}


def test_adverbs_and_a_verb_before_a_title_do_not_enter_the_cast():
    text = (
        "知道先生回来了，众人蜂拥而至。\n"
        "他忽然问道：“都到了？”\n她只是摇头。须臾回报道：“到了。”\n"
        "一齐启奏道：“请准。”\n俯伏禀报道：“有事。”"
    )
    table, _ = _read(text)
    assert set(table.id_registry).isdisjoint(
        {"知道", "知道先生", "他忽然", "她只是", "须臾", "一齐", "俯伏"}
    )


@pytest.mark.parametrize(
    ("actor", "line"),
    [
        ("韩燕", "韩燕压低了嗓音：“附近有人。”"),
        ("叶澄", "叶澄提高声音：“听见了吗？”"),
        ("秦秀", "秦秀接过话茬：“我来说。”"),
        ("俞安", "“等一等！”俞安脱口而出。"),
        ("中尉", "中尉宣布：“演出开始。”"),
        ("侍郎", "侍郎拜奏道：“臣有一事。”"),
    ],
)
def test_explicit_speech_and_voice_signatures(actor, line):
    table, turns = _read(line)
    assert turns[0].speaker == table.id_registry[actor]


def test_voice_changes_outside_a_signature_and_reactions_do_not_claim_a_line():
    doc = ingest_text(
        "“好。”林青提高声音准备唱歌。\n"
        "余波说道：“到了。”林青问隔壁的住客去了哪里。\n"
        "余波说道：“请进。”林青答礼。",
        known_names=["林青", "余波"],
    )
    assert [
        [c.mention_text for c in q.attribution_cues] for q in doc.segments if q.kind == "quote"
    ] == [[], ["余波"], ["余波"]]


@pytest.mark.parametrize("name", ["卢才", "于文才", "孙正", "黎正", "高明"])
def test_a_given_name_can_contain_a_modifier(name):
    table, turns = _read(f"{name}说道：“来了。”")
    assert turns[0].speaker == table.id_registry[name]
    assert turns[0].evidence != "explicit_tag"


def test_an_order_does_not_transfer_the_speakers_voice_to_its_recipient():
    table, turns = _read("魏清问：“有何吩咐？”\n乔北点头，随即命魏清道：“把信送去。”")
    assert [a.speaker for a in turns] == [table.id_registry[n] for n in ("魏清", "乔北")]
    assert not set(table.id_registry) & {"随即命", "命魏清"}


@pytest.mark.parametrize("subject", ["两名工程师一齐", "三个学徒齐声", "两人异口同声", "人人"])
def test_collective_signature_is_not_a_new_person(subject):
    table, turns = _read(f"{subject}答道：“好！”")
    assert turns[0].speaker == "char_crowd"
    assert subject not in table.id_registry


def test_two_hits_in_one_reporting_paragraph_do_not_corroborate_each_other():
    doc = ingest_text("沈澈说：“沈澈收到。”\n甲板上有位船长。")
    p1, p2 = [p.id for p in doc.paragraphs]
    candidate = RawCharacterCandidate(
        name="沈澈", aliases=["船长"], mention_count=3, mention_paragraphs=[p1, p2]
    )
    raw = EntitiesRawDocument(characters=[candidate, candidate])

    def strength(trusted):
        extract_attribution_cues(doc.segments, known_names=["沈澈"])
        _limit_single_source_cues(doc, raw, trusted)
        return doc.segments[1].attribution_cues[0].strength

    assert strength(set()) == "medium"
    assert strength({"沈澈"}) == "strong"
    doc.paragraphs[1].text = "沈澈在甲板上。"
    assert strength(set()) == "strong"


def test_self_introduction_supports_a_signature_found_in_a_later_chunk():
    table, turns = _read("第一章\n“我叫邵宁。”\n第二章\n邵宁喊道：“等等！”")
    assert turns[-1].speaker == table.id_registry["邵宁"]
    assert turns[-1].speaker_can_anchor


@pytest.mark.parametrize(
    ("alias", "name", "verb"),
    [("瘦高男人", "叶舟", "我是"), ("蓝围巾", "薛宁", "我就是"), ("灰衣女子", "陶然", "我叫")],
)
def test_signed_introduction_preserves_the_description(alias, name, verb):
    table, turns = _read(f"{alias}说：“{verb}{name}。”\n{name}说：“请进。”")
    assert table.id_registry[alias] == table.id_registry[name]
    assert [a.speaker for a in turns] == [table.id_registry[name]] * 2
    assert table.merge_decisions[0].evidence_paragraphs == ["p_000001"]


def test_plain_identity_needs_a_separate_signature_and_no_conflict():
    table, _ = _read("灰衣客说：“我是旅客。”\n旅客走进门。")
    assert "旅客" not in next(c for c in table.characters if c.display_name == "灰衣客").aliases
    for line in ["灰衣客说：“我是沈星。”", "灰衣客谎称：“我是沈星。”"]:
        table, _ = _read("灰衣客问：“来了吗？”\n沈星答：“在。”\n" + line)
        assert table.id_registry["灰衣客"] != table.id_registry["沈星"]
    _, turns = _read("灰衣客走进来。\n“我是沈星。”\n沈星说：“请进。”")
    assert turns[0].speaker == turns[1].speaker != "char_unknown"


@pytest.mark.parametrize(("nickname", "name"), [("小飞羽", "苏映秋"), ("银隼", "颜霜")])
def test_quoted_nickname_and_named_actor_are_one_across_windows(nickname, name):
    source = ingest_text(
        f"第一章\n“{nickname}”站在窗边。\n第二章\n领队是“{nickname}”{name}，大家都很熟悉。\n"
        f"{name}说：“早。”\n“{nickname}”说：“跟我来。”\n他这么说了，随后跟“{nickname}”一起离开。\n"
        f"小林喊：“{nickname}！”"
    )
    raw = extract_entities(source)
    table = merge_entities(raw, source)
    assert table.id_registry[nickname] == table.id_registry[name]
    person = next(c for c in table.characters if c.display_name == name)
    assert person.first_named_segment_id == "p_000004.s03"
    assert person.default_anonymous_label == nickname
    _, turns = _read(source.text)
    assert [a.speaker for a in turns] == [person.id, person.id, table.id_registry["小林"]]


@pytest.mark.parametrize(
    "extra",
    [
        "银隼问：“谁？”\n颜霜答：“我。”",
        "“银隼”问：“谁？”\n颜霜答：“我。”",
        "颜霜问：“谁？”\n“银隼”答：“我。”",
        "银隼对颜霜点头。",
        "另一个是“银隼”尤倩，尤倩说：“早。”",
    ],
)
def test_quoted_nickname_does_not_override_interaction_or_competing_owners(extra):
    table, _ = _read("领队是“银隼”颜霜，大家都很熟悉。\n“银隼”站着。\n颜霜说：“走吧。”\n" + extra)
    assert "银隼" not in next(c for c in table.characters if c.display_name == "颜霜").aliases


def test_reported_apposition_cannot_assign_a_nickname():
    table, _ = _read("据说领队是“银隼”颜霜，大家都很熟悉。\n“银隼”站着。\n颜霜说：“走吧。”")
    assert "银隼" not in next(c for c in table.characters if c.display_name == "颜霜").aliases


def test_append_reclassifies_an_earlier_nickname_without_hiding_a_known_speaker(tmp_path):
    path = tmp_path / "chapters.txt"
    path.write_text(
        "第一章\n颜霜说：“各位好。”\n“银隼”站在窗边。\n"
        "第二章\n领队是“银隼”颜霜，大家都很熟悉。\n“银隼”说：“跟我来。”",
        encoding="utf-8",
    )
    ws = runner.init_workspace(path, tmp_path / "serial.n2s", encoding="utf-8")
    digest = ingest(ws.source_file).normalized_sha256
    for chapter in ("ch_0001", "ch_0002"):
        pack, report = runner.build_chapter_selection(ws, [chapter], expected_source_sha256=digest)
        assert report.ok and validate_package(pack.root, strict=True).ok
    turns = [b for s in pack.scenes.values() for b in s.blocks if isinstance(b, DialogueBlock)]
    assert [b.text for b in turns] == ["“各位好。”", "“跟我来。”"]
    assert turns[0].speaker == turns[1].speaker != "char_unknown"
    assert not turns[0].display_name_override


def test_append_confirms_two_long_signatures_without_replacing_first_raw_reading(tmp_path):
    path = tmp_path / "serial.txt"
    path.write_text(
        "第一章\n“先走。”阿尔维斯说。\n第二章\n阿尔维斯问：“到家了吗？”", encoding="utf-8"
    )
    ws = runner.init_workspace(path, tmp_path / "serial.n2s", encoding="utf-8")
    digest = ingest(ws.source_file).normalized_sha256

    def select(chapter):
        pack, report = runner.build_chapter_selection(ws, [chapter], expected_source_sha256=digest)
        assert report.ok and validate_package(pack.root, strict=True).ok
        raw = json.loads((ws.artifacts_dir / "40_annotations.raw.json").read_bytes())
        return raw["annotations"], [
            b
            for scene in pack.scenes.values()
            for b in scene.blocks
            if isinstance(b, DialogueBlock)
        ]

    previous, [first] = select("ch_0001")
    assert first.speaker == "char_unknown"
    raw, [before, after] = select("ch_0002")
    assert raw[: len(previous)] == previous
    assert before.speaker == after.speaker != "char_unknown"
    assert before.display_name_override == "？？？"
    assert not after.display_name_override


def test_offline_continuation_keeps_the_anchor_without_inflating_confidence():
    table, (first, second) = _read("何队长说道：“清点一下。”随后又说：“我来核对。”")
    assert first.speaker == second.speaker == table.id_registry["何队长"]
    assert first.evidence != "explicit_tag"
    assert second.speaker_anchor == first.segment_id
    assert second.confidence <= first.confidence


@pytest.mark.parametrize(
    ("alias", "name", "introduction"),
    [
        ("红斗篷", "江雪", "{alias}说：“我叫{name}。”"),
        ("白帆客", "叶遥", "{alias}指着名牌回答：“我的名字是{name}。请进。”"),
        ("银面客", "夏宁", "「我本名叫{name}。」{alias}答道。"),
        ("灰衣人", "谢程", "{alias}低声道：“我名叫{name}。”"),
    ],
)
def test_direct_self_introduction_has_a_precise_reveal(alias, name, introduction):
    statement = introduction.format(alias=alias, name=name)
    source = f"纸上写着{name}。\n{alias}说：“我来带路。”\n{statement}\n{name}说：“跟我走。”"
    table, turns = _read(source)
    cid = table.id_registry[name]
    assert table.id_registry[alias] == cid
    assert [a.speaker for a in turns] == [cid] * 3
    assert [a.display_name_override for a in turns] == [alias, None, None]
    decision = next(d for d in table.merge_decisions if d.canonical_id == cid)
    assert decision.evidence_excerpt == statement
    assert not decision.needs_review
    assert (
        next(c for c in table.characters if c.id == cid).first_named_segment_id
        == turns[1].segment_id
    )


def test_a_reveal_in_the_same_paragraph_does_not_leak_into_the_opening_turn():
    _, turns = _read("红斗篷说：“请听好。”红斗篷说道：“我叫许黎。”\n许黎说：“你好。”")
    assert [a.display_name_override for a in turns] == ["红斗篷", None, None]


@pytest.mark.parametrize("entrance", ["", "门口站着一个背书包的男孩。\n"])
def test_description_used_only_for_a_signed_introduction_has_one_owner(entrance):
    table, turns = _read(entrance + "男孩说：“我叫季安。”\n季安答道：“没错。”")
    assert table.id_registry["男孩"] == table.id_registry["季安"]
    assert not any(c.display_name == "男孩" for c in table.characters)
    assert all(t.speaker == table.id_registry["季安"] for t in turns)


@pytest.mark.parametrize(
    "other",
    [
        "男孩说：“慢一点。”",
        "门口站着两个男孩。",
        "旁边又跑来另一个男孩。",
        "一个男孩和另一个男孩并肩坐着。",
        "一个男孩走过。\n第二章 雨夜",
    ],
)
def test_reused_description_cannot_become_a_global_alias(other):
    table, _ = _read(f"第一章 候车\n{other}\n男孩说：“我叫季安。”\n季安说：“再见。”")
    assert table.id_registry["男孩"] != table.id_registry["季安"]


@pytest.mark.parametrize("beat", ["抬了抬手", "推了推眼镜", "把衣领往上拉了拉"])
def test_unambiguous_action_can_sign_a_self_introduction(beat):
    text = f"灰衣客说：“请进。”\n灰衣客{beat}：“我叫沈芮。”\n沈芮说：“早。”"
    table, turns = _read(text)
    assert [t.speaker for t in turns] == [table.id_registry["沈芮"]] * 3
    assert [t.display_name_override for t in turns] == ["灰衣客", None, None]
    assert table.merge_decisions[0].evidence_excerpt == f"灰衣客{beat}：“我叫沈芮。”"


@pytest.mark.parametrize(
    "tag",
    [
        "灰衣客抬手。",
        "灰衣客看向陌生人：",
        "灰衣客的同伴点头：",
        "灰衣客把客人推了推：",
        "灰衣客点头，旁人接话：",
        "灰衣客摇头，另一个灰衣客抬手：",
    ],
)
def test_ambiguous_action_cannot_sign_a_self_introduction(tag):
    table, _ = _read(f"灰衣客说：“请进。”\n{tag}“我叫沈芮。”\n沈芮说：“早。”")
    assert table.id_registry["灰衣客"] != table.id_registry["沈芮"]


@pytest.mark.parametrize("entry", ["两位灰衣客走来。", "另一名灰衣客走来。", "又来了一位灰衣客。"])
def test_an_introduction_cannot_bind_every_holder_of_a_description(entry):
    table, _ = _read(f"{entry}\n灰衣客说：“我在。”\n灰衣客推了推眼镜：“我叫沈芮。”\n沈芮说：“早。”")
    assert table.id_registry["灰衣客"] != table.id_registry["沈芮"]


@pytest.mark.parametrize("alias, name", [("阿霁", "文澜"), ("孟七", "邵云")])
def test_disclosure_and_adjacent_self_report_share_a_single_identity(alias, name):
    text = f"{alias}说：“请收好。”\n{alias}取下工牌，公布了本名。“我叫{name}。”\n{name}说：“明白。”"
    table, turns = _read(text)
    (owner,) = [c for c in table.characters if {name, alias} & {c.display_name, *c.aliases}]
    assert owner.display_name == name and owner.default_anonymous_label == alias
    assert owner.first_named_segment_id == turns[1].segment_id
    assert [t.speaker for t in turns] == [owner.id] * 3
    assert turns[0].display_name_override == alias
    assert table.merge_decisions[0].evidence_paragraphs == ["p_000002", "p_000001"]


@pytest.mark.parametrize(
    "lead",
    [
        "柳青询问对方的本名。",
        "柳青瞥向段星，提起他的真名。",
        "柳青假装报出真名。",
        "柳青出示了胸牌。",
        "柳青公布了本名。\n",
        "柳青告诉段星自己的本名。",
    ],
)
def test_nearby_name_alone_cannot_bind_an_unsigned_introduction(lead):
    table, _ = _read(f"柳青说：“先听我说。”\n{lead}“我叫段星。”\n段星说：“再会。”")
    assert table.id_registry["柳青"] != table.id_registry["段星"]


@pytest.mark.parametrize(
    "prior", ["柳青走到站台。", "段星说：“你好。”\n柳青说：“听好了。”", "柳青说：“段星，别急。”"]
)
def test_disclosure_needs_an_independent_signature_and_no_other_owner(prior):
    table, _ = _read(f"{prior}\n柳青公布了本名。“我叫段星。”\n段星说：“再会。”\n柳青说：“再会。”")
    assert table.id_registry["柳青"] != table.id_registry["段星"]


@pytest.mark.parametrize("label", ["本部代表", "司仪"])
def test_an_unresolved_shared_signature_is_not_a_speaker(label):
    text = f"两位{label}在主席台上。\n{label}说：“好。”\n{label}答道：“行。”"
    table, turns = _read(text)
    assert all(t.speaker == "char_unknown" and t.needs_review for t in turns)
    assert all(t.display_name_override == label and not t.speaker_can_anchor for t in turns)
    table, turns = _read(f"{label}说：“好。”\n{label}答道：“行。”")
    assert [t.speaker for t in turns] == [table.id_registry[label]] * 2


def test_scoped_nomination_does_not_create_a_permanent_signatory(tmp_path):
    text = "第一章\n领航员说：“起航。”\n第二章\n乙队的领航员名叫陶新。\n领航员摇了摇头。“停。”"
    book = tmp_path / "pilot.txt"
    book.write_text(text, encoding="utf-8")
    ws = runner.init_workspace(book, tmp_path / "pilot.n2s", encoding="utf-8")
    pack, report = runner.build_workspace(ws)
    assert report.ok
    lines = [
        b for scene in pack.scenes.values() for b in scene.blocks if isinstance(b, DialogueBlock)
    ]
    assert [b.speaker for b in lines] == ["char_unknown"] * 2
    rows = json.loads((ws.artifacts_dir / "40_annotations.json").read_bytes())["annotations"]
    assert all(a["needs_review"] for a in rows if a["block_type"] == "dialogue")


def test_a_job_at_an_introduction_stays_local():
    table, _ = _read(
        "第一章 云\n队长抬了抬手：“我叫程澄。”\n程澄说：“晚安。”\n第二章 雾\n队长说：“走吧。”"
    )
    assert table.id_registry["队长"] != table.id_registry["程澄"]


@pytest.mark.parametrize("role", ["老者", "村长", "老板", "师父"])
def test_bare_title_does_not_identify_a_speaker_across_separate_episodes(role):
    text = f"第一章\n{role}说：“等一下。”\n第二章\n雨停了。\n第三章\n{role}说：“进来。”"
    table, turns = _read(text)
    ids = {c.id for c in table.characters if c.display_name == role}
    assert len(ids) == 2
    assert {t.speaker for t in turns} == ids
    assert role not in table.id_registry
    doc = ingest_text(text)
    plans = plan_scenes(doc, table)
    actions = annotate_segments(doc, table, scene_plans=plans).annotations
    assert [a.actor for a in actions if a.actor] == [t.speaker for t in turns]
    assert [cid for sc in plans.scenes for cid in sc.characters_present if cid in ids] == [
        t.speaker for t in turns
    ]
    carried, _ = _read(text.replace("雨停了", f"先前那{role}一路跟着"))
    assert len([c for c in carried.characters if c.display_name == role]) == 1


@pytest.mark.parametrize("rank", ["二", "三", "五"])
def test_number_before_honorific_is_the_rank_unless_the_two_people_interact(rank):
    a, b = rank + "叔", rank + "老爷"
    text = f"{a}说：“早。”\n{b}说：“请进。”"
    table, _ = _read(text)
    assert table.id_registry[a] == table.id_registry[b]
    distinct, _ = _read(text + f"\n{a}问{b}：“有事吗？”")
    assert distinct.id_registry[a] != distinct.id_registry[b]
    distinct, _ = _read(f"{a}问：“去吗？”\n{b}回答：“好。”")
    assert distinct.id_registry[a] != distinct.id_registry[b]


def test_rank_alone_cannot_resolve_competing_families():
    table, _ = _read("李三叔说：“早。”\n王三老爷说：“走。”\n三叔答：“好。”")
    assert len({table.id_registry[n] for n in ("三叔", "李三叔", "王三老爷")}) == 3


def test_refresh_respects_old_ids_and_manual_edits_for_numbered_titles(monkeypatch):
    from n2s.stages.ai.cast_review import refresh_pending_links

    text = "三叔说：“早。”\n三老爷说：“晚安。”"
    with monkeypatch.context() as old:
        old.setattr(s2_merge, "canonical_forms", lambda doc, names: {n: n for n in names})
        table, _ = _read(text)
    prior, current = (table.id_registry[n] for n in ("三老爷", "三叔"))
    assert prior != current
    refresh_pending_links(table, ingest_text(text), {prior})
    assert not table.id_redirects
    refresh_pending_links(table, ingest_text(text), set())
    assert table.id_redirects == {prior: current}


@pytest.mark.parametrize("edited", [False, True])
def test_refresh_scopes_an_old_title_only_when_unedited(tmp_path, monkeypatch, edited):
    path = tmp_path / "book.txt"
    path.write_text(
        "第一章\n师父说：“早。”\n第二章\n雨停了。\n第三章\n师父说：“晚安。”", encoding="utf-8"
    )
    ws = runner.init_workspace(path, tmp_path / "book.n2s", encoding="utf-8")
    with monkeypatch.context() as old:
        old.setattr(s2_merge, "_separate_local_roles", lambda *args: None)
        old.setattr("n2s.pipeline.steps.entities.EPISODIC_TITLES", set())
        assert runner.build_workspace(ws)[1].ok
    raw = ws.artifacts_dir / "20_entities.raw.json"
    before = raw.read_bytes()
    original = json.loads(before)["id_registry"]["师父"]
    if edited:
        edit = OverrideEntry(id="keep", op="rename_character", target=original, value="恩师")
        atomic_write_json(ws.overrides_path, OverridesFile(entries=[edit]))
    pack, report = runner.build_workspace(ws, replay_semantics=True)
    assert report.ok and raw.read_bytes() == before and validate_package(pack.root, strict=True).ok
    first, last = [
        b.speaker for s in pack.scenes.values() for b in s.blocks if isinstance(b, DialogueBlock)
    ]
    assert first == original and (first == last) == edited
    assert last != "char_unknown"


@pytest.mark.parametrize(
    "line",
    [
        "师父给青衣客赐名清尘。",
        "青衣客被赐名清尘。",
        "师父为青衣客起名“清尘”。",
        "青衣客的法号是清尘。",
        "青衣客从此改称清尘。",
        "青衣客改名为清尘。",
        "师父对青衣客说：“从今以后，你便叫清尘。”",
    ],
)
def test_offline_naming_keeps_one_identity_and_hides_the_later_name(line):
    table, turns = _read(f"青衣客说：“早。”\n{line}\n清尘答道：“是。”")
    owner = next(c for c in table.characters if c.display_name == "清尘")
    assert "青衣客" in owner.aliases
    assert owner.first_named_paragraph == "p_000002"
    assert turns[0].speaker == turns[-1].speaker == owner.id
    assert turns[0].display_name_override == "青衣客"
    assert turns[-1].display_name_override is None
    assert all(c.display_name != "青衣客" for c in table.characters)


def test_recipient_can_be_introduced_in_the_grant_itself():
    table, _ = _read("师父看了看那少年，说道：“从今以后，你便叫清尘。”\n清尘向师父行了一礼。")
    owner = next(c for c in table.characters if c.display_name == "清尘")
    assert owner.aliases == ["少年"] and owner.default_anonymous_label == "少年"
    assert owner.first_named_segment_id == "p_000001.s02"


@pytest.mark.parametrize(
    ("acceptance", "signature", "same"),
    [
        ("好！自今就叫做林清尘也。", "清尘道：“我今姓林，法名清尘。”", True),
        ("从今以后，我就叫林清尘。", "清尘说：“我姓林，法名清尘。”", True),
        ("好！自今就叫做林清尘也。", "清尘道：“我姓周，法名清尘。”", False),
        ("好！自今就叫做林清尘也。", "清尘道：“我叫清尘。”", False),
        ("好！自今就叫做周清尘也。", "清尘道：“我姓林，法名清尘。”", False),
        ("让我想想。", "清尘道：“我姓林，法名清尘。”", False),
    ],
)
def test_a_granted_full_name_needs_acceptance_and_a_signed_short_name(acceptance, signature, same):
    table, turns = _read(
        f"青衣客说：“早。”\n师父道：“与你起个法名叫做‘林清尘’，好么？”青衣客笑道：“{acceptance}”\n"
        f"{signature}\n青衣客道：“我原有个法名，叫做林清尘。”"
    )
    owner = next(c for c in table.characters if c.display_name == "清尘")
    assert (turns[0].speaker == owner.id) == same
    if same:
        assert turns[0].display_name_override == "青衣客"
        assert table.id_registry["林清尘"] == owner.id
        assert set(owner.aliases) == {"青衣客", "林清尘"}
        link = next(d for d in table.merge_decisions if d.candidate_id)
        assert link.evidence_paragraphs == ["p_000002", "p_000003"]


def test_pending_model_alias_cannot_block_an_explicit_name_change():
    doc = ingest_text("青衣客说：“早。”\n青衣客改名为清尘。\n清尘说：“好。”")
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name="青衣客", aliases=["清尘"], mention_count=2),
            RawCharacterCandidate(name="清尘", mention_count=2),
        ]
    )
    table = merge_entities(raw, doc)
    assert table.id_redirects[table.id_registry["青衣客"]] == table.id_registry["清尘"]
    assert not any(d.needs_review for d in table.merge_decisions)


@pytest.mark.parametrize(
    "conflict", ["", "林清尘对青衣客说：“慢走。”", "清尘问：“走吗？”\n林清尘答：“走。”"]
)
def test_signed_grant_resolves_separate_model_cards_together(conflict):
    doc = ingest_text(
        "青衣客说：“早。”\n师父道：“与你起个法名叫做‘林清尘’，好么？”"
        "青衣客笑道：“好！自今就叫做林清尘也。”\n清尘道：“我今姓林，法名清尘。”\n" + conflict
    )
    names = ["青衣客", "清尘", "林清尘"]
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name=n, aliases=[a for a in names if a != n], mention_count=2)
            for n in names
        ]
    )
    table = merge_entities(raw, doc)
    if conflict:
        assert not table.id_redirects
        return
    (owner,) = [c for c in table.characters if c.display_name in names]
    assert owner.display_name == "清尘" and owner.default_anonymous_label == "青衣客"
    assert set(owner.aliases) == {"林清尘", "青衣客"}
    assert table.id_redirects == {table.id_registry[n]: owner.id for n in ("青衣客", "林清尘")}
    assert not any(d.needs_review for d in table.merge_decisions)


def test_old_model_cards_respect_edits_and_require_local_support_for_a_shared_label(monkeypatch):
    doc = ingest_text(
        "青衣客说：“早。”\n师父道：“与你起个法名叫做‘林清尘’，好么？”"
        "青衣客笑道：“好！自今就叫做林清尘也。”\n清尘道：“我今姓林，法名清尘。”"
    )
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name="青衣客",
                aliases=["林清尘", "小道士"],
                mention_count=1,
                mention_paragraphs=["p_000001", "p_000002"],
            ),
            RawCharacterCandidate(name="林清尘", aliases=["清尘"], mention_count=1),
            RawCharacterCandidate(name="清尘", mention_count=1),
            RawCharacterCandidate(
                name="小道士",
                aliases=["青衣客", "林清尘"],
                mention_count=1,
                mention_paragraphs=["p_000002"],
            ),
        ]
    )
    monkeypatch.setattr(s2_merge, "apply_name_grants", lambda *args: None)
    table = merge_entities(raw, doc)
    # Legacy cards kept other primary names as aliases while the link was pending.
    owners = {c.display_name: c for c in table.characters}
    for candidate in raw.characters:
        owners[candidate.name].aliases = candidate.aliases.copy()
    refresh_pending_links(table, doc, {table.id_registry["林清尘"]})
    assert not table.id_redirects
    refresh_pending_links(table, doc, set())
    refs = CharacterRefs(table.characters, doc.paragraphs, doc.segments)
    assert refs.at_paragraph("青衣客", "p_000001") == table.id_registry["清尘"]
    assert refs.at_paragraph("青衣客", "p_000002") is None
    (pending,) = [d for d in table.merge_decisions if d.needs_review]
    assert set(pending.merged_names) == {"小道士", "清尘"}
    assert {pending.canonical_id, pending.candidate_id} <= refs.characters.keys()


def test_grant_on_append_supports_a_manual_split_and_undo(tmp_path):
    path = tmp_path / "book.txt"
    opening = "第一章\n青衣客说道：“来了。”\n"
    path.write_text(opening, encoding="utf-8")
    ws = runner.init_workspace(path, tmp_path / "book.n2s", encoding="utf-8")

    def build(**options):
        pack, report = runner.build_workspace(ws, **options)
        assert report.ok and validate_package(pack.root, strict=True).ok
        return [
            b
            for scene in pack.scenes.values()
            for b in scene.blocks
            if isinstance(b, DialogueBlock)
        ]

    (old,) = build()
    raw = ws.artifacts_dir / "40_annotations.raw.json"
    prefix = json.loads(raw.read_bytes())["annotations"]
    ws.source_file.write_text(
        opening + "第二章\n青衣客改名为清尘。\n清尘说：“走吧。”", encoding="utf-8"
    )
    first, last = build()
    assert first.speaker == last.speaker != old.speaker
    assert first.display_name_override == "青衣客" and last.display_name_override is None
    assert json.loads(raw.read_bytes())["annotations"][: len(prefix)] == prefix
    original = raw.read_bytes()
    split = OverrideEntry(id="split", op="split_character", target=last.speaker, value="青衣客")
    atomic_write_json(ws.overrides_path, OverridesFile(entries=[split]))
    assert [b.speaker for b in build(replay_semantics=True)] == [old.speaker, last.speaker]
    atomic_write_json(ws.overrides_path, OverridesFile())
    assert [b.speaker for b in build(replay_semantics=True)] == [last.speaker, last.speaker]
    assert raw.read_bytes() == original


def test_old_target_merged_with_the_speaker_recomputes_the_listener(tmp_path, monkeypatch):
    path = tmp_path / "book.txt"
    path.write_text(
        "陆泉说：“早。”\n青衣客说：“早。”\n青衣客改名为清尘。\n清尘说：“走吧。”", encoding="utf-8"
    )
    ws = runner.init_workspace(path, tmp_path / "old.n2s", encoding="utf-8")
    with monkeypatch.context() as old:
        old.setattr(s2_merge, "apply_name_grants", lambda *args: None)
        assert runner.build_workspace(ws)[1].ok
    raw = ws.artifacts_dir / "40_annotations.raw.json"
    before = raw.read_bytes()
    previous = [a for a in json.loads(before)["annotations"] if a["block_type"] == "dialogue"]
    assert previous[-1]["target"] == previous[1]["speaker"] != previous[-1]["speaker"]
    pack, report = runner.build_workspace(ws, replay_semantics=True)
    assert report.ok and raw.read_bytes() == before
    first, old, new = [
        b for s in pack.scenes.values() for b in s.blocks if isinstance(b, DialogueBlock)
    ]
    assert old.speaker == new.speaker and new.target == first.speaker


@pytest.mark.parametrize(
    "line",
    [
        "据说青衣客从此改名为清尘。",
        "假如青衣客改名为清尘。",
        "青衣客假冒清尘。",
        "青衣客给门童赐名清尘。",
        "青衣客起名清尘。",
        "师父对青衣客说：“我给他起名叫清尘。”",
        "师父对青衣客说：“从今以后，你便叫清尘来帮忙。”",
        "师父对青衣客说：“从今以后，你便叫清尘？”",
        "师父对青衣客和门童说：“从今以后，你便叫清尘。”",
        "青衣客心想：“从今以后，你便叫清尘。”",
    ],
)
def test_indirect_or_ambiguous_naming_cannot_redirect_the_speaker(line):
    table, _ = _read(f"青衣客说：“早。”\n{line}\n清尘说：“好。”")
    assert not any("青衣客" in c.aliases and c.display_name == "清尘" for c in table.characters)
    assert any(c.display_name == "青衣客" for c in table.characters)


@pytest.mark.parametrize(
    "extra",
    ["青衣客问：“去吗？”\n清尘回答：“去。”", "青衣客拔剑，清尘退后。", "青衣客对清尘点头。"],
)
def test_naming_with_opposing_evidence_is_only_a_suggestion(extra):
    table, _ = _read(f"青衣客说：“早。”\n青衣客改名为清尘。\n清尘说：“好。”\n{extra}")
    assert not table.id_redirects
    assert any(
        d.needs_review and d.candidate_id and d.evidence_paragraphs == ["p_000002"]
        for d in table.merge_decisions
    )


def test_append_with_a_second_holder_keeps_each_entrance_with_its_own_speaker(tmp_path):
    first = "第一章 集合\n门口站着一个扎马尾的女孩。\n女孩说：“我叫程澄。”\n程澄说：“大家好。”\n"
    second = "第二章 秋天\n另一个女孩从操场走来。\n女孩说：“我叫唐可。”\n唐可说：“你好。”"
    path = tmp_path / "serial.txt"
    path.write_text(first, encoding="utf-8")
    batch = runner.init_workspace(path, tmp_path / "batch.n2s", encoding="utf-8")
    runner.build_workspace(batch)
    raw = batch.artifacts_dir / "40_annotations.raw.json"
    prior = json.loads(raw.read_bytes())["annotations"]
    batch.source_file.write_text(first + second, encoding="utf-8")
    whole = runner.init_workspace(batch.source_file, tmp_path / "whole.n2s", encoding="utf-8")
    for ws in (batch, whole):
        pack, report = runner.build_workspace(ws)
        assert report.ok and validate_package(pack.root, strict=True).ok
        table = json.loads((ws.artifacts_dir / "20_entities.json").read_bytes())
        ids = table["id_registry"]
        assert len({ids[n] for n in ("女孩", "程澄", "唐可")}) == 3
        rows = json.loads((ws.artifacts_dir / "40_annotations.json").read_bytes())["annotations"]
        assert not any(a["target"] == ids["女孩"] for a in rows)
        for scene, name in zip(pack.scenes.values(), ("程澄", "唐可"), strict=True):
            assert {b.speaker for b in scene.blocks if isinstance(b, DialogueBlock)} == {ids[name]}
            assert {b.character for b in scene.blocks if getattr(b, "command", None) == "show"} == {
                ids[name]
            }
    assert json.loads(raw.read_bytes())["annotations"][: len(prior)] == prior


def test_the_source_must_verify_a_suggested_anonymous_label():
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name="温泽", default_anonymous_label="小木匠", mention_count=1)
        ]
    )
    heard = merge_entities(raw, ingest_text("小木匠说：“听说他叫温泽。”"))
    assert "小木匠" not in heard.id_registry
    proved = merge_entities(raw, ingest_text("小木匠说：“我的真名是温泽。”"))
    assert proved.id_registry["小木匠"] == proved.id_registry["温泽"]
    assert proved.merge_decisions[0].evidence_paragraphs


@pytest.mark.parametrize("opposing_turns", [False, True])
@pytest.mark.parametrize(
    "form",
    [
        "{alias}说道：“我叫{name}。”",
        "“我名叫{name}。”{alias}回答。",
        "{alias}指着徽章说：“我的名字是{name}。”",
        "{alias}低声道：「我的本名叫{name}。」",
    ],
)
def test_identity_depends_on_evidence_under_cast_substitution(form, opposing_turns):
    aliases = "银斗篷 白围巾 南巷客 纸面人 蓝帽子 摆渡客".split()
    names = "裴川 程莉 秦正 郑文才 宋明月 欧阳宁".split()
    for alias, name in product(aliases, names):
        introduction = form.format(alias=alias, name=name)
        exchange = f"{alias}问：“你住这儿？”\n{name}答道：“对。”\n" if opposing_turns else ""
        text = (
            f"第一章\n{alias}说：“先进去。”\n{exchange}第二章\n{introduction}\n{name}说：“门开了。”"
        )
        table, turns = _read(text)
        assert turns[0].speaker == table.id_registry[alias], text
        assert turns[-1].speaker == table.id_registry[name], text
        assert (turns[0].speaker != turns[-1].speaker) == opposing_turns, text
        if not opposing_turns:
            assert turns[0].display_name_override == alias, text
            assert turns[-1].display_name_override is None, text


@pytest.mark.parametrize(
    "sentence",
    [
        "青衣客说：“我叫林安吗？”",
        "青衣客问：“我叫林安？”",
        "青衣客说：“我叫林安来接你。”",
        "青衣客说：“假如我叫林安。”",
        "青衣客说：“他说‘我叫林安’。”",
        "青衣客说：“我不叫林安。”",
        "青衣客心想：“我叫林安。”",
        "青衣客假装镇定地说：“我叫林安。”",
        "青衣客让别人说：“我叫林安。”",
        "青衣客说：“林安，你先走。”\n青衣客说：“我叫林安。”",
        "林安向青衣客打招呼。\n青衣客说：“我叫林安。”",
        "青衣客问：“你来做什么？”\n林安回答：“找人。”\n青衣客说：“我叫林安。”",
        "青衣客说：“我叫林安。”\n青衣客说：“我叫吴青。”",
        "青衣客说：“我叫林安。”\n蓝衣客说：“我叫林安。”",
    ],
)
def test_disputed_or_indirect_identification_keeps_separate_ids(sentence):
    doc = ingest_text(f"青衣客说：“来了。”\n{sentence}\n林安说：“好。”")
    table = merge_entities(extract_entities(doc), doc)
    assert table.id_registry["青衣客"] != table.id_registry["林安"]


def test_shared_jobs_and_shared_surnames_cannot_establish_identity():
    text = "护士说：“我叫林安。”\n林医生说：“好。”\n林安说：“谢谢。”\n林悦说：“等一下。”"
    table, _ = _read(text)
    assert len({table.id_registry[n] for n in ("林医生", "护士", "林安", "林悦")}) == 4


def test_an_isolated_vocative_after_a_named_turn_only_suggests_a_review():
    text = "银面客说：“我叫郑舟。”\n郑舟说：“该走了。”\n阿沅说：“郑老师，我还要等车。”"
    table, _ = _read(text)
    (review,) = [d for d in table.merge_decisions if d.needs_review]
    assert review.merged_names == ["郑舟", "郑老师"]
    assert review.evidence_paragraphs == ["p_000002", "p_000003"]
    assert table.id_registry["郑舟"] != table.id_registry["郑老师"]
    assert not table.id_redirects
    for other in ("郑倩说：“走吧。”", "郑老师说：“等等。”"):
        table, _ = _read(text + "\n" + other)
        assert not any(d.needs_review for d in table.merge_decisions)


def test_an_identity_transition_with_an_independent_witness_only_suggests_a_review():
    text = (
        "男人说：“红雨衣先到了。”\n红雨衣说：“我叫苏梨。”\n合照上是穿皮鞋的男人。\n"
        "背面写着苏师傅和女儿苏梨。\n苏师傅说：“没错。”"
    )
    table, _ = _read(text)
    (review,) = [d for d in table.merge_decisions if d.needs_review]
    assert review.merged_names == ["苏师傅", "男人"]
    assert set(review.evidence_paragraphs) == {f"p_{i:06d}" for i in range(1, 5)}
    assert table.id_registry["男人"] != table.id_registry["苏师傅"]
    assert not table.id_redirects
    for changed in (text.replace("红雨衣先到了", "他先到了"), text + "\n男人向苏师傅招手。"):
        table, _ = _read(changed)
        assert not any(d.needs_review for d in table.merge_decisions)


def test_title_address_needs_a_direct_gesture_toward_the_preceding_speaker():
    text = (
        "银面客说：“我叫郑舟。”\n阿沅说：“知道了。”\n"
        "郑舟说：“该走了。”\n阿沅拉了他一把：“郑老师，我还要等车。”"
    )
    table, _ = _read(text)
    person = next(c for c in table.characters if c.display_name == "郑舟")
    assert (
        "郑老师" in person.aliases and table.id_redirects[table.id_registry["郑老师"]] == person.id
    )
    for changed in (
        text.replace("拉了他一把", "摇摇头"),
        text.replace("拉了他一把", "拉了林辉一把"),
        text.replace("郑舟说", "郑舟在电话里说"),
        text.replace("该走了。", "林辉该走了。") + "\n林辉说：“走吧。”",
        text + "\n郑倩问：“去哪？”",
        text + "\n郑老师答：“等等。”",
        text.replace("阿沅拉", "第二章\n阿沅拉"),
    ):
        table, _ = _read(changed)
        assert not table.id_redirects


def test_photo_caption_requires_matching_family_evidence_and_identification():
    text = (
        "“有人见过我女儿吗？”\n第二章 雨中\n“多大了？”我问道。\n男人答道：“九岁，穿件红雨衣。”\n"
        "红雨衣说：“您看。”\n合照上有个男人，肩上坐着个小女孩。\n"
        "照片背面写着苏师傅和女儿苏梨。\n红雨衣说：“我叫苏梨。”\n苏师傅说：“没错。”"
    )
    table, _ = _read(text)
    person = next(c for c in table.characters if c.display_name == "苏师傅")
    assert "男人" in person.aliases and table.id_redirects[table.id_registry["男人"]] == person.id
    assert person.default_anonymous_label == "男人"
    for changed in (
        text.replace("我女儿", "我儿子"),
        "王阿姨问：" + text,
        text.replace("红雨衣说", "陌生男人走了。\n红雨衣说", 1),
        text.replace("小女孩", "小男孩"),
        text.replace("我女儿", "隔壁的孩子"),
        text.replace("女儿苏梨", "侄女苏梨"),
        text.replace("女儿苏梨。", "女儿苏梨。题字写错了。"),
        text.replace("穿件红雨衣", "扎了辫子"),
        text.replace("有个男人", "有两个男人"),
        text.replace("我叫苏梨", "你叫苏梨"),
        text + "\n男人向苏师傅招手。",
    ):
        table, _ = _read(changed)
        assert not table.id_redirects


@pytest.mark.parametrize("mode", ["offline", "edited", "identity_review"])
def test_memory_refresh_rechecks_old_suggestions_without_overwriting_raw_or_edits(
    tmp_path, monkeypatch, mode
):
    path = tmp_path / "story.txt"
    path.write_text(
        "第一章 雨\n银面客说：“我叫郑舟。”\n阿沅说：“知道了。”\n"
        "郑舟说：“该走了。”\n阿沅拉了他一把：“郑老师，我还要等车。”",
        encoding="utf-8",
    )
    ws = runner.init_workspace(path, tmp_path / "story.n2s", encoding="utf-8")
    art = ws.artifacts_dir
    current = s2_merge._adjacent_reviews

    def pending(*args):
        return [
            d.model_copy(update={"needs_review": True, "confidence": 0.5}) for d in current(*args)
        ]

    def build():
        pack, report = runner.build_chapter_selection(
            ws, ["ch_0001"], expected_source_sha256=ingest(ws.source_file).normalized_sha256
        )
        assert report.ok and validate_package(pack.root, strict=True).ok
        return json.loads((art / "20_entities.json").read_bytes())

    with monkeypatch.context() as old:
        old.setattr(s2_merge, "_adjacent_reviews", pending)
        table = build()
    assert not table["id_redirects"]
    teacher = table["id_registry"]["郑老师"]
    if mode == "identity_review":
        cache = art / ".stage_cache.json"
        state = json.loads(cache.read_bytes())
        state["s2_merge"]["identity_review"] = True
        atomic_write_json(cache, state)
    elif mode == "edited":
        atomic_write_json(
            ws.overrides_path,
            OverridesFile(
                entries=[
                    OverrideEntry(id="edited", op="set_alias", target=teacher, value=["班主任"])
                ]
            ),
        )
    raw = {p.name: p.read_bytes() for p in art.glob("*.raw.json")}
    memory = art / "41_speaker_memory.json"
    atomic_write_json(memory, dict(json.loads(memory.read_bytes()), revision="v10"))
    updated = build()
    assert {p.name: p.read_bytes() for p in art.glob("*.raw.json")} == raw
    if mode == "identity_review":
        assert not updated["id_redirects"]
        assert updated["merge_decisions"] == table["merge_decisions"]
    elif mode == "edited":
        assert not updated["id_redirects"] and updated["id_registry"]["班主任"] == teacher
    else:
        assert updated["id_redirects"] == {teacher: table["id_registry"]["郑舟"]}
        assert not any(d["needs_review"] for d in updated["merge_decisions"])


def test_late_name_preserves_the_earlier_exchange_and_visible_labels(tmp_path):
    path = tmp_path / "serial.txt"
    prefix = (
        "第一章 集合\n银面客说：“我到了。”\n唐莉问银面客：“还要等吗？”\n"
        "“要等。”\n“几点？”\n“七点。”\n银面客点点头：“跟我走。”\n"
    )
    suffix = "第二章 雨声\n银面客把衣领往上拉了拉：“我叫夏宁。”\n夏宁说：“晚安。”"
    path.write_text(prefix, encoding="utf-8")
    ws = runner.init_workspace(path, tmp_path / "serial.n2s", encoding="utf-8")

    def dialogue(pack, report):
        assert report.ok and validate_package(pack.root, strict=True).ok
        return [b for s in pack.scenes.values() for b in s.blocks if isinstance(b, DialogueBlock)]

    first = dialogue(*runner.build_workspace(ws))
    old, asker = first[0].speaker, first[1].speaker
    assert old != asker and "char_unknown" not in (old, asker)
    assert [t.speaker for t in first] == [old, asker] * 2 + [old, old]
    raw = ws.artifacts_dir / "40_annotations.raw.json"
    prior = json.loads(raw.read_bytes())["annotations"]
    ws.source_file.write_text(prefix + suffix, encoding="utf-8")
    appended = dialogue(*runner.build_workspace(ws))
    assert json.loads(raw.read_bytes())["annotations"][: len(prior)] == prior
    whole = runner.init_workspace(ws.source_file, tmp_path / "whole.n2s", encoding="utf-8")
    full = dialogue(*runner.build_workspace(whole))
    for turns in (appended, full):
        owner = turns[-1].speaker
        assert owner not in (old, asker, "char_unknown")
        assert [t.speaker for t in turns] == [owner, asker] * 2 + [owner] * 4
        assert [t.display_name_override for t in turns] == ["银面客", None] * 2 + [
            "银面客",
            "银面客",
            "银面客",
            None,
        ]


@pytest.mark.parametrize("selected", [True, False])
def test_append_rebinds_only_effective_annotations_and_preserves_manual_edits(tmp_path, selected):
    path = tmp_path / "serial.txt"
    prefix = "第一章\n白帆客说：“路通了。”\n沈檀说：“我听着。”\n"
    suffix = "第二章\n白帆客指着名牌说：“我叫夏宁。”\n夏宁说：“来吧。”"
    path.write_text(prefix, encoding="utf-8")
    ws = runner.init_workspace(path, tmp_path / "serial.n2s", encoding="utf-8")

    def build(chapter):
        if selected:
            pack, report = runner.build_chapter_selection(
                ws, [chapter], expected_source_sha256=ingest(ws.source_file).normalized_sha256
            )
        else:
            pack, report = runner.build_workspace(ws)
        assert report.ok and validate_package(pack.root, strict=True).ok
        return [
            b
            for scene in pack.scenes.values()
            for b in scene.blocks
            if isinstance(b, DialogueBlock)
        ]

    def annotations(suffix):
        return json.loads((ws.artifacts_dir / f"40_annotations{suffix}.json").read_bytes())[
            "annotations"
        ]

    first, second = build("ch_0001")
    previous = annotations(".raw")
    atomic_write_json(
        ws.overrides_path,
        OverridesFile(
            entries=[
                OverrideEntry(
                    id="confirmed",
                    op="set_speaker",
                    anchor=OverrideAnchor(segment=second.source_refs[0].segment, text=second.text),
                    value=first.speaker,
                )
            ]
        ),
    )
    ws.source_file.write_text(prefix + suffix, encoding="utf-8")
    result = build("ch_0002")
    assert annotations(".raw")[: len(previous)] == previous
    assert [b.display_name_override for b in result] == ["白帆客", "白帆客", "白帆客", None]
    assert len({b.speaker for b in result}) == 1
    assert result[-1].speaker != first.speaker
    effective = next(a for a in annotations("") if a["segment_id"] == second.source_refs[0].segment)
    assert effective["evidence"] == "override" and effective["speaker"] == result[-1].speaker
    assert [b.speaker for b in build("ch_0002")] == [b.speaker for b in result]


def test_append_updates_earlier_actions_and_listeners_without_changing_the_raw_prefix(tmp_path):
    path = tmp_path / "serial.txt"
    text = "第一章\n季安在桥边等了很久。\n沈舟说：“别急。”\n"
    path.write_text(text, encoding="utf-8")
    ws = runner.init_workspace(path, tmp_path / "serial.n2s", encoding="utf-8")

    def rows(work, suffix=""):
        return json.loads((work.artifacts_dir / f"40_annotations{suffix}.json").read_bytes())[
            "annotations"
        ]

    assert runner.build_workspace(ws)[1].ok
    prior = rows(ws, ".raw")
    assert prior[1]["actor"] is None
    ws.source_file.write_text(text + "第二章\n季安说：“我到了。”", encoding="utf-8")
    whole = runner.init_workspace(ws.source_file, tmp_path / "whole.n2s", encoding="utf-8")
    for work in (ws, whole):
        assert runner.build_workspace(work)[1].ok
    assert rows(ws, ".raw")[: len(prior)] == prior
    assert rows(ws) == rows(whole)
    assert rows(ws)[1]["actor"] == rows(ws)[3]["target"] == rows(ws)[-1]["speaker"]


@pytest.mark.parametrize("mode", ["offline", "model", "edited"])
def test_legacy_reporting_phrase_refresh_preserves_raw_and_authored_fields(tmp_path, mode):
    path = tmp_path / "book.txt"
    path.write_text("第一章\n沈舟闻言道：“走吧。”\n陆宁说道：“好。”", encoding="utf-8")
    ws = runner.init_workspace(path, tmp_path / "book.n2s", encoding="utf-8")
    art = ws.artifacts_dir

    def read(name):
        return json.loads((art / f"{name}.json").read_bytes())

    assert runner.build_workspace(ws)[1].ok
    table = read("20_entities.raw")
    real, listener = (table["id_registry"][n] for n in ("沈舟", "陆宁"))
    fake = "char_false"
    if mode == "offline":
        candidates = read("10_entities_raw")
        for c in candidates["characters"]:
            if c["name"] == "沈舟":
                c["name"] = "沈舟闻言"
        atomic_write_json(art / "10_entities_raw.json", candidates)
        table["characters"] = [c for c in table["characters"] if c["id"] != real]
        del table["id_registry"]["沈舟"]
    table["characters"].append(dict(id=fake, display_name="沈舟闻言"))
    table["id_registry"]["沈舟闻言"] = fake
    table["id_redirects"]["char_former"] = listener
    atomic_write_json(art / "20_entities.raw.json", table)
    plans = read("30_scenes.raw")
    scene = plans["scenes"][0]
    scene.update(
        cast_from_mentions=False,
        characters_present=[real, fake, "char_former"],
        character_variants={fake: "default", "char_former": "default"},
    )
    atomic_write_json(art / "30_scenes.raw.json", plans)
    doc = read("40_annotations.raw")
    _, tag, turn, _, reply = doc["annotations"]
    tag.update(actor=fake, staging_events=[dict(kind="enter", subjects=[fake])])
    turn.update(speaker=fake, expression="sad", action="nod", with_character=fake)
    reply.update(speaker="char_former", target=fake)
    atomic_write_json(art / "40_annotations.raw.json", doc)
    direction = read("60_direction.raw")
    direction["scenes"][0]["effects"].append(
        dict(effect="character_hit", at_segment=turn["segment_id"], params={"target": fake})
    )
    atomic_write_json(art / "60_direction.raw.json", direction)
    cache = read(".stage_cache")
    cache["s4_annotate"]["offline"] = mode != "model"
    atomic_write_json(art / ".stage_cache.json", cache)
    edits = [
        OverrideEntry(
            id="face",
            op="set_block_field",
            field="expression",
            value="happy",
            anchor=OverrideAnchor(
                segment=reply["segment_id"], text="“好。”", text_sha1=sha1_text("“好。”")
            ),
        )
    ]
    if mode == "edited":
        edits.append(OverrideEntry(id="name", op="rename_character", target=fake, value="引路人"))
    atomic_write_json(ws.overrides_path, OverridesFile(entries=edits))
    raw = {
        p: p.read_bytes()
        for p in [art / "10_entities_raw.json", *art.glob("*.raw.json"), ws.overrides_path]
    }

    def refresh():
        pack, report = runner.build_workspace(ws, replay_semantics=True)
        assert report.ok and validate_package(pack.root, strict=True).ok
        assert all(p.read_bytes() == contents for p, contents in raw.items())
        return [
            read(name)
            for name in (
                "20_entities",
                "30_scenes",
                "40_annotations",
                "41_speaker_memory",
                "50_staging",
                "60_direction",
            )
        ]

    result = refresh()
    assert refresh() == result
    table, plans, doc, *_ = result
    assert plans["scenes"][0]["character_variants"][listener] == "default"
    turn, reply = [a for a in doc["annotations"] if a["block_type"] == "dialogue"]
    assert (reply["speaker"], reply["expression"]) == (listener, "happy")
    if mode == "edited":
        assert table["id_registry"]["引路人"] == fake and turn["speaker"] == fake
        assert any(i["code"] == "S2_EDITED_LABEL" for i in read("issues")["issues"])
    else:
        assert fake not in json.dumps(result)
        assert turn["speaker"] == real and reply["target"] == real
        if mode == "model":
            assert (turn["expression"], turn["action"]) == ("sad", "nod")
