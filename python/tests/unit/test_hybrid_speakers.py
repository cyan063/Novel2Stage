"""Hybrid cast and attribution tests. All endpoints are synthetic and offline."""

import json
from types import SimpleNamespace

import httpx
import pytest

from n2s.core.models_internal import (
    EntitiesRawDocument,
    Issue,
    RawCharacterCandidate,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.core.vocab import load_vocab
from n2s.ingest import ingest, ingest_text
from n2s.ingest.cues import extract_attribution_cues
from n2s.llm import ContextOverflow, LLMClient, LLMEndpoint, LLMTransportError
from n2s.pipeline import runner
from n2s.pipeline.steps.entities import _limit_single_source_cues
from n2s.stages.ai import s4_speakers
from n2s.stages.ai.cast_refs import CharacterRefs
from n2s.stages.ai.dialogue import read_speakers
from n2s.stages.ai.s1_entities import S1Config, extract_entities
from n2s.stages.ai.s2_merge import merge_entities
from n2s.stages.ai.s3_scenes import plan_scenes
from n2s.stages.ai.s4_annotate import refresh_reused_annotations
from n2s.stages.ai.s4_context import annotation_scope
from n2s.stages.ai.s4_speakers import S4Config, lock_quotes
from n2s.stages.ai.speaker_evidence import _directed_reply
from n2s.stages.ai.speaker_models import SpeakerReading
from n2s.stages.ai.speaker_review import _reread_turn


def _client(*answers):
    replies = iter(answers)
    endpoint = LLMEndpoint(
        name="test", model="mock", locality="local", base_url="https://test.invalid/v1"
    )

    def serve(request):
        payload = json.dumps(next(replies), ensure_ascii=False)
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    return LLMClient(endpoint, transport=httpx.MockTransport(serve))


def _extract(text, *answers):
    issues = []
    with _client(*answers) as client:
        raw = extract_entities(ingest_text(text), client, issues=issues)
        assert client.requests == len(answers)
    assert not issues
    return {c.name: c for c in raw.characters}


@pytest.mark.parametrize(
    "bad", [{"name": "莫陵"}, {"characters": [], "people": []}, {"locations": []}]
)
def test_missing_or_competing_cast_fields_are_repaired_instead_of_silently_dropping_roles(bad):
    result = _extract("莫陵站在桥头。", bad, {"people": [{"name": "莫陵"}, {"name": "无中生有"}]})
    assert set(result) == {"莫陵"}


def test_model_cast_does_not_turn_repeated_reporting_fragments_into_speakers():
    text = "沈舟拿起书，放下道：“开门。”\n陆宁看完信，放下道：“关门。”"
    names = {"沈舟", "陆宁"}
    raw = _extract(text, {"characters": [{"name": n} for n in sorted(names)]})
    assert set(raw) == names and not any(c.aliases for c in raw.values())
    doc = ingest_text(text)
    table = merge_entities(EntitiesRawDocument(characters=list(raw.values())), doc)
    extract_attribution_cues(doc.segments, known_names=list(raw))
    scope = annotation_scope(doc, None, None, None, None, None)
    readings, fixed = s4_speakers._Conversation(
        scope, CharacterRefs(table.characters, doc.paragraphs, doc.segments), {}
    ).initial_readings({s.id for s in doc.segments if s.kind == "quote"}, {}, {}, strong_only=True)
    assert len(readings) == 2 and not fixed
    assert all(not r.speaker_id for r in readings.values())


@pytest.mark.parametrize("mode", ["live", "replay", "single"])
def test_truncated_entity_chunks_retry_only_smaller_paragraph_groups(mode):
    doc = ingest_text(
        "\n".join(name + "坐" * 990 + "。" for name in ("莫陵", "林舟", "陈江", "白沙"))
    )
    calls = []

    class Extractor:
        def has_cached_response(self, prompt, sampling):
            return True

        def complete(self, prompt, output_model, sampling):
            names = [p.text[:2] for p in doc.paragraphs if p.text in str(prompt)]
            calls.append(names)
            if len(names) > 1 or (mode == "single" and names == ["林舟"]):
                if mode == "replay":
                    raise LLMTransportError("cache miss")
                raise ContextOverflow("output limit")
            return SimpleNamespace(parsed=output_model(characters=[{"name": names[0]}]))

    llm = Extractor()
    llm.mode = mode
    issues = []
    progress = []
    raw = extract_entities(
        doc, llm, issues=issues, on_progress=lambda done, total: progress.append((done, total))
    )
    assert progress == [(i, 4) for i in range(5)]
    names = [p.text[:2] for p in doc.paragraphs]
    assert calls == [names, *[[n] for n in names]]
    assert [c.name for c in raw.characters] == [n for n in names if mode != "single" or n != "林舟"]
    assert [i.location for i in issues] == ([doc.paragraphs[1].id] if mode == "single" else [])


@pytest.mark.parametrize("failed", [0, 1, None])
def test_only_uncovered_paragraphs_use_fallback_even_when_the_model_returns_no_people(failed):
    doc = ingest_text("掌柜道：“早。”\n伙计道：“晚。”\n船夫道：“好。”")

    class Extractor:
        calls = 0

        def complete(self, prompt, output_model, sampling):
            self.calls += 1
            if self.calls - 1 == failed:
                raise LLMTransportError("unavailable")
            return SimpleNamespace(parsed=output_model(characters=[]))

    issues = []
    llm = Extractor()
    progress = []
    raw = extract_entities(
        doc,
        llm,
        S1Config(chunk_chars=16),
        work_title="伙计",
        issues=issues,
        on_progress=lambda done, total: progress.append((done, total)),
    )
    assert progress == [(0, 3), (2, 3), (3, 3)]
    assert llm.calls == 2
    assert [i.code for i in issues] == ([] if failed is None else ["S1_CHUNK_FALLBACK"])
    assert {c.name for c in raw.characters} == {0: {"掌柜"}, 1: {"船夫"}, None: set()}[failed]
    assert {c.name for c in extract_entities(doc).characters} == {"掌柜", "伙计", "船夫"}


def test_empty_model_cast_keeps_explicit_introductions_and_grants():
    text = "“我叫林清。”\n青衣客说：“在。”\n青衣客改名为清尘。\n清尘说：“走吧。”"
    raw = _extract(text, {"characters": []})
    assert {"林清", "清尘", "青衣客"} == set(raw)


def test_model_omissions_keep_a_configured_speaker_but_not_a_guessed_one():
    doc = ingest_text("阿尔维斯说：\n“先走。”\n伙计答道：“好。”", known_names=["阿尔维斯"])
    with _client({"characters": []}) as client:
        raw = extract_entities(doc, client)
    assert [(c.name, c.mention_paragraphs) for c in raw.characters] == [
        ("阿尔维斯", [doc.paragraphs[0].id])
    ]


def test_s1_shares_only_prior_signatures_present_in_the_current_window():
    doc = ingest_text("柳静说：“稍候。”\n秦越在旁边等柳静。\n秦越说：“到了。”")
    prompts = []

    class Extractor:
        def complete(self, prompt, output_model, sampling):
            prompts.append(prompt.user)
            return SimpleNamespace(parsed=output_model(characters=[{"name": "柳静"}]))

    raw = extract_entities(doc, Extractor(), S1Config(chunk_chars=1))
    first, second, third = prompts
    assert "前文署名" not in first and "秦越" not in first
    assert "前文署名" in second and "柳静（p_000001）" in second and "p_000003" not in second
    assert "柳静" not in third
    assert [r.mention_paragraphs for r in raw.characters] == [["p_000001"], ["p_000002"]]


def test_partial_fallback_cannot_borrow_a_model_covered_signature():
    doc = ingest_text("“先走。”阿尔维斯说。\n阿尔维斯问：“到家了吗？”")

    class Extractor:
        def complete(self, prompt, output_model, sampling):
            if "先走" in prompt.user:
                raise LLMTransportError("unavailable")
            return SimpleNamespace(parsed=output_model(characters=[]))

    raw = extract_entities(doc, Extractor(), S1Config(chunk_chars=1))
    assert not raw.characters


def test_model_append_does_not_reopen_signatures_on_the_combined_text(tmp_path):
    path = tmp_path / "serial.txt"
    path.write_text(
        "第一章\n“先走。”阿尔维斯说。\n第二章\n阿尔维斯问：“到家了吗？”", encoding="utf-8"
    )
    ws = runner.init_workspace(path, tmp_path / "serial.n2s", encoding="utf-8")
    digest = ingest(ws.source_file).normalized_sha256
    runner.build_chapter_selection(ws, ["ch_0001"], expected_source_sha256=digest)
    with _client({"characters": []}) as client:
        runner.build_workspace(ws, selected_chapters=["ch_0002"], llm=client, to_stage="s2")
        assert client.requests == 1
    raw = ws.artifacts_dir / "10_entities_raw.json"
    assert not EntitiesRawDocument.model_validate_json(raw.read_bytes()).characters
    runner.build_workspace(ws, selected_chapters=["ch_0002"], replay_semantics=True, to_stage="s2")
    assert not EntitiesRawDocument.model_validate_json(raw.read_bytes()).characters


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        ("一阵风吹来。\n老人又问", "看船的老人"),
        ("另一位老人走过来。\n老人又问", None),
        ("陶宁说：“快点。”\n老人又问", "老人"),
        ("老人问", "老人"),
        ("第二章 远行\n老人又问", "老人"),
    ],
)
def test_only_a_verified_continuing_speaker_reuses_a_longer_description(other, expected):
    text = f"看船的老人答道：“不收钱。”\n{other}：“要渡江么？”"
    raw = _extract(text, *[{"characters": [{"name": "看船的老人"}]}] * (1 + ("第二章" in other)))
    assert set(raw) == {"看船的老人"} and not raw["看船的老人"].aliases
    doc = ingest_text(text)
    table = merge_entities(EntitiesRawDocument(characters=list(raw.values())), doc)
    extract_attribution_cues(doc.segments, known_names=list(raw))
    turn = doc.segments[-1]
    scope = annotation_scope(doc, None, None, {turn.id}, None, None)
    reader = _Unlisted(turn, "老人", doc.segments[-2].text, turn.paragraph_id)
    locked, refs = lock_quotes(scope, table, S4Config(), reader, None, [])
    if expected:
        assert locked[turn.id].speaker == refs.unique(expected) == table.id_registry[expected]
    else:
        assert locked[turn.id].speaker == "char_unknown" and locked[turn.id].needs_review
        assert "老人" not in table.id_registry


class _Unlisted:
    def __init__(self, turn, name, evidence, pid):
        self.item = dict(
            segment_id=turn.id,
            role="spoken",
            speaker_id=None,
            unlisted_speaker=name,
            evidence=evidence,
            evidence_paragraph=pid,
        )

    def complete_structured(self, *, stage, output_model, **kwargs):
        assert stage == "s4_speakers"
        return SimpleNamespace(value=output_model(items=[self.item]))


@pytest.mark.parametrize("evidence", ["伙计问：", "伙计问：\n“怎么了？”"])
def test_new_speaker_can_be_signed_across_paragraphs(evidence):
    doc = ingest_text("伙计问：\n“怎么了？”")
    table = merge_entities(EntitiesRawDocument(), doc)
    turn = doc.segments[-1]
    pid = doc.paragraphs[0].id
    reader = _Unlisted(turn, "伙计", evidence, pid)
    issues = []
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, refs = lock_quotes(scope, table, S4Config(), reader, None, issues)
    cid = refs.unique("伙计")
    assert not issues and cid and locked[turn.id].speaker == cid
    assert refs.characters[cid].mention_paragraphs == [pid]


def test_recovered_speaker_keeps_the_registered_id_and_only_anchors_the_split_quote():
    doc = ingest_text("驿丞说：“第一段，\n“第二段。”")
    table = merge_entities(EntitiesRawDocument(), doc, existing_registry={"驿丞": "char_saved"})
    tag, head, tail = doc.segments
    scope = annotation_scope(doc, None, None, None, None, None)
    reader = _Unlisted(head, "驿丞", tag.text, head.paragraph_id)
    locked, _ = lock_quotes(scope, table, S4Config(), reader, None, [])
    assert locked[head.id].speaker == locked[tail.id].speaker == "char_saved"
    assert locked[tail.id].speaker_anchor == head.id and not locked[tail.id].speaker_can_anchor


@pytest.mark.parametrize("middle", ["", "第二章\n夜深了。\n第三章\n"])
def test_recovered_titles_follow_the_same_chapter_boundaries_as_listed_roles(middle, monkeypatch):
    doc = ingest_text(f"第一章\n侍卫说：“站住。”\n{middle}侍卫道：“进去。”")
    table = merge_entities(EntitiesRawDocument(), doc)
    turns = [s for s in doc.segments if s.kind == "quote"]

    def infer(*args):
        for turn in turns:
            tag = next(
                s for s in doc.segments if s.id == turn.attribution_cues[0].narration_segment_id
            )
            reading = SpeakerReading(**_Unlisted(turn, "侍卫", tag.text, tag.paragraph_id).item)
            yield [turn], {turn.id: reading}, []

    monkeypatch.setattr(s4_speakers._Conversation, "infer", infer)
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, refs = lock_quotes(scope, table, S4Config(), object(), None, [])
    ids = {locked[turn.id].speaker for turn in turns}
    assert len(ids) == (2 if middle else 1)
    assert ids == refs.names["侍卫"]
    assert ids <= set(table.id_registry.values())


@pytest.mark.parametrize("group,conflict", [("南站", True), ("北站", False), ("西站", False)])
def test_only_independent_group_evidence_reopens_a_shared_signature(group, conflict):
    doc = ingest_text("北站的领队方涛到达。\n南站的领队董云入席。\n方涛点头，领队说：“现在开始。”")
    roles = [dict(name="领队", group=g) for g in ("北站", group)]
    with _client(dict(characters=[*roles, dict(name="方涛"), dict(name="董云")])) as client:
        table = merge_entities(extract_entities(doc, client), doc)
    extract_attribution_cues(doc.segments, known_names=["领队", "方涛", "董云"])
    tag, turn = doc.segments[-2:]
    scope = annotation_scope(doc, None, None, None, None, None)
    cid = table.id_registry["方涛"]
    row = dict(segment_id=turn.id, role="spoken", speaker_id=cid)
    item = dict(
        row, turn_basis="explicit_cue", evidence=tag.text, evidence_paragraph=turn.paragraph_id
    )
    check = dict(row, basis="attribution", paragraphs=[turn.paragraph_id])
    with _client(dict(items=[item]), dict(items=[check])) as client:
        locked, refs = lock_quotes(scope, table, S4Config(), client, None, [])
        assert bool(client.requests) == conflict
    assert (refs.unique("领队") is None) == conflict
    assert locked[turn.id].speaker == (cid if conflict else table.id_registry["领队"])
    assert not locked[turn.id].needs_review


@pytest.mark.parametrize("listed", [True, False])
def test_speaker_recovery_cannot_promote_an_ambiguous_label(listed):
    doc = ingest_text("两位领队都落座了。\n领队说：“现在开始。”")
    table = merge_entities(_raw(doc, "领队") if listed else EntitiesRawDocument(), doc)
    tag, turn = doc.segments[-2:]
    scope = annotation_scope(doc, None, None, None, None, None)
    row = _Unlisted(turn, "领队", tag.text, turn.paragraph_id).item
    with _client(dict(items=[row])) as client:
        locked, refs = lock_quotes(scope, table, S4Config(review_threshold=0), client, None, [])
        assert client.requests == 1
    assert refs.unique("领队") is None
    assert locked[turn.id].speaker == "char_unknown"
    assert locked[turn.id].needs_review and not locked[turn.id].speaker_can_anchor


@pytest.mark.parametrize("old_card", [True, False])
def test_a_model_can_supply_the_earlier_signature_as_an_anonymous_label(old_card):
    doc = ingest_text("孟七说：“收好。”\n孟七公布了本名。“我叫邵云。”\n邵云说：“明白。”")
    roles = [dict(name="邵云", default_anonymous_label="孟七", first_named_quote="我叫邵云。")]
    if old_card:
        roles.append(dict(name="孟七"))
    with _client(dict(characters=roles)) as client:
        raw = extract_entities(doc, client)
    table = merge_entities(raw, doc)
    refs = CharacterRefs(table.characters, doc.paragraphs, doc.segments)
    owner = refs.unique("邵云")
    assert owner and refs.unique("孟七") == owner
    assert refs.characters[owner].first_named_segment_id == doc.segments[3].id
    extract_attribution_cues(doc.segments, known_names=list(refs.names))
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = lock_quotes(scope, table, S4Config(), None, None, [])
    assert [a.speaker for a in locked.values()] == [owner] * 3
    assert locked[doc.segments[1].id].display_name_override == "孟七"


@pytest.mark.parametrize("other", ["南站的领队是董云。", "南站的领队是方涛。"])
def test_one_alias_claim_does_not_outweigh_competing_appointments(other):
    doc = ingest_text(f"北站的领队是方涛。\n{other}\n领队说：“现在开始。”")
    roles = [dict(name="方涛", aliases=["领队"]), dict(name="董云")]
    with _client(dict(characters=roles)) as client:
        table = merge_entities(extract_entities(doc, client), doc)
    extract_attribution_cues(doc.segments, known_names=["领队", "方涛", "董云"])
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = lock_quotes(scope, table, S4Config(), None, None, [])
    ann = locked[doc.segments[-1].id]
    if "董云" in other:
        assert ann.speaker == "char_unknown" and ann.needs_review
    else:
        assert ann.speaker == table.id_registry["方涛"] and not ann.needs_review


@pytest.mark.parametrize("listed", [True, False])
@pytest.mark.parametrize(
    "role,first,second,interaction",
    [("领队", "方涛", "董云", "领队与方涛握手。"), ("代表", "肖兰", "周泉", "肖兰迎向代表。")],
)
def test_excluding_a_global_alias_does_not_erase_a_conflicting_holder(
    role, first, second, interaction, listed
):
    doc = ingest_text(
        f"北站的{role}{first}到达。\n南站的{role}{second}入席。\n{interaction}\n"
        f"{role}说：“现在开始。”\n{second}说：“好。”"
    )
    roles = [
        dict(name=first, group="北站", aliases=[role]),
        dict(name=second, group="南站", aliases=[role]),
    ]
    if listed:
        roles.append(dict(name=role, group="北站"))
    with _client(dict(characters=roles)) as client:
        table = merge_entities(extract_entities(doc, client), doc)
    extract_attribution_cues(doc.segments, known_names=[role, first, second])
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, refs = lock_quotes(scope, table, S4Config(), None, None, [])
    ambiguous, signed = locked.values()
    assert refs.unique(role) is None
    assert ambiguous.speaker == "char_unknown" and ambiguous.needs_review
    assert not ambiguous.speaker_can_anchor and ambiguous.display_name_override == role
    assert signed.speaker == table.id_registry[second] and not signed.needs_review


def test_disputed_titles_follow_their_owners_through_name_normalization():
    doc = ingest_text(
        "方涛与董云都在。\n北站的领队方涛先生递来名单。\n南站的领队董云先生随后抵达。\n"
        "领队说：“开会。”"
    )
    raw = _raw(doc, "方涛", "董云", "方涛先生", "董云先生")
    for candidate in raw.characters[2:]:
        candidate.aliases = ["领队"]
    table = merge_entities(raw, doc)
    refs = CharacterRefs(table.characters, doc.paragraphs)
    assert refs.unique("方涛先生") == table.id_registry["方涛"]
    assert refs.unique("董云先生") == table.id_registry["董云"]
    assert refs.names["领队"] == set()
    assert any(d.needs_review for d in table.merge_decisions)


@pytest.mark.parametrize(
    ("text", "label", "presence", "expected"),
    [
        ("陆岚说：“请进。”", "？？？", "on_stage", None),
        ("“请进。”陆岚说。", "？？？", "on_stage", "？？？"),
        ("陆岚说：“请进。”", "？？？", "silhouette", "？？？"),
        ("陆岚说：“请进。”", "领队", "on_stage", "领队"),
    ],
)
def test_replay_expires_only_automatic_masks_after_the_reveal(text, label, presence, expected):
    doc = ingest_text(text)
    table = merge_entities(_raw(doc, "陆岚"), doc)
    turn = next(s for s in doc.segments if s.kind == "quote")
    row = SegmentAnnotation(
        segment_id=turn.id,
        block_type="dialogue",
        speaker=table.id_registry["陆岚"],
        evidence="grounded_exchange",
        presence=presence,
        display_name_override=label,
    )
    rows = SceneAnnotationsDocument(annotations=[row])
    wanted = row.model_copy(update={"display_name_override": expected})
    plans = plan_scenes(doc, table)
    refresh_reused_annotations(doc, table, plans, rows, set(), False, load_vocab())
    assert rows.annotations == [wanted]


def test_replaying_an_old_title_drops_only_the_disputed_speaker():
    doc = ingest_text(
        "北站的代表肖兰到达。\n南站的代表周泉入席。\n肖兰迎向代表。\n"
        "代表说：“到齐了。”\n周泉说：“好。”"
    )
    raw = _raw(doc, "肖兰", "周泉", "代表")
    for candidate in raw.characters[:2]:
        candidate.aliases = ["代表"]
    table = merge_entities(raw, doc)
    extract_attribution_cues(doc.segments, known_names=["肖兰", "周泉", "代表"])
    plans = plan_scenes(doc, table)
    previous = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id,
                block_type="dialogue",
                speaker=table.id_registry[name],
                evidence="explicit_tag",
                expression="proud",
            )
            for s, name in zip(
                (s for s in doc.segments if s.kind == "quote"), ["代表", "周泉"], strict=True
            )
        ]
    )
    refresh_reused_annotations(doc, table, plans, previous, set(), False, load_vocab())
    disputed, signed = previous.annotations
    assert disputed.speaker == "char_unknown" and disputed.needs_review
    assert signed.speaker == table.id_registry["周泉"] and not signed.needs_review
    assert disputed.expression == signed.expression == "proud"


def _raw(doc, *names):
    return EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=name,
                mention_count=1,
                mention_paragraphs=[p.id for p in doc.paragraphs if name in p.text],
            )
            for name in names
        ]
    )


@pytest.mark.parametrize(
    ("bridge", "valid"),
    [
        ("一阵风吹来。", True),
        ("文清和陆宁相视无言。", True),
        ("陶宁说：“快点。”", False),
        ("陶宁心想：“太迟了。”", False),
        ("她想起那句话：“别回头。”", False),
        ("另一位老人推门进来。", False),
        ("次日，天晴了。", False),
        ("一个人冲进来打断了他们。", False),
        ("第二章 雨停", False),
    ],
)
def test_review_checks_a_short_reprise_without_teaching_the_cast_an_alias(bridge, valid):
    long = "看船的老人"
    doc = ingest_text(
        f"文清靠着栏杆。\n{long}说：“到岸了。”\n{bridge}\n老人又问：“还走吗？”\n“走。”"
    )
    names = [long, "文清"]
    if "陆宁" in bridge:
        names.append("陆宁")
    table = merge_entities(_raw(doc, *names), doc)
    extract_attribution_cues(doc.segments, known_names=names)
    question, answer = [s for s in doc.segments if s.kind == "quote"][-2:]
    cid = table.id_registry[long]
    partner = table.id_registry["文清"]
    before = table.model_dump()

    class Review:
        def complete_structured(self, *, stage, output_model, **kwargs):
            if stage == "s4_speakers":
                return SimpleNamespace(value=output_model(items=[]))
            if stage == "s4_turn_identity":
                return SimpleNamespace(
                    value=output_model(role="unknown", speaker_id=None, supporting_lines=[])
                )
            assert stage == "s4_speaker_check"
            return SimpleNamespace(
                value=output_model(
                    items=[
                        dict(
                            segment_id=question.id,
                            role="spoken",
                            speaker_id=cid,
                            addressee_id=partner,
                            paragraphs=[question.paragraph_id],
                            basis="attribution",
                        ),
                        dict(
                            segment_id=answer.id,
                            role="spoken",
                            speaker_id=table.id_registry.get("陆宁", partner),
                            addressee_id=cid,
                            paragraphs=[question.paragraph_id, answer.paragraph_id],
                            basis="exchange",
                        ),
                    ]
                )
            )

    scope = annotation_scope(doc, None, None, {question.id, answer.id}, None, None)
    locked, _ = lock_quotes(scope, table, S4Config(), Review(), None, [])
    assert locked[question.id].speaker == (cid if valid else "char_unknown")
    assert locked[answer.id].speaker == (
        partner if valid and "陆宁" not in bridge else "char_unknown"
    )
    assert table.model_dump() == before
    assert not locked[question.id].speaker_can_anchor and not locked[answer.id].speaker_can_anchor


@pytest.mark.parametrize(
    "barrier", ["ambiguous", "manual", "gap", "time_jump", "location_change", "timeline_shift"]
)
def test_short_signature_requires_one_uninterrupted_source(barrier):
    long = "送信的青年"
    doc = ingest_text(
        f"{long}说：“天黑了。”\n放哨的青年站在屋里。\n青年又问：“走吗？”"
        if barrier == "ambiguous"
        else f"{long}说：“天黑了。”\n林舟看向窗外。\n青年又问：“走吗？”"
    )
    other = "放哨的青年" if barrier == "ambiguous" else "林舟"
    table = merge_entities(_raw(doc, long, other), doc)
    extract_attribution_cues(doc.segments, known_names=[long, other])
    first, last = [s for s in doc.segments if s.kind == "quote"]
    visible = {first.paragraph_id, last.paragraph_id} if barrier == "gap" else None
    plans = None
    if barrier in {"time_jump", "location_change", "timeline_shift"}:
        plans = ScenePlanDocument(
            scenes=[
                ScenePlan(
                    scene_key=p.id,
                    chapter_id=p.chapter_id,
                    start_paragraph=p.id,
                    end_paragraph=p.id,
                    title="场景",
                    location_id="a" if i < 2 else "b",
                    continuity="continuous" if i < 2 else barrier,
                )
                for i, p in enumerate(doc.paragraphs)
            ]
        )
    scope = annotation_scope(doc, plans, visible, None, None, None)
    refs = CharacterRefs(table.characters, scope.document.paragraphs, scope.document.segments)
    conversation = s4_speakers._Conversation(scope, refs, {})
    fixed = {first.id: table.id_registry[other]} if barrier == "manual" else {}
    assert not conversation._reprises([last], scope.document.segments, fixed)


@pytest.mark.parametrize(
    "result", ["accepted", "unknown", "provisional", "new", "failed", "other", "isolated"]
)
def test_a_new_signature_only_reopens_unresolved_turns_once(monkeypatch, result):
    doc = ingest_text("驿丞说：“报上名来。”\n陶宁答道：“陶宁。”\n“请进。”")
    table = merge_entities(_raw(doc, "陶宁"), doc)
    extract_attribution_cues(doc.segments, known_names=["陶宁"])
    first, fixed, last = [s for s in doc.segments if s.kind == "quote"]
    calls = []

    def read(client, paragraphs, turns, cast, **kwargs):
        calls.append([t.id for t in turns])
        missing = Issue(
            level="warning", code="S4_SPEAKER_MISSING", location=last.id, message="unresolved"
        )
        if len(calls) == 1:
            return {
                first.id: SpeakerReading(
                    **_Unlisted(first, "驿丞", "驿丞说", first.paragraph_id).item
                ),
                last.id: SpeakerReading(
                    segment_id=last.id,
                    role="unknown",
                    speaker_id=None,
                    evidence=None,
                    evidence_paragraph=None,
                ),
            }, [missing]
        cid = table.id_registry["驿丞"]
        assert cid in cast
        if result == "failed":
            return {}, [
                Issue(
                    level="warning", code="S4_SPEAKER_REQUEST", location=last.id, message="failed"
                )
            ]
        if result == "unknown":
            return {}, [missing]
        row = SpeakerReading(
            segment_id=last.id,
            role="spoken",
            speaker_id=None if result == "new" else cid,
            unlisted_speaker="店主" if result == "new" else None,
            provisional=result == "provisional",
            evidence="驿丞说",
            evidence_paragraph=first.paragraph_id,
        )
        if result == "other":
            row.speaker_id = table.id_registry["陶宁"]
        row._isolated = result == "isolated"
        row._can_anchor = True
        return {last.id: row}, []

    monkeypatch.setattr(s4_speakers, "read_speakers", read)
    issues = []
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = lock_quotes(
        scope, table, S4Config(), object(), {fixed.id: table.id_registry["陶宁"]}, issues
    )
    assert calls == [[first.id, last.id], [last.id]]
    assert locked[first.id].speaker == table.id_registry["驿丞"]
    assert locked[fixed.id].speaker == table.id_registry["陶宁"]
    assert locked[last.id].speaker == (
        locked[first.id].speaker if result == "accepted" else "char_unknown"
    )
    assert not locked[last.id].speaker_can_anchor and "店主" not in table.id_registry
    assert sum(i.code == "S4_SPEAKER_MISSING" for i in issues) == (result != "accepted")
    assert sum(i.code == "S4_SPEAKER_REQUEST" for i in issues) == (result == "failed")


@pytest.mark.parametrize(
    "stop",
    [
        "次日清晨。",
        "有个人插嘴。",
        "陈光说：“且慢。”",
        "陶宁心想：“好险。”",
        "第二章 风起",
        "人工清空",
        "暂定",
        "受话人",
        "段内插话",
    ],
)
def test_a_registration_cannot_reopen_a_different_conversation(monkeypatch, stop):
    bridge = stop if stop not in {"人工清空", "暂定", "受话人"} else ""
    line = "驿丞，听我说。" if stop == "受话人" else "请进。"
    doc = ingest_text(
        "驿丞说：“等一下。”陶宁说：“我有路引。”一阵巨响打断了交谈。“慢着。”"
        if stop == "段内插话"
        else f"驿丞说：“等一下。”\n陶宁说：“我有路引。”\n{bridge}\n“{line}”"
    )
    names = [n for n in ("陶宁", "陈光") if any(n in p.text for p in doc.paragraphs)]
    table = merge_entities(_raw(doc, *names), doc)
    extract_attribution_cues(doc.segments, known_names=names)
    first, second, *rest = [s for s in doc.segments if s.kind == "quote"]
    last = rest[-1]
    fixed = {second.id: table.id_registry["陶宁"]}
    if "陈光" in names:
        fixed[rest[0].id] = table.id_registry["陈光"]
    if stop == "人工清空":
        fixed[last.id] = None
    calls = []

    def read(client, paragraphs, turns, cast, **kwargs):
        calls.extend(t.id for t in turns)
        rows = {
            t.id: SpeakerReading(
                segment_id=t.id,
                role="unknown",
                speaker_id=None,
                evidence=None,
                evidence_paragraph=None,
            )
            for t in turns
        }
        if first in turns:
            row = SpeakerReading(**_Unlisted(first, "驿丞", "驿丞说", first.paragraph_id).item)
            row.provisional = stop == "暂定"
            rows[first.id] = row
        return rows, []

    monkeypatch.setattr(s4_speakers, "read_speakers", read)
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = lock_quotes(scope, table, S4Config(), object(), fixed, [])
    assert calls.count(last.id) == 1 and locked[last.id].speaker == "char_unknown"
    assert ("驿丞" in table.id_registry) == (stop != "暂定")


@pytest.mark.parametrize("group", ["三名船夫", "两位学徒", "五个学生"])
def test_model_extracted_unison_is_not_a_new_individual_or_an_api_retry(group):
    doc = ingest_text(f"{group}齐声答道：“记住了！”")
    raw = _raw(doc, group)
    table = merge_entities(raw, doc, existing_registry={group: "char_previous"})
    assert table.id_redirects["char_previous"] == "char_crowd"
    assert [c.id for c in table.characters if group in [c.display_name, *c.aliases]] == [
        "char_crowd"
    ]
    extract_attribution_cues(doc.segments, known_names=[group])
    _limit_single_source_cues(doc, raw, set())
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = lock_quotes(scope, table, S4Config(), _Reader(), None, [])
    assert [a.speaker for a in locked.values()] == ["char_crowd"]


class _Reader:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def complete_structured(self, *, stage, prompt, output_model, sampling):
        self.calls.append((stage, sampling.purpose, prompt.user))
        result = next(self.responses)
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(value=output_model(links=result))


def _story(alias="钟楼里的老人", name="许伯言", ending=""):
    doc = ingest_text(
        f"{alias}说道：“这串银铃只归我。”\n银铃背后刻着唯一的编号。\n{name}拿回了那串银铃。\n叶清在旁边记下编号。{ending}"
    )
    link = dict(
        alias=alias,
        name=name,
        alias_ref="p_001",
        name_ref="p_003",
        support_ref="p_002",
        support="银铃背后刻着唯一的编号",
        confidence=0.96,
    )
    return doc, _raw(doc, alias, name, "叶清"), link


@pytest.mark.parametrize(
    ("alias", "name"), [("钟楼里的老人", "许伯言"), ("赤衣人", "柳静"), ("蒙面客", "云烈")]
)
def test_two_blind_readings_resolve_evidence_and_preserve_the_early_label(alias, name):
    doc, raw, row = _story(alias, name)
    previous = merge_entities(raw, doc)
    old_id = previous.id_registry[alias]
    reader = _Reader([row], [row])
    result = merge_entities(raw, doc, llm=reader, existing_registry=previous.id_registry)
    assert [c[1] for c in reader.calls] == ["initial", "review"]
    assert reader.calls[0][2] != reader.calls[1][2]
    actor = next(c for c in result.characters if c.display_name == name)
    assert result.id_redirects[old_id] == actor.id
    assert alias in actor.aliases and actor.default_anonymous_label == alias
    assert actor.first_named_paragraph == doc.paragraphs[2].id
    assert set(result.merge_decisions[0].evidence_paragraphs) == {p.id for p in doc.paragraphs[:3]}
    # Unchanged old chapters must never require a new request.
    reused = merge_entities(
        raw,
        doc,
        llm=_Reader(),
        existing_registry=result.id_registry,
        review_paragraphs=set(),
        prior_decisions=result.merge_decisions,
    )
    assert reused.id_redirects == result.id_redirects


@pytest.mark.parametrize(
    "change",
    [
        {"support": "不存在的一句话"},
        {"alias_ref": "p_999"},
        {"name_ref": "p_001"},
        {"support_ref": "p_001", "support": "这串银铃只归我"},
        {"name": "叶清", "name_ref": "p_004"},
        {"confidence": 0.65},
        {"name": "未出场"},
    ],
)
def test_disagreement_low_confidence_and_fabricated_evidence_keep_distinct_roles(change):
    doc, raw, row = _story()
    table = merge_entities(raw, doc, llm=_Reader([row], [dict(row, **change)]))
    assert not table.id_redirects
    assert table.merge_decisions[0].needs_review


@pytest.mark.parametrize(
    "ending",
    [
        "钟楼里的老人望着许伯言。",
        "另一位钟楼里的老人走进来。",
        "\n钟楼里的老人问：“谁？”\n许伯言答道：“我。”",
    ],
)
def test_conflicting_source_overrules_two_confident_answers(ending):
    doc, raw, row = _story(ending=ending)
    table = merge_entities(raw, doc, llm=_Reader([row], [row]))
    assert not table.id_redirects and table.merge_decisions[0].needs_review


def test_duplicate_claims_failed_review_and_disjoint_selections_do_not_merge():
    doc, raw, row = _story()
    assert not merge_entities(raw, doc, llm=_Reader([row, row])).id_redirects
    issues = []
    reader = _Reader([row], LLMTransportError("offline"))
    assert not merge_entities(raw, doc, llm=reader, issues=issues).id_redirects
    assert [i.code for i in issues] == ["S2_IDENTITY_FALLBACK"]
    doc.paragraphs.pop(1)
    assert not merge_entities(raw, doc, llm=_Reader()).id_redirects


def test_a_shared_label_in_an_unchecked_window_cannot_get_a_global_redirect():
    doc, raw, row = _story(ending="\n叙事在这里跳转。\n钟楼里的老人背着竹筐。")
    doc.paragraphs.pop(4)
    reader = _Reader([row], [row])
    result = merge_entities(raw, doc, llm=reader)
    assert not result.id_redirects
    assert result.merge_decisions[0].needs_review


def test_a_model_proposed_anonymous_label_still_needs_two_readings():
    doc, raw, row = _story(alias="银面琴师")
    raw.characters[1].default_anonymous_label = "银面琴师"
    assert not merge_entities(raw, doc, llm=_Reader([row], [])).id_redirects
    assert merge_entities(raw, doc, llm=_Reader([row], [row])).id_redirects


@pytest.mark.parametrize(
    "outcome", ["verified", "partial", "wrong_person", "invented", "unavailable"]
)
def test_uncertain_link_requires_verified_third_party_in_both_excerpts(outcome):
    doc = ingest_text(
        "蒙面客说：“红斗篷是我唯一的徒弟。”\n"
        "她捧起一对玉杯。\n"
        "红斗篷说：“我叫杜荞。”\n"
        "杜荞的师父顾舟接过了玉杯。\n"
        "邱平默默离开。"
    )
    raw = _raw(doc, "蒙面客", "红斗篷", "杜荞", "顾舟", "邱平")
    row = dict(
        alias="蒙面客",
        name="顾舟",
        alias_ref=1,
        name_ref="4",
        support_ref="p_002",
        support="她捧起一对玉杯",
        confidence=0.84,
    )
    proof = dict(
        alias="蒙面客",
        name="顾舟",
        alias_ref="1",
        name_ref="4",
        support="蒙面客说：“红斗篷是我唯一的徒弟。”",
        corroboration="杜荞的师父顾舟接过了玉杯",
        confidence=0.97,
    )
    if outcome == "partial":
        proof["corroboration"] = "顾舟接过了玉杯"
    elif outcome == "wrong_person":
        proof.update(name="邱平", name_ref=5, corroboration="邱平默默离开")
    elif outcome == "invented":
        proof["support"] = "蒙面客说红斗篷就是她"
    reader = _Reader(
        [row], [row], LLMTransportError("offline") if outcome == "unavailable" else [proof]
    )
    result = merge_entities(raw, doc, llm=reader)
    assert [r[0] for r in reader.calls] == ["s2_identity", "s2_identity", "s2_identity_check"]
    assert bool(result.id_redirects) == (outcome == "verified")
    assert result.merge_decisions[-1].needs_review == (outcome != "verified")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("陆离问我：“信收到没有？”\n“还没。”", "self"),
        ("陆离问：“小林！信收到没有？”\n外面有人答道：“还没。”", "lin"),
        ("陆离问我：“小林，信收到没有？”\n“还没。”", None),
        ("陆离问我：“信收到没有？”\n小林答道：“还没。”", None),
        ("陆离问我：“信收到没有？”\n船靠了岸。\n“还没。”", None),
        ("陆离问：“信收到没有？”\n“还没。”", None),
    ],
)
def test_only_a_grounded_and_directly_addressed_reply_can_break_a_tie(source, expected):
    doc = ingest_text(source)
    cast = {"self": "我", "lin": "林文 / 小林", "lu": "陆离", "wang": "王福"}
    extract_attribution_cues(doc.segments, known_names=["小林", "陆离"])
    question, reply = [s for s in doc.segments if s.kind == "quote"]
    for role in cast:
        guess = SpeakerReading(
            segment_id=reply.id,
            role="spoken",
            speaker_id=role,
            turn_basis="reply_to_prev",
            evidence_paragraph=question.paragraph_id,
            evidence=doc.paragraphs[0].text,
        )
        assert _directed_reply(reply, guess, doc.segments, cast) == (
            question.id if role == expected else None
        )
        guess.evidence = "没有出现过的原文"
        assert not _directed_reply(reply, guess, doc.segments, cast)


@pytest.mark.parametrize(
    ("lines", "accepted"),
    [([1, 2, 3, 4], True), ([2], False), ([1, 2, 90], False), ([1, 3, 4, 5], False)],
)
def test_reread_counts_only_distinct_independent_lines(lines, accepted):
    doc = ingest_text("一角衣襟露了出来。\n“收摊了？”\n“谁？”\n林文答道：“我。”")
    target = doc.segments[1]

    class Reader:
        def complete_structured(self, *, output_model, **kwargs):
            return SimpleNamespace(
                value=output_model(role="spoken", speaker_id="lin", supporting_lines=lines)
            )

    result = _reread_turn(Reader(), target, doc.segments, {"lin": "林文"})
    assert bool(result) == accepted
    if result:
        assert target.text not in result.evidence


def test_changed_model_vote_cannot_replace_a_supported_direct_answer():
    doc = ingest_text("店主问我：“你带钱了吗？”\n“没有。”")
    question, answer = [s for s in doc.segments if s.kind == "quote"]
    cast = {"self": "我", "shop": "店主", "guest": "韩冬"}

    class Reader:
        def complete_structured(self, *, stage, output_model, **kwargs):
            if stage == "s4_speakers":
                row = dict(
                    speaker_id="self",
                    turn_basis="reply_to_prev",
                    anchor_ref=question.id,
                    evidence_paragraph=question.paragraph_id,
                    evidence=doc.paragraphs[0].text,
                )
            else:
                assert stage == "s4_speaker_check"
                row = dict(speaker_id="guest", basis="exchange", paragraphs=[1, 2])
            return SimpleNamespace(
                value=output_model(items=[dict(row, role="spoken", segment_id=answer.id)])
            )

    result, issues = read_speakers(Reader(), doc.paragraphs, [answer], cast, nearby=doc.segments)
    assert not issues
    assert result[answer.id].speaker_id == "self"
    assert result[answer.id].anchor_ref == question.id
    assert result[answer.id].provisional


@pytest.mark.parametrize("gap", [False, True])
def test_reread_can_see_a_later_signed_turn_but_never_across_a_selection_gap(monkeypatch, gap):
    doc = ingest_text("“走吗？”\n" + "风声不断。\n" * 7 + "任荷答道：“走。”")
    table = merge_entities(_raw(doc, "任荷"), doc)
    extract_attribution_cues(doc.segments, known_names=["任荷"])
    visible = {p.id for p in doc.paragraphs}
    if gap:
        visible.remove(doc.paragraphs[3].id)
    scope = annotation_scope(doc, None, visible, None, None, None)
    refs = CharacterRefs(table.characters, scope.document.paragraphs, scope.document.segments)
    actor = table.id_registry["任荷"]

    def capture(llm, context, turns, cast, *, review_cast, **kwargs):
        assert actor not in cast
        assert (actor in review_cast) == (not gap)
        return {}, []

    monkeypatch.setattr(s4_speakers, "read_speakers", capture)
    conversation = s4_speakers._Conversation(scope, refs, {})
    conversation.solve_batch(_Reader(), doc.paragraphs[:1], doc.segments[:1], {}, {}, 500)
