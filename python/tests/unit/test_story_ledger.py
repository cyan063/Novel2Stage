"""Continuity across scenes, rewrites, and optional player choices."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.models_internal import (
    DirectedItemPopupIntent,
    EntitiesRawDocument,
    EntityCharacter,
    EntityTable,
    RawCharacterCandidate,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    StageEvent,
    StoryNote,
)
from n2s.core.simulator import evaluate_condition
from n2s.ingest import ingest_text
from n2s.pipeline import build_workspace, init_workspace, runner
from n2s.pipeline.automatic_exploration import ProposedVisit, _validated_window, _visit_requests
from n2s.pipeline.chapter_cache import ChapterReuse
from n2s.pipeline.steps import performance
from n2s.stages.ai.s1_entities import extract_entities
from n2s.stages.ai.s6_direction import LLMDirectionResponse
from n2s.stages.det.story_ledger import project_story


def _workspace(tmp_path, text):
    novel = tmp_path / "novel.txt"
    novel.write_text(text, encoding="utf-8")
    return init_workspace(novel, tmp_path / "story.n2s", encoding="utf-8")


def _read(ws, name):
    return json.loads((ws.artifacts_dir / f"{name}.json").read_bytes())


def _ledger_inputs(text, *people):
    doc = ingest_text(text, known_names=[c.display_name for c in people])
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=p.id,
                chapter_id=p.chapter_id,
                start_paragraph=p.id,
                end_paragraph=p.id,
                title="",
                characters_present=[c.id for c in people],
            )
            for p in doc.paragraphs
            if not p.is_heading
        ]
    )
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id, block_type="dialogue" if s.kind == "quote" else "narration"
            )
            for s in doc.segments
        ]
    )
    return doc, plans, EntityTable(characters=list(people)), anns


@pytest.mark.parametrize("timeline", ["flashback", "dream", "imagined", "present"])
def test_only_the_present_can_replace_a_fact_or_extend_character_history(timeline):
    doc, plans, cast, anns = _ledger_inputs(
        "第一章\n航站使用旧徽记。\n第二章\n航站改用新徽记。\n第三章\n航站亮灯。",
        EntityCharacter(id="a", display_name="林沫"),
    )
    before, middle, after = plans.scenes
    middle.timeline = timeline
    notes = [
        StoryNote(paragraph_id=p.id, kind="world", subject="航站", evidence=p.text)
        for p in (doc.paragraphs[1], doc.paragraphs[3])
    ]
    anns.annotations[3].actor = "a"
    anns.annotations[3].expression = "angry"
    ledger = project_story(doc, plans, cast, anns, notes, set(), set())
    present = timeline == "present"
    assert ledger.after[doc.segments[1].id] == [notes[0].evidence]
    assert ledger.before[after.scene_key] == [notes[int(present)].evidence]
    assert bool(ledger.chapters[middle.chapter_id]["emotions"]) == present
    assert bool(ledger.chapters[middle.chapter_id]["facts"]) == present
    assert (middle.scene_key in ledger.before) == present
    assert (doc.segments[3].id in ledger.visits) == present
    assert before.scene_key not in ledger.before


@pytest.mark.parametrize(
    "fields",
    [
        {"speaker_basis": "remembered_speech"},
        {"speaker_basis": "imagined_exchange"},
        {"speaker_basis": "unspoken"},
        {"speaker_basis": "written_citation"},
        {"condition": "optional"},
        {"edited_text": ""},
        {"needs_review": True},
        {"block_type": "thought"},
        {},
    ],
)
def test_one_nonliteral_turn_in_a_present_scene_cannot_supply_history(fields):
    person = EntityCharacter(id="a", display_name="林沫")
    doc, plans, cast, anns = _ledger_inputs(
        "第一章\n“林沫负责今天的航班。”\n第二章\n“林沫负责今天的航班吗？”", person
    )
    turn = anns.annotations[1]
    turn.speaker = "a"
    turn.expression = "sad"
    anns.annotations[1] = turn.model_copy(update=fields)
    candidate = RawCharacterCandidate(
        name="林沫", persona="谨慎", mention_paragraphs=[plans.scenes[0].start_paragraph]
    )
    ledger = project_story(doc, plans, cast, anns, [], set(), set(), [candidate])
    assert bool(ledger.chapters["ch_0001"]["emotions"]) == (not fields)
    assert bool(ledger.profiles) == (not fields)
    assert bool(ledger.callbacks) == (not fields)
    assert bool(ledger.traits[plans.scenes[1].scene_key]) == (not fields)
    assert (turn.segment_id in ledger.visits) == (not fields)


@pytest.mark.parametrize(
    "continuation, name, lines",
    [
        (True, "袁澜", "“先说，\n“再说，\n“说完了。”"),
        (False, "严昕", "“问好。”\n“你好。”\n“再见。”"),
    ],
)
@pytest.mark.parametrize(
    "source",
    [
        "present",
        "dream",
        "flashback",
        "imagined",
        "suppressed",
        "reported",
        "missing",
        "time_jump",
        "timeline_shift",
        "cycle",
        "narrated",
    ],
)
def test_dependent_turns_need_a_live_origin_even_across_scene_boundaries(
    continuation, name, lines, source
):
    doc, plans, cast, anns = _ledger_inputs(
        f"第一章\n{lines}\n第二章\n“下回见。”", EntityCharacter(id="a", display_name=name)
    )
    head, middle, end, independent = [a for a in anns.annotations if a.block_type == "dialogue"]
    for a in (head, middle, end, independent):
        a.speaker = "a"
    if not continuation:
        middle.speaker_anchor = head.segment_id
        end.speaker_anchor = middle.segment_id
    for a in (middle, end):
        a.speaker_basis = "continue_same"
        a.expression = "angry"
        a.confidence = 1
    if source in ("dream", "flashback", "imagined"):
        plans.scenes[0].timeline = source
    elif source in ("time_jump", "timeline_shift"):
        plans.scenes[1].continuity = source
    elif source == "narrated":
        head.block_type = "narration"
        head.speaker = None
    elif source == "cycle":
        head.speaker_anchor = end.segment_id
    elif source == "reported":
        head.speaker_basis = "remembered_speech"
    elif source == "missing":
        plans.scenes.pop(0)
    suppressed = {head.segment_id} if source == "suppressed" else set()
    ledger = project_story(doc, plans, cast, anns, [], suppressed, set())
    assert bool(ledger.chapters["ch_0001"]["emotions"]) == (source == "present")
    for a in (middle, end):
        assert (a.segment_id in ledger.visits) == (source == "present")
    assert independent.segment_id in ledger.visits


def _two_speakers(text, names=("江宁", "林悦")):
    doc = ingest_text(text, known_names=names)
    a, b = [
        EntityCharacter(id=cid, display_name=name)
        for cid, name in zip(("char_a", "char_b"), names, strict=True)
    ]
    scenes = []
    for ch in doc.chapters:
        paragraphs = [p for p in doc.paragraphs if p.chapter_id == ch.id]
        scenes.append(
            ScenePlan(
                scene_key=paragraphs[0].id,
                chapter_id=ch.id,
                start_paragraph=paragraphs[0].id,
                end_paragraph=paragraphs[-1].id,
                title=ch.id,
                characters_present=[a.id, b.id],
            )
        )
    turns = []
    speaker, listener = a, b
    for seg in doc.segments:
        row = SegmentAnnotation(segment_id=seg.id)
        if seg.kind == "quote":
            row.block_type = "dialogue"
            row.speaker, row.target = speaker.id, listener.id
            row.evidence = "explicit_tag"
            speaker, listener = listener, speaker
        turns.append(row)
    return (
        doc,
        ScenePlanDocument(scenes=scenes),
        EntityTable(characters=[a, b]),
        SceneAnnotationsDocument(annotations=turns),
    )


def _with_memories(*notes):
    def extract(doc, **kwargs):
        raw = extract_entities(doc, **kwargs)
        paragraphs = {p.id for p in doc.paragraphs}
        raw.memories = [note for note in notes if note.paragraph_id in paragraphs]
        return raw

    return patch.object(runner, "extract_entities", extract)


def test_only_literal_narration_survives_extraction_and_chapter_relocation():
    doc = ingest_text("渡口已经封闭。\n阿禾说：“渡口今日开门。”\n听说渡口明日开放。")
    note = dict(paragraph_id="p_000001", kind="location", subject="渡口", evidence="渡口已经封闭。")

    def complete(prompt, model, **kwargs):
        assert "memories" in prompt.json_schema["properties"]
        notes = [
            note,
            {**note, "subject": "王城"},
            {**note, "evidence": "渡口已经开放。"},
            {**note, "paragraph_id": "p_000002", "evidence": "渡口今日开门。"},
            {**note, "paragraph_id": "p_000003", "evidence": "听说渡口明日开放。"},
            {"kind": "bogus"},
        ]
        return SimpleNamespace(parsed=model(characters=[], memories=notes))

    raw = extract_entities(doc, llm=SimpleNamespace(complete=complete))
    assert [n.model_dump() for n in raw.memories] == [note]
    new = EntitiesRawDocument()
    ChapterReuse(paragraphs={"p_000001": "p_000012"}).candidates(raw, new)
    assert [n.paragraph_id for n in new.memories] == ["p_000012"]
    assert EntitiesRawDocument.model_validate({"characters": []}).memories == []
    cached = EntitiesRawDocument.model_validate(
        {"memories": [note, {**note, "paragraph_id": "p_000003", "evidence": "听说渡口明日开放。"}]}
    )
    assert cached.memories == raw.memories


def test_selected_fact_must_match_its_original_paragraph_and_sentence():
    text = "研究所暂时停用全部设备。"
    args = _two_speakers(text)
    note = StoryNote(paragraph_id="p_000001", kind="organization", subject="研究所", evidence=text)
    wrong = [
        note.model_copy(update={"paragraph_id": "p_000002"}),
        note.model_copy(update={"evidence": "研究所暂时停用。"}),
    ]
    assert not project_story(*args, wrong, set(), set()).chapters["ch_0001"]["facts"]
    (fact,) = project_story(*args, [note], set(), set()).chapters["ch_0001"]["facts"]
    assert fact["segment"] == args[0].segments[0].id and fact["evidence"] == text


def _appointment(pid, organization, title, holder, text):
    return StoryNote(
        paragraph_id=pid,
        kind="organization",
        subject=organization,
        title=title,
        holder=holder,
        evidence=text,
    )


def test_appointment_fields_must_be_grounded_in_the_same_sentence():
    text = "远洋研究所的技术总监一职由江宁负责。"
    note = _appointment("p_000001", "远洋研究所", "技术总监", "江宁", text)
    bad = [
        note.model_copy(update=update)
        for update in [
            {"holder": "林悦"},
            {"title": "工程师"},
            {"subject": "档案馆"},
            {"holder": None},
            {"title": "江宁"},
            {"kind": "event"},
        ]
    ]

    def complete(prompt, model, **kwargs):
        fields = prompt.json_schema["properties"]["memories"]["items"]["properties"]
        assert {"title", "holder"} <= fields.keys()
        return SimpleNamespace(parsed=model(characters=[], memories=[note, *bad]))

    args = _two_speakers(text + "\n林悦正式接任青云宗掌门。")
    raw = extract_entities(args[0], llm=SimpleNamespace(complete=complete))
    assert raw.memories == [note]
    assert not project_story(*args, bad, set(), set()).chapters["ch_0001"]["facts"]
    ledger = project_story(*args, raw.memories, set(), set())
    (fact,) = ledger.chapters["ch_0001"]["facts"]
    assert (fact["title"], fact["holder"]) == ("技术总监", "char_a")


def test_office_binding_reaches_stage_events_without_leaking_a_hidden_identity():
    text = "档案馆的值班主任由林悦担任。"
    args = _two_speakers(text + "\n值班主任已经到场。\n她是林悦。")
    doc, plans, cast, rows = args
    title = EntityCharacter(id="char_role", display_name="值班主任")
    cast.characters.append(title)
    plan = plans.scenes[0]
    plan.cast_from_mentions = True
    plan.characters_present = [title.id]
    note = StoryNote(
        paragraph_id=doc.paragraphs[0].id,
        kind="organization",
        subject="档案馆",
        title=title.display_name,
        holder="林悦",
        evidence=text,
    )
    row = rows.annotations[1]
    row.staging_events = [StageEvent(kind="place", subjects=[title.id])]
    holder = cast.characters[1]
    holder.first_named_segment_id = doc.segments[-1].id
    project_story(*args, [note], set(), set())
    assert row.staging_events[0].subjects == plan.characters_present == [title.id]
    holder.first_named_segment_id = None
    project_story(*args, [note], set(), {row.segment_id})
    assert row.staging_events[0].subjects == plan.characters_present == [title.id]
    project_story(*args, [note], set(), set())
    assert row.staging_events[0].subjects == plan.characters_present == [holder.id]


def test_office_changes_locally_without_a_ghost_actor_and_can_be_vetoed(tmp_path):
    ws = _workspace(
        tmp_path,
        (
            "第一章\n青云宗掌门是李长风。\n李长风说：“收徒。”\n掌门说：“听令。”\n"
            "第二章\n李长风不再担任此职。\n沈舟于午时接任青云宗掌门。\n沈舟说：“请坐。”\n掌门说：“开会。”\n"
            "第三章\n李长风和沈舟并肩而立。\n掌门说：“散会。”"
        ),
    )
    with _with_memories(
        _appointment("p_000002", "青云宗", "掌门", "李长风", "青云宗掌门是李长风。"),
        StoryNote(
            paragraph_id="p_000006",
            kind="vacancy",
            subject="李长风",
            evidence="李长风不再担任此职。",
        ),
        _appointment("p_000007", "青云宗", "掌门", "沈舟", "沈舟于午时接任青云宗掌门。"),
    ):
        pack, report = build_workspace(ws)
    assert report.ok
    blocks = [b for scene in pack.scenes.values() for b in scene.blocks]
    assert not any(getattr(b, "character", None) == "char_zhangmen" for b in blocks)
    assert [b.speaker for b in blocks if getattr(b, "display_name_override", None) == "掌门"] == [
        "char_lizhangfeng",
        "char_shenzhou",
        "char_shenzhou",
    ]
    assert _read(ws, "40_annotations.raw")["annotations"][-1]["speaker"] == "char_zhangmen"
    atomic_write_json(
        ws.overrides_path,
        {
            "entries": [
                {"id": "ignore", "op": "suppress_memory", "anchor": {"segment": "p_000007.s01"}},
                {
                    "id": "speaker",
                    "op": "set_speaker",
                    "anchor": {"segment": "p_000004.s02"},
                    "value": "char_shenzhou",
                },
            ]
        },
    )
    with patch.object(runner, "annotate_segments", side_effect=AssertionError):
        assert build_workspace(ws)[1].ok
    turns = {a["segment_id"]: a["speaker"] for a in _read(ws, "40_annotations")["annotations"]}
    assert turns["p_000004.s02"] == "char_shenzhou"
    assert turns["p_000012.s02"] == "char_zhangmen"
    assert _read(ws, "story_ledger")["suppressed"] == ["p_000007.s01"]

    raw = _read(ws, "10_entities_raw")
    raw["memories"] = [n for n in raw["memories"] if n["kind"] != "vacancy"]
    atomic_write_json(ws.artifacts_dir / "10_entities_raw.json", raw)
    with patch.object(runner, "annotate_segments", side_effect=AssertionError):
        assert build_workspace(ws)[1].ok
    turns = {a["segment_id"]: a["speaker"] for a in _read(ws, "40_annotations")["annotations"]}
    assert turns["p_000004.s02"] == "char_shenzhou"
    assert turns["p_000012.s02"] == "char_lizhangfeng"


def test_only_a_verified_vacancy_ends_a_unique_tenure():
    first = "北山盟盟主是林悦。"
    last = "林悦正式卸任。"
    args = _two_speakers(first + "\n" + last)
    post = _appointment("p_000001", "北山盟", "盟主", "林悦", first)
    note = StoryNote(paragraph_id="p_000002", kind="vacancy", subject="林悦", evidence=last)
    assert not project_story(*args, [], set(), set()).chapters["ch_0001"]["facts"]
    ledger = project_story(*args, [post], set(), set())
    assert [f["kind"] for f in ledger.chapters["ch_0001"]["facts"]] == ["office"]
    cleared = project_story(*args, [post, note], set(), set())
    assert cleared.after["p_000002.s01"] == [last]
    rejected = project_story(*args, [post, note], {"p_000002.s01"}, set())
    assert "p_000002.s01" not in rejected.after
    later = _two_speakers(f"{first}\n{last}\n第二章\n盟主的席位仍然空着。")
    resumed = project_story(*later, [post, note], {"p_000002.s01"}, set())
    assert resumed.before[later[1].scenes[-1].scene_key] == [first]


def test_only_a_confirmed_change_reaches_subsequent_present_scenes():
    args = _two_speakers(
        "第一章\n沈舟说：“你我从此恩断义绝！”\n陆平说：“往日的嫌隙就此揭过吧。”\n"
        "第二章\n沈舟说：“近来可好？”\n陆平说：“互不相容。”\n"
        "第三章\n沈舟说：“请坐。”\n陆平说：“你我从此恩断义绝！”",
        ("沈舟", "陆平"),
    )
    doc, plans, cast, anns = args
    first, past, last = plans.scenes
    past.timeline = "flashback"
    cast.characters.append(EntityCharacter(id="char_c", display_name="叶安"))
    last.characters_present.append("char_c")
    turns = [a for a in anns.annotations if a.speaker]
    turns[1].expression = "happy"
    turns[1].bond_change = "close"
    turns[3].bond_change = "hostile"
    turns[5].bond_change = "estranged"
    ledger = project_story(*args, [], set(), set())
    assert ledger.relations[first.scene_key] == {}
    assert ledger.relations[last.scene_key] == {("char_a", "char_b"): "close"}
    chapter = ledger.chapters[first.chapter_id]
    assert chapter["emotions"]["char_b"]["expression"] == "happy"
    (change,) = chapter["relations"]
    assert change["segment"] == turns[1].segment_id
    assert change["evidence"] == next(s.text for s in doc.segments if s.id == turns[1].segment_id)
    for scene in (past, last):
        assert not ledger.chapters[scene.chapter_id]["relations"]


def test_only_factual_source_dialogue_can_change_a_bond():
    args = _two_speakers("江宁对林悦说：“以后各走各的路。”")
    row = args[-1].annotations[-1]
    row.bond_change = "estranged"

    def changes(*suppressed):
        return project_story(*args, [], set(suppressed), set()).chapters["ch_0001"]["relations"]

    assert changes()[0]["state"] == "estranged"
    assert not changes(row.segment_id)
    for field, value in (
        ("condition", "flag"),
        ("edited_text", ""),
        ("needs_review", True),
        ("confidence", 0.6),
        ("speaker_basis", "remembered_speech"),
        ("speaker_members", ["char_a", "char_b"]),
        ("target", "char_a"),
        ("target", "char_unknown"),
    ):
        with patch.object(row, field, value):
            assert not changes(), field


def test_age_changes_forward_only_and_resets_after_a_chapter_gap(tmp_path):
    ws = _workspace(
        tmp_path,
        (
            "第一章\n沈舟今年十六岁，正是少年。\n沈舟说：“走吧。”\n"
            "第二章\n沈舟说：“来吧。”\n第三章\n沈舟说：“回来了。”\n"
            "第四章\n二十多年后，沈舟已是中年。\n沈舟说：“坐吧。”"
        ),
    )
    assert build_workspace(ws)[1].ok
    scenes = _read(ws, "30_scenes")["scenes"]
    assert [p["character_variants"].get("char_shenzhou") for p in scenes] == [
        "youth",
        "youth",
        "youth",
        "middle_aged",
    ]
    assert build_workspace(ws, selected_chapters=["ch_0001", "ch_0003", "ch_0004"])[1].ok
    scenes = _read(ws, "30_scenes")["scenes"]
    assert not next(p for p in scenes if p["chapter_id"] == "ch_0003")["character_variants"]


def test_goal_requires_a_selected_sentence_and_preserves_its_subject():
    text = "江宁的新目标是取回档案。"
    args = _two_speakers(text + "\n林悦决定去取回档案。")
    note = StoryNote(paragraph_id="p_000001", kind="goal", subject="江宁", evidence=text)
    ledger = project_story(*args, [note], set(), set())
    assert ledger.visits["p_000002.s01"]["goals"] == {"char_a": [text]}
    assert [f["evidence"] for f in ledger.chapters["ch_0001"]["facts"]] == [text]
    assert not project_story(*args, [], set(), set()).chapters["ch_0001"]["facts"]


def test_append_reuses_prior_work_and_an_earlier_change_updates_only_affected_contexts(tmp_path):
    original = "第一章\n阿禾决定去点灯。\n阿禾说：“先歇歇。”\n第二章\n阿禾说：“走吧。”"
    ws = _workspace(tmp_path, original)
    first = StoryNote(
        paragraph_id="p_000002", kind="goal", subject="阿禾", evidence="阿禾决定去点灯。"
    )
    later = first.model_copy(update={"paragraph_id": "p_000007", "evidence": "阿禾决定去渡口。"})
    with _with_memories(first):
        assert build_workspace(ws)[1].ok
    previous = _read(ws, "40_annotations.raw")["annotations"]
    extended = (
        original + "\n第三章\n阿禾决定去渡口。\n阿禾说：“还有一晚。”\n第四章\n阿禾说：“天亮了。”"
    )
    ws.source_file.write_text(extended, encoding="utf-8")
    with (
        _with_memories(later),
        patch.object(runner, "direct_scenes", wraps=runner.direct_scenes) as direct,
    ):
        assert build_workspace(ws)[1].ok
    scenes = _read(ws, "30_scenes")["scenes"]
    keys = [s["scene_key"] for s in scenes]
    assert direct.call_args.kwargs["only_scenes"] == set(keys[2:])
    assert _read(ws, "40_annotations.raw")["annotations"][: len(previous)] == previous
    ws.source_file.write_text(extended.replace("点灯", "敲钟"), encoding="utf-8")
    with (
        _with_memories(first.model_copy(update={"evidence": "阿禾决定去敲钟。"})),
        patch.object(runner, "direct_scenes", wraps=runner.direct_scenes) as direct,
    ):
        assert build_workspace(ws)[1].ok
    assert direct.call_args.kwargs["only_scenes"] == set(keys[:3])
    assert direct.call_args.kwargs["story_context"] == {
        keys[1]: ["阿禾决定去敲钟。"],
        keys[2]: ["阿禾决定去敲钟。"],
        keys[3]: ["阿禾决定去渡口。"],
    }


def test_office_recall_uses_the_full_title_instead_of_its_suffix():
    source = "档案馆确认林悦为值班主任。"
    note = _appointment("p_000002", "档案馆", "值班主任", "林悦", source)
    args = _two_speakers(f"第一章\n{source}\n第二章\n主任来函。\n第三章\n值班主任来函。")
    ledger = project_story(*args, [note], set(), set())
    assert "p_000003" not in ledger.before
    assert ledger.before["p_000005"] == [source]


def test_two_organizations_do_not_share_a_bare_title(tmp_path):
    ws = _workspace(
        tmp_path,
        (
            "第一章\n青云宗掌门是李长风。\n李长风说：“收徒。”\n"
            "落霞派掌门是沈舟。\n沈舟说：“请坐。”\n掌门说：“开会。”"
        ),
    )
    with _with_memories(
        _appointment("p_000002", "青云宗", "掌门", "李长风", "青云宗掌门是李长风。"),
        _appointment("p_000004", "落霞派", "掌门", "沈舟", "落霞派掌门是沈舟。"),
    ):
        assert build_workspace(ws)[1].ok
    ledger = _read(ws, "story_ledger")["chapters"]["ch_0001"]
    assert len(ledger["facts"]) == 2
    turn = _read(ws, "40_annotations")["annotations"][-1]
    assert turn["speaker"] == "char_unknown" and turn["needs_review"]
    assert turn["display_name_override"] == "掌门" and not turn["speaker_can_anchor"]


@pytest.mark.parametrize(
    "org,role,old,new",
    [("秋山派", "掌门", "方文", "柳辛"), ("西岭帮", "帮主", "莫远", "余桦")],
)
@pytest.mark.parametrize("timeline", ["present", "imagined"])
def test_tenure_at_the_turn_controls_post_tags_and_staging_references(
    org, role, old, new, timeline
):
    doc, plans, cast, anns = _ledger_inputs(
        f"{org}{role}是{old}。\n“今日简报。”{role}说。\n{old}卸任。\n"
        f"{role}说：“中场。”\n{new}接任{org}{role}。\n{role}说：“请核对。”",
        EntityCharacter(id="first", display_name=old),
        EntityCharacter(id="next", display_name=new),
        EntityCharacter(id="role", display_name=role),
    )
    for i in (2, 4):
        plans.scenes[i].timeline = timeline
    turns = [a for a in anns.annotations if a.block_type == "dialogue"]
    for a in turns:
        a.speaker = "role"
        a.staging_events = [StageEvent(kind="look", subjects=["role"], anchors=["witness"])]
    for plan in plans.scenes:
        plan.cast_from_mentions = True
        plan.characters_present = ["role"]
    notes = [
        _appointment("p_000001", org, role, old, doc.paragraphs[0].text),
        StoryNote(
            paragraph_id="p_000003", kind="vacancy", subject=old, evidence=doc.paragraphs[2].text
        ),
        _appointment("p_000005", org, role, new, doc.paragraphs[4].text),
    ]
    project_story(doc, plans, cast, anns, notes, set(), set())
    expected = ["first", "role", "next"] if timeline == "present" else ["first"] * 3
    assert [a.speaker for a in turns] == expected
    assert [a.staging_events[0].subjects for a in turns] == [[cid] for cid in expected]
    assert [p.characters_present for p in plans.scenes[1::2]] == [[cid] for cid in expected]
    assert all(a.display_name_override == role for a in turns if a.speaker != "role")
    assert not cast.id_redirects and not any(c.aliases for c in cast.characters)


def test_office_cannot_replace_an_explicit_recipient_or_a_protected_event():
    doc, plans, cast, anns = _ledger_inputs(
        "秋山派掌门是方文。\n掌门对方文说：“请签字。”\n掌门说：“别急。”\n掌门说：“再见。”",
        EntityCharacter(id="a", display_name="方文"),
        EntityCharacter(id="role", display_name="掌门"),
    )
    conflict, manual, normal = [a for a in anns.annotations if a.block_type == "dialogue"]
    for a in (conflict, manual, normal):
        a.speaker = "role"
    conflict.target = "a"
    manual.staging_events = [StageEvent(kind="move", subjects=["role"])]
    notes = [
        _appointment("p_000001", "秋山派", "掌门", "方文", doc.paragraphs[0].text),
    ]
    project_story(doc, plans, cast, anns, notes, set(), {manual.segment_id})
    assert (conflict.speaker, conflict.target) == ("role", "a")
    assert manual.speaker == "role" and manual.staging_events[0].subjects == ["role"]
    assert normal.speaker == "a" and normal.display_name_override == "掌门"


def test_a_single_scene_keeps_each_tenure_and_unresolved_turn_in_its_inferred_cast():
    doc, plans, cast, anns = _ledger_inputs(
        "雁南盟盟主是商晴。\n盟主说：“开会。”\n商晴退位。\n盟主说：“稍等。”\n"
        "罗宁出任雁南盟盟主。\n盟主说：“继续。”",
        EntityCharacter(id="a", display_name="商晴"),
        EntityCharacter(id="b", display_name="罗宁"),
        EntityCharacter(id="role", display_name="盟主"),
    )
    scene = plans.scenes[0]
    scene.end_paragraph = plans.scenes[-1].end_paragraph
    scene.cast_from_mentions = True
    scene.characters_present = ["role"]
    plans.scenes = [scene]
    turns = [a for a in anns.annotations if a.block_type == "dialogue"]
    for turn in turns:
        turn.speaker = "role"
        turn.staging_events = [StageEvent(kind="look", subjects=["observer"], anchors=["role"])]
    notes = [
        _appointment("p_000001", "雁南盟", "盟主", "商晴", doc.paragraphs[0].text),
        StoryNote(
            paragraph_id="p_000003", kind="vacancy", subject="商晴", evidence=doc.paragraphs[2].text
        ),
        _appointment("p_000005", "雁南盟", "盟主", "罗宁", doc.paragraphs[4].text),
    ]
    project_story(doc, plans, cast, anns, notes, set(), set())
    assert [turn.speaker for turn in turns] == ["a", "role", "b"]
    assert [turn.staging_events[0].anchors for turn in turns] == [["a"], ["role"], ["b"]]
    assert sorted(scene.characters_present) == ["a", "b", "role"]


@pytest.mark.parametrize("second", ["", "江心寨寨主是文东。\n文东说：“好。”\n"])
@pytest.mark.parametrize("speech", ["“第一段，\n“第二段。”", "“第一段。”又说：“第二段。”"])
def test_continued_turns_use_the_same_office_evidence(tmp_path, second, speech):
    ws = _workspace(
        tmp_path,
        f"飞鸿寨寨主是黎平。\n黎平说：“请。”\n{second}寨主说：{speech}",
    )
    notes = [_appointment("p_000001", "飞鸿寨", "寨主", "黎平", "飞鸿寨寨主是黎平。")]
    if second:
        notes.append(_appointment("p_000003", "江心寨", "寨主", "文东", "江心寨寨主是文东。"))
    with _with_memories(*notes):
        assert build_workspace(ws)[1].ok
    rows = [a for a in _read(ws, "40_annotations")["annotations"] if a["block_type"] == "dialogue"]
    expected = "char_unknown" if second else rows[0]["speaker"]
    assert [r["speaker"] for r in rows[-2:]] == [expected, expected]
    assert all(r["needs_review"] == bool(second) for r in rows[-2:])
    assert all(r["display_name_override"] == "寨主" for r in rows[-2:])
    assert all(not r["speaker_can_anchor"] for r in rows[-2:])


def test_qualified_office_remains_usable_while_bare_title_is_ambiguous():
    doc, plans, cast, anns = _ledger_inputs(
        "飞鸿寨寨主是黎平。\n江心寨寨主是文东。\n寨主说：“一。”\n"
        "飞鸿寨寨主说：“二。”\n黎平卸任。\n寨主说：“三。”",
        EntityCharacter(id="a", display_name="黎平"),
        EntityCharacter(id="b", display_name="文东"),
        EntityCharacter(id="role", display_name="寨主"),
        EntityCharacter(id="full", display_name="飞鸿寨寨主"),
    )
    turns = [a for a in anns.annotations if a.block_type == "dialogue"]
    for turn, role in zip(turns, ("role", "full", "role"), strict=True):
        turn.speaker = role
    notes = [
        _appointment("p_000001", "飞鸿寨", "寨主", "黎平", doc.paragraphs[0].text),
        _appointment("p_000002", "江心寨", "寨主", "文东", doc.paragraphs[1].text),
        StoryNote(
            paragraph_id="p_000005", kind="vacancy", subject="黎平", evidence=doc.paragraphs[4].text
        ),
    ]
    project_story(doc, plans, cast, anns, notes, set(), set())
    assert [a.speaker for a in turns] == ["char_unknown", "a", "b"]
    assert [a.needs_review for a in turns] == [True, False, False]


@pytest.mark.parametrize("source", ["explicit_tag", "llm", "override"])
def test_multiple_holders_only_invalidate_the_unresolved_role(source):
    doc, plans, cast, anns = _ledger_inputs(
        "暮云帮帮主是吴越。\n朝露帮帮主是季宁。\n帮主说：“慢些。”\n帮主说：“来吧。”",
        EntityCharacter(id="east", display_name="吴越"),
        EntityCharacter(id="west", display_name="季宁"),
        EntityCharacter(id="office", display_name="帮主"),
    )
    first, second = [a for a in anns.annotations if a.block_type == "dialogue"]
    first.speaker, second.speaker = "office", "west"
    first.speaker_can_anchor = True
    first.evidence = second.evidence = source
    notes = [
        _appointment("p_000001", "暮云帮", "帮主", "吴越", doc.paragraphs[0].text),
        _appointment("p_000002", "朝露帮", "帮主", "季宁", doc.paragraphs[1].text),
    ]
    project_story(doc, plans, cast, anns, notes, set(), set())
    if source == "override":
        assert first.speaker == "office" and not first.needs_review
    else:
        assert first.speaker == "char_unknown" and first.needs_review
        assert not first.speaker_can_anchor and first.display_name_override == "帮主"
    assert second.speaker == "west" and not second.needs_review


def test_only_confirmed_world_notes_enter_shared_visit_context():
    text = "档案馆的阅览证仅限本人使用。"
    args = _two_speakers(text + "\n本城禁止外借旧档案。")
    note = StoryNote(paragraph_id="p_000001", kind="world", subject="阅览证", evidence=text)
    ledger = project_story(*args, [note], set(), set())
    assert ledger.visits["p_000002.s01"]["world"] == [text]
    rejected = project_story(*args, [note], {"p_000001.s01"}, set())
    assert not rejected.visits["p_000002.s01"]["world"]


def test_automatic_return_visit_is_player_specific_and_survives_offline_build(tmp_path):
    ws = _workspace(
        tmp_path,
        (
            "第一章\n本城入夜后禁止点灯。\n阿禾决定找回失踪的渡船。\n阿禾说：“先在渡口歇一晚。”\n"
            "次日，岸边多了一截红绳。\n第二章\n阿禾说：“今晚还在这里等。”\n次日，渡船回来了。"
        ),
    )
    contexts = []

    def complete(prompt, model, **kwargs):
        (row,) = json.loads(prompt.user.split("<candidates>")[1].split("</candidates>")[0])
        assert kwargs["sampling"].temperature > 0
        contexts.append(row)
        visit = dict(
            character_id="char_ahe",
            location_id=row["location_id"],
            label="听风",
            dialogue=["那枚旧铜铃" if len(contexts) == 1 else "它又响了。"],
        )
        proposal = {"anchor": row["anchor"], "visits": [visit]}
        if len(contexts) == 2:
            proposal["returning_character_id"] = "char_ahe"
        return SimpleNamespace(parsed=model(windows=[proposal]))

    planner = performance.plan_automatic_exploration

    def generate(*args, **kwargs):
        kwargs["llm"] = SimpleNamespace(complete=complete)
        return planner(*args, **kwargs)

    with (
        _with_memories(
            StoryNote(
                paragraph_id="p_000002",
                kind="world",
                subject="点灯",
                evidence="本城入夜后禁止点灯。",
            ),
            StoryNote(
                paragraph_id="p_000003",
                kind="goal",
                subject="阿禾",
                evidence="阿禾决定找回失踪的渡船。",
            ),
        ),
        patch.object(performance, "plan_automatic_exploration", generate),
        patch.object(runner, "direct_scenes", wraps=runner.direct_scenes) as direct,
    ):
        pack, report = build_workspace(ws, auto_exploration=True)
    assert report.ok and len(contexts) == 2
    first, second = contexts
    assert not first.get("previous_visits")
    assert "本城入夜后禁止点灯。" in second["memory"]
    assert "阿禾决定找回失踪的渡船。" in second["memory"]
    assert "p_000001" not in direct.call_args.kwargs["story_context"]
    prior = second["previous_visits"]["char_ahe"]
    assert prior["dialogue"] == ["那枚旧铜铃"]
    assert "铜铃" not in str(_read(ws, "story_ledger"))
    assert "铜铃" not in str(direct.call_args.kwargs["story_context"])
    rebuilt, report = build_workspace(ws, from_stage="s8_assemble")
    assert report.ok and rebuilt.scenes.keys() == pack.scenes.keys()
    conditional, direct_edge = rebuilt.scenes["sc_0003"].next
    assert direct_edge.to == "sc_0004"
    assert not evaluate_condition(conditional.condition, {})
    assert evaluate_condition(conditional.condition, {f"seen_{prior['id']}": True})


def test_literal_callback_uses_prior_exchange_without_making_it_a_fact(tmp_path):
    source = Path(__file__).parents[3] / "eval/dialogue_cases/webnovel/summer_league/source.txt"
    ws = _workspace(tmp_path, source.read_text("utf-8"))
    with patch.object(runner, "direct_scenes", wraps=runner.direct_scenes) as direct:
        assert build_workspace(ws)[1].ok
    keys = [s["scene_key"] for s in _read(ws, "30_scenes")["scenes"]]
    lines = direct.call_args.kwargs["story_context"]
    assert "两千" in str(lines[keys[-1]]) and "两顿" in str(lines[keys[-1]])
    assert "两顿" not in str(lines.get(keys[-2]))
    chapters = _read(ws, "story_ledger")["chapters"]
    assert all("两顿" not in str(c["facts"]) for c in chapters.values())
    assert chapters["ch_0004"]["callbacks"][keys[-1]][0]["scene"] == keys[-2]
    with patch.object(runner, "direct_scenes", wraps=runner.direct_scenes) as direct:
        ws.source_file.write_text(source.read_text("utf-8").replace("两顿。", "三顿。"), "utf-8")
        assert build_workspace(ws)[1].ok
    assert keys[-1] in direct.call_args.kwargs["only_scenes"]
    assert "两千" not in str(direct.call_args.kwargs["story_context"].get(keys[-1]))


@pytest.mark.parametrize("alias,name", [("飞絮", "唐佩"), ("银雀", "闻洛")])
@pytest.mark.parametrize(
    "reveal", ["exact", "legacy", "flashback", "suppressed", "gap", "missing", "unknown"]
)
def test_cover_profiles_wait_for_an_attested_mainline_reveal(alias, name, reveal):
    person = EntityCharacter(
        id="a",
        display_name=name,
        aliases=[alias, "远帆"],
        default_anonymous_label=alias,
    )
    doc, plans, cast, anns = _ledger_inputs(
        f"第一章\n{alias}说：“到了。”\n第二章\n{alias}留下记录。\n"
        f"第三章\n名册上写着{name}。\n第四章\n{name}重返会场。",
        person,
    )
    first, before, at, after = plans.scenes
    anchor = next(s.id for s in doc.segments if s.paragraph_id == at.start_paragraph)
    if reveal != "unknown":
        person.first_named_paragraph = at.start_paragraph
        if reveal != "legacy":
            person.first_named_segment_id = "missing" if reveal == "missing" else anchor
    if reveal == "flashback":
        at.timeline = "flashback"
    if reveal == "gap":
        plans.scenes.remove(before)
    suppressed = {anchor} if reveal == "suppressed" else set()
    candidate = RawCharacterCandidate(
        name=alias,
        aliases=["远帆"],
        mention_paragraphs=[first.start_paragraph],
        persona=f"{name}的旧档",
        habits=["握拳"],
        default_expression="sad",
    )
    ledger = project_story(doc, plans, cast, anns, [], suppressed, set(), [candidate])
    for scene in (first, before, at):
        assert not ledger.traits.get(scene.scene_key)
    if reveal in ("exact", "legacy"):
        assert ledger.profiles["a"] == [
            {
                "through": anchor,
                "aliases": [alias],
                "persona": candidate.persona,
                "habits": candidate.habits,
                "default_expression": "sad",
            }
        ]
        assert ledger.traits[after.scene_key]["a"]["persona"] == candidate.persona
    else:
        assert not ledger.profiles
        assert not ledger.traits[after.scene_key]


def test_deferred_candidate_cannot_overwrite_later_traits_or_publish_a_nested_alias():
    person = EntityCharacter(
        id="a", display_name="何元", aliases=["洛云山", "洛云"], default_anonymous_label="洛云山"
    )
    doc, plans, cast, anns = _ledger_inputs(
        "第一章\n洛云山报到。\n第二章\n何元公布了身份。\n第三章\n何元离场。", person
    )
    early, public, late = plans.scenes
    person.first_named_segment_id = doc.segments[3].id
    old = RawCharacterCandidate(
        name="洛云山",
        aliases=["洛云"],
        persona="旧档",
        habits=["轻声"],
        mention_paragraphs=[early.start_paragraph],
    )
    new = RawCharacterCandidate(
        name="何元", persona="近况", mention_paragraphs=[public.start_paragraph]
    )
    ledger = project_story(doc, plans, cast, anns, [], set(), set(), [new, old])
    assert not ledger.traits[public.scene_key]
    assert ledger.traits[late.scene_key]["a"] == {
        "persona": "近况",
        "habits": ["轻声"],
        "default_expression": "neutral",
    }
    assert len(ledger.profiles["a"]) == 1
    assert ledger.profiles["a"][0]["aliases"] == ["洛云山"]


@pytest.mark.parametrize("cover,name", [("飞絮", "唐佩"), ("银雀", "闻洛")])
def test_cover_and_profile_unlock_at_the_same_reading_boundary_on_rebuild(tmp_path, cover, name):
    text = (
        f"第一章\n{cover}说：“早。”\n第二章\n{cover}说：“午安。”\n"
        f"第三章\n{cover}说：“我叫{name}。”\n第四章\n{name}说：“晚安。”"
    )
    ws = _workspace(tmp_path, text)
    doc = ingest_text(text)
    raw = extract_entities(doc, llm=None)
    raw.characters = [
        RawCharacterCandidate(
            name=label,
            mention_count=1,
            mention_paragraphs=[chapter.paragraph_ids[-1]],
        )
        for chapter, label in zip(doc.chapters, (cover, cover, name, name), strict=True)
    ]
    raw.characters[0].persona = f"{name}的旧档"
    raw.characters[0].default_expression = "sad"
    with patch.object(runner, "extract_entities", return_value=raw) as extract:
        first = build_workspace(ws)
        cached = build_workspace(ws)
        extract.assert_called_once()
    for pack, report in (first, cached):
        assert report.ok
        owner = next(c for c in pack.characters if c.display_name == name)
        turns = [b for sc in pack.scenes.values() for b in sc.blocks if b.type == "dialogue"]
        assert {b.speaker for b in turns} == {owner.id}
        assert [b.display_name_override for b in turns] == [cover, cover, cover, None]
        assert [b.expression for b in turns] == ["neutral", "neutral", "neutral", "sad"]
        (profile,) = owner.extensions["n2s.profiles"]
        assert profile["through"] == owner.first_named_segment_id == doc.segments[-4].id
        assert profile["persona"] == raw.characters[0].persona


def test_prior_profiles_reach_director_and_codex_in_source_order(tmp_path):
    ws = _workspace(
        tmp_path, "第一章\n沈舟说：“出发！”\n第二章\n沈舟说：“停。”\n第三章\n沈舟说：“回来。”"
    )

    def candidates(*args, **kwargs):
        traits = iter(
            [
                dict(persona="爽朗"),
                dict(persona="沉默寡言", habits=["说话前先低头"], default_expression="sad"),
                {},
            ]
        )

        def extract(prompt, model, **kwargs):
            return SimpleNamespace(parsed=model(characters=[dict(name="沈舟", **next(traits))]))

        kwargs["llm"] = SimpleNamespace(complete=extract)
        return extract_entities(*args, **kwargs)

    prompts = []

    def complete(**kwargs):
        prompts.append(kwargs["prompt"].user)
        return SimpleNamespace(value=LLMDirectionResponse())

    def direct(*args, **kwargs):
        kwargs["llm"] = SimpleNamespace(complete_structured=complete)
        return original(*args, **kwargs)

    original = runner.direct_scenes
    with (
        patch.object(runner, "extract_entities", candidates),
        patch.object(runner, "direct_scenes", direct),
    ):
        pack, report = build_workspace(ws)
    assert report.ok
    assert "爽朗" not in prompts[0] and "沉默寡言" not in prompts[0]
    assert "爽朗" in prompts[1] and "说话前先低头" not in prompts[1]
    assert "沉默寡言" in prompts[2] and "说话前先低头" in prompts[2]
    person = next(c for c in pack.characters if c.display_name == "沈舟")
    profiles = person.extensions["n2s.profiles"]
    assert [p["persona"] for p in profiles] == ["爽朗", "沉默寡言"]
    assert profiles[0]["through"] == "p_000002.s02" and not profiles[0].get("habits")
    assert [
        b.expression for sc in pack.scenes.values() for b in sc.blocks if b.type == "dialogue"
    ] == ["neutral", "neutral", "sad"]
    atomic_write_json(
        ws.overrides_path,
        {
            "entries": [
                {
                    "id": "manual",
                    "op": "set_character_field",
                    "target": person.id,
                    "field": "persona",
                    "value": "工坊指定口吻",
                }
            ]
        },
    )
    prompts.clear()
    with patch.object(runner, "direct_scenes", direct):
        assert build_workspace(ws)[1].ok
    assert prompts and all("工坊指定口吻" in p and "沉默寡言" not in p for p in prompts)


def test_private_input_is_isolated_and_gated_even_without_model_marker():
    ctx = dict(
        anchor="p_000004.s01",
        anchor_sha256="hash",
        next_paragraph_id="p_000005",
        location_id="loc_a",
        characters=[{"id": "a"}, {"id": "b"}],
        after="次日，他才得知真相。",
        memory=["旁白透露的秘密"],
        previous_visits={"a": {"id": "visit_first", "dialogue": ["仅在上次拜访中说过"]}},
    )
    public, private = _visit_requests(ctx, {"goals": {"a": ["本人的目标"]}})
    assert "仅在上次" not in str(public) and "本人的目标" not in str(public)
    assert "本人的目标" in str(private)
    assert "真相" not in str(private) and "旁白" not in str(private)
    visit = ProposedVisit(
        character_id="a", location_id="loc_a", label="再问", dialogue=["上次说过了。"]
    )
    assert _validated_window(private, [visit]).visits[0].after_visit == "visit_first"
    assert _validated_window(public, [visit]) is None
    assert _validated_window(private, [visit], returning="b") is None


def test_exchange_survives_alternative_attribution_but_not_intervening_narration():
    text = (
        "第一章\n江宁说：“明天见。”\n林悦低声问：“明天几点来接你？”\n"
        "第二章\n江宁说：“就在这里。”\n林悦说：“好的。”"
    )
    ledger = project_story(*_two_speakers(text), [], set(), set())
    assert ledger.chapters["ch_0002"]["prior_dialogue"] == {"p_000004": "p_000003.s02"}
    other = text.replace("低声问", "等了一会儿，林悦低声问")
    interrupted = project_story(*_two_speakers(other), [], set(), set())
    assert "prior_dialogue" not in interrupted.chapters["ch_0002"]


def test_previous_exchange_requires_same_pair_and_unbroken_history(tmp_path):
    ws = _workspace(
        tmp_path,
        "第一章\n沈舟说：“明天见。”\n陆平说：“明早我来送你去车站。”\n"
        "第二章\n落了场雪。\n第三章\n沈舟说：“你来了。”\n陆平说：“走吧。”",
    )
    assert build_workspace(ws)[1].ok
    last = _read(ws, "story_ledger")["chapters"]["ch_0003"]
    assert last["prior_dialogue"] == {"p_000006": "p_000003.s02"}
    assert not last["relations"]
    assert build_workspace(ws, selected_chapters=["ch_0001", "ch_0003"])[1].ok
    assert "prior_dialogue" not in _read(ws, "story_ledger")["chapters"]["ch_0003"]
    ws.source_file.write_text(
        ws.source_file.read_text("utf-8").replace("陆平说：“走", "叶安说：“走"), "utf-8"
    )
    assert build_workspace(ws)[1].ok
    assert "prior_dialogue" not in _read(ws, "story_ledger")["chapters"]["ch_0003"]


def test_echo_reuses_actual_track_and_prop_without_overwriting_direction(tmp_path):
    ws = _workspace(
        tmp_path,
        "第一章\n沈舟拿出一只漆黑的八音盒。\n沈舟说：“请收下。”\n"
        "第二章\n天亮了。\n第三章\n沈舟接过那只漆黑的八音盒。\n沈舟说：“谢谢。”",
    )
    original = runner.direct_scenes

    def direct(*args, **kwargs):
        result = original(*args, **kwargs)
        first, _, last = result.scenes
        first.music_tag = last.music_tag = "warm_slow"
        first.music_asset = "bgm.warm_slow.v2"
        for scene, sid, name in (
            (first, "p_000002.s01", "box"),
            (last, "p_000007.s01", "music_box"),
        ):
            scene.item_popups = [
                DirectedItemPopupIntent(
                    at_segment=sid, item_id=name, label="八音盒", prompt_hint=name
                )
            ]
        return result

    with patch.object(runner, "direct_scenes", direct):
        pack, report = build_workspace(ws)
    assert report.ok
    blocks = pack.scenes["sc_0003"].blocks
    assert any(getattr(b, "asset", None) == "bgm.warm_slow.v2" for b in blocks)
    assert any(getattr(b, "asset", None) == "item.box" for b in blocks)
    assert _read(ws, "60_direction.raw")["scenes"][-1]["item_popups"][0]["item_id"] == "music_box"
    atomic_write_json(
        ws.overrides_path,
        {
            "entries": [
                {
                    "id": "manual",
                    "op": "set_asset",
                    "field": "music",
                    "anchor": {"scene_start": "p_000006"},
                    "value": "bgm.tense",
                },
            ]
        },
    )
    edited, report = build_workspace(ws)
    assert report.ok
    assert any(getattr(b, "asset", None) == "bgm.tense" for b in edited.scenes["sc_0003"].blocks)
