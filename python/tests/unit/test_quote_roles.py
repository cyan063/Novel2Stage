"""Keep internal and reported words out of the current spoken exchange."""

import json
from types import SimpleNamespace

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.models import (
    DialogueBlock,
    OverrideAnchor,
    OverrideEntry,
    OverridesFile,
    ThoughtBlock,
)
from n2s.core.models_internal import EntityCharacter, EntityTable
from n2s.core.validate import validate_package
from n2s.ingest import ingest_text
from n2s.pipeline import runner
from n2s.stages.ai import s4_speakers
from n2s.stages.ai.cast_names import introduced_names
from n2s.stages.ai.dialogue import SpeakerReading
from n2s.stages.ai.s1_entities import extract_entities
from n2s.stages.ai.s4_annotate import S4Config, annotate_segments


def read(text, **options):
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_lin", display_name="林霜"),
            EntityCharacter(id="char_yu", display_name="余浩"),
            EntityCharacter(id="char_narrator_self", display_name="我", is_narrator=True),
        ]
    )
    doc = ingest_text(text, known_names=["林霜", "余浩"])
    quotes = {s.id for s in doc.segments if s.kind == "quote"}
    result = annotate_segments(doc, cast, **options)
    return [a for a in result.annotations if a.segment_id in quotes]


def test_answer_noun_is_not_a_signature():
    doc = ingest_text("第一题的答案是，“青色。”\n余浩答：“蓝色。”")
    one, two = [s for s in doc.segments if s.kind == "quote"]
    assert not one.attribution_cues
    assert [c.verb for c in two.attribution_cues] == ["答"]


def test_reflection_after_an_utterance_is_not_a_direct_thought_tag():
    spoken, inner = read("“明天再来吧……”他看着窗外，出神地想。\n“明天再来吧……”他想。")
    assert spoken.block_type == "dialogue"
    assert inner.block_type == "thought"


def test_private_aside_requires_the_same_viewpoint_and_stays_reviewable():
    text = "林霜沉思片刻。\n“真精致。”她端详着花瓶。\n林霜放下杯子，心里忽然冒出一个念头。"
    (aside,) = read(text)
    assert (aside.block_type, aside.speaker) == ("thought", "char_lin")
    assert aside.needs_review and not aside.speaker_can_anchor
    for other in (
        text.replace("林霜放下", "余浩放下"),
        text.replace("心里忽然", "余浩心里忽然"),
        text.replace("林霜放下", "“拿来。”林霜放下"),
        text.replace("她端详", "她说着，端详"),
        text.replace("真精致。", "你喜欢吗？"),
        text.replace("林霜放下", "第二章\n林霜放下"),
    ):
        assert read(other)[0].block_type == "dialogue"


def test_called_name_corroborates_an_unlisted_thinker():
    text = "陈青禾的脚步慢了。她想：“是这里。”"
    assert "陈青禾" not in {c.name for c in extract_entities(ingest_text(text)).characters}
    doc = ingest_text(text + "\n“陈青禾！”")
    assert "陈青禾" in {c.name for c in extract_entities(doc).characters}
    cut = ingest_text("第一章\n" + text + "\n第二章\n“陈青禾！”")
    assert "陈青禾" not in {c.name for c in extract_entities(cut).characters}


def test_punctuation_in_a_cited_passage_does_not_make_it_a_live_utterance():
    citation, spoken = read("她从前读过“天高，海阔”，却不懂这句话。\n她大声读道：“天高，海阔！”")
    assert citation.block_type == "narration" and spoken.block_type == "dialogue"


@pytest.mark.parametrize(
    "text",
    [
        "林霜想：“走吧。”",
        "“走吧。”林霜想。",
        "林霜暗自思忖：“走吧。”",
        "林霜的手僵住了。她想：“走吧。”",
        "林霜愣住了。\n“走吧。”她想。",
        "林霜心里说：“走吧。”",
        "“走吧。”林霜在心里喊道。",
        "林霜想说：“走吧。”却没发出声音。",
        "林霜总不能对余浩说：“走吧。”",
        "林霜想说却没说出口：“走吧。”",
        "余浩走后，林霜想：“走吧。”",
        "林霜心想：\n“走吧。”",
    ],
)
def test_clear_thought_survives_an_apparent_reply(text):
    inner, spoken = read(text + "\n余浩回答：“我还有事。”")
    assert (inner.block_type, inner.speaker) == ("thought", "char_lin")
    assert not inner.speaker_can_anchor and not inner.target
    assert (spoken.block_type, spoken.speaker) == ("dialogue", "char_yu")


@pytest.mark.parametrize(
    "lead",
    ["林霜想了想说", "林霜回过神来答道", "林霜大声朗读告示", "林霜开口说", "林霜想起往事，笑道"],
)
def test_reflection_or_a_document_does_not_silence_real_speech(lead):
    (line,) = read(lead + "：“别走！”")
    assert line.block_type == "dialogue"


@pytest.mark.parametrize(
    "lead",
    [
        "门上写着",
        "屏幕上显示",
        "《旅途》里写道",
        "林霜想起余浩曾经说过",
        "她记起了余浩当年的话",
        "林霜回想起余浩曾对她说",
        "林霜的脑海里响起余浩的声音",
    ],
)
def test_written_and_remembered_words_are_narration(lead):
    (line,) = read(lead + "：“明天我就走。”")
    assert line.block_type == "narration"
    assert not any((line.speaker, line.actor, line.target, line.staging_events))


def test_reported_tags_do_not_add_names_and_a_reaction_cannot_replace_spoken_words():
    doc = ingest_text("“走吧。”林霜在心里喊道。\n林霜在脑海里预演了一遍：\n余浩会问道：“去哪？”")
    assert {c.name for c in extract_entities(doc).characters} == {"林霜"}
    (line,) = read("林霜说：“走吧。”余浩想。")
    assert (line.block_type, line.speaker) == ("dialogue", "char_lin")


def test_numbered_rehearsal_ends_at_the_real_question():
    text = (
        "林霜愣住了。\n第一道题本来应该是“姓名”或者“住址”。\n"
        "第一题的答案是，“我叫小宁。”\n第二题的答案是，“住山上。”\n"
        "余浩问：“还没想好吗？”\n林霜答：“好了。”"
    )
    lines = read(text)
    assert [a.block_type for a in lines] == ["thought"] * 4 + ["dialogue"] * 2
    assert {a.speaker for a in lines[:4]} == {"char_lin"}
    assert all(not a.speaker_can_anchor and not a.target for a in lines[:4])
    assert [a.speaker for a in lines[4:]] == ["char_yu", "char_lin"]
    assert not introduced_names(ingest_text(text))


def test_rehearsal_does_not_make_the_imagined_questioner_a_live_speaker():
    lines = read(
        "林霜在脑海里预演了一遍：\n余浩会问：“几点了？”\n她会回答：“七点。”\n"
        "门铃忽然响了。\n余浩问：“谁来了？”"
    )
    assert [(a.block_type, a.speaker) for a in lines] == [
        ("thought", "char_lin"),
        ("thought", "char_lin"),
        ("dialogue", "char_yu"),
    ]


def test_a_thought_type_can_be_known_without_a_safe_thinker():
    (line,) = read("林霜和余浩一起走到桥边。\n他想：“我会跳下去吗？”")
    assert line.block_type == "thought" and line.speaker == "char_unknown" and line.needs_review
    assert not line.speaker_can_anchor


def test_no_transfer_across_chapters_and_selection_gaps():
    (line,) = read("第一章 雨\n林霜转过身。\n第二章 雾\n她想：“走吧。”")
    assert line.block_type == "thought" and line.speaker == "char_unknown"
    (line,) = read(
        "林霜转过身。\n余浩进门。\n她想：“走吧。”", readable_paragraph_ids={"p_000001", "p_000003"}
    )
    assert line.block_type == "thought" and line.speaker == "char_unknown"


def test_unspoken_answer_uses_the_signed_speaker_not_the_listener():
    spoken, inner = read("“还行。”林霜说。\n总不能对余浩说：“我早就知道了。”")
    assert spoken.block_type == "dialogue"
    assert inner.block_type == "thought" and inner.speaker == spoken.speaker == "char_lin"


def test_thought_cannot_move_a_character_or_set_up_a_listener():
    one, inner, two = read(
        "余浩说：“来吧。”\n林霜心想：“余浩推开门，冲了进来。”\n余浩说：“等一下。”"
    )
    assert inner.block_type == "thought" and inner.action == "none"
    assert inner.expression == "thinking"
    assert not inner.staging_events and not inner.target and not inner.with_character
    assert one.target is None and two.target is None


def test_quoted_subjects_and_sounds_are_not_replies():
    lines = read(
        "“小石头”也是第一次上船。\n“小石头”出来时，天黑了。\n林霜“扑哧”地笑了。\n"
        "林霜答：“也是”\n“哈！”余浩笑道。\n林霜说：“你先走。”余浩想了想。"
    )
    assert [a.block_type for a in lines] == ["narration"] * 3 + ["dialogue"] * 3
    assert lines[-1].speaker == "char_lin"


@pytest.mark.parametrize("early_role", ["inner", "spoken"])
def test_grounded_inline_mention_can_correct_early_classification(monkeypatch, early_role):
    def classify(document, *args):
        return {seg.id: early_role for seg in document.segments if seg.kind == "quote"}

    def solve(llm, paragraphs, targets, cast, **kw):
        return {
            t.id: SpeakerReading(
                segment_id=t.id,
                role="mention",
                speaker_id=None,
                evidence_paragraph=t.paragraph_id,
                evidence=t.text,
            )
            for t in targets
        }, []

    monkeypatch.setattr(s4_speakers, "_review_embedded_quotes", classify)
    monkeypatch.setattr(s4_speakers, "read_speakers", solve)
    lines = read(
        "他心里“咯噔”一声。\n风铃“叮”地响了。",
        llm=SimpleNamespace(),
        cfg=S4Config(speakers_only=True),
    )
    assert [a.evidence for a in lines] == ["quoted_mention", "quoted_mention"]


def test_model_cannot_turn_a_thought_into_an_anchor_or_assign_a_spoken_answer(monkeypatch):
    calls = []

    def solve(llm, paragraphs, targets, cast, **kw):
        calls.append(kw["anchors"])
        return {
            t.id: SpeakerReading(
                segment_id=t.id,
                role="spoken",
                speaker_id="char_yu",
                evidence_paragraph=t.paragraph_id,
                evidence=t.text,
            )
            for t in targets
        }, []

    monkeypatch.setattr(s4_speakers, "read_speakers", solve)
    lines = read(
        "林霜心想：“雨要停了。”\n他想：“能走了吗？”\n“走吧。”",
        llm=SimpleNamespace(),
        cfg=S4Config(speakers_only=True),
    )
    assert calls and not any(calls)
    assert [(a.block_type, a.speaker) for a in lines] == [
        ("thought", "char_lin"),
        ("thought", "char_unknown"),
        ("dialogue", "char_yu"),
    ]


def test_reclassified_old_signature_is_not_reintroduced_from_raw_text(monkeypatch):
    doc = ingest_text("林霜说：“要变天了。”\n“还走吗？”", known_names=["林霜"])
    cast = EntityTable(characters=[EntityCharacter(id="char_lin", display_name="林霜")])
    raw = annotate_segments(doc, cast)
    head, tail = [s.id for s in doc.segments if s.kind == "quote"]
    assert raw.annotations[1].speaker_can_anchor
    calls = []

    def solve(*args, **kw):
        calls.append(kw["anchors"])
        return {}, []

    monkeypatch.setattr(s4_speakers, "read_speakers", solve)
    result = annotate_segments(
        doc,
        cast,
        llm=SimpleNamespace(),
        cfg=S4Config(speakers_only=True),
        previous=raw,
        only_segment_ids={tail},
        confirmed_speakers={head: None},
    )
    assert calls and not any(calls)
    assert result.annotations[1] == raw.annotations[1]


def test_private_context_review_includes_only_adjacent_readable_narration(monkeypatch):
    class Reader:
        def complete_structured(self, *, stage, prompt, output_model, **kw):
            assert stage == "s4_quote_role"
            assert "⟦“该走了。”⟧" in prompt.user and "念头" in prompt.user
            assert "另一章" not in prompt.user
            return SimpleNamespace(
                value=output_model(items=[{"index": 0, "text": "“该走了。”", "role": "inner"}])
            )

    monkeypatch.setattr(s4_speakers, "read_speakers", lambda *a, **kw: ({}, []))
    text = "第一章 湖\n“该走了。”\n林霜把这个念头压了下去。\n第二章 另一章"
    (line,) = read(text, llm=Reader(), cfg=S4Config(speakers_only=True))
    assert line.block_type == "thought" and line.needs_review
    (line,) = read(text)
    assert line.needs_review and line.speaker_basis == "uncertain_quote_role"
    assert not line.speaker_can_anchor
    (line,) = read(text, readable_paragraph_ids={"p_000002", "p_000004"})
    assert line.speaker_basis != "uncertain_quote_role"


def test_quote_review_survives_cached_build_and_clears_after_correction(tmp_path):
    src = tmp_path / "story.txt"
    src.write_text("林霜说：“快进来。”\n他想：“该走了。”", encoding="utf-8")
    ws = runner.init_workspace(src, tmp_path / "cached.n2s", encoding="utf-8")

    def pending():
        runner.build_workspace(ws)
        issues = json.loads((ws.artifacts_dir / "issues.json").read_bytes())["issues"]
        return [i["location"] for i in issues if i["code"] == "S4_THINKER_UNRESOLVED"]

    assert pending() == pending() == ["p_000002.s02"]
    edit = OverrideEntry(
        id="ov_t",
        op="set_speaker",
        anchor=OverrideAnchor(segment="p_000002.s02"),
        value="char_linshuang",
    )
    atomic_write_json(ws.overrides_path, OverridesFile(entries=[edit]))
    assert not pending()


def test_reported_words_in_a_storypack_and_append(tmp_path):
    first = (
        "第一章 回忆\n林霜说：“人还没回来。”\n她想起余浩曾经说过：“我会回来的。”\n"
        "林霜在脑海里预演了一遍：\n余浩会问：“几点了？”\n她会回答：“七点。”\n"
        "门上写着：“禁止入内，内有闪电。”\n林霜心想：“闪电掠过，余浩推开门，冲了进来。”\n"
    )
    text = first + "第二章 重逢\n余浩说：“我回来了。”\n林霜问：“真的吗？”"
    src = tmp_path / "story.txt"
    src.write_text(text, encoding="utf-8")
    ws = runner.init_workspace(src, tmp_path / "story.n2s", encoding="utf-8")
    chapters = [c.id for c in ingest_text(text).chapters]

    def artifact(key):
        return json.loads((ws.artifacts_dir / (key + ".json")).read_bytes())

    def check(pack, report):
        assert report.ok and validate_package(pack.root, strict=True).ok
        assert "余浩会" not in artifact("20_entities")["id_registry"]
        scene, reunion = pack.scenes.values()
        assert [b.speaker for b in scene.blocks if isinstance(b, ThoughtBlock)] == [
            "char_linshuang"
        ] * 3
        assert [b.speaker for b in scene.blocks if isinstance(b, DialogueBlock)] == [
            "char_linshuang"
        ]
        assert all(getattr(b, "character", None) != "char_yuhao" for b in scene.blocks)
        assert any(getattr(b, "character", None) == "char_yuhao" for b in reunion.blocks)
        direction = artifact("60_direction")["scenes"][0]
        assert not direction["effects"] and not direction["sfx"]

    check(*runner.build_workspace(ws))
    ws = runner.init_workspace(src, tmp_path / "append.n2s", encoding="utf-8")
    ws.source_file.write_text(first, encoding="utf-8")
    runner.build_chapter_selection(
        ws, chapters[:1], expected_source_sha256=ingest_text(first).normalized_sha256
    )
    prior = artifact("40_annotations.raw")["annotations"]
    ws.source_file.write_text(text, encoding="utf-8")
    check(
        *runner.build_chapter_selection(
            ws, chapters[1:], expected_source_sha256=ingest_text(text).normalized_sha256
        )
    )
    assert artifact("40_annotations.raw")["annotations"][: len(prior)] == prior


@pytest.mark.parametrize("speaker_first", [True, False])
def test_manual_thought_is_preserved_and_cannot_anchor_speech(tmp_path, speaker_first):
    src = tmp_path / "story.txt"
    src.write_text("林霜说：“快进来。”\n余浩说：“走吧。”", encoding="utf-8")
    ws = runner.init_workspace(src, tmp_path / "manual.n2s", encoding="utf-8")
    runner.build_workspace(ws)
    anchor = OverrideAnchor(segment="p_000002.s02")
    edits = [
        OverrideEntry(id="ov_1", op="set_speaker", anchor=anchor, value="char_linshuang"),
        OverrideEntry(id="ov_2", op="set_block_type", anchor=anchor, value="thought"),
    ]
    atomic_write_json(
        ws.overrides_path, OverridesFile(entries=edits if speaker_first else edits[::-1])
    )
    pack, report = runner.build_workspace(ws)
    assert report.ok and validate_package(pack.root, strict=True).ok
    (thought,) = [
        b for scene in pack.scenes.values() for b in scene.blocks if isinstance(b, ThoughtBlock)
    ]
    assert thought.speaker == "char_linshuang"
    effective = json.loads((ws.artifacts_dir / "40_annotations.json").read_bytes())
    line = effective["annotations"][-1]
    assert not line["speaker_can_anchor"] and not line["target"] and not line["staging_events"]
