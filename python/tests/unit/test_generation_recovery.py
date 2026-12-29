"""Generation must distinguish retry, interruption and cached success."""

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from pydantic import BaseModel

from n2s.core.models_internal import (
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
)
from n2s.ingest import ingest, ingest_text
from n2s.llm.cache import RequestCache
from n2s.llm.client import BudgetExceeded, ContextOverflow, GenerationBlocked, LLMClient
from n2s.llm.models import LLMEndpoint, RenderedPrompt, Sampling
from n2s.pipeline.runner import build_chapter_selection, build_workspace, init_workspace
from n2s.review.service import ReviewService
from n2s.stages.ai.s1_entities import S1Config, extract_entities
from n2s.stages.ai.s4_context import group_segments
from n2s.stages.ai.s4_speakers import _review_embedded_quotes
from n2s.stages.ai.s6_direction import direct_scenes
from n2s.studio.jobs import StudioJobRunner


class Result(BaseModel):
    value: int


def test_entity_progress_reaches_job_between_chapters_and_clears_on_cache_hit(tmp_path):
    source = tmp_path / "novel.txt"
    source.write_text("第一章 清晨\n林舟问：“早？”\n第二章 午后\n宋雨说：“好。”", encoding="utf-8")
    ws = init_workspace(source, tmp_path / "novel.n2s", encoding="utf-8")
    runner = StudioJobRunner()
    snapshots = []

    def task(report):
        def observe(event):
            report(event)
            if event["status"] == "progress":
                snapshots.append(runner.active_job_for_project("p"))

        build_workspace(ws, to_stage="s2", on_progress=observe)
        return {}

    try:
        job = runner.submit("p", "extract_characters", task)
        done = runner.wait(job.job_id, 10)
        assert done.status == "succeeded", done.error
        assert [s.progress for s in snapshots] == [0, 0.25, 0.5]
        detail = snapshots[1].generation["stage_detail"]
        assert "50%" in detail and any(detail in line for line in done.logs)
        assert "stage_detail" not in done.generation
        snapshots.clear()
        cached = runner.submit("p", "extract_characters", task)
        assert runner.wait(cached.job_id, 10).status == "succeeded"
        assert not snapshots
    finally:
        runner.shutdown()


@pytest.mark.parametrize("status", [402, 503])
def test_blocked_build_persists_metrics_and_does_not_publish(tmp_path, status):
    source = tmp_path / "novel.txt"
    source.write_text("白松问：“还有多久？”", encoding="utf-8")
    ws = init_workspace(source, tmp_path / "novel.n2s", encoding="utf-8")
    events = []
    with LLMClient(
        endpoint(),
        transport=httpx.MockTransport(lambda _: httpx.Response(status)),
        max_retries=1,
        sleep=lambda _: None,
        cache=RequestCache(ws.cache_dir),
    ) as client:
        with pytest.raises(GenerationBlocked):
            build_workspace(ws, llm=client, on_progress=events.append)
    assert not (ws.default_pack_dir / "manifest.json").exists()
    record = json.loads(next(ws.runs_dir.glob("interrupted_*.json")).read_text(encoding="utf-8"))
    assert record["resumable"] and record["blocked_stage"] == "s1_entities"
    assert record["failed_requests"] == record["requests"] == (1 if status == 402 else 2)
    assert events[-1]["generation"]["step_label"] == "识别人物与称谓"
    assert events[-1]["status"] == "blocked"


def endpoint(**kwargs):
    return LLMEndpoint(
        name="test", model="mock", locality="local", base_url="https://test.invalid/v1", **kwargs
    )


def answer(reason="stop"):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": '{"value":7}'}, "finish_reason": reason}],
            "usage": {
                "prompt_tokens": 11,
                "completion_tokens": 8,
                "completion_tokens_details": {"reasoning_tokens": 6},
            },
        },
    )


def call(client, text):
    return client.complete_structured(
        stage="s4_speakers",
        prompt=RenderedPrompt(system="read", user=text),
        output_model=Result,
        sampling=Sampling(max_tokens=900),
    )


def test_parallel_cast_reports_fast_window_and_replays_split_in_source_order(tmp_path):
    names = ["莫陵", "林舟", "陈江"]
    doc = ingest_text("\n".join(name + "站在桥头。" for name in names))
    cfg = S1Config(chunk_chars=14, overlap_paragraphs=1)
    cache = RequestCache(tmp_path)
    ep = endpoint(concurrency=2)
    progress = []
    first_started = threading.Event()
    second_done = threading.Event()

    def observe(done, total):
        progress.append(done)
        if done == 2:
            second_done.set()

    def serve(req):
        text = json.loads(req.content)["messages"][-1]["content"]
        people = [n for n in names if n in text]
        if people == names[:2]:
            first_started.set()
            assert second_done.wait(5)
            return answer("length")
        if people == names[1:]:
            assert first_started.wait(5)
        cast = [{"name": n, "persona": ["克制", "话少"] if n == "陈江" else None} for n in people]
        payload = json.dumps({"characters": cast})
        return httpx.Response(200, json={"choices": [{"message": {"content": payload}}]})

    with LLMClient(ep, transport=httpx.MockTransport(serve), cache=cache) as client:
        client._probed = True  # These windows must overlap after capability negotiation.
        cast = extract_entities(doc, client, cfg, on_progress=observe)
        assert client.requests == 4
    assert progress == [0, 2, 3]
    assert [c.name for c in cast.characters] == ["莫陵", "林舟", "林舟", "陈江"]
    assert [c.persona for c in cast.characters] == ["", "", "", "克制，话少"]
    with LLMClient(ep, mode="replay", cache=cache) as replay:
        assert extract_entities(doc, replay, cfg) == cast
        assert replay.requests == 0 and replay.cache_hits == 3


def test_degraded_cast_retries_only_the_failed_request_on_next_live_build(tmp_path):
    source = tmp_path / "novel.txt"
    source.write_text("第一章 出发\n林晓撑伞。\n第二章 抵达\n陈江关门。", encoding="utf-8")
    ws = init_workspace(source, tmp_path / "novel.n2s", encoding="utf-8")
    cache = RequestCache(ws.cache_dir)
    requests = []

    def serve(req):
        name = (
            "林晓" if "林晓撑伞" in json.loads(req.content)["messages"][-1]["content"] else "陈江"
        )
        requests.append(name)
        if name == "陈江" and requests.count(name) == 1:
            return httpx.Response(200, json={"choices": [{"message": {"content": "invalid"}}]})
        text = json.dumps({"characters": [{"name": name}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    for expected in [2, 1, 0]:
        with LLMClient(
            endpoint(concurrency=1),
            transport=httpx.MockTransport(serve),
            max_repair_attempts=0,
            cache=cache,
        ) as client:
            build_workspace(ws, to_stage="s1", llm=client)
            assert client.requests == expected
            assert client.cache_hits == int(expected == 1)
    assert requests == ["林晓", "陈江", "陈江"]


def _scene_from_source(prompt):
    pid, text = re.search(r"^\[(p_\d+)\] \(ch=[^)]+\) (.+)$", prompt, re.M).groups()
    return {"start_paragraph": pid, "title": text, "evidence_text": text}


def _continuity_from_source(prompt):
    first, last = map(int, re.search(r"从第 (\d+) 到第 (\d+) 段", prompt).groups())
    return {
        "first": first,
        "last": last,
        "evidence": re.search(rf"^p_{first:06d}: (.+)$", prompt, re.M)[1],
        "time": "now",
        "place": "",
        "cast": [],
        "change": "continue",
    }


def test_parallel_scenes_retry_only_the_window_with_unverified_evidence(tmp_path):
    source = tmp_path / "novel.txt"
    paragraphs = [f"展厅记录编号{i}。" for i in range(1, 73)]
    source.write_text("\n".join(paragraphs), encoding="utf-8")
    ws = init_workspace(source, tmp_path / "novel.n2s", encoding="utf-8")
    ws.stages_config = {"s3_scenes": {"window_paragraphs": 24, "overlap_paragraphs": 0}}
    completed = []
    middle_done = threading.Event()
    review_done = threading.Event()

    def serve(req):
        body = json.loads(req.content)
        fields = body["response_format"]["json_schema"]["schema"]["properties"]
        prompt = body["messages"][-1]["content"]
        if "characters" in fields:
            data = {"characters": []}
        elif "scenes" in fields:
            scene = _scene_from_source(prompt)
            pid = scene["start_paragraph"]
            scene["location"] = "展厅"
            if pid == "p_000001":
                assert middle_done.wait(5)
            completed.append(pid)
            if pid == "p_000025" and not middle_done.is_set():
                scene["evidence_text"] = paragraphs[23]  # Valid text, wrong paragraph.
                middle_done.set()
            data = {"scenes": [scene]}
        else:
            assert "frames" in fields
            frame = _continuity_from_source(prompt)
            if frame["first"] == 1:
                assert review_done.wait(5)
            else:
                review_done.set()
            data = {"frames": [frame]}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(data)}}]})

    def build(requests, hits):
        with LLMClient(
            endpoint(concurrency=2),
            cache=RequestCache(ws.cache_dir),
            max_repair_attempts=0,
            transport=httpx.MockTransport(serve),
        ) as client:
            build_workspace(ws, to_stage="s3", llm=client)
            assert (client.requests, client.cache_hits) == (requests, hits)
        state = json.loads((ws.artifacts_dir / ".stage_cache.json").read_bytes())["s0_ingest"]
        scenes = json.loads((ws.artifacts_dir / "30_scenes.json").read_bytes())["scenes"]
        assert [s["start_paragraph"] for s in scenes] == ["p_000001", "p_000025", "p_000049"]
        return scenes, state.get("failed_windows", {})

    partial, issues = build(6, 0)  # One cast request, three scene windows, two reviews.
    assert sorted(completed) == ["p_000001", "p_000025", "p_000049"]
    assert completed.index("p_000025") < completed.index("p_000001")
    assert issues == {"s3_scenes": [["S3_FALLBACK", "p_000025"]]}
    assert [s["needs_review"] for s in partial] == [False, True, False]
    assert [partial[i]["title"] for i in (0, 2)] == [paragraphs[0], paragraphs[48]]
    repaired, issues = build(1, 4)
    assert not issues and not any(s["needs_review"] for s in repaired)
    assert [s["title"] for s in repaired] == paragraphs[::24]
    assert (repaired[0], repaired[2]) == (partial[0], partial[2])
    assert build(0, 0) == (repaired, {})
    assert completed[3:] == ["p_000025"]


def _narrated_response(req, direction):
    body = json.loads(req.content)
    fields = body["response_format"]["json_schema"]["schema"]["properties"]
    prompt = body["messages"][-1]["content"]
    data = {}
    if "characters" in fields:
        data = {"characters": []}
    if "scenes" in fields:
        data = {"scenes": [_scene_from_source(prompt)]}
    if "frames" in fields:
        data = {"frames": [_continuity_from_source(prompt)]}
    if "segments" in fields:
        data = {
            "segments": [
                {"segment_id": sid, "block_type": "narration"}
                for sid in sorted(set(re.findall(r"p_\d+\.s\d+", prompt)))
            ]
        }
    if "music_tag" in fields and direction(prompt) is False:
        return httpx.Response(200, json={"choices": [{"message": {"content": "invalid"}}]})
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(data)}}]})


@pytest.mark.parametrize("switch_model, edit", [(False, "beat"), (False, "field"), (True, "field")])
def test_offline_review_preserves_model_for_subsequent_append(tmp_path, switch_model, edit):
    source = tmp_path / "serial.txt"
    source.write_text("第一章 展馆\n钟面映着彩光。", encoding="utf-8")
    ws = init_workspace(source, tmp_path / "serial.n2s", encoding="utf-8")
    directed = []

    def build(model="mock"):
        with LLMClient(
            endpoint().model_copy(update={"model": model}),
            max_repair_attempts=0,
            transport=httpx.MockTransport(lambda req: _narrated_response(req, directed.append)),
        ) as client:
            package, report = build_workspace(ws, llm=client)
            assert report.ok
            return package, client.requests

    def provenance():
        state = json.loads((ws.artifacts_dir / ".stage_cache.json").read_bytes())
        return state["s0_ingest"]["built_chapters"]["llm"]

    package, _ = build()
    fingerprint = provenance()
    assert len(directed) == 1 and "mock" in fingerprint
    scene = next(iter(package.scenes.values()))
    line = next(b for b in scene.blocks if b.type == "narration")
    change = (
        {"op": "set_scene_beat", "value": {"kind": "accent", "pause_sec": 0.6}}
        if edit == "beat"
        else {"op": "set_block_field", "field": "action", "value": "nod"}
    )
    result = ReviewService(ws).add_override(
        {**change, "anchor": {"segment": line.source_refs[0].segment}}
    )
    assert result["rebuild"]["ok"]
    assert provenance() == fingerprint
    assert build()[1] == 0
    directed.clear()
    with ws.source_file.open("a", encoding="utf-8") as out:
        out.write("\n第二章 剧院\n幕布映着彩光。")
    model = "replacement" if switch_model else "mock"
    appended, _ = build(model)
    assert len(appended.scenes) == 2
    assert len(directed) == (2 if switch_model else 1)
    assert any("场景标题：第二章" in prompt for prompt in directed)
    assert (provenance() != fingerprint) == switch_model
    assert build(model)[1] == 0


def test_append_keeps_direction_warning_until_the_author_rebuilds_that_chapter(tmp_path):
    source = tmp_path / "novel.txt"
    source.write_text("第一章 出发\n雨停了。\n第二章 抵达\n雪化了。", encoding="utf-8")
    ws = init_workspace(source, tmp_path / "novel.n2s", encoding="utf-8")
    digest = ingest(ws.source_file).normalized_sha256
    directed = []

    def direction(prompt):
        directed.append("出发" if "场景标题：第一章" in prompt else "抵达")
        return len(directed) != 1

    def build(chapter, force=False):
        events = []
        with LLMClient(
            endpoint(),
            cache=RequestCache(ws.cache_dir),
            max_repair_attempts=0,
            transport=httpx.MockTransport(lambda req: _narrated_response(req, direction)),
        ) as client:
            _, report = build_chapter_selection(
                ws,
                [chapter],
                expected_source_sha256=digest,
                llm=client,
                force=force,
                on_progress=events.append,
            )
            assert report.ok
            return client.requests, [e["log"] for e in events if e.get("status") == "warning"]

    _, warnings = build("ch_0001")
    assert len(warnings) == 1 and "第一章 出发" in warnings[0]
    assert build("ch_0002")[1] == warnings
    assert build("ch_0001") == (0, [])
    assert build("ch_0001", force=True) == (1, [])
    assert directed == ["出发", "抵达", "出发"]
    assert not json.loads((ws.artifacts_dir / ".stage_cache.json").read_bytes())["s0_ingest"][
        "failed_windows"
    ]


def test_quote_batches_keep_original_order_and_repair_only_missing_rows():
    doc = ingest_text("\n".join(f"他心里“咯噔{i}”一声。" for i in range(36)))
    ids = [s.id for s in doc.segments if s.kind == "quote"]
    second = threading.Event()

    def serve(req):
        source = json.loads(req.content)["messages"][-1]["content"].partition("<source>")[2]
        words = re.findall("⟦(.*?)⟧", source)
        if words[0] == "“咯噔0”":
            assert second.wait(3)
            words.pop()
        elif words[0] == "“咯噔18”":
            second.set()
        else:
            assert words == ["“咯噔17”"]
        items = [dict(index=i, text=word, role="mention") for i, word in enumerate(words)]
        text = json.dumps({"items": items})
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    issues = []
    with LLMClient(endpoint(concurrency=2), transport=httpx.MockTransport(serve)) as client:
        client._probed = True
        roles = _review_embedded_quotes(
            doc, group_segments(doc.segments), client, set(ids), issues, {}, 2
        )
        assert client.requests == 3
    assert list(roles) == ids and set(roles.values()) == {"mention"}
    assert not issues


def test_parallel_direction_reports_completion_but_commits_issues_in_reading_order():
    doc = ingest_text("岸上雨急。\n山间月明。")
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=p.id,
                title=p.text,
                chapter_id=p.chapter_id,
                start_paragraph=p.id,
                end_paragraph=p.id,
            )
            for p in doc.paragraphs
        ]
    )
    progress, issues = [], []
    second_done = threading.Event()

    def serve(req):
        if "岸上雨急" in json.loads(req.content)["messages"][-1]["content"]:
            assert second_done.wait(3)
        return httpx.Response(200, json={"choices": [{"message": {"content": "invalid"}}]})

    def observe(done, total):
        progress.append((done, total))
        if done == 1:
            second_done.set()

    with LLMClient(
        endpoint(concurrency=2), transport=httpx.MockTransport(serve), max_repair_attempts=0
    ) as client:
        client._probed = True
        result = direct_scenes(
            doc,
            EntityTable(),
            plans,
            SceneAnnotationsDocument(),
            llm=client,
            issues=issues,
            on_progress=observe,
        )
        assert client.requests == 2
    assert progress == [(0, 2), (1, 2), (2, 2)]
    assert [s.scene_key for s in result.scenes] == [p.id for p in doc.paragraphs]
    assert [(i.code, i.location) for i in issues] == [
        ("S6_LLM_FALLBACK", p.id) for p in doc.paragraphs
    ]


def test_replay_of_remote_cache_never_opens_network(tmp_path):
    cache = RequestCache(tmp_path)
    ep = endpoint().model_copy(update={"locality": "remote"})
    with LLMClient(
        ep, allow_remote=True, transport=httpx.MockTransport(lambda _: answer()), cache=cache
    ) as original:
        call(original, "a")
    with LLMClient(
        ep,
        mode="replay",
        cache=cache,
        transport=httpx.MockTransport(lambda _: pytest.fail("network")),
    ) as reader:
        assert call(reader, "a").cache_hit and reader.requests == 0
        from n2s.llm import LLMTransportError

        with pytest.raises(LLMTransportError):
            call(reader, "absent")


@pytest.mark.parametrize("status", [401, 402, 403, 429])
def test_refusal_stops_all_subsequent_requests_and_keeps_successful_windows(status, tmp_path):
    responses = iter(
        [answer(), httpx.Response(status, json={"error": {"code": "insufficient_quota"}})]
    )
    cache = RequestCache(tmp_path)
    with LLMClient(
        endpoint(), transport=httpx.MockTransport(lambda _: next(responses)), cache=cache
    ) as client:
        client.stop_on_refusal = True
        updates = []
        client.on_usage = updates.append
        assert call(client, "first").value.value == 7
        for text in ["second", "third"]:
            with pytest.raises(GenerationBlocked, match=str(status)):
                call(client, text)
        assert client.requests == 2 and client.failed_requests == 1
        assert updates[-1]["failed_requests"] == 1
    with LLMClient(
        endpoint(), transport=httpx.MockTransport(lambda _: answer()), cache=cache
    ) as resumed:
        assert call(resumed, "first").cache_hit
        assert not call(resumed, "second").cache_hit
        assert resumed.requests == 1 and resumed.usage.total_tokens == 19
        assert resumed.metrics()["reasoning_tokens"] == 6


def test_reasoning_capability_fallback_throttle_and_truncation(tmp_path):
    payloads = []
    delays = []
    responses = iter(
        [
            httpx.Response(400, text="unsupported reasoning_effort"),
            httpx.Response(429, headers={"Retry-After": "8"}),
            answer("length"),
            answer(),
        ]
    )

    def respond(request):
        payloads.append(json.loads(request.content))
        return next(responses)

    with LLMClient(
        endpoint(reasoning_effort="low"),
        transport=httpx.MockTransport(respond),
        sleep=delays.append,
        cache=RequestCache(tmp_path),
    ) as client:
        with pytest.raises(ContextOverflow):
            call(client, "one")
        assert client._concurrency == 2 and delays == [8]
        assert client.metrics()["unsupported_controls"] == 1
        assert payloads[0]["reasoning_effort"] == "low"
        assert all("reasoning_effort" not in p and p["max_tokens"] == 900 for p in payloads[1:])
        assert not call(client, "one").cache_hit and call(client, "one").cache_hit
        assert client.metrics()["failed_requests"] == 3
        assert client.metrics()["completion_tokens"] == 16


def test_concurrent_workers_cannot_all_spend_the_last_budget():
    with LLMClient(
        endpoint(price_per_mtok_in=1_000_000),
        max_cost_cny=11,
        transport=httpx.MockTransport(lambda _: answer()),
    ) as client:
        with ThreadPoolExecutor(4) as pool:
            futures = [pool.submit(call, client, str(i)) for i in range(8)]
        assert sum(isinstance(f.exception(), BudgetExceeded) for f in futures) == 7
        assert client.spent_cny == 11 and client.requests == 1


@pytest.mark.parametrize("behavior", ["accepted", "rejected", "ignored"])
def test_explicit_no_thinking_never_silently_spends_reasoning_tokens(behavior):
    def handler(request):
        body = json.loads(request.content)
        assert body["thinking"] == {"type": "disabled"} and "reasoning_effort" not in body
        if behavior == "rejected":
            return httpx.Response(400, text="unsupported thinking parameter")
        if behavior == "ignored":
            return answer()
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"value":7}'}}]})

    with LLMClient(
        endpoint(reasoning_effort="disabled"), transport=httpx.MockTransport(handler)
    ) as client:
        if behavior == "accepted":
            assert call(client, "one").value.value == 7
        else:
            with pytest.raises(GenerationBlocked):
                call(client, "one")
            with pytest.raises(GenerationBlocked):
                call(client, "two")
            assert client.metrics()["unsupported_controls"] == 1
        assert client.requests == 1


@pytest.mark.parametrize("action,status", [("resume", "succeeded"), ("cancel", "cancelled")])
def test_user_can_pause_then_resume_or_cancel_without_another_request(action, status):
    runner = StudioJobRunner()
    started, release, passed = threading.Event(), threading.Event(), threading.Event()

    def task(progress):
        progress({"stage": "s4_annotate", "status": "usage", "generation": {"requests": 3}})
        started.set()
        assert release.wait(5)
        progress({"stage": "s4_annotate", "status": "checkpoint"})
        passed.set()
        return {}

    try:
        job = runner.submit("p", "full_build", task)
        assert started.wait(5)
        assert runner.control(job.job_id, "pause").paused
        release.set()
        assert not passed.wait(0.05)
        runner.control(job.job_id, action)
        done = runner.wait(job.job_id, 5)
        assert done.status == status and done.generation["requests"] == 3
        assert passed.is_set() == (action == "resume")
    finally:
        release.set()
        runner.shutdown()


def test_daemon_shutdown_stops_active_and_queued_jobs_before_next_request():
    runner = StudioJobRunner()
    started, release = threading.Event(), threading.Event()

    def task(progress):
        started.set()
        assert release.wait(5)
        progress({"status": "checkpoint"})
        return {}

    active = runner.submit("p", "full_build", task)
    assert started.wait(5)
    queued = runner.submit("p", "full_build", lambda _: {})
    runner.shutdown(timeout=0)
    release.set()
    assert runner.wait(active.job_id, 5).status == "cancelled"
    assert runner.wait(queued.job_id, 5).status == "cancelled"


def test_one_routed_reasoning_reply_does_not_enable_thinking_for_subsequent_calls():
    payloads = []

    def serve(req):
        payloads.append(json.loads(req.content))
        return answer()

    ep = endpoint().model_copy(update={"model": "deepseek/deepseek-v4.1-flash"})
    with LLMClient(ep, transport=httpx.MockTransport(serve)) as client:
        call(client, "甲")
        call(client, "乙")
        assert [p.get("thinking") for p in payloads] == [{"type": "disabled"}] * 2
        assert client.metrics()["unsupported_controls"] == 1
        assert client.metrics()["reasoning_tokens"] == 12


def test_flash_auto_mode_falls_back_once_and_attributes_each_request():
    payloads = []

    def serve(req):
        payloads.append(json.loads(req.content))
        if len(payloads) == 1:
            return httpx.Response(422, text="unsupported thinking mode")
        return answer()

    ep = endpoint().model_copy(update={"model": "deepseek/deepseek-v4.1-flash"})
    with LLMClient(ep, transport=httpx.MockTransport(serve)) as client:
        call(client, "甲")
        call(client, "乙")
        assert payloads[0]["thinking"] == {"type": "disabled"}
        assert all("thinking" not in p for p in payloads[1:])
        assert client.metrics()["unsupported_controls"] == 1
        log = client.request_log()
        assert [r["reason"] for r in log] == ["initial", "control_fallback", "initial"]
        assert {r["stage"] for r in log} == {"s4_speakers"}
        assert sum(r["prompt_tokens"] for r in log) == 22
        assert all("messages" not in row for row in log)


def test_request_log_distinguishes_repair_fallback_and_transport_retry():
    responses = iter(
        [
            httpx.Response(429),
            httpx.Response(400, text="unsupported response_format"),
            httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]}),
            answer(),
        ]
    )
    with LLMClient(
        endpoint(), transport=httpx.MockTransport(lambda _: next(responses)), sleep=lambda _: None
    ) as client:
        client.complete_structured(
            stage="test",
            prompt=RenderedPrompt(
                system="test", user="private", json_schema=Result.model_json_schema()
            ),
            output_model=Result,
        )
        assert [r["reason"] for r in client.request_log()] == [
            "initial",
            "transport_retry",
            "schema_fallback",
            "json_repair",
        ]
        assert len(client.request_log(2)) == 2
        assert "private" not in str(client.request_log())


def test_bad_model_never_retries_other_response_formats():
    def bad_model(_):
        return httpx.Response(400, text="unknown model")

    with LLMClient(endpoint(), transport=httpx.MockTransport(bad_model)) as client:
        from n2s.llm.client import LLMTransportError

        with pytest.raises(LLMTransportError, match="unknown model"):
            client.complete_structured(
                stage="test",
                prompt=RenderedPrompt(
                    system="test", user="q", json_schema=Result.model_json_schema()
                ),
                output_model=Result,
            )
        assert client.requests == 1


def test_waiting_worker_rechecks_cancellation_before_sending():
    started, waiting, release, cancelled = (threading.Event() for _ in range(4))

    def serve(req):
        started.set()
        assert release.wait(5)
        return answer()

    def checkpoint():
        if cancelled.is_set():
            raise InterruptedError

    with LLMClient(endpoint(concurrency=1), transport=httpx.MockTransport(serve)) as client:
        client.before_request = checkpoint

        def another():
            waiting.set()
            return call(client, "next")

        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(call, client, "first")
            assert started.wait(5)
            next_job = pool.submit(another)
            assert waiting.wait(5)
            cancelled.set()
            release.set()
            assert first.result(timeout=5).value.value == 7
            with pytest.raises(InterruptedError):
                next_job.result(timeout=5)
        assert client.requests == 1 and client._active == 0


def test_concurrent_flash_workers_share_one_capability_check():
    payloads = []

    def serve(req):
        payloads.append(json.loads(req.content))
        if "thinking" in payloads[-1]:
            return httpx.Response(400, text="unsupported thinking")
        return answer()

    ep = endpoint().model_copy(update={"model": "deepseek-v4.1-flash"})
    with (
        LLMClient(ep, transport=httpx.MockTransport(serve)) as client,
        ThreadPoolExecutor(4) as workers,
    ):
        assert all(
            r.value.value == 7 for r in workers.map(lambda i: call(client, str(i)), range(8))
        )
        assert sum("thinking" in p for p in payloads) == 1
        assert len(client.request_log()) == client.requests == 9


@pytest.mark.parametrize(
    "model,auto",
    [
        ("deepseek-v3-1", True),
        ("deepseek-v3-2", True),
        ("deepseek/DeepSeek-V3.1", True),
        ("deepseek-v3.2", True),
        ("gateway/deepseek-v4.1-flash", True),
        ("deepseek-v3-10", False),
        ("deepseek-v3.20", False),
        ("other-v3-1", False),
    ],
)
def test_reasoning_auto_uses_version_boundaries(model, auto):
    ep = endpoint().model_copy(update={"model": model})
    assert ep.auto_disable_thinking is auto
    assert not ep.model_copy(update={"reasoning_effort": "high"}).auto_disable_thinking
