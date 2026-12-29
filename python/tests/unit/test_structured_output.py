"""Adversarial compatible-gateway responses. No network or provider required."""

import json
from typing import Literal

import httpx
import pytest
from pydantic import BaseModel

from n2s.llm import LLMClient, LLMEndpoint, LLMOutputInvalid, RenderedPrompt, RequestCache
from n2s.stages.ai.s6_direction import LLMDirectionResponse


@pytest.mark.parametrize("timeline", ["present", "flashback"])
def test_cached_cut_uses_the_resolved_time_even_if_the_dialogue_mentions_the_past(timeline):
    from n2s.core.models_internal import ScenePlan
    from n2s.ingest import ingest_text
    from n2s.stages.ai.continuity import reconcile_timelines

    doc = ingest_text("他们坐在屋里。\n“当年大雪，车没来。”\n林青追问：“后来呢？”\n门打开了。")
    scenes = [
        ScenePlan(
            scene_key=p.id,
            chapter_id="one",
            title="围炉",
            start_paragraph=p.id,
            end_paragraph=doc.paragraphs[2].id if i == 1 else p.id,
            location_id="room",
            timeline=timeline if i == 1 else "present",
            boundary_evidence="当年大雪" if i == 1 else "",
            continuity="timeline_shift",
        )
        for i, p in enumerate(doc.paragraphs)
        if i != 2
    ]
    reconcile_timelines(scenes)
    assert scenes[1].timeline == timeline
    assert (
        scenes[1].continuity
        == scenes[2].continuity
        == ("continuous" if timeline == "present" else "timeline_shift")
    )


class Row(BaseModel):
    segment_id: str
    role: Literal["spoken", "inner"]


class Rows(BaseModel):
    items: list[Row]


def gateway(*answers, **kwargs):
    replies = iter(answers)

    def reply(request):
        response = next(replies)
        if callable(response):
            response = response(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(response, ensure_ascii=False)}}]},
        )

    return LLMClient(
        LLMEndpoint(name="fake", base_url="http://127.0.0.1:9/v1", model="mock", locality="local"),
        transport=httpx.MockTransport(reply),
        **kwargs,
    )


def ask(client, model=Rows):
    return client.complete(
        RenderedPrompt(system="只输出 JSON", user="private", json_schema=model.model_json_schema()),
        model,
    )


def test_bare_batch_and_enum_case_are_lossless_and_replayable(tmp_path):
    data = [{"segment_id": "Alpha", "role": "SPOKEN "}, {"segment_id": "Beta", "role": "Inner"}]
    cache = RequestCache(tmp_path)
    with gateway(data, cache=cache, max_repair_attempts=0) as client:
        result = ask(client)
        assert [(r.segment_id, r.role) for r in result.value.items] == [
            ("Alpha", "spoken"),
            ("Beta", "inner"),
        ]
        log = client.request_log()
        assert len(log) == 1 and log[0]["response_format"] == "json_schema"
        assert "private" not in str(log) and "Beta" not in str(log)
    with gateway(mode="replay", cache=cache) as replay:
        assert ask(replay).value == result.value and not replay.request_log()


def test_direction_repairs_only_unambiguous_enums():
    data = {
        "beats": [{"at_segment": "AbC", "kind": "LISTENER"}],
        "performances": [
            {
                "at_segment": "AbC",
                "actor": "Zhao",
                "after_text": "OPEN",
                "steps": [{"intensity": "Strong"}],
            }
        ],
    }
    with gateway(data, max_repair_attempts=0) as client:
        result = ask(client, LLMDirectionResponse).value
        assert result.beats[0].kind == "listener"
        perf = result.performances[0]
        assert (perf.actor, perf.after_text, perf.steps[0].intensity) == ("Zhao", "OPEN", "strong")
        assert "music_cues" not in result.model_fields_set
        assert len(client.request_log()) == 1


@pytest.mark.parametrize(
    "answer",
    [
        {"items": [{"segment_id": 3, "role": "spoken"}]},
        {"items": [{"segment_id": "Test", "role": "narrator"}]},
        [{"segment_id": "OK", "role": "spoken"}, {"segment_id": "missing"}],
    ],
)
def test_unknown_enum_or_bad_identifier_still_fails(answer):
    with gateway(answer, max_repair_attempts=0) as client, pytest.raises(LLMOutputInvalid):
        ask(client)


def test_no_guessing_array_destination_on_scene_model():
    with (
        gateway([{"prompt_hint": "one"}, {"prompt_hint": "two"}], max_repair_attempts=0) as client,
        pytest.raises(LLMOutputInvalid),
    ):
        ask(client, LLMDirectionResponse)


def test_errors_log_static_paths_without_invalid_inputs_or_mapping_keys():
    class Container(BaseModel):
        entries: dict[str, Row]

    with gateway(
        {"entries": {"private-name": {"segment_id": "private", "role": "private-role"}}},
        {"entries": {}},
    ) as client:
        ask(client, Container)
        log = client.request_log()
        assert "entries" in log[0]["invalid_fields"]
        assert "private" not in str(log)
        assert log[1]["repair_for"] == "literal_error:1"


def test_successful_items_survive_a_partial_correction():
    rows = [{"segment_id": f"S{i}", "role": "spoken"} for i in range(8)]
    rows[2]["role"] = "nope"

    def fix(payload):
        messages = payload["messages"]
        assert "S2" in messages[-2]["content"] and "S7" not in messages[-2]["content"]
        return {"items": [{"segment_id": "S2", "role": "inner"}]}

    with gateway({"items": rows}, fix) as client:
        result = ask(client)
        assert [x.segment_id for x in result.value.items] == [r["segment_id"] for r in rows]
        assert result.value.items[2].role == "inner"
        assert len(client.request_log()) == 2


@pytest.mark.parametrize(
    "correction",
    [
        [{"segment_id": "c", "role": "inner"}],
        [{"segment_id": "b", "role": "spoken"}, {"segment_id": "b", "role": "inner"}],
        [],
    ],
)
def test_correction_cannot_change_identity_or_omit_a_row(correction):
    rows = [{"segment_id": "a", "role": "spoken"}, {"segment_id": "b", "role": "wrong"}]
    with (
        gateway({"items": rows}, {"items": correction}, max_repair_attempts=1) as client,
        pytest.raises(LLMOutputInvalid),
    ):
        ask(client)


def test_full_batch_correction_cannot_overwrite_accepted_identity(tmp_path):
    original = [{"segment_id": "a", "role": "spoken"}, {"segment_id": "b", "role": "wrong"}]
    corrected = [{"segment_id": "b", "role": "inner"}, {"segment_id": "a", "role": "inner"}]
    cache = RequestCache(tmp_path)
    with gateway({"items": original}, {"items": corrected}, cache=cache) as client:
        out = ask(client)
        assert [(x.segment_id, x.role) for x in out.value.items] == [
            ("a", "spoken"),
            ("b", "inner"),
        ]
    with gateway(mode="replay", cache=cache) as client:
        assert ask(client).value == out.value


def test_compact_continuity_covers_short_text_without_crossing_chapters_or_gaps():
    from n2s.ingest import ingest_text
    from n2s.stages.ai.continuity import _continuity_windows

    sentences = ["“还没有吗？”"] * 34
    doc = ingest_text("\n".join(sentences))
    assert list(_continuity_windows(doc.paragraphs)) == [(0, 34)]
    assert list(_continuity_windows(doc.paragraphs[:2] + doc.paragraphs[4:])) == [(0, 2), (2, 32)]
    doc = ingest_text(
        "第一章\n" + "\n".join(sentences[:4]) + "\n第二章\n" + "\n".join(sentences[:3])
    )
    cuts = list(_continuity_windows(doc.paragraphs))
    assert len(cuts) == 2 and all(
        len({p.chapter_id for p in doc.paragraphs[a:b]}) == 1 for a, b in cuts
    )
    long = ingest_text("\n".join(["非常漫长的叙述。" * 18] * 34))
    assert list(_continuity_windows(long.paragraphs)) == [(0, 18), (18, 34)]


@pytest.mark.parametrize(
    ("first", "evidence", "starts", "missing"),
    [(1, "敲门", [2], 0), (1, "开门", [3], 1), (1, "小孟", [], 2), (2, "开门", [], 2)],
)
def test_continuity_header_never_credits_body_before_the_unique_excerpt(
    first, evidence, starts, missing
):
    from n2s.ingest import ingest_text
    from n2s.stages.ai.continuity import read_continuity

    doc = ingest_text("第一章 到家\n小孟敲门。\n小孟开门。")
    frame = dict(
        first=first, last=3, evidence=evidence, time="now", place="", cast=[], change="continue"
    )
    issues = []
    with gateway({"frames": [frame]}, {"frames": []}) as client:
        frames = read_continuity(doc.paragraphs, [], client, issues)
        assert client.requests == (2 if missing == 1 else 1)
    assert [f.first for f in frames] == starts
    assert [i.message.split()[0] for i in issues] == ([str(missing)] if missing else [])
    if missing:
        assert issues[0].location == doc.paragraphs[1].id


def test_continuity_only_retries_unverified_ranges_and_keeps_source_order():
    from n2s.ingest import ingest_text
    from n2s.stages.ai.continuity import read_continuity

    doc = ingest_text("第一章 到家\n小孟敲门。\n小孟开门。\n灯亮了。\n他们坐下。")
    frame = dict(first=1, last=3, evidence="开门", time="now", place="", cast=[], change="continue")
    last = dict(frame, first=5, last=5, evidence="坐下")
    gaps = iter([(2, "敲门"), (4, "灯亮了")])

    def repair(payload):
        i, evidence = next(gaps)
        assert f"从第 {i} 到第 {i} 段" in payload["messages"][-1]["content"]
        return {"frames": [dict(frame, first=i, last=i, evidence=evidence)]}

    issues = []
    progress = []
    with gateway({"frames": [frame, last]}, repair, repair) as client:
        frames = read_continuity(doc.paragraphs, [], client, issues, on_progress=progress.append)
    assert progress == [0, 1, 3, 5]
    assert not issues and [(f.first, f.last) for f in frames] == [(2, 2), (3, 3), (4, 4), (5, 5)]


def test_continuity_overflow_retries_only_failed_range_and_checks_absolute_ids():
    from types import SimpleNamespace

    from n2s.ingest import ingest_text
    from n2s.llm import ContextOverflow
    from n2s.stages.ai.continuity import read_continuity
    from n2s.stages.ai.s3_scenes import _LLMSceneItem

    doc = ingest_text("\n".join(f"走到第{i}站。" for i in range(1, 38)))
    calls = []

    class Fake:
        def complete(self, prompt, output_model, sampling):
            import re

            a, b = map(int, re.search(r"从第 (\d+) 到第 (\d+) 段", prompt.user).groups())
            calls.append((a, b))
            if len(calls) == 1:
                raise ContextOverflow("small")
            return SimpleNamespace(
                parsed=output_model(
                    frames=[
                        dict(
                            first=f"p_{a:06d}",
                            last=b,
                            time="remembered" if a == 1 else "now",
                            cast=[],
                            change="continue",
                            place="站台",
                            evidence=doc.paragraphs[a - 1].text,
                        )
                    ]
                )
            )

    issues = []
    frames = read_continuity(doc.paragraphs, [], Fake(), issues)
    assert not issues
    assert calls == [(1, 36), (1, 18), (19, 36), (37, 37)]
    assert [(f.first, f.last) for f in frames] == calls[1:]
    assert [f.time for f in frames] == ["remembered"] * 3
    assert _LLMSceneItem(start_paragraph=18, title="车站").start_paragraph == "p_000018"


@pytest.mark.parametrize("repair", ["missing_opening", "duplicate_cut", "duplicate_time"])
def test_recoverable_scene_window_keeps_the_cut_and_replays(tmp_path, repair):
    from n2s.core.models_internal import EntityTable
    from n2s.ingest import ingest_text
    from n2s.stages.ai.s3_scenes import plan_scenes

    doc = ingest_text("天文台开始记录。\n接收器捕获了新信号。")
    opening = dict(start_paragraph=1, title="观测", evidence_text="记录", continuity="continuous")
    cut = dict(start_paragraph=2, title="接收", evidence_text="新信号", continuity="time_jump")
    shots = [cut] if repair == "missing_opening" else [opening, cut]
    changes = []
    if repair == "duplicate_cut":
        shots.append(dict(cut, start_paragraph="p_000002", title="捕获", evidence_text="接收器"))
    if repair == "duplicate_time":
        changes = [dict(cut, timeline="flashback")] * 2
    frame = dict(first=1, last=2, time="now", place="", cast=[], change="continue", evidence="记录")
    frames = [frame]
    if changes:
        frames = [
            dict(frame, last=1),
            dict(frame, first=2, time="remembered", change="time", evidence="新信号"),
        ]
    cache = RequestCache(tmp_path)
    with gateway(
        {"scenes": shots, "timeline_changes": changes}, {"frames": frames}, cache=cache
    ) as client:
        issues = []
        result = plan_scenes(doc, EntityTable(), llm=client, issues=issues)
        assert not issues and client.requests == 2
        first, second = result.scenes
        assert first.start_paragraph == first.end_paragraph == doc.paragraphs[0].id
        assert first.continuity == "continuous" and not first.needs_review
        assert second.start_paragraph == second.end_paragraph == doc.paragraphs[1].id
        assert second.title == "接收" and second.boundary_evidence == "新信号"
        assert second.timeline == ("flashback" if changes else "present")
        assert second.continuity == ("timeline_shift" if changes else "time_jump")
        assert not second.needs_review
    with gateway(mode="replay", cache=cache) as replay:
        assert plan_scenes(doc, EntityTable(), llm=replay) == result
        assert replay.cache_hits == 2 and not replay.requests


@pytest.mark.parametrize(
    "invalid",
    [
        "empty",
        "outside",
        "outside_duplicate",
        "location",
        "timeline",
        "forged",
        "forged_duplicate",
        "time",
        "conflicting_changes",
    ],
)
def test_invalid_scene_window_is_not_cached(tmp_path, invalid):
    from n2s.core.models_internal import EntityTable
    from n2s.ingest import ingest_text
    from n2s.stages.ai.s3_scenes import plan_scenes

    doc = ingest_text("列车停靠。\n旅客下车。")
    opening = dict(start_paragraph=1, title="到达", evidence_text="停靠")
    outside = dict(opening, start_paragraph=3)
    forged = dict(opening, evidence_text="下车")
    bad = {
        "empty": [],
        "outside": [opening, outside],
        "outside_duplicate": [opening, outside, outside],
        "location": [dict(opening, location="站台"), dict(opening, location="候车厅")],
        "timeline": [opening, dict(opening, timeline="imagined")],
        "forged": [forged],
        "forged_duplicate": [opening, forged],
        "time": [opening],
        "conflicting_changes": [opening],
    }
    reply = {"scenes": bad[invalid]}
    if invalid == "time":
        reply["timeline_changes"] = [dict(opening, start_paragraph=2, timeline="imagined")]
    if invalid == "conflicting_changes":
        reply["timeline_changes"] = [dict(opening, timeline=t) for t in ("flashback", "imagined")]
    verified = dict(
        first=1, last=2, time="now", place="", cast=[], change="continue", evidence="停靠"
    )
    with gateway(
        reply, {"scenes": [opening]}, {"frames": [verified]}, cache=RequestCache(tmp_path)
    ) as client:
        issues = []
        before = plan_scenes(doc, EntityTable(), llm=client, issues=issues)
        assert before.scenes[0].needs_review and [i.code for i in issues] == ["S3_FALLBACK"]
        assert client.requests == 1
        after = plan_scenes(doc, EntityTable(), llm=client)
        assert after.scenes[0].boundary_evidence == "停靠" and not after.scenes[0].needs_review
        assert plan_scenes(doc, EntityTable(), llm=client) == after
        assert client.requests == 3 and client.cache_hits == 2


@pytest.mark.parametrize("review", [True, False])
@pytest.mark.parametrize("privacy", [True, False])
def test_scene_window_stops_at_privacy_or_budget_block(review, privacy):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from n2s.core.models_internal import EntityTable
    from n2s.ingest import ingest_text
    from n2s.llm import BudgetExceeded, PrivacyBlocked
    from n2s.stages.ai.s3_scenes import _S3LLMResponse, plan_scenes

    doc = ingest_text("晨光照进船舱。")
    llm = Mock(spec=LLMClient)
    error = PrivacyBlocked if privacy else BudgetExceeded
    opening = _S3LLMResponse(scenes=[dict(start_paragraph=1, title="清晨", evidence_text="晨光")])
    answers = [SimpleNamespace(parsed=opening)] if review else []
    llm.complete.side_effect = [*answers, error("blocked")]
    with pytest.raises(error):
        plan_scenes(doc, EntityTable(), llm=llm)
    assert llm.complete.call_count == 1 + int(review)


def test_scene_overlap_keeps_both_successful_windows_around_failure():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from n2s.core.models_internal import EntityTable
    from n2s.ingest import ingest_text
    from n2s.llm import ContextOverflow
    from n2s.stages.ai.continuity import ContinuityResponse
    from n2s.stages.ai.s3_scenes import S3Config, _S3LLMResponse, plan_scenes

    doc = ingest_text("\n".join(f"信号{i}。" for i in range(1, 8)))
    llm = Mock(spec=LLMClient)

    def opening(i):
        item = dict(
            start_paragraph=i, title=f"片段{i}", evidence_text=f"信号{i}", continuity="continuous"
        )
        return SimpleNamespace(parsed=_S3LLMResponse(scenes=[item]))

    llm.complete.side_effect = [
        opening(1),
        ContextOverflow("window"),
        opening(5),
        SimpleNamespace(parsed=ContinuityResponse(frames=[])),
    ]
    cfg = S3Config(window_paragraphs=3, overlap_paragraphs=1)
    issues = []
    scenes = plan_scenes(doc, EntityTable(), llm, cfg, issues=issues).scenes
    assert [(s.end_paragraph, s.needs_review) for s in scenes] == [
        ("p_000003", False),
        ("p_000004", True),
        ("p_000007", False),
    ]
    assert [scenes[0].title, scenes[-1].title] == ["片段1", "片段5"]
    assert issues[0].code == "S3_FALLBACK" and issues[0].location == "p_000003"


@pytest.mark.parametrize(
    "location,continuity,expected",
    [
        ("展厅", "location_change", ("loc_hall", "location_change")),
        ("展厅", "continuous", ("loc_hall", "location_change")),
        ("广场", "location_change", None),
        ("正门广场", "location_change", None),
        (None, "location_change", None),
        ("广场", "time_jump", ("loc_square", "time_jump")),
    ],
)
def test_scene_overlap_preserves_real_cuts_when_review_fails(location, continuity, expected):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from n2s.core.models_internal import EntityLocation, EntityTable
    from n2s.ingest import ingest_text
    from n2s.stages.ai.s3_scenes import S3Config, _S3LLMResponse, plan_scenes

    doc = ingest_text(f"广场亮起了灯。\n乐声渐弱。\n{location or ''}传来掌声。\n人群散去。")
    entities = EntityTable(
        locations=[
            EntityLocation(id="loc_hall", display_name="展厅"),
            EntityLocation(id="loc_square", display_name="广场", aliases=["正门广场"]),
        ]
    )
    llm = Mock(spec=LLMClient)

    def opening(index, place, change):
        item = dict(
            start_paragraph=index,
            title=place or "掌声",
            location=place,
            continuity=change,
            evidence_text=doc.paragraphs[index - 1].text,
        )
        return SimpleNamespace(parsed=_S3LLMResponse(scenes=[item]))

    llm.complete.side_effect = [
        opening(1, "广场", "location_change"),
        opening(3, location, continuity),
        LLMOutputInvalid("review", after_attempts=1),
    ]
    cfg = S3Config(window_paragraphs=3, overlap_paragraphs=1)
    issues = []
    scenes = plan_scenes(doc, entities, llm, cfg, issues=issues).scenes
    assert [issue.code for issue in issues] == ["S3_CONTINUITY"]
    assert scenes[0].location_id == "loc_square"
    assert scenes[-1].end_paragraph == doc.paragraphs[-1].id
    if expected is None:
        assert len(scenes) == 1
    else:
        assert len(scenes) == 2
        assert scenes[0].end_paragraph == doc.paragraphs[1].id
        assert scenes[1].start_paragraph == doc.paragraphs[2].id
        assert scenes[1].boundary_evidence == doc.paragraphs[2].text
        assert (scenes[1].location_id, scenes[1].continuity) == expected


def test_missing_performance_anchor_restored_inside_real_window_and_cached(tmp_path):
    from n2s.core.models_internal import (
        EntityCharacter,
        EntityTable,
        SceneAnnotationsDocument,
        ScenePlan,
        ScenePlanDocument,
        SegmentAnnotation,
    )
    from n2s.ingest import ingest_text
    from n2s.stages.ai.s6_direction import direct_scenes

    doc = ingest_text("风吹动白窗帘。\n“我回来了。”")
    seg = doc.segments[-1]
    entity = EntityTable(characters=[EntityCharacter(id="a", display_name="路安")])
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="hall",
                chapter_id=doc.chapters[0].id,
                title="家",
                start_paragraph=doc.paragraphs[0].id,
                end_paragraph=seg.paragraph_id,
                characters_present=["a"],
            )
        ]
    )
    anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id,
                block_type="dialogue" if s == seg else "narration",
                speaker="a" if s == seg else None,
            )
            for s in doc.segments
        ]
    )
    data = {
        "performances": [{"actor": "a", "after_text": "我回来了", "steps": [{"action": "nod"}]}]
    }
    cache = RequestCache(tmp_path)
    with gateway(data, max_repair_attempts=0, cache=cache) as llm:
        result = direct_scenes(doc, entity, plans, anns, llm=llm)
        assert result.scenes[0].performances[0].at_segment == seg.id
        assert len(llm.request_log()) == 1 and llm.request_log()[0]["normalized"]
    with gateway(mode="replay", cache=cache) as llm:
        assert direct_scenes(doc, entity, plans, anns, llm=llm) == result and not llm.request_log()


@pytest.mark.parametrize("partial", [False, True])
def test_speaker_replay_uses_only_matching_subwindows(tmp_path, partial):
    from n2s.ingest import ingest_text
    from n2s.llm import CacheMode, ContextOverflow, LLMTransportError
    from n2s.stages.ai.dialogue import read_speakers

    doc = ingest_text("“我是林欢。”\n“我是杨新。”\n“我是赵宁。”")
    cast = {"a": "林欢", "b": "杨新", "c": "赵宁"}
    args = doc.paragraphs, doc.segments

    def truncate(_):
        raise ContextOverflow("truncated")

    def unavailable(_):
        raise LLMTransportError("unavailable")

    replies = [
        dict(
            items=[
                dict(
                    segment_id=t.id,
                    speaker_id=cid,
                    role="spoken",
                    turn_basis="self_identification",
                    evidence=t.text,
                    evidence_paragraph=t.paragraph_id,
                )
            ]
        )
        for t, cid in zip(doc.segments, cast, strict=True)
    ]
    first, second, last = replies
    answers = [truncate, first, truncate, second, unavailable if partial else last]
    with gateway(*answers, cache=RequestCache(tmp_path)) as live:
        expected, _ = read_speakers(live, *args, cast, nearby=doc.segments)
        assert live.requests == 5
        assert [r.speaker_id for r in expected.values()] == ["a", "b", None if partial else "c"]
    with gateway(mode="replay", cache=RequestCache(tmp_path, CacheMode.READ_ONLY)) as replay:
        rows, notes = read_speakers(replay, *args, cast, nearby=doc.segments)
        assert rows == expected and replay.cache_hits == 3 - partial
        assert {i.location for i in notes} == ({doc.segments[-1].id} if partial else set())
        rows, notes = read_speakers(replay, *args, {"a": "陆齐"}, nearby=doc.segments)
        assert all(r.role == "unknown" for r in rows.values()) and replay.requests == 0
        assert sum(i.code == "S4_SPEAKER_REQUEST" for i in notes) == 1


def test_direction_replay_recovers_truncated_window_without_masking_missing_children(tmp_path):
    from n2s.core.models_internal import (
        EntityTable,
        SceneAnnotationsDocument,
        ScenePlan,
        ScenePlanDocument,
    )
    from n2s.ingest import ingest_text
    from n2s.llm import ContextOverflow
    from n2s.stages.ai.s6_direction import direct_scenes

    doc = ingest_text("下雨了。\n天晴了。")
    a, b = doc.paragraphs
    plan = ScenePlan(
        scene_key=a.id,
        chapter_id=a.chapter_id,
        start_paragraph=a.id,
        end_paragraph=b.id,
        title="天气",
    )
    args = doc, EntityTable(), ScenePlanDocument(scenes=[plan]), SceneAnnotationsDocument()

    def truncate(_):
        raise ContextOverflow("truncated")

    cache = RequestCache(tmp_path)
    with gateway(truncate, {}, {}, cache=cache) as live:
        result = direct_scenes(*args, llm=live)
        assert live.requests == 3
    issues = []
    with gateway(mode="replay", cache=cache) as replay:
        assert direct_scenes(*args, llm=replay, issues=issues) == result
        assert not issues and replay.requests == 0 and replay.cache_hits == 2
        direct_scenes(*args, llm=replay, issues=issues, work_title="另一篇")
        assert [i.code for i in issues] == ["S6_LLM_FALLBACK"]


def test_entrance_recovers_only_a_unique_verified_actor_and_sentence():
    from n2s.core.models_internal import SegmentAnnotation, StageEvent
    from n2s.ingest import ingest_text
    from n2s.stages.ai.s6_direction import _restore_direction_anchors

    doc = ingest_text("她推门而入。\n她又走进大厅。")
    first, second = doc.segments
    annotations = {
        seg.id: SegmentAnnotation(
            segment_id=seg.id,
            staging_events=[
                StageEvent(kind="enter", subjects=["a"], at_sentence=0, evidence_text=seg.text)
            ],
        )
        for seg in doc.segments
    }

    def repair(window, **changes):
        row = {"actor": "a", "at_sentence": 0, **changes}
        changed = _restore_direction_anchors(window, annotations, {"a"}, {"entrances": [row]})
        return row["at_segment"] if changed else None

    assert repair([first]) == first.id
    assert repair([first, second]) is None
    assert repair([first], actor="b") is None
    assert repair([first], at_sentence=True) is None
    assert repair([first], segment_id=second.id) is None
    assert repair([first], at_segment=second.id) is None
    annotations[first.id].staging_events[0].evidence_text = "原文不存在"
    assert repair([first]) is None


def test_performance_anchors_never_guess_on_ambiguity_or_overwrite_ids():
    from n2s.ingest import ingest_text
    from n2s.stages.ai.s6_direction import _restore_performance_anchors

    doc = ingest_text("“等等，再等等。”\n“原来是你。”\n“等等。”")
    for row in (
        {"after_text": "等等"},
        {"after_text": "等候"},
        {"after_text": "。"},
        {"after_text": "原来", "at_segment": "elsewhere"},
        {"after_text": "原来", "segment_id": "conflict"},
        {"after_text": "原来", "occurrence": 2},
        {"after_text": "等等", "occurrence": 2},
    ):
        assert not _restore_performance_anchors(doc.segments, {"performances": [row]})
    row = {"after_text": "等等"}
    assert not _restore_performance_anchors(doc.segments[:1], {"performances": [row]})
    row["occurrence"] = 2
    assert _restore_performance_anchors(doc.segments[:1], {"performances": [row]})
    assert row["at_segment"] == doc.segments[0].id


@pytest.mark.parametrize(
    "change,expected",
    [
        ({}, 1),
        ({"scope": "shot"}, 2),
        ({"continuity": "time_jump"}, 2),
        ({"location": "茶楼"}, 2),
        ({"time_of_day": "night"}, 2),
    ],
)
def test_scene_without_continuity_cannot_invent_a_location_change(change, expected):
    from n2s.core.models_internal import EntityTable
    from n2s.ingest import ingest_text
    from n2s.stages.ai.s3_scenes import plan_scenes

    doc = ingest_text("她在车站等车。\n她挥挥手。\n列车靠站。")
    shots = [
        dict(start_paragraph=i + 1, title="候车", location="车站", evidence_text=p.text)
        for i, p in enumerate(doc.paragraphs[:2])
    ]
    shots[1].update(change)
    frames = [
        dict(first=1, last=3, evidence="车站", time="now", place="车站", cast=[], change="continue")
    ]
    with gateway({"scenes": shots}, {"frames": frames}, max_repair_attempts=0) as llm:
        scenes = plan_scenes(doc, EntityTable(), llm=llm).scenes
    assert len(scenes) == expected
    assert scenes[-1].end_paragraph == doc.paragraphs[-1].id


def test_continuity_uses_the_reviewed_time_and_place_for_both_sides_of_a_cut():
    from n2s.core.models_internal import EntityTable
    from n2s.ingest import ingest_text
    from n2s.stages.ai.s3_scenes import plan_scenes

    doc = ingest_text("小舟靠岸。\n风平了。\n走进茶馆。\n儿时也常来这里。\n她把茶喝完了。")
    shots = [
        dict(
            start_paragraph=i,
            title="小镇",
            timeline="flashback" if i == 2 else "present",
            continuity="timeline_shift" if i in (2, 3) else "continuous",
            evidence_text=p.text,
        )
        for i, p in enumerate(doc.paragraphs, 1)
    ]
    frames = [
        dict(
            first=i,
            last=i,
            evidence=p.text,
            time="remembered" if i == 4 else "now",
            place="岸边" if i < 3 else "茶馆",
            cast=[],
            change="place" if i == 3 else "time" if i >= 4 else "continue",
        )
        for i, p in enumerate(doc.paragraphs, 1)
    ]
    with gateway({"scenes": shots}, {"frames": frames}, max_repair_attempts=0) as llm:
        scenes = plan_scenes(doc, EntityTable(), llm=llm).scenes
    assert [(s.end_paragraph, s.continuity) for s in scenes] == [
        ("p_000002", "continuous"),
        ("p_000003", "location_change"),
        ("p_000004", "timeline_shift"),
        ("p_000005", "timeline_shift"),
    ]
