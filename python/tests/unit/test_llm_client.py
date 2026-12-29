import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from pydantic import BaseModel, ValidationError

from n2s.llm import (
    BudgetExceeded,
    ContextOverflow,
    LLMClient,
    LLMEndpoint,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
    RenderedPrompt,
    RequestCache,
)
from n2s.llm.client import extract_json


class Answer(BaseModel):
    value: str


def prompt() -> RenderedPrompt:
    return RenderedPrompt(
        system="只输出 JSON",
        user="请回答",
        schema_name="Answer",
        json_schema={
            "title": "Answer",
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
            "additionalProperties": False,
        },
    )


def completion(content: str, prompt_tokens: int = 10, completion_tokens: int = 5) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
        },
    )


def endpoint(**overrides) -> LLMEndpoint:
    data = {
        "name": "test",
        "base_url": "http://127.0.0.1:9/v1",
        "model": "test-model",
        "locality": "local",
        "max_context_tokens": 32768,
    }
    data.update(overrides)
    return LLMEndpoint(**data)


def make_client(handler, **kwargs):
    return LLMClient(
        kwargs.pop("endpoint", endpoint()),
        transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
        **kwargs,
    )


def test_privacy_gate_blocks_remote_before_any_request() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return completion('{"value": "x"}')

    client = make_client(handler, endpoint=endpoint(locality="remote"))
    with pytest.raises(PrivacyBlocked):
        client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)
    assert calls == []


def test_json_schema_request_and_usage() -> None:
    payloads = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return completion('{"value": "ok"}', 100, 20)

    client = make_client(handler)
    result = client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)

    assert result.value.value == "ok"
    assert result.usage.prompt_tokens == 100
    assert result.usage.completion_tokens == 20
    assert payloads[0]["response_format"]["type"] == "json_schema"
    assert payloads[0]["response_format"]["json_schema"]["schema"]["title"] == "Answer"
    assert payloads[0]["temperature"] == 0


def test_degrades_to_json_object_then_plain_text() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload.get("response_format"))
        if len(seen) == 1:
            return httpx.Response(400, text="response_format json_schema is not supported")
        return completion('```json\n{"value": "fallback"}\n```')

    client = make_client(handler)
    result = client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)

    assert result.value.value == "fallback"
    assert seen[0]["type"] == "json_schema"
    assert seen[1]["type"] == "json_object"


def test_plain_text_level_when_json_object_also_rejected() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload.get("response_format"))
        if payload.get("response_format"):
            return httpx.Response(400, text="response_format is not supported")
        return completion('这里是结果：{"value": "plain"}')

    client = make_client(handler)
    result = client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)

    assert result.value.value == "plain"
    assert seen[-1] is None


def test_repair_retry_sends_validation_error() -> None:
    messages = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        messages.append(payload["messages"])
        if len(messages) == 1:
            return completion('{"wrong": 1}')
        return completion('{"value": "fixed"}')

    client = make_client(handler)
    result = client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)

    assert result.value.value == "fixed"
    assert result.attempts == 2
    assert "不符合要求" in messages[1][-1]["content"]
    assert client.request_log()[1]["repair_for"] == "missing:1"


def test_repair_log_preserves_stage_without_recording_private_values():
    from n2s.llm.prompts import load_prompt

    class Batch(BaseModel):
        items: list[Answer]

    messages = []
    private = "不应该在日志里出现"

    def respond(request):
        messages.append(json.loads(request.content)["messages"])
        if len(messages) == 1:
            return completion(
                json.dumps(
                    {"items": [{"value": {private: i}} for i in range(20)]}, ensure_ascii=False
                )
            )
        return completion('{"items":[{"value":"fixed"}]}')

    rendered = load_prompt("s3_continuity").render(
        source=private, names=[], first=1, last=1, previous=""
    )
    with make_client(respond) as client:
        client.complete(rendered, Batch)
        client.complete(rendered, Batch, stage="explicit")
        log = client.request_log()
    assert [row["stage"] for row in log] == ["s3_continuity", "s3_continuity", "explicit"]
    assert [row.get("repair_for") for row in log] == [None, "string_type:20", None]
    correction = messages[1][-1]["content"]
    assert "items.0.value" in correction and "另有 12 处" in correction
    assert private not in str(log) and private not in correction
    assert "errors.pydantic.dev" not in correction


def test_repair_exhaustion_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return completion('{"wrong": 1}')

    client = make_client(handler, max_repair_attempts=2)
    with pytest.raises(LLMOutputInvalid) as error:
        client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)
    assert error.value.after_attempts == 3


def test_retries_on_429_and_honours_retry_after() -> None:
    delays = []
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return completion('{"value": "after-retry"}')

    client = LLMClient(
        endpoint(),
        transport=httpx.MockTransport(handler),
        sleep=delays.append,
    )
    result = client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)

    assert result.value.value == "after-retry"
    assert len(attempts) == 2
    assert delays and delays[0] >= 3.5


def test_non_retryable_error_fails_fast() -> None:
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(401, text="unauthorized")

    client = make_client(handler)
    with pytest.raises(LLMTransportError):
        client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)
    assert len(attempts) == 1


def test_cache_hit_avoids_second_request(tmp_path) -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return completion('{"value": "cached"}', 7, 3)

    cache = RequestCache(tmp_path)
    first = make_client(handler, cache=cache)
    second = make_client(handler, cache=cache)

    assert (
        first.complete_structured(stage="s4", prompt=prompt(), output_model=Answer).cache_hit
        is False
    )
    result = second.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)

    assert result.cache_hit is True
    assert result.usage.prompt_tokens == 7
    assert len(calls) == 1


@pytest.mark.parametrize("fail", [False, True])
def test_same_concurrent_request_shares_one_attempt_and_releases_on_error(tmp_path, fail):
    start = threading.Barrier(4)
    attempts = []

    def handler(request):
        attempts.append(request)
        time.sleep(0.1)
        if fail:
            return httpx.Response(400, text="bad request")
        return completion('{"value": "ok"}')

    with make_client(
        handler, endpoint=endpoint(concurrency=4), cache=RequestCache(tmp_path)
    ) as client:

        def request(_):
            start.wait(timeout=5)
            if fail:
                with pytest.raises(LLMTransportError):
                    client.complete(prompt(), Answer)
            else:
                return client.complete(prompt(), Answer)

        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(request, range(4)))
        assert len(attempts) == client.requests == 1
        if fail:
            fail = False
            assert client.complete(prompt(), Answer).value.value == "ok"
            assert client.requests == 2
        else:
            assert sum(r.cache_hit for r in results) == client.cache_hits == 3
            assert len({id(r.value) for r in results}) == 4


def test_cold_concurrent_requests_probe_schema_once_without_thinking():
    formats = []
    start = threading.Barrier(4)

    def handler(request):
        fmt = json.loads(request.content)["response_format"]["type"]
        formats.append(fmt)
        if fmt == "json_schema":
            time.sleep(0.05)
            return httpx.Response(400, text="unsupported response_format")
        return completion('{"value":"ok"}')

    with make_client(handler, endpoint=endpoint(concurrency=4)) as client:

        def ask(_):
            start.wait(timeout=5)
            return client.complete(prompt(), Answer).value.value

        with ThreadPoolExecutor(4) as pool:
            assert list(pool.map(ask, range(4))) == ["ok"] * 4
    assert formats == ["json_schema"] + ["json_object"] * 4


def test_replay_mode_requires_cache(tmp_path) -> None:
    client = make_client(lambda request: completion('{"value": "x"}'), cache=RequestCache(tmp_path))
    client.mode = "replay"
    with pytest.raises(LLMTransportError, match="no cached response"):
        client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)


def test_context_overflow_is_detected_before_sending() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return completion('{"value": "x"}')

    client = make_client(handler, endpoint=endpoint(max_context_tokens=4))
    with pytest.raises(ContextOverflow):
        client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)
    assert calls == []


def test_budget_guard() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return completion('{"value": "x"}', 1_000_000, 1_000_000)

    client = make_client(
        handler,
        endpoint=endpoint(price_per_mtok_in=1.0, price_per_mtok_out=4.0),
        max_cost_cny=1.0,
    )
    with pytest.raises(BudgetExceeded):
        client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)


def test_http_budget_is_shared_by_concurrent_tasks_and_retries():
    attempts = []

    def busy(request):
        attempts.append(request)
        return httpx.Response(503)

    with make_client(busy, max_requests=5, max_retries=10) as client:

        def run(_):
            with pytest.raises(BudgetExceeded):
                client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)

        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(run, range(12)))
        assert len(attempts) == client.requests == len(client.request_log()) == 5
        assert any(r["reason"] == "transport_retry" for r in client.request_log())


def test_http_budget_includes_schema_repair_and_excludes_cache_hits(tmp_path):
    cached = RequestCache(tmp_path)
    with make_client(
        lambda _: completion('{"value":"ok"}'), cache=cached, max_requests=1
    ) as client:
        for _ in range(2):
            client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)
        assert (client.requests, client.cache_hits) == (1, 1)
    with make_client(lambda _: completion("{}"), max_requests=1) as client:
        with pytest.raises(BudgetExceeded):
            client.complete_structured(stage="s4", prompt=prompt(), output_model=Answer)
        assert client.requests == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"value": "a"}', {"value": "a"}),
        ('```json\n{"value": "a"}\n```', {"value": "a"}),
        ('好的，结果如下：\n{"value": "a"}\n以上。', {"value": "a"}),
        ('{"value": "含 } 的花括号"}', {"value": "含 } 的花括号"}),
    ],
)
def test_extract_json(text: str, expected: dict) -> None:
    assert json.loads(extract_json(text)) == expected


def test_extract_json_rejects_garbage() -> None:
    with pytest.raises(ValueError):
        extract_json("没有 JSON")
    with pytest.raises(ValueError):
        extract_json('{"value": "未闭合"')


def test_numeric_dialogue_evidence_uses_source_ids_without_repair():
    from n2s.ingest import ingest_text
    from n2s.stages.ai.dialogue import read_speakers

    doc = ingest_text("夜色正浓。\n程青推开门。\n“门没锁。”\n小周走进来。\n“这里有人。”")
    turns = doc.segments[2::2]
    leads = doc.segments[1::2]
    replies = []
    for review in (False, True):
        items = []
        for t, lead, cid, ref in zip(turns, leads, ["a", "b"], [2, "4"], strict=True):
            row = dict(segment_id=t.id, role="spoken", speaker_id=cid)
            if review:
                row.update(basis="attribution", paragraphs=[ref])
            else:
                row.update(evidence=lead.text, evidence_paragraph=ref)
            items.append(row)
        replies.append(json.dumps({"items": items}, ensure_ascii=False))
    client = make_client(lambda request: completion(replies.pop(0)))
    rows, issues = read_speakers(
        client,
        doc.paragraphs[1:],
        turns,
        {"a": "程青", "b": "小周", "c": "金海"},
        nearby=doc.segments[1:],
    )
    assert not issues and not replies
    assert all(
        rows[t.id].reviewed and rows[t.id].evidence_paragraph == lead.paragraph_id
        for t, lead in zip(turns, leads, strict=True)
    )
    assert [r["reason"] for r in client.request_log()] == ["initial", "initial"]


@pytest.mark.parametrize("invalid", [True, 2.5, -3, 0])
def test_numeric_dialogue_refs_do_not_coerce_other_types_or_ids(invalid):
    from n2s.stages.ai.dialogue import _SpeakerDecision

    row = dict(
        segment_id="p_000003.s01",
        role="spoken",
        speaker_id="b",
        basis="attribution",
        paragraphs=[invalid],
    )
    with pytest.raises(ValidationError):
        _SpeakerDecision(**row)
    with pytest.raises(ValidationError):
        _SpeakerDecision(**{**row, "paragraphs": [2], "speaker_id": 2})


def test_review_rejects_paragraph_number_outside_excerpt():
    from n2s.ingest import ingest_text
    from n2s.stages.ai.dialogue import _adjudicate

    doc = ingest_text("许周说：\n“谁来？”\n乔云举起手。\n“我来。”")
    t = doc.segments[-1]
    item = dict(segment_id=t.id, role="spoken", speaker_id="q", basis="attribution", paragraphs=[1])
    client = make_client(lambda request: completion(json.dumps({"items": [item]})))
    issues = []
    rows = _adjudicate(
        client,
        {p.id: p.text for p in doc.paragraphs[-2:]},
        {t.id: t},
        {"q": "乔云"},
        {},
        {},
        issues,
        doc.segments[-2:],
        {t.id: set()},
        {},
    )
    assert not rows and not issues
    assert len(client.request_log()) == 1
