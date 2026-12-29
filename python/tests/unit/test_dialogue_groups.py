"""Model-independent regression cases for dialogue grouping and identity evidence."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from n2s.core.models_internal import (
    EntitiesRawDocument,
    RawCharacterCandidate,
    RawLocationCandidate,
    ScenePlan,
    ScenePlanDocument,
)
from n2s.ingest import ingest_text
from n2s.ingest.config import IngestConfig
from n2s.llm import ContextOverflow, LLMTransportError
from n2s.stages.ai.dialogue import conversation_batches, read_speakers, vocative_ids
from n2s.stages.ai.s1_entities import extract_entities
from n2s.stages.ai.s2_merge import merge_entities
from n2s.stages.ai.s4_annotate import annotate_segments
from n2s.stages.ai.s4_context import CharacterRefs
from n2s.stages.det.s8_assemble import assemble_package


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("小雨你过来。", {"a"}),
        ("老师您听我解释。", {"b"}),
        ("你说呢，小雨？", {"a"}),
        ("喂，小雨！", {"a"}),
        ("对不起，爸爸，妈妈。", {"c", "d"}),
        ("我是老师。", set()),
        ("别人都叫我小雨。", set()),
        ("小雨你认识吗？", set()),
        ("他们叫我——大先生。", set()),
        ("她刚才喊了一声‘妈妈’。", set()),
        ("小雨、我、还有老师都在场。", set()),
    ],
)
def test_direct_address(line, expected):
    cast = {"a": "小雨", "b": "老师", "c": "爸爸", "d": "妈妈", "e": "大先生"}
    assert vocative_ids(f"“{line}”", cast) == expected
    assert not vocative_ids("“老师好！”", {**cast, "f": "老师"})


def test_speaker_hints_do_not_turn_the_listener_into_a_subject():
    doc = ingest_text(
        "老王对小李说：“等一下。”\n向问天冷冷道：“走吧。”\n“好吗？”他没有回答，对柜里说，“温酒。”",
        known_names=["老王", "小李", "向问天"],
    )
    a, b, c, _ = [s for s in doc.segments if s.kind == "quote"]
    cue = a.attribution_cues[0]
    assert (cue.mention_text, cue.addressee_hint, cue.strength) == ("老王", "小李", "medium")
    assert b.attribution_cues[0].mention_text == "向问天"
    assert not c.attribution_cues
    names = {x.name for x in extract_entities(doc).characters}
    assert {"向问天", "老王", "小李"} <= names and "对小李" not in names


def test_parallel_scene_cuts_and_chapter_boundaries():
    doc = ingest_text("\n".join(f"“第{i}句。”" for i in range(26)))
    grouped = {s.paragraph_id: [s] for s in doc.segments}
    scenes = {
        p.id: ScenePlan(
            scene_key=p.id,
            title="集市",
            scope="shot",
            chapter_id=p.chapter_id,
            start_paragraph=p.id,
            end_paragraph=p.id,
            continuity="time_jump" if i == 22 else "continuous",
            location_id="loc_market",
        )
        for i, p in enumerate(doc.paragraphs)
    }
    turns = {s.id for s in doc.segments}
    batches = list(conversation_batches(doc.paragraphs, grouped, scenes, turns))
    assert [len(ts) for _, ts in batches] == [20, 2, 4]
    assert [s for _, ts in batches for s in ts] == doc.segments
    small = list(conversation_batches(doc.paragraphs, grouped, scenes, turns, char_budget=30))
    assert len(small) > len(batches)


def test_long_serial_grouping_preserves_every_turn_once():
    chapter = "夜里，车站的灯还亮着。" * 180 + "\n" + "\n".join(["“到了吗？”\n“快了。”"] * 12)
    doc = ingest_text(
        "\n".join(f"第{i}章\n{chapter}" for i in range(1, 101)), IngestConfig(allow_long=True)
    )
    grouped = {}
    for seg in doc.segments:
        grouped.setdefault(seg.paragraph_id, []).append(seg)
    ids = [s.id for s in doc.segments if s.kind == "quote"]
    groups = list(conversation_batches(doc.paragraphs, grouped, {}, set(ids)))
    assert len(doc.text) > 200000 and len(groups) == 200
    assert all(len({p.chapter_id for p in ps}) == 1 for ps, _ in groups)
    assert [s.id for _, ts in groups for s in ts] == ids


def test_an_inferred_reply_is_not_evidence_for_the_next_turn():
    doc = ingest_text("“谁值班？”\n“我。什么事？”\n“钥匙在吗？”\n“在。”")
    root, *turns = doc.segments
    calls = []

    class Reader:
        def complete_structured(self, *, stage, output_model, prompt, sampling):
            calls.append(stage)
            if stage == "s4_turn_identity":
                return SimpleNamespace(
                    value=output_model(role="unknown", speaker_id=None, supporting_lines=[])
                )
            if stage != "s4_speakers":
                return SimpleNamespace(value=output_model(items=[]))
            assert sampling.max_tokens
            return SimpleNamespace(
                value=output_model(
                    items=[
                        dict(
                            segment_id=t.id,
                            role="spoken",
                            speaker_id=cid,
                            turn_basis="reply_to_prev",
                            anchor_ref=prev.id,
                            evidence=prev.text,
                            evidence_paragraph=prev.paragraph_id,
                        )
                        for t, prev, cid in zip(
                            turns, doc.segments[:-1], ["b", "a", "b"], strict=True
                        )
                    ]
                )
            )

    rows, issues = read_speakers(
        Reader(),
        doc.paragraphs,
        turns,
        {"a": "程青", "b": "小周"},
        anchors={root.id: "a 谁值班？"},
        nearby=doc.segments,
    )
    assert calls.count("s4_speakers") == 1
    assert rows[turns[0].id].depth == 1 and not rows[turns[0].id]._can_anchor
    assert all(rows[t.id].role == "unknown" for t in turns[1:])
    assert {i.location for i in issues if i.code == "S4_SPEAKER_MISSING"} == {
        t.id for t in turns[1:]
    }


@pytest.mark.parametrize("failure", ["transport", "unknown", "confirm"])
def test_disputes_share_review_and_only_verified_answers_survive(failure):
    doc = ingest_text("程青推开门。\n“门没锁。”\n小周走进来。\n“这里有人。”")
    turns = doc.segments[1::2]
    leads = doc.segments[::2]
    calls = []

    class Reader:
        def complete_structured(self, *, stage, output_model, prompt, sampling):
            calls.append(stage)
            assert all(s.id in prompt.user for s in turns)
            items = []
            for s, lead, cid in zip(turns, leads, ["a", "b"], strict=True):
                row = dict(segment_id=s.id, role="spoken", speaker_id=cid)
                if stage == "s4_speakers":
                    row.update(evidence=lead.text, evidence_paragraph=lead.paragraph_id)
                else:
                    assert stage == "s4_speaker_check"
                    if failure == "transport":
                        raise LLMTransportError("offline")
                    row.update(basis="attribution", paragraphs=[lead.paragraph_id])
                    if failure == "unknown":
                        row.update(
                            role="unknown", speaker_id=None, basis="uncertain", paragraphs=[]
                        )
                items.append(row)
            return SimpleNamespace(value=output_model(items=items))

    rows, _ = read_speakers(
        Reader(),
        doc.paragraphs,
        turns,
        {"a": "程青", "b": "小周", "c": "金海"},
        nearby=doc.segments,
    )
    assert calls == ["s4_speakers", "s4_speaker_check"]
    assert [rows[t.id].speaker_id for t in turns] == ["a", "b"]
    assert all(rows[t.id].provisional == (failure != "confirm") for t in turns)


def test_truncated_batch_splits_without_repeating_completed_turns():
    doc = ingest_text("“我是程青。”\n“我是小周。”")
    calls = []

    class Reader:
        def complete_structured(self, *, stage, output_model, prompt, sampling):
            assert stage == "s4_speakers"
            subset = [
                (t, cid)
                for t, cid in zip(doc.segments, ["a", "b"], strict=True)
                if t.id in prompt.user
            ]
            calls.append(len(subset))
            if len(subset) > 1:
                raise ContextOverflow("truncated")
            return SimpleNamespace(
                value=output_model(
                    items=[
                        dict(
                            segment_id=t.id,
                            role="spoken",
                            speaker_id=cid,
                            turn_basis="self_identification",
                            evidence=t.text,
                            evidence_paragraph=t.paragraph_id,
                        )
                        for t, cid in subset
                    ]
                )
            )

    rows, issues = read_speakers(
        Reader(), doc.paragraphs, doc.segments, {"a": "程青", "b": "小周"}, nearby=doc.segments
    )
    assert calls == [2, 1, 1] and len(rows) == 2 and not issues


@pytest.mark.parametrize(
    ("reveal", "same"),
    [
        ("那个白衣人正是季宁。", True),
        ("白衣人就是季宁吗？", False),
        ("白衣人寻找的人就是季宁。", False),
        ("白衣人向季宁挥手。", False),
        ("白衣人问季宁。白衣人正是季宁。", False),
    ],
)
def test_narrative_identity_assertions(reveal, same):
    doc = ingest_text("白衣人走进大厅。\n" + reveal)
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=n, mention_count=1, mention_paragraphs=[doc.paragraphs[i].id]
            )
            for i, n in enumerate(["白衣人", "季宁"])
        ]
    )
    table = merge_entities(raw, doc)
    assert (table.id_registry["白衣人"] == table.id_registry["季宁"]) == same
    if same:
        claim, witness = doc.paragraphs[-1], doc.paragraphs[0]
        assert table.merge_decisions[0].evidence_paragraphs == [claim.id, witness.id]
        person = next(c for c in table.characters if c.id == table.id_registry["季宁"])
        assert person.first_named_segment_id == doc.segments[-1].id


def test_service_roles_are_local_and_stable_across_rebuilds(tmp_path):
    doc = ingest_text("在南站，保安说：“请进。”\n在北站，保安说：“请等候。”", known_names=["保安"])
    pids = [p.id for p in doc.paragraphs]
    raw = EntitiesRawDocument(
        characters=[RawCharacterCandidate(name="保安", mention_count=2, mention_paragraphs=pids)],
        locations=[
            RawLocationCandidate(name=n, mention_count=1, mention_paragraphs=[pid])
            for n, pid in zip(["南站", "北站"], pids, strict=True)
        ],
    )
    first = merge_entities(raw, doc)
    again = merge_entities(raw, doc, existing_registry=first.id_registry)
    for table in (first, again):
        refs = CharacterRefs(table.characters, doc.paragraphs)
        assert not refs.unique("保安")
        ids = [refs.at_paragraph("保安", p) for p in pids]
        assert None not in ids and len(set(ids)) == 2
    assert again.id_registry == first.id_registry
    roles = [c for c in again.characters if c.display_name == "保安"]
    assert all(c.is_episodic for c in roles)
    assert {c.portrait_source_id for c in roles} == {roles[0].id}
    scenes = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=pid,
                chapter_id=doc.chapters[0].id,
                title="候车厅",
                start_paragraph=pid,
                end_paragraph=pid,
                characters_present=[role.id],
            )
            for pid, role in zip(pids, roles, strict=True)
        ]
    )
    anns = annotate_segments(doc, again, scene_plans=scenes)
    assert [a.speaker for a in anns.annotations if a.block_type == "dialogue"] == [
        c.id for c in roles
    ]
    pack = assemble_package(doc, again, scenes, anns, tmp_path / "roles.storypack")
    pictures = [c.asset_ids["neutral"] for c in pack.characters if c.display_name == "保安"]
    assert len(pictures) == 2 and pictures[0] == pictures[1]


def test_inner_thought_cannot_become_speech_because_someone_else_speaks_next():
    doc = ingest_text(
        "秦风心想：“今天又迟到了。”\n刘宇问：“你在想什么？”", known_names=["秦风", "刘宇"]
    )
    raw = extract_entities(doc)
    anns = annotate_segments(doc, merge_entities(raw, doc))
    assert [a.block_type for a in anns.annotations if a.speaker] == ["thought", "dialogue"]


def test_actions_and_listeners_are_not_new_speaking_characters():
    doc = ingest_text(
        "岸上人声嘈杂，厉声高叫道：“慢着！”\n"
        "一人走进门，叩头道：“大人明鉴。”\n"
        "陈平高叫道：“请留步！”\n他赶上前，对掌柜笑道：“谢谢。”\n"
        "她转过身，笑回道：“不用客气。”\n"
        "林青暗笑道：“原来如此。”\n路上人多，上前拦住，才问道：“何事？”"
    )
    names = {c.name for c in extract_entities(doc).characters}
    assert {"陈平", "林青"} <= names
    assert not names & {"厉声高", "叩头", "陈平高", "对掌柜", "笑回", "林青暗", "上前"}


def test_same_paragraph_continuation_and_silent_listener():
    doc = ingest_text(
        "陈平道：“东西留下。”因又说道：“明早再来。”林青道：“我记住了。”陈平一笑，点头不语。",
        known_names=["陈平", "林青"],
    )
    cast = merge_entities(extract_entities(doc), doc)
    names = {c.id: c.display_name for c in cast.characters}
    anns = annotate_segments(doc, cast)
    turns = [a for a in anns.annotations if a.block_type == "dialogue"]
    assert [names[a.speaker] for a in turns] == ["陈平", "陈平", "林青"]
    assert turns[1].speaker_anchor == turns[0].segment_id
    assert turns[1].speaker_basis == "continue_same"


@pytest.mark.parametrize("bridge", ["林青又说道：", "又说道：“陈平，你来。”林青道：", "\n又说道："])
def test_continuation_does_not_cross_another_subject_or_paragraph(bridge):
    doc = ingest_text(f"陈平道：“别急。”{bridge}“稍等。”", known_names=["陈平", "林青"])
    cast = merge_entities(extract_entities(doc), doc)
    chen = next(c.id for c in cast.characters if c.display_name == "陈平")
    anns = annotate_segments(doc, cast)
    assert all(a.speaker != chen for a in anns.annotations[2:])


@pytest.mark.parametrize(("work", "count"), [("xiyouji", 11), ("hongloumeng", 7)])
def test_classic_excerpts_align_with_their_own_labels(work, count):
    root = Path(__file__).resolve().parents[3] / "eval/dialogue_cases/classics" / work
    doc = ingest_text((root / "source.txt").read_text(encoding="utf-8"))
    labels = json.loads((root / "expected.json").read_bytes())
    quotes = [s.text[1:-1] for s in doc.segments if s.kind == "quote"]
    assert len(quotes) == count
    assert quotes == [q[2] for q in labels["quotes"]]


def test_development_and_held_out_sources_are_aligned_and_disjoint():
    root = Path(__file__).resolve().parents[3] / "eval/dialogue_cases"
    sources = set()
    dialogues = 0
    for split, count in [("dev", 6), ("holdout", 4)]:
        paths = list((root / split).glob("*/source.txt"))
        assert len(paths) == count
        for path in paths:
            text = path.read_text(encoding="utf-8")
            labels = json.loads(path.with_name("expected.json").read_text(encoding="utf-8"))
            quotes = [s.text[1:-1] for s in ingest_text(text).segments if s.kind == "quote"]
            assert 500 <= len(text) <= 800 and text not in sources
            assert quotes == [q[2] for q in labels["quotes"]]
            n = sum(q[0] == "dialogue" for q in labels["quotes"])
            assert 25 <= n <= 35
            dialogues += n
            sources.add(text)
    assert dialogues >= 300


@pytest.mark.parametrize("paired", [True, False])
def test_multiparty_review_cannot_use_a_previous_guess_as_independent_evidence(paired):
    doc = ingest_text("“谁有票？”\n" + "\n".join(f"“第{i}排。”" for i in range(8)))
    first, *turns = doc.segments
    stages = []

    class Reader:
        def complete_structured(self, *, stage, output_model, prompt, sampling):
            stages.append(stage)
            if stage == "s4_turn_identity":
                return SimpleNamespace(
                    value=output_model(role="unknown", speaker_id=None, supporting_lines=[])
                )
            rows = []
            for i, (prev, turn) in enumerate(zip(doc.segments[:-1], turns, strict=True)):
                row = dict(segment_id=turn.id, speaker_id=["a", "b", "c"][i % 3], role="spoken")
                if stage == "s4_speakers":
                    row.update(
                        evidence_paragraph=prev.paragraph_id,
                        evidence=prev.text,
                        turn_basis="reply_to_prev",
                        anchor_ref=prev.id,
                    )
                else:
                    row.update(basis="exchange", paragraphs=[prev.paragraph_id])
                    if paired and i:
                        row["paragraphs"].append(turn.paragraph_id)
                        row["addressee_id"] = rows[-1]["speaker_id"]
                rows.append(row)
            return SimpleNamespace(value=output_model(items=rows))

    rows, _ = read_speakers(
        Reader(),
        doc.paragraphs,
        turns,
        {"a": "季云", "b": "周同", "c": "何川"},
        anchors={first.id: "c 谁有票？"},
        nearby=doc.segments,
    )
    assert rows[turns[0].id].depth == 1 and not rows[turns[0].id]._can_anchor
    if paired:
        second = rows[turns[1].id]
        assert second.speaker_id == "b" and second.provisional and not second._can_anchor
    assert all(rows[t.id].role == "unknown" for t in turns[2 if paired else 1 :])


@pytest.mark.parametrize("name", ["林笑", "方正", "陆正", "王才", "秀才", "周明正", "许文才"])
def test_open_subjects_keep_name_suffixes(name):
    from n2s.ingest.cues import extract_open_speech_subjects

    assert name in extract_open_speech_subjects(ingest_text(f"{name}说：“请进。”"))


@pytest.mark.parametrize(
    ("phrase", "listener"),
    [
        ("老王对小李无奈地说", "小李"),
        ("老王向李医生仔细询问", "李医生"),
        ("老王对小李的老师说", None),
        ("老王对小李和同事说", None),
    ],
)
def test_modified_address(phrase, listener):
    doc = ingest_text(phrase + "：“你知道吗？”", known_names=["老王", "小李", "李医生"])
    cue = doc.segments[-1].attribution_cues[0]
    assert (cue.mention_text, cue.addressee_hint) == ("老王", listener)


def test_short_dialogue_windows_bound_length_and_selected_runs():
    from n2s.stages.ai.s4_context import S4Config, build_windows, workspace_windows

    doc = ingest_text("\n".join("“第几次？”" for _ in range(32)))
    cfg = S4Config()
    assert [len(w.paragraph_ids) for w in build_windows(doc, cfg)] == [18, 14]
    selected = {seg.id for seg in doc.segments if seg != doc.segments[8]}
    assert [len(w.paragraph_ids) for w in workspace_windows(doc, cfg, {}, selected)] == [8, 18, 5]
    assert all(len(w.paragraph_ids) <= 2 for w in build_windows(doc, S4Config(window_paragraphs=2)))
    long = ingest_text("\n".join("“" + "字" * 105 + "”" for _ in range(12)))
    assert all(len(w.paragraph_ids) <= 7 for w in build_windows(long, cfg))


@pytest.mark.parametrize(
    "interlude,expected",
    [("她皱了皱眉。", True), ("金海走进来。", False), ("有人插嘴。", False), ("翌日。", False)],
)
def test_local_exchange_requires_grounded_pair_and_safe_gap(interlude, expected):
    from n2s.stages.ai.dialogue import SpeakerReading, _ground_group

    doc = ingest_text(f"小周说：“还有问题吗？”\n程青说：“票在哪？”{interlude}\n“这里。”")
    a, b, t = [s for s in doc.segments if s.kind == "quote"]
    row = SpeakerReading(
        segment_id=t.id,
        speaker_id="b",
        role="spoken",
        evidence_paragraph=b.paragraph_id,
        evidence="程青说：“票在哪？”",
        anchor_ref=b.id,
        turn_basis="reply_to_prev",
    )
    disputed = {}
    _ground_group(
        [t],
        doc.segments,
        {t.id: row},
        {a.id: "b 还有问题吗？", b.id: "a 票在哪？"},
        {"a": "程青", "b": "小周", "c": "金海", "char_narrator_self": "我"},
        disputed,
        {},
    )
    assert (t.id not in disputed) == expected


def test_role_uses_nearby_place_in_same_chapter():
    doc = ingest_text("到了南站。\n值班员说：“你好。”\n到了北站。\n值班员说：“再见。”")
    ids = [p.id for p in doc.paragraphs]
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name="值班员", mention_count=2, mention_paragraphs=ids[1::2])
        ],
        locations=[
            RawLocationCandidate(name=n, mention_count=1, mention_paragraphs=[pid])
            for n, pid in zip(["南站", "北站"], ids[::2], strict=True)
        ],
    )
    table = merge_entities(raw, doc)
    assert [r.mention_paragraphs for r in table.characters if r.display_name == "值班员"] == [
        [ids[1]],
        [ids[3]],
    ]


@pytest.mark.parametrize(
    ("phrase", "confidence", "extra", "canonical", "merged"),
    [
        ("顾宁站起身，这位顾医生叹了口气。", 0.96, "", "顾宁", True),
        ("顾宁站起身，这位顾医生叹了口气。", 0.85, "", "顾宁", False),
        ("顾宁站起身，这位顾医生叹了口气。", 0.99, "顾宁看向顾医生。", "顾宁", False),
        ("顾宁站起身，这位顾医生叹了口气。", 0.99, "顾明来了。", "顾宁", False),
        ("顾宁走进办公室，顾医生点头。", 0.99, "", "", False),
        ("“顾宁站起身，这位顾医生叹了口气。”", 0.99, "", "", False),
        ("“顾宁站起身，这位顾医生叹了口气。”", 0.99, "", "顾宁", True),
    ],
)
def test_title_link_needs_a_verified_unique_owner(phrase, confidence, extra, canonical, merged):
    confirmation = "登记簿上顾医生的姓名是顾宁。"
    doc = ingest_text(phrase + "\n" + confirmation + "\n" + extra)
    first = doc.paragraphs[0].id
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=n,
                mention_count=1,
                mention_paragraphs=[first, doc.paragraphs[1].id],
                aliases=["顾医生"] if n == "顾宁" else [],
            )
            for n in ["顾宁", "顾医生"] + (["顾明"] if "顾明" in extra else [])
        ]
    )

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            return SimpleNamespace(
                value=output_model(
                    same_entity=True,
                    canonical_name=canonical,
                    confidence=confidence,
                    first_named_quote=phrase.strip("“”"),
                    corroborating_quote=confirmation,
                )
            )

    table = merge_entities(raw, doc, llm=Judge())
    assert ("顾医生" not in [x.display_name for x in table.characters]) == merged
    if merged:
        again = merge_entities(
            raw,
            doc,
            existing_registry=table.id_registry,
            prior_decisions=table.merge_decisions,
            review_paragraphs=set(),
        )
        assert again.id_redirects == table.id_redirects and again.id_redirects


@pytest.mark.parametrize(
    "beat",
    [
        "同一位值班员先到了北站。",
        "他准备去北站。",
        "翌日。",
        "值班员提到北站。",
        "他说：“去北站吧。”",
    ],
)
def test_role_does_not_split_on_travel_or_reported_destination(beat):
    doc = ingest_text("到了南站。\n值班员说：“请进。”\n" + beat + "\n值班员说：“再见。”")
    ids = [p.id for p in doc.paragraphs]
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name="值班员", mention_count=2, mention_paragraphs=ids[1::2])
        ],
        locations=[
            RawLocationCandidate(name=n, mention_count=1, mention_paragraphs=[pid])
            for n, pid in zip(["南站", "北站"], ids[::2], strict=True)
        ],
    )
    table = merge_entities(raw, doc)
    assert len([r for r in table.characters if r.display_name == "值班员"]) == 1


def test_stage_window_overflow_shrinks_without_repeating_success():
    import re

    from n2s.stages.ai.s4_annotate import S4Annotator

    doc = ingest_text("\n".join(f"“第{i}次。”" for i in range(12)))
    sizes = []

    class Reader:
        endpoint = SimpleNamespace(model="fake")

        def complete_structured(self, *, stage, prompt, output_model, sampling):
            ids = re.findall(r"^(p_\d+\.s\d+) \[引号\]", prompt.user, re.M)
            sizes.append(len(ids))
            if len(ids) > 6:
                raise ContextOverflow("too long")
            return SimpleNamespace(
                value=output_model(
                    segments=[dict(segment_id=sid, block_type="dialogue") for sid in ids]
                )
            )

    stage = S4Annotator(Reader())
    stage.annotate(doc)
    assert sizes == [12, 6, 6]
    assert set(stage.raw_items_by_id) == {s.id for s in doc.segments}
    assert not any(issue.level == "warning" for issue in stage.issues)


@pytest.mark.parametrize(
    ("follow", "safe"), [("许阳抬起头。", True), ("吴楠抬起头。", False), ("许阳推门进来。", False)]
)
def test_recent_partner_needs_independent_local_support(follow, safe):
    from n2s.stages.ai.dialogue import SpeakerReading, _ground_group

    doc = ingest_text(
        f"许阳说：“明天吧。”\n灯光暗了下来。\n林月问：“几点？”\n“七点。”\n“在哪里？”\n{follow}“楼下。”",
        known_names=["许阳", "林月", "吴楠"],
    )
    other, root, reply, question, _ = [s for s in doc.segments if s.kind == "quote"]
    rows = {
        t.id: SpeakerReading(
            segment_id=t.id,
            role="spoken",
            speaker_id=cid,
            evidence=prev.text,
            evidence_paragraph=prev.paragraph_id,
            anchor_ref=prev.id,
            turn_basis="reply_to_prev",
        )
        for prev, t, cid in [(root, reply, "x"), (reply, question, "l")]
    }
    disputed = {}
    _ground_group(
        [reply, question],
        doc.segments,
        rows,
        {other.id: "x 明天吧", root.id: "l 几点"},
        {"x": "许阳", "l": "林月", "w": "吴楠"},
        disputed,
        {},
    )
    assert (reply.id not in disputed) == safe
    assert question.id in disputed
    if safe:
        assert rows[reply.id].depth == 1 and not rows[reply.id]._can_anchor


def test_reviewing_an_unmarked_repeat_does_not_imply_certainty():
    doc = ingest_text("“我先检查。”\n“现在可以了。”")
    root, t = doc.segments

    class Reader:
        def complete_structured(self, *, stage, output_model, prompt, sampling):
            row = dict(segment_id=t.id, speaker_id="a", role="spoken")
            if stage == "s4_speakers":
                row.update(
                    evidence=root.text,
                    evidence_paragraph=root.paragraph_id,
                    anchor_ref=root.id,
                    turn_basis="continue_same",
                )
            else:
                row.update(basis="exchange", paragraphs=[root.paragraph_id])
            return SimpleNamespace(value=output_model(items=[row]))

    rows, _ = read_speakers(
        Reader(),
        doc.paragraphs,
        [t],
        {"a": "乔安", "b": "周晨"},
        anchors={root.id: "a 我先检查"},
        nearby=doc.segments,
    )
    assert rows[t.id].reviewed and rows[t.id].provisional


def test_three_recent_named_speakers_block_automatic_pair():
    from n2s.stages.ai.dialogue import SpeakerReading, _ground_group

    cast = {"a": "许阳", "b": "顾宁", "c": "林月"}
    doc = ingest_text(
        "许阳说：“来了。”\n顾宁说：“坐吧。”\n林月问：“还好吗？”\n“没事。”",
        known_names=list(cast.values()),
    )
    a, b, c, t = [s for s in doc.segments if s.kind == "quote"]
    row = SpeakerReading(
        segment_id=t.id,
        speaker_id="b",
        role="spoken",
        evidence=c.text,
        evidence_paragraph=c.paragraph_id,
        anchor_ref=c.id,
        turn_basis="reply_to_prev",
    )
    disputed = {}
    _ground_group(
        [t],
        doc.segments,
        {t.id: row},
        {a.id: "a 来了", b.id: "b 坐吧", c.id: "c 还好吗"},
        cast,
        disputed,
        {},
    )
    assert t.id in disputed


@pytest.mark.parametrize("verb", ["插嘴道", "追问道", "质问道", "打断道"])
def test_full_reporting_verb_locks_known_subject(verb):
    doc = ingest_text(f"乔云{verb}：“等一等。”", known_names=["乔云"])
    (cue,) = doc.segments[-1].attribution_cues
    assert (cue.verb, cue.mention_text, cue.strength) == (verb, "乔云", "strong")


@pytest.mark.parametrize(
    "gap", ["程青问。", "他愣了一下。", "她顿了顿。", "他推了推眼镜。", "她低头不语。"]
)
def test_reply_across_post_tag_or_quiet_gesture(gap):
    doc = ingest_text(f"“钥匙呢？”{gap}\n“在包里。”", known_names=["程青", "乔云"])
    root, _, reply = doc.segments

    class Reader:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            assert stage == "s4_speakers"
            return SimpleNamespace(
                value=output_model(
                    items=[
                        dict(
                            segment_id=reply.id,
                            role="spoken",
                            speaker_id="q",
                            evidence=doc.paragraphs[0].text if gap == "程青问。" else root.text,
                            evidence_paragraph=root.paragraph_id,
                            anchor_ref=root.id,
                            turn_basis="reply_to_prev",
                        )
                    ]
                )
            )

    rows, issues = read_speakers(
        Reader(),
        doc.paragraphs,
        [reply],
        {"c": "程青", "q": "乔云"},
        anchors={root.id: "c 钥匙呢"},
        nearby=doc.segments,
    )
    assert not issues and rows[reply.id].depth == 1 and not rows[reply.id].reviewed


@pytest.mark.parametrize(
    "tail",
    [
        "程青问。她转身离开。",
        "程青问，乔云推开门。",
        "她顿了顿，另一个人答道。",
        "乔云走进来，程青问。",
    ],
)
def test_post_citation_cannot_bridge_extra_action_or_another_turn(tail):
    from n2s.stages.ai.dialogue import _previous_turn

    doc = ingest_text(f"“明天？”{tail}\n“行。”", known_names=["程青", "乔云"])
    assert _previous_turn(doc.segments, len(doc.segments) - 1, {"c": "程青", "q": "乔云"}) is None


@pytest.mark.parametrize(
    "first_pass,flip,tagged", [(None, True, False), ("b", False, False), ("b", False, True)]
)
def test_changed_identity_is_provisional_unless_explicit(first_pass, flip, tagged):
    doc = ingest_text(
        "赵安问：“谁来？”\n" + ("许周说：" if tagged else "许周举起手。") + "“我来。”",
        known_names=["赵安", "许周", "李敏"],
    )
    root, t = [s for s in doc.segments if s.kind == "quote"]

    class Reader:
        def complete_structured(self, *, stage, output_model, prompt, sampling):
            row = dict(segment_id=t.id, speaker_id="c", role="spoken")
            if stage == "s4_speakers":
                if flip:
                    row.update(
                        speaker_id="b",
                        evidence=root.text,
                        evidence_paragraph=root.paragraph_id,
                        anchor_ref=root.id,
                        turn_basis="reply_to_prev",
                    )
                else:
                    row.update(evidence=doc.segments[-2].text, evidence_paragraph=t.paragraph_id)
            else:
                assert stage == "s4_speaker_check"
                row.update(basis="attribution", paragraphs=[t.paragraph_id])
            return SimpleNamespace(value=output_model(items=[row]))

    rows, _ = read_speakers(
        Reader(),
        doc.paragraphs,
        [t],
        {"a": "赵安", "b": "李敏", "c": "许周"},
        first_pass={t.id: first_pass} if first_pass else None,
        anchors={root.id: "a 谁来"},
        nearby=doc.segments,
    )
    assert rows[t.id].speaker_id == "c" and rows[t.id].reviewed
    assert rows[t.id].provisional is (not tagged)


def _clinic_story():
    return "\n".join(
        f"来到{place}。\n" + "走廊里很安静。\n" * 10 + f"护士说：“{line}。”"
        for place, line in [("急诊室", "请排队"), ("体检中心", "请登记")]
    )


def _clinic_roles(doc, *args, **kwargs):
    return EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name="护士",
                mention_count=2,
                mention_paragraphs=[p.id for p in doc.paragraphs if "护士" in p.text],
            )
        ],
        locations=[
            RawLocationCandidate(
                name=name,
                mention_count=1,
                mention_paragraphs=[p.id for p in doc.paragraphs if name in p.text],
            )
            for name in ("急诊室", "体检中心")
            if any(name in p.text for p in doc.paragraphs)
        ],
    )


def _clinic_plans(doc, entities, **kwargs):
    role = next(c for c in entities.characters if c.display_name == "护士")
    return ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=p.id,
                chapter_id=p.chapter_id,
                title=loc.display_name,
                location_id=loc.id,
                start_paragraph=p.id,
                end_paragraph=doc.paragraphs[i + 11].id,
                characters_present=[role.id],
                character_variants={role.id: "default"},
            )
            for i, p in enumerate(doc.paragraphs)
            if i + 11 < len(doc.paragraphs)
            for loc in entities.locations
            if loc.display_name in p.text
        ]
    )


def test_long_scene_roles_persist_and_rebind_cast_and_variants(tmp_path, monkeypatch):
    from n2s.pipeline import runner

    source = tmp_path / "clinic.txt"
    source.write_text(_clinic_story(), encoding="utf8")
    ws = runner.init_workspace(source, tmp_path / "clinic.n2s", encoding="utf8")
    monkeypatch.setattr(runner, "extract_entities", _clinic_roles)
    monkeypatch.setattr(runner, "plan_scenes", _clinic_plans)

    def read(file):
        return json.loads((ws.artifacts_dir / file).read_bytes())

    def build(force):
        _, report = runner.build_workspace(ws, force=force)
        assert report.ok
        roles = [
            ch for ch in read("20_entities.json")["characters"] if ch["display_name"] == "护士"
        ]
        ids = [c["id"] for c in roles]
        assert len(set(ids)) == 2
        assert {c["portrait_source_id"] for c in roles} == {ids[0]}
        assert [
            c["id"]
            for c in read("20_entities.raw.json")["characters"]
            if c["display_name"] == "护士"
        ] == ids
        assert "护士" not in read("id_registry.json")
        for file in ("30_scenes.json", "30_scenes.raw.json"):
            scenes = read(file)["scenes"]
            assert [sc["characters_present"] for sc in scenes] == [[cid] for cid in ids]
            assert [sc["character_variants"] for sc in scenes] == [{cid: "default"} for cid in ids]
        assert [
            a["speaker"]
            for a in read("40_annotations.json")["annotations"]
            if a["block_type"] == "dialogue"
        ] == ids
        return ids

    first = build(False)
    assert first == build(True)
    monkeypatch.setattr(
        runner, "plan_scenes", lambda *a, **k: pytest.fail("unexpected scene rebuild")
    )
    assert first == build(False)


@pytest.mark.parametrize("case", ["travel", "fallback_location", "time_jump", "same_person"])
def test_scene_expansion_keeps_boundaries_and_travel_guards(case):
    from n2s.stages.ai.s2_merge import refine_scene_roles

    text = _clinic_story()
    if case == "travel":
        text = text.replace("来到体检中心。", "准备去体检中心。")
    elif case == "time_jump":
        text = text.replace("走廊里很安静。", "翌日。", 1)
    elif case == "same_person":
        text = text.replace("来到体检中心。", "同一位护士来到体检中心。")
    doc = ingest_text(text)
    table = merge_entities(_clinic_roles(doc), doc)
    plans = _clinic_plans(doc, table)
    if case == "fallback_location":
        plans.scenes[1].location_id = plans.scenes[0].location_id
    assert not refine_scene_roles(doc, table, plans, table.locations)
    assert len([c for c in table.characters if c.display_name == "护士"]) == 1


def test_two_postposed_tags_support_a_local_pair_with_bystanders():
    from n2s.stages.ai.dialogue import SpeakerReading, _ground_group

    cast = {"a": "程青", "b": "小周", "c": "阿文"}
    doc = ingest_text(
        "“还有一件事。”小周说。\n“几点？”程青问。\n“七点。”", known_names=list(cast.values())
    )
    b, a, t = [s for s in doc.segments if s.kind == "quote"]
    row = SpeakerReading(
        segment_id=t.id,
        speaker_id="b",
        role="spoken",
        evidence=doc.paragraphs[1].text,
        evidence_paragraph=a.paragraph_id,
        turn_basis="reply_to_prev",
        anchor_ref=a.id,
    )
    disputed = {}
    _ground_group(
        [t], doc.segments, {t.id: row}, {a.id: "a 几点", b.id: "b 还有一件事"}, cast, disputed, {}
    )
    assert not disputed and row.depth == 1


def test_long_scene_roles_survive_adding_a_second_chapter(tmp_path, monkeypatch):
    from n2s.ingest import ingest
    from n2s.pipeline import runner

    source = tmp_path / "clinic.txt"
    text = "第一章 挂号\n" + _clinic_story().replace("来到体检中心", "第二章 复查\n来到体检中心")
    source.write_text(text, encoding="utf8")
    ws = runner.init_workspace(source, tmp_path / "work.n2s", encoding="utf8")
    monkeypatch.setattr(runner, "extract_entities", _clinic_roles)
    monkeypatch.setattr(runner, "plan_scenes", _clinic_plans)
    doc = ingest(ws.source_file)
    assert len(doc.chapters) == 2

    def select(i):
        _, report = runner.build_chapter_selection(
            ws, [doc.chapters[i].id], expected_source_sha256=doc.normalized_sha256
        )
        assert report.ok
        anns = json.loads((ws.artifacts_dir / "40_annotations.json").read_bytes())
        return [a["speaker"] for a in anns["annotations"] if a["block_type"] == "dialogue"]

    first = select(0)
    both = select(1)
    assert first == both[:1] and len(set(both)) == 2 and "char_unknown" not in both


def test_closed_post_tag_is_never_reused_to_assign_the_next_utterance():
    from n2s.stages.ai.dialogue import _cites_turn, _spent_tag

    doc = ingest_text("“票呢？”许月问。\n“拿着。”", known_names=["许月", "方盈"])
    root, post, reply = doc.segments
    cast = {"x": "许月", "f": "方盈"}
    anchors = {root.id: "x 票呢"}
    whole = doc.paragraphs[0].text
    assert _spent_tag(reply, "x", whole, root.paragraph_id, doc.segments, cast, anchors)
    assert _spent_tag(reply, "x", post.text, root.paragraph_id, doc.segments, cast, anchors)
    assert not _cites_turn(whole, root, None, [root, post])
    assert not _cites_turn(whole, root, reply.id, [root, post])
    assert not _cites_turn(post.text, root, root.id, [root, post])
