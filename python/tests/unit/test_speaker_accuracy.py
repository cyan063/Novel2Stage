import json
from types import SimpleNamespace

import pytest

from n2s.core.ids import sha256_text
from n2s.core.io import atomic_write_json, dump_canonical_json, file_sha256
from n2s.core.models import OverrideAnchor, OverrideEntry, OverridesFile
from n2s.core.models_internal import (
    AttributionCue,
    EntitiesRawDocument,
    EntityCharacter,
    EntityTable,
    RawCharacterCandidate,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    SourceDocument,
    StageEvent,
)
from n2s.ingest import ingest_text
from n2s.llm import LLMOutputInvalid
from n2s.pipeline import runner
from n2s.pipeline.cache import ANNOTATION_REVISION, RAW_ARTIFACTS, SCENE_DIRECTION_REVISION
from n2s.stages.ai import s4_speakers
from n2s.stages.ai.dialogue import read_speakers, vocative_ids
from n2s.stages.ai.s1_entities import extract_entities
from n2s.stages.ai.s2_merge import merge_entities
from n2s.stages.ai.s4_annotate import annotate_segments, rebind_confirmed_speakers
from n2s.stages.ai.s4_context import annotation_scope
from n2s.stages.det.s8_assemble import assemble_package


@pytest.mark.parametrize("opening,closing", [("“", "”"), ("‘", "’"), ("「", "」"), ("『", "』")])
def test_vocatives_distinguish_outer_from_nested_quotation(opening, closing):
    cast = {"sister": "姐姐", "teacher": "先生"}
    assert vocative_ids(f"{opening}姐姐，听他说“先生，快走！”{closing}", cast) == {"sister"}


@pytest.mark.parametrize(
    ("speaker", "confidence", "absorb"),
    [("char_host", 0.79, False), ("char_unknown", 0.99, False), ("char_host", 0.80, True)],
)
def test_condensed_storypack_protects_both_sides_of_uncertain_dialogue(
    tmp_path, speaker, confidence, absorb
):
    doc = ingest_text(
        "街上雨声渐渐远了。\n掌柜说道：“早。”\n“慢走。”掌柜说道。", known_names=["掌柜"]
    )
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_host", display_name="掌柜"),
            EntityCharacter(id="char_unknown", display_name="？？？"),
        ]
    )
    scenes = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=doc.paragraphs[0].id,
                chapter_id=doc.chapters[0].id,
                title="店内",
                start_paragraph=doc.paragraphs[0].id,
                end_paragraph=doc.paragraphs[-1].id,
            )
        ]
    )
    anns = annotate_segments(doc, cast)
    for a in anns.annotations:
        if a.block_type == "dialogue":
            a.speaker, a.confidence = speaker, confidence
        else:
            a.actor = None
    pack = assemble_package(
        doc, cast, scenes, anns, tmp_path / "test.storypack", adaptation_mode="stage_condensed"
    )
    blocks = [block for sc in pack.scenes.values() for block in sc.blocks]
    narrations = [block.text for block in blocks if block.type == "narration"]
    assert narrations == ["街上雨声渐渐远了。", *([] if absorb else ["掌柜说道：", "掌柜说道。"])]


def test_studio_updates_cropped_manuscript_without_reformatting_other_chapters(tmp_path):
    original = "第一章\r\n　店门开着。\r\n\r\n\r\n第二章\r\n雨停了。\r\n"
    source = tmp_path / "book.txt"
    source.write_bytes(original.encode())
    ws = runner.init_workspace(source, tmp_path / "book.n2s")
    backup = runner.sync_full_source(ws)
    atomic_write_json(ws.root / ".studio_ingest.json", {"selected_chapter_indices": [1]})
    ws.source_file.write_text("第二章\n雨停了。\n第三章\n客人走了。", encoding="utf-8")
    runner.sync_full_source(ws)
    assert backup.read_bytes().startswith(original.encode())
    with ws.source_file.open("a", encoding="utf-8") as stream:
        stream.write("\n第四章\n门关了。")
    runner.sync_full_source(ws)
    assert backup.read_bytes().startswith(original.encode())
    assert backup.read_bytes().decode().count("第三章") == 1
    assert len(runner.ingest(backup).chapters) == 4


def test_append_after_partial_build_uses_each_artifacts_own_paragraph_positions(tmp_path):
    src = tmp_path / "story.txt"
    original = "第一章\n掌柜说：“请进。”\n第二章\n车夫说：“有劳了。”"
    src.write_text(original, encoding="utf-8")
    ws = runner.init_workspace(src, tmp_path / "story.n2s")
    _, report = runner.build_workspace(ws)
    assert report.ok
    raw_path = ws.artifacts_dir / "40_annotations.raw.json"

    def raw_speakers():
        return {
            a.segment_id: a.speaker
            for a in SceneAnnotationsDocument.model_validate_json(raw_path.read_bytes()).annotations
            if a.speaker
        }

    before = raw_speakers()
    chapter_two_speaker = before["p_000004.s02"]
    updated = original.replace("掌柜说", "天亮了。\n掌柜说") + "\n第三章\n船夫说：“船到了。”"
    ws.source_file.write_text(updated, encoding="utf-8")
    runner.build_workspace(ws, to_stage="s4")
    assert raw_speakers()["p_000005.s02"] == chapter_two_speaker
    final = updated.replace("天亮了。", "鸡鸣了。\n天亮了。") + "\n第四章\n日上三竿。"
    ws.source_file.write_text(final, encoding="utf-8")
    pack, report = runner.build_workspace(ws)
    assert report.ok
    assert raw_speakers()["p_000006.s02"] == chapter_two_speaker
    assert len(pack.chapters) == 4


def test_s1_resets_cached_cues_without_joining_separate_chapters(tmp_path, monkeypatch) -> None:
    source = tmp_path / "journal.txt"
    source.write_text(
        "序言。\n贺川说道：\n“明天出发。”\n温澄问：\n风声慢慢停了。\n“再想想。”\n尾声。",
        encoding="utf-8",
    )
    ws = runner.init_workspace(source, tmp_path / "journal.n2s", encoding="utf-8")
    ws.ingest_config = {"chapter_target_chars": 1}
    runner.build_workspace(ws, to_stage="s0_ingest")
    path = ws.artifacts_dir / "00_source.json"
    doc = SourceDocument.model_validate_json(path.read_bytes())
    first, second = [s for s in doc.segments if s.kind == "quote"]
    expected = first.attribution_cues
    assert expected and not second.attribution_cues
    first.attribution_cues, second.attribution_cues = [], expected
    atomic_write_json(path, doc)
    observed = {}
    extract = runner.extract_entities

    def capture(view, **kwargs):
        observed.update((s.id, s.attribution_cues) for s in view.segments if s.kind == "quote")
        return extract(view, **kwargs)

    monkeypatch.setattr(runner, "extract_entities", capture)
    runner.build_workspace(
        ws, selected_chapters=["ch_0003", "ch_0004", "ch_0006"], to_stage="s1_entities"
    )
    assert observed == {first.id: expected, second.id: []}


def test_append_limits_cue_refresh_only_for_the_same_cast(tmp_path, monkeypatch):
    from n2s.pipeline.steps import entities

    src = tmp_path / "roster.txt"
    src.write_text(
        "梁川说：“明白。”\n梁川说：“准备。”\n梁川问：“就绪了吗？”\n梁川说：“就绪。”\n"
        "谢晨说：“稍等。”\n谢晨说：“请继续。”",
        encoding="utf-8",
    )
    ws = runner.init_workspace(src, tmp_path / "roster.n2s", encoding="utf-8")
    ws.ingest_config = {"chapter_target_chars": 1}
    _, report = runner.build_workspace(ws, selected_chapters=["ch_0002", "ch_0003"])
    assert report.ok
    s0 = ws.artifacts_dir / "00_source.json"
    doc = SourceDocument.model_validate_json(s0.read_bytes())
    before = next(s for s in doc.segments if s.kind == "quote")
    assert before.attribution_cues
    sizes = []
    refresh = entities.extract_attribution_cues

    def observe(segments, *args, **kwargs):
        if "known_names" in kwargs:
            sizes.append(len(segments))
        return refresh(segments, *args, **kwargs)

    monkeypatch.setattr(entities, "extract_attribution_cues", observe)
    modified = s0.stat().st_mtime_ns
    _, report = runner.build_workspace(ws, selected_chapters=["ch_0004"])
    assert report.ok and sizes[-1] < len(doc.segments)
    assert s0.stat().st_mtime_ns == modified
    partial = s0.read_bytes()
    assert (
        next(s for s in SourceDocument.model_validate_json(partial).segments if s.kind == "quote")
        == before
    )

    cache = ws.artifacts_dir / ".stage_cache.json"
    state = json.loads(cache.read_bytes())
    del state["s0_ingest"]["cast_cues"]
    atomic_write_json(cache, state)
    runner.build_workspace(ws, from_stage="s4", to_stage="s4", replay_semantics=True)
    assert sizes[-1] == len(doc.segments) and partial == s0.read_bytes()

    sizes.clear()
    _, report = runner.build_workspace(ws, selected_chapters=["ch_0005", "ch_0006"])
    assert report.ok and sizes == [len(doc.segments)]


def test_append_saves_stronger_evidence_with_unchanged_cast(tmp_path):
    src = tmp_path / "relay.txt"
    src.write_text("沈安答道：“收到。”\n沈安说：“我再核对一下。”", encoding="utf-8")
    ws = runner.init_workspace(src, tmp_path / "relay.n2s", encoding="utf-8")
    ws.ingest_config = {"chapter_target_chars": 1}
    s0 = ws.artifacts_dir / "00_source.json"
    state = ws.artifacts_dir / ".stage_cache.json"

    def append(cid):
        _, report = runner.build_workspace(ws, selected_chapters=[cid])
        assert report.ok
        doc = SourceDocument.model_validate_json(s0.read_bytes())
        cue = next(s.attribution_cues[0] for s in doc.segments if s.attribution_cues)
        stamp = json.loads(state.read_bytes())["s0_ingest"]["cast_cues"]
        return stamp["cast"], cue.strength

    cast, strength = append("ch_0001")
    assert strength == "medium"
    assert append("ch_0002") == (cast, "strong")


def test_replay_reuses_only_verified_cast_cues(tmp_path, monkeypatch):
    from n2s.pipeline.steps import entities

    src = tmp_path / "report.txt"
    src.write_text(
        "第一章 队列\n方禾说：“清点完毕。”\n方禾问：“人数对吗？”\n第二章 集合\n集合完毕。",
        encoding="utf-8",
    )
    ws = runner.init_workspace(src, tmp_path / "report.n2s", encoding="utf-8")
    _, report = runner.build_chapter_selection(
        ws, ["ch_0001"], expected_source_sha256=runner.ingest(src).normalized_sha256
    )
    assert report.ok
    s0 = ws.artifacts_dir / "00_source.json"
    cache = ws.artifacts_dir / ".stage_cache.json"
    original = s0.read_bytes()
    modified = s0.stat().st_mtime_ns
    calls = []
    refresh = entities.extract_attribution_cues

    def observe(*args, **kwargs):
        calls.append(kwargs.get("known_names"))
        return refresh(*args, **kwargs)

    def replay():
        calls.clear()
        runner.build_workspace(ws, from_stage="s4", to_stage="s4", replay_semantics=True)

    monkeypatch.setattr(entities, "extract_attribution_cues", observe)
    replay()
    assert calls == [] and s0.stat().st_mtime_ns == modified
    state = json.loads(cache.read_bytes())
    del state["s0_ingest"]["cast_cues"]
    atomic_write_json(cache, state)
    replay()
    assert len(calls) == 1 and s0.read_bytes() == original

    doc = SourceDocument.model_validate_json(original)
    next(seg for seg in doc.segments if seg.attribution_cues).attribution_cues.clear()
    atomic_write_json(s0, doc)
    replay()
    assert len(calls) == 1 and s0.read_bytes() == original

    raw = ws.artifacts_dir / "10_entities_raw.json"
    candidates = json.loads(raw.read_bytes())
    candidates["characters"][0]["mention_paragraphs"] = []
    atomic_write_json(raw, candidates)
    replay()
    assert len(calls) == 1
    effective = ws.artifacts_dir / "20_entities.json"
    cast = EntityTable.model_validate_json(effective.read_bytes())
    next(c for c in cast.characters if c.display_name == "方禾").aliases.append("方队长")
    atomic_write_json(effective, cast)
    replay()
    assert len(calls) == 1 and "方队长" in calls[0]


@pytest.mark.parametrize("replay", [False, True])
def test_old_selection_replays_exact_inputs_and_upgrades_all_stages_once(tmp_path, replay):
    source = tmp_path / "text.txt"
    source.write_text(
        "第一章 筹备\n杜霖说：“集合。”\n第二章 结束\n梅枝说：“散会。”", encoding="utf-8"
    )
    ws = runner.init_workspace(source, tmp_path / "legacy.n2s", encoding="utf-8")
    digest = runner.ingest(ws.source_file).normalized_sha256

    def select():
        pkg, report = runner.build_chapter_selection(ws, ["ch_0001"], expected_source_sha256=digest)
        assert report.ok
        return pkg

    original = select()
    turn = next(b for s in original.scenes.values() for b in s.blocks if b.type == "dialogue")
    edit = OverrideEntry(
        id="edit",
        op="edit_text",
        anchor=OverrideAnchor(segment=turn.source_refs[0].segment),
        value="集合完毕。",
    )
    atomic_write_json(ws.overrides_path, OverridesFile(entries=[edit]))
    select()
    edits = ws.overrides_path.read_bytes()
    art = ws.artifacts_dir
    path = art / ".stage_cache.json"
    cache = json.loads(path.read_bytes())
    key = sha256_text(
        f"s0:v3:{file_sha256(ws.source_file)}:{ws.encoding}:{dump_canonical_json(ws.ingest_config)}"
    )
    history = dict(ws.chapter_selection(), source_key=key)
    cache["s0_ingest"].update(raw_key=key, effective_key=key, built_chapters=history)
    cache["s4_annotate"]["revision"] = "s4:v48"
    cache["s6_direction"]["revision"] = "subjectless-narration-v18"
    atomic_write_json(path, cache)
    atomic_write_json(art / "chapter_selection.json", history)

    def check(pkg):
        line = next(b for s in pkg.scenes.values() for b in s.blocks if b.id == turn.id)
        assert line.text == edit.value and line.extensions["n2s.verbatim_text"] == turn.text
        assert ws.overrides_path.read_bytes() == edits

    if replay:
        before = {art / n: (art / n).stat().st_mtime_ns for n in RAW_ARTIFACTS}
        pkg, report = runner.build_workspace(ws, replay_semantics=True)
        assert report.ok
        check(pkg)
        assert all(p.stat().st_mtime_ns == stamp for p, stamp in before.items())
    check(select())
    upgraded = json.loads(path.read_bytes())
    assert upgraded["s0_ingest"]["raw_key"] != key
    assert upgraded["s4_annotate"]["revision"] == ANNOTATION_REVISION
    assert upgraded["s6_direction"]["revision"] == SCENE_DIRECTION_REVISION
    runs = set(ws.runs_dir.iterdir())
    check(select())
    assert set(ws.runs_dir.iterdir()) == runs


@pytest.mark.parametrize("switch_to_selection", [False, True])
@pytest.mark.parametrize("changed_segmenter", [False, True])
def test_legacy_append_only_reuses_chapters_with_compatible_segmentation(
    tmp_path, monkeypatch, switch_to_selection, changed_segmenter
):
    src = tmp_path / "legacy.txt"
    src.write_text("第一章\n车夫说：“到了。”", encoding="utf-8")
    ws = runner.init_workspace(src, tmp_path / "legacy.n2s")
    assert runner.build_workspace(ws)[1].ok
    cache_path = ws.artifacts_dir / ".stage_cache.json"
    old_cache = json.loads(cache_path.read_bytes())
    del old_cache["s0_ingest"]["built_chapters"]
    old_cache["s0_ingest"]["raw_key"] = "older-fingerprint-format"
    atomic_write_json(cache_path, old_cache)
    if changed_segmenter:
        path = ws.artifacts_dir / "00_source.json"
        atomic_write_json(path, dict(json.loads(path.read_bytes()), segmenter_version="1"))
    with ws.source_file.open("a", encoding="utf-8") as out:
        out.write("\n第二章\n掌柜说：“请进。”")
    seen = []
    extract = runner.extract_entities

    def observe(doc, **kwargs):
        seen.extend(c.id for c in doc.chapters)
        return extract(doc, **kwargs)

    monkeypatch.setattr(runner, "extract_entities", observe)
    if switch_to_selection:
        pack, report = runner.build_chapter_selection(
            ws, ["ch_0002"], expected_source_sha256=runner.ingest(ws.source_file).normalized_sha256
        )
    else:
        pack, report = runner.build_workspace(ws)
    assert report.ok and len(pack.chapters) == 2
    assert seen == (["ch_0001", "ch_0002"] if changed_segmenter else ["ch_0002"])


@pytest.mark.parametrize("selected", [False, True])
def test_same_chapters_replay_manual_speaker_and_merge_without_semantic_requests(
    tmp_path, monkeypatch, selected
):
    source = tmp_path / "book.txt"
    source.write_text("第一章\n掌柜说：“请进。”\n第二章\n车夫说：“知道了。”", encoding="utf-8")
    ws = runner.init_workspace(source, tmp_path / "book.n2s")

    def build():
        if selected:
            return runner.build_chapter_selection(
                ws,
                ["ch_0001", "ch_0002"],
                expected_source_sha256=runner.ingest(ws.source_file).normalized_sha256,
            )
        return runner.build_workspace(ws)

    _, report = build()
    assert report.ok

    def unexpected(*args, **kwargs):
        pytest.fail("身份补丁触发了已确认章节的模型阶段")

    for name in ("extract_entities", "plan_scenes", "annotate_segments", "direct_scenes"):
        monkeypatch.setattr(runner, name, unexpected)
    raw_file = ws.artifacts_dir / "40_annotations.raw.json"
    raw = raw_file.read_bytes()
    first = next(
        a for a in SceneAnnotationsDocument.model_validate_json(raw).annotations if a.speaker
    )
    entry = OverrideEntry(
        id="manual",
        op="set_speaker",
        anchor=OverrideAnchor(segment=first.segment_id),
        value="char_chefu",
    )
    for edits in (
        [entry],
        [
            entry,
            OverrideEntry(
                id="merge", op="merge_characters", target="char_chefu", sources=["char_zhanggui"]
            ),
        ],
    ):
        atomic_write_json(ws.overrides_path, OverridesFile(entries=edits))
        _, report = build()
        assert report.ok
        anns = SceneAnnotationsDocument.model_validate_json(
            (ws.artifacts_dir / "40_annotations.json").read_bytes()
        )
        assert (
            next(a for a in anns.annotations if a.segment_id == first.segment_id).speaker
            == "char_chefu"
        )
        assert raw_file.read_bytes() == raw
    _, report = build()
    assert report.ok


def test_staging_retries_only_the_missing_target_after_the_speaker_lock():
    doc = ingest_text("沈林说：“请坐。”", known_names=["沈林"])
    narration, speech = doc.segments
    entities = EntityTable(characters=[EntityCharacter(id="char_shen", display_name="沈林")])
    queries = []

    class Stager:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            assert stage == "s4_annotate"
            queries.append(prompt.user)
            if len(queries) == 2:
                schema = prompt.json_schema["properties"]["segments"]
                assert schema["minItems"] == schema["maxItems"] == 1
                assert schema["items"]["properties"]["segment_id"]["enum"] == [speech.id]
            rows = [
                dict(
                    segment_id=narration.id,
                    block_type="narration",
                    action="nod" if len(queries) == 1 else "shake_head",
                )
            ]
            if len(queries) == 2:
                rows.append(dict(segment_id=speech.id, block_type="thought", speaker="其他人"))
            return SimpleNamespace(value=output_model(segments=rows))

    issues = []
    anns = annotate_segments(doc, entities, llm=Stager(), issues=issues).annotations
    assert all("〈已锁定发言: char_shen 沈林" in query for query in queries)
    assert len(queries) == 2 and f"{narration.id} [叙述]（只读）" in queries[1]
    assert (
        anns[0].action == "nod"
        and anns[1].block_type == "dialogue"
        and anns[1].speaker == "char_shen"
    )
    assert not any(i.code == "S4_SEGMENT_MISSING" for i in issues)


@pytest.mark.parametrize("recovers", [True, False])
def test_invalid_stage_window_gets_one_complete_repair(recovers):
    doc = ingest_text("雪下了一夜。")
    segment = doc.segments[0]
    calls = []

    class Stager:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            calls.append(stage)
            if len(calls) == 1 or not recovers:
                raise LLMOutputInvalid("invalid stage JSON", after_attempts=1)
            assert "遗漏片段" in prompt.user
            return SimpleNamespace(
                value=output_model(segments=[dict(segment_id=segment.id, block_type="narration")])
            )

    issues = []
    annotations = annotate_segments(doc, EntityTable(), llm=Stager(), issues=issues).annotations
    assert calls == ["s4_annotate", "s4_annotate"]
    assert [a.segment_id for a in annotations] == [segment.id]
    assert [i.code for i in issues] == (
        [] if recovers else ["S4_WINDOW_FAILED", "S4_SEGMENT_MISSING"]
    )


def test_local_crowds_share_the_crowd_id_across_chapters():
    doc = ingest_text("镇上的人们在门口。\n“我们听过。”他们答道。")
    raw = EntitiesRawDocument(
        characters=[RawCharacterCandidate(name="镇上的人们", aliases=["他们"], mention_count=1)]
    )
    table = merge_entities(
        raw, doc, existing_registry={"镇上的人们": "char_townspeople", "他们": "char_townspeople"}
    )
    assert table.id_redirects["char_townspeople"] == "char_crowd"
    assert table.id_registry["镇上的人们"] == "char_crowd"
    assert "他们" not in table.id_registry
    assert not any(c.display_name == "镇上的人们" for c in table.characters)
    crowd = next(c for c in table.characters if c.id == "char_crowd")
    assert "镇上的人们" in crowd.aliases and "他们" not in crowd.aliases


def test_matching_kinship_rank_does_not_remerge_explicit_interlocutors():
    doc = ingest_text("四嫂问四婶：“如今怎样？”")
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name="四嫂", aliases=["四婶"], mention_count=1),
            RawCharacterCandidate(name="四婶", aliases=["四嫂"], mention_count=1),
        ]
    )
    table = merge_entities(raw, doc)
    assert table.id_registry["四嫂"] != table.id_registry["四婶"]


def test_historical_pronoun_in_an_explicit_nickname_clause():
    doc = ingest_text("店里总坐着一位林婆婆，人都叫伊‘百灵鸟’。")
    raw = EntitiesRawDocument(
        characters=[RawCharacterCandidate(name="林婆婆", aliases=["百灵鸟"], mention_count=1)]
    )
    table = merge_entities(raw, doc)
    assert table.id_registry["百灵鸟"] == table.id_registry["林婆婆"]


def test_open_attribution_respects_the_readable_source_mask():
    doc = ingest_text("掌柜问：\n“什么事？”", known_names=["掌柜"])
    cast = EntityTable(characters=[EntityCharacter(id="char_host", display_name="掌柜")])
    quote = doc.segments[-1]
    masked = annotate_segments(doc, cast, readable_paragraph_ids={quote.paragraph_id})
    assert masked.annotations[0].speaker == "char_unknown"
    assert annotate_segments(doc, cast).annotations[-1].speaker == "char_host"


@pytest.mark.parametrize("text,expected", [("“你会写字么？”", "char_lin"), ("“几点开船？”", None)])
def test_finished_indirect_question_cannot_attribute_a_different_topic(text, expected):
    doc = ingest_text(f"林叔招呼小雨，问她可会写字。\n{text}")
    lead, turn = doc.segments

    class Reader:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            row = dict(segment_id=turn.id, role="spoken", speaker_id="char_lin")
            if stage == "s4_turn_identity":
                return SimpleNamespace(
                    value=output_model(
                        role="spoken", speaker_id="char_lin", supporting_lines=[1, 2]
                    )
                )
            if stage == "s4_speakers":
                row.update(evidence_paragraph=lead.paragraph_id, evidence=lead.text)
            else:
                row.update(basis="exchange", paragraphs=[lead.paragraph_id])
            return SimpleNamespace(value=output_model(items=[row]))

    readings, _ = read_speakers(
        Reader(),
        doc.paragraphs,
        [turn],
        {"char_lin": "林叔", "char_yu": "小雨"},
        nearby=doc.segments,
    )
    assert readings[turn.id].speaker_id == expected


@pytest.mark.parametrize("lines,expected", [([1, 2], "char_ferry"), ([2, 3], None)])
def test_bare_question_and_answer_need_independent_identity_evidence(lines, expected):
    doc = ingest_text("船家拿着时刻表，阿秦抬头看他。\n“几时开船？”\n“九点。”")
    _, question, answer = doc.segments
    calls = []

    class Reader:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            calls.append(stage)
            row = dict(segment_id=answer.id, role="spoken", speaker_id="char_ferry")
            if stage == "s4_turn_identity":
                return SimpleNamespace(
                    value=output_model(
                        role="spoken", speaker_id="char_ferry", supporting_lines=lines
                    )
                )
            if stage == "s4_speakers":
                row.update(evidence_paragraph=question.paragraph_id, evidence=question.text)
            else:
                row.update(basis="exchange", paragraphs=[question.paragraph_id])
            return SimpleNamespace(value=output_model(items=[row]))

    readings, _ = read_speakers(
        Reader(),
        doc.paragraphs,
        [answer],
        {"char_ferry": "船家", "char_qin": "阿秦"},
        nearby=doc.segments,
    )
    assert calls == ["s4_speakers", "s4_speaker_check", "s4_turn_identity"]
    assert readings[answer.id].speaker_id == expected


def test_later_chapter_sees_the_manual_speaker_in_a_continuous_scene_only():
    doc = ingest_text("第一章\n掌柜走进门。\n“我来过。”\n第二章\n“什么时候？”")
    previous, turn = [s for s in doc.segments if s.kind == "quote"]
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=c.id,
                start_paragraph=c.paragraph_ids[0],
                end_paragraph=c.paragraph_ids[-1],
                chapter_id=c.id,
                title="客店",
                location_id="loc_inn",
                continuity="continuous",
            )
            for c in doc.chapters
        ]
    )
    cast = EntityTable(characters=[EntityCharacter(id="char_host", display_name="掌柜")])
    prompts = []

    class Reader:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            if stage == "s4_speakers":
                prompts.append(prompt.user)
                return SimpleNamespace(
                    value=output_model(
                        items=[
                            dict(
                                segment_id=turn.id,
                                role="unknown",
                                speaker_id=None,
                                evidence=None,
                                evidence_paragraph=None,
                            )
                        ]
                    )
                )
            if stage == "s4_speaker_check":
                return SimpleNamespace(value=output_model(items=[]))
            if stage == "s4_turn_identity":
                return SimpleNamespace(
                    value=output_model(role="unknown", speaker_id=None, supporting_lines=[])
                )
            return SimpleNamespace(
                value=output_model(segments=[dict(segment_id=turn.id, block_type="dialogue")])
            )

    for ids in ({p.id for p in doc.paragraphs}, set(doc.chapters[-1].paragraph_ids)):
        annotate_segments(
            doc,
            cast,
            llm=Reader(),
            only_segment_ids={turn.id},
            scene_plans=plans,
            readable_paragraph_ids=ids,
            confirmed_speakers={previous.id: "char_host"},
        )
    assert f"{previous.id} char_host" in prompts[0] and "掌柜走进门" in prompts[0]
    assert previous.text not in prompts[1] and previous.id not in prompts[1]


def test_later_arrival_is_readable_but_cannot_speak_before_a_time_jump(monkeypatch):
    doc = ingest_text("掌柜独自在柜边数账本。\n“几本？”\n十年以后，许宁才第一次来到柜边。")
    first, turn, future = doc.paragraphs
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_host", display_name="掌柜"),
            EntityCharacter(id="char_later", display_name="许宁"),
        ]
    )
    scenes = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=start.id,
                chapter_id=start.chapter_id,
                title="柜边",
                location_id="loc_shop",
                start_paragraph=start.id,
                end_paragraph=end.id,
                continuity=continuity,
                characters_present=people,
            )
            for start, end, continuity, people in (
                (first, turn, "continuous", ["char_host"]),
                (future, future, "time_jump", ["char_later"]),
            )
        ]
    )
    seen = []

    def read(client, paragraphs, turns, candidates, **kwargs):
        seen.append(([p.id for p in paragraphs], set(candidates)))
        return {}, []

    class Stager:
        def complete_structured(self, *, stage, prompt, output_model, sampling):
            return SimpleNamespace(
                value=output_model(
                    segments=[dict(segment_id=s.id, block_type="narration") for s in doc.segments]
                )
            )

    monkeypatch.setattr(s4_speakers, "read_speakers", read)
    annotate_segments(doc, cast, llm=Stager(), scene_plans=scenes)
    assert seen == [([first.id, turn.id, future.id], {"char_host"})]


def test_unlisted_speaker_survives_cache_hits_and_entity_override_replay(tmp_path, monkeypatch):
    source = tmp_path / "book.txt"
    source.write_text("“慢走。”驿丞说。", encoding="utf-8")
    ws = runner.init_workspace(source, tmp_path / "book.n2s")

    class Reader:
        def complete(self, prompt, output_model, sampling):
            return SimpleNamespace(parsed=output_model(characters=[]))

        def complete_structured(self, *, stage, prompt, output_model, sampling):
            if stage == "s4_speakers":
                return SimpleNamespace(
                    value=output_model(
                        items=[
                            dict(
                                segment_id="p_000001.s01",
                                role="spoken",
                                speaker_id=None,
                                unlisted_speaker="驿丞",
                                evidence_paragraph="p_000001",
                                evidence="驿丞说",
                            )
                        ]
                    )
                )
            return SimpleNamespace(
                value=output_model(
                    segments=[
                        dict(segment_id="p_000001.s01", block_type="dialogue"),
                        dict(segment_id="p_000001.s02", block_type="narration"),
                    ]
                )
            )

    original = runner.annotate_segments
    calls = []

    def extract(doc, **kwargs):
        kwargs["llm"] = Reader()
        raw = extract_entities(doc, **kwargs)
        assert not raw.characters
        return raw

    def annotate(*args, **kwargs):
        calls.append(True)
        kwargs["llm"] = Reader()
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "extract_entities", extract)
    monkeypatch.setattr(runner, "annotate_segments", annotate)
    runner.build_workspace(ws)
    runner.build_workspace(ws)
    assert len(calls) == 1
    registry = json.loads((ws.artifacts_dir / "id_registry.json").read_bytes())
    cid = registry["驿丞"]
    assert (
        json.loads((ws.artifacts_dir / "40_annotations.raw.json").read_bytes())["annotations"][0][
            "speaker"
        ]
        == cid
    )
    atomic_write_json(
        ws.overrides_path,
        OverridesFile(
            entries=[OverrideEntry(id="rename", op="rename_character", target=cid, value="许驿丞")]
        ),
    )
    runner.build_workspace(ws, to_stage="s2")
    for artifact, label in (("20_entities.raw.json", "驿丞"), ("20_entities.json", "许驿丞")):
        table = EntityTable.model_validate_json((ws.artifacts_dir / artifact).read_bytes())
        assert any(c.id == cid and c.display_name == label for c in table.characters)


def test_successful_s1_defers_missing_speakers_to_s4_and_s2_removes_alias_contamination():
    doc = ingest_text(
        "只有四嫂，因为后来雇用的女工，大抵非懒即馋，或者馋而且懒，左右不如意，所以也还提起祥林嫂。\n"
        "四婶也叫四太太。\n她走了。\n“还不是？”那短工简捷的说。"
    )

    class Extractor:
        def complete(self, prompt, output_model, sampling):
            return SimpleNamespace(
                parsed=output_model(
                    characters=[
                        dict(name="祥林嫂", aliases=["四嫂", "她"]),
                        dict(name="四婶", aliases=["四太太"]),
                    ]
                )
            )

    raw = extract_entities(doc, llm=Extractor())
    assert "短工" not in {c.name for c in raw.characters}
    assert all("她" not in c.aliases for c in raw.characters)
    raw.characters[0].aliases.append("她")  # Existing pre-Phase-0 artifact.
    raw.characters[0].mention_paragraphs.append("p_000003")
    table = merge_entities(raw, doc)
    by_name = {c.display_name: c for c in table.characters}
    assert "四嫂" not in by_name["祥林嫂"].aliases
    assert "p_000003" not in by_name["祥林嫂"].mention_paragraphs
    assert table.id_registry["四嫂"] == by_name["四婶"].id
    assert by_name["四婶"].address_terms == ["太太"] and "太太" not in by_name["四婶"].aliases
    turn = next(s for s in doc.segments if s.kind == "quote")

    class Reader:
        def complete_structured(self, *, stage, output_model, **kwargs):
            assert stage == "s4_speakers"
            return SimpleNamespace(
                value=output_model(
                    items=[
                        dict(
                            segment_id=turn.id,
                            role="spoken",
                            speaker_id=None,
                            unlisted_speaker="短工",
                            evidence_paragraph=turn.paragraph_id,
                            evidence="那短工简捷的说",
                        )
                    ]
                )
            )

    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = s4_speakers.lock_quotes(scope, table, s4_speakers.S4Config(), Reader(), None, [])
    assert locked[turn.id].speaker == table.id_registry["短工"]
    assert (
        AttributionCue(type="pre", verb="说", char_start=1, char_end=2).narration_segment_id is None
    )


def test_soliloquy_and_reply_have_distinct_block_types():
    doc = ingest_text(
        "阿红自言自语的说：“我想回去。”\n天色渐晚。\n"
        "阿红独语似的说：“天冷了。”\n“阿红，你又来了。”李婶答道。",
        known_names=["阿红", "李婶"],
    )
    entities = EntityTable(
        characters=[
            EntityCharacter(id="char_a", display_name="阿红"),
            EntityCharacter(id="char_b", display_name="李婶"),
        ]
    )
    rows = [a for a in annotate_segments(doc, entities).annotations if a.speaker]
    assert [(a.speaker, a.block_type) for a in rows] == [
        ("char_a", "thought"),
        ("char_a", "dialogue"),
        ("char_b", "dialogue"),
    ]


@pytest.mark.parametrize(
    ("text", "name", "review"),
    [
        ("来客递给何远一枚徽记。\n“南宫千羽。”", "南宫千羽", True),
        ("领航员向何远略一点头。\n“领航员！林珊。”", "林珊", False),
    ],
)
def test_verified_self_identification_survives_speaker_lock(text, name, review):
    doc = ingest_text(text)
    turn = doc.segments[-1]
    cast = {"char_guest": name, "char_host": "何远"}
    assert vocative_ids(turn.text, cast) == {"char_guest"}
    table = EntityTable(characters=[EntityCharacter(id=k, display_name=v) for k, v in cast.items()])
    calls = []

    class Reader:
        def complete_structured(self, *, stage, output_model, **kwargs):
            if stage == "s4_quote_role":
                return SimpleNamespace(value=output_model(items=[]))
            calls.append(stage)
            row = dict(segment_id=turn.id, role="spoken", speaker_id="char_guest")
            if stage == "s4_speaker_check":
                row.update(
                    basis="self_identification",
                    addressee_id="char_host",
                    paragraphs=[p.id for p in doc.paragraphs],
                )
            else:
                assert stage == "s4_speakers"
                row.update(
                    turn_basis="self_identification",
                    evidence_paragraph=turn.paragraph_id,
                    evidence=turn.text,
                )
                if review:
                    row.update(role="unknown", speaker_id=None, turn_basis=None)
            return SimpleNamespace(value=output_model(items=[row]))

    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = s4_speakers.lock_quotes(scope, table, s4_speakers.S4Config(), Reader(), None, [])
    assert calls == (["s4_speakers", "s4_speaker_check"] if review else ["s4_speakers"])
    assert locked[turn.id].speaker == "char_guest"
    assert locked[turn.id].speaker_basis == "self_identification"
    assert locked[turn.id].speaker_can_anchor


@pytest.mark.parametrize(
    ("text", "other", "evidence"),
    [
        ("“南宫千羽。”", "何远", "南宫千羽刚到"),
        ("“南宫千羽。”", "南宫千羽", None),
        ("“南宫千羽。”", "千羽", None),
        ("他对千羽说：“千羽。”", "何远", None),
        ("何远说：“千羽。”", "何远", None),
    ],
)
def test_initial_self_identification_needs_exact_evidence_and_unique_speaker(text, other, evidence):
    cast = {"char_a": "千羽", "char_b": other}
    doc = ingest_text(text, known_names=list(cast.values()))
    turn = doc.segments[-1]

    class Reader:
        def complete_structured(self, *, stage, output_model, **kwargs):
            if stage == "s4_speaker_check":
                return SimpleNamespace(value=output_model(items=[]))
            assert stage == "s4_speakers"
            row = dict(
                segment_id=turn.id,
                role="spoken",
                speaker_id="char_a",
                turn_basis="self_identification",
                evidence_paragraph=turn.paragraph_id,
                evidence=evidence or turn.text,
            )
            return SimpleNamespace(value=output_model(items=[row]))

    rows, _ = read_speakers(Reader(), doc.paragraphs, [turn], cast)
    assert rows[turn.id].speaker_id is None


def test_all_speaker_channels_reject_the_vocative_even_with_real_citations():
    doc = ingest_text("“真的？”四婶惊奇的说。\n“阿呀，我的太太！您听我说。”", known_names=["四婶"])
    turn = doc.segments[-1]
    calls = []

    class Reader:
        def complete_structured(self, *, stage, output_model, **kwargs):
            calls.append(stage)
            row = dict(role="spoken", speaker_id="char_a")
            if stage == "s4_turn_identity":
                return SimpleNamespace(value=output_model(**row, supporting_lines=[1, 2]))
            if stage == "s4_speaker_check":
                row.update(basis="exchange", paragraphs=[doc.paragraphs[0].id])
            else:
                row.update(evidence_paragraph=doc.paragraphs[0].id, evidence="四婶惊奇的说")
            return SimpleNamespace(value=output_model(items=[dict(**row, segment_id=turn.id)]))

    rows, _ = read_speakers(
        Reader(), doc.paragraphs, [turn], {"char_a": "四婶 / 太太"}, nearby=doc.segments
    )
    assert rows[turn.id].speaker_id is None
    assert calls == ["s4_speakers", "s4_speakers", "s4_speaker_check", "s4_turn_identity"]


def test_verified_reveal_redirects_every_participant_and_preserves_an_earlier_nameplate():
    doc = ingest_text("黑衣人说：“请等我。”\n第二章\n黑衣人真名是陆沉。")
    reveal = doc.paragraphs[-1]
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name="黑衣人", mention_count=1, mention_paragraphs=[doc.paragraphs[0].id]
            ),
            RawCharacterCandidate(
                name="陆沉",
                aliases=["黑衣人"],
                default_anonymous_label="黑衣人",
                first_named_quote=reveal.text,
                mention_count=1,
                mention_paragraphs=[reveal.id],
            ),
        ]
    )
    table = merge_entities(raw, doc, existing_registry={"黑衣人": "char_old"})
    cid = table.id_registry["陆沉"]
    assert table.id_redirects == {"char_old": cid}
    quote = doc.segments[1]
    a = SegmentAnnotation(
        segment_id=quote.id,
        block_type="dialogue",
        speaker="char_old",
        referred_as="黑衣人",
        staging_events=[StageEvent(kind="look", subjects=["char_old"], anchors=["char_other"])],
    )
    other = SegmentAnnotation(
        segment_id=doc.segments[0].id,
        actor="char_other",
        target="char_old",
        with_character="char_old",
    )
    anns = SceneAnnotationsDocument(annotations=[a, other])
    rebind_confirmed_speakers(anns, doc, table)
    assert (a.speaker, a.display_name_override, a.staging_events[0].subjects) == (
        cid,
        "黑衣人",
        [cid],
    )
    assert (other.actor, other.target, other.with_character) == ("char_other", cid, cid)


@pytest.mark.parametrize("selected", [False, True])
def test_append_and_correct_one_chapter_reuses_all_other_semantic_outputs(
    tmp_path, monkeypatch, selected
):
    source = tmp_path / "连载.txt"
    source.write_text(
        "第一章\n掌柜说道：“第一章的客人这样问。”\n第二章\n车夫答道：“这便是第二章。”",
        encoding="utf-8",
    )
    ws = runner.init_workspace(source, tmp_path / "book.n2s")

    def build(ids):
        if selected:
            return runner.build_chapter_selection(
                ws, ids, expected_source_sha256=runner.ingest(ws.source_file).normalized_sha256
            )
        return runner.build_workspace(ws)

    _, report = build(["ch_0001", "ch_0002"])
    assert report.ok

    def raw():
        return SceneAnnotationsDocument.model_validate_json(
            (ws.artifacts_dir / "40_annotations.raw.json").read_bytes()
        ).annotations

    first = next(a for a in raw() if a.speaker)
    atomic_write_json(
        ws.overrides_path,
        OverridesFile(
            entries=[
                OverrideEntry(
                    id="manual",
                    op="set_speaker",
                    anchor=OverrideAnchor(segment=first.segment_id, text="“第一章的客人这样问。”"),
                    value="char_chefu",
                )
            ]
        ),
    )
    calls = []
    orig1, orig3, orig4, orig6 = (
        runner.extract_entities,
        runner.plan_scenes,
        runner.annotate_segments,
        runner.direct_scenes,
    )

    def s1(doc, **kw):
        calls.append(("s1", {c.id for c in doc.chapters}))
        return orig1(doc, **kw)

    def s3(doc, *args, **kw):
        calls.append(("s3", {c.id for c in doc.chapters}))
        return orig3(doc, *args, **kw)

    def s4(doc, *args, **kw):
        calls.append(
            (
                "s4",
                {
                    p.chapter_id
                    for p in doc.paragraphs
                    if any(sid.split(".")[0] == p.id for sid in kw["only_segment_ids"])
                },
            )
        )
        if kw["confirmed_speakers"]:
            assert kw["confirmed_speakers"][first.segment_id] == "char_chefu"
        return orig4(doc, *args, **kw)

    def s6(doc, entities, scenes, anns, **kw):
        calls.append(
            ("s6", {s.chapter_id for s in scenes.scenes if s.scene_key in kw["only_scenes"]})
        )
        return orig6(doc, entities, scenes, anns, **kw)

    for name, func in (
        ("extract_entities", s1),
        ("plan_scenes", s3),
        ("annotate_segments", s4),
        ("direct_scenes", s6),
    ):
        monkeypatch.setattr(runner, name, func)
    with ws.source_file.open("a", encoding="utf-8") as f:
        f.write("\n第三章\n船夫问道：“今日开船么？”")
    _, report = build(["ch_0003"])
    assert report.ok
    assert calls == [(stage, {"ch_0003"}) for stage in ("s1", "s3", "s4", "s6")]
    assert first in raw()  # Applying the author's correction must never bake it into raw output.
    calls.clear()
    text = ws.source_file.read_text(encoding="utf-8")
    ws.source_file.write_text(
        text.replace("第一章\n", "第一章\n风起来了。\n") + "\n第四章\n天晴了。", encoding="utf-8"
    )
    _, report = build(["ch_0004"])
    assert report.ok
    assert set.union(*(chapters for _, chapters in calls)) == {"ch_0001", "ch_0004"}
    cache = json.loads((ws.artifacts_dir / ".stage_cache.json").read_bytes())
    assert len(cache["s0_ingest"]["built_chapters"]["chapter_hashes"]) == 4
    effective = json.loads((ws.artifacts_dir / "40_annotations.json").read_bytes())["annotations"]
    assert any(a["speaker"] == "char_chefu" and a["evidence"] == "override" for a in effective)
