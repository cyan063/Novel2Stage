"""作品工坊后端：work.json、收件箱、章节清单与按章节生成（设计文档 6.16.2 / 6.16.8）。"""

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import httpx
import pytest

from n2s.core.loader import load_package
from n2s.core.stage_adaptation import reconstruct_verbatim_text
from n2s.ingest import ingest_text
from n2s.ingest.config import IngestConfig
from n2s.llm import LLMClient, LLMEndpoint
from n2s.pipeline.runner import build_workspace, load_workspace
from n2s.pipeline.workspace import trial_excerpt
from n2s.studio import StudioService, create_studio_server
from n2s.studio.image_gen import FakeImageBackend
from n2s.studio.models import ImportProjectRequest, ReingestRequest
from n2s.studio.story_brief import SOURCE_SAMPLE_LIMIT, _source_samples
from n2s.studio.work import WorkConfig, load_work, patch_work, save_work, work_path
from n2s.studio.workshop import (
    MAX_INBOX_ITEMS,
    build_inbox,
    chapter_rows,
    inbox_from_review_issues,
    normalize_provider_item,
    overview_next_step,
)

TOKEN = "ws-token"
NOVEL = (
    "第一章 雪夜\n\n沈舟握紧断剑说道：“今夜风雪太急。”\n\n"
    "苏晚晴低声道：“当心门外有人。”\n\n"
    "第二章 古刹\n\n钟声悠远，沈舟回首叹道：“十年血仇，终有水落石出。”\n\n"
    "第三章 渡口\n\n苏晚晴按住剑柄答道：“渡口已有埋伏。”\n"
)


def _call(
    base: str, method: str, path: str, body: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{base}{path}", data=data, method=method)
    req.add_header("X-N2S-Token", TOKEN)
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=utf-8")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


@pytest.fixture()
def env(tmp_path: Path):
    svc = StudioService(tmp_path / "ws", settings_path=tmp_path / "settings.json", token=TOKEN)
    server, _ = create_studio_server(tmp_path / "ws", port=0, service=svc)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    code, proj = _call(
        base, "POST", "/api/studio/projects/import", {"text_content": NOVEL, "title": "工坊测试"}
    )
    assert code == 201
    try:
        yield base, svc, proj["project_id"], tmp_path
    finally:
        server.shutdown()
        server.server_close()
        svc.close()


def test_work_defaults_roundtrip_and_unknown_fields_preserved(tmp_path: Path) -> None:
    ws = tmp_path / "p.n2s"
    ws.mkdir()
    assert load_work(ws).model_dump()["schema_version"] == 1
    assert not load_work(ws).auto_exploration
    work_path(ws).write_text(
        json.dumps({"genre_preset": "wuxia", "future": {"a": 1}, "chapters": {"c": {"zz": 9}}}),
        encoding="utf-8",
    )
    loaded = load_work(ws)
    assert loaded.genre_preset == "wuxia"
    save_work(ws, loaded)
    raw = json.loads(work_path(ws).read_text(encoding="utf-8"))
    assert raw["future"] == {"a": 1} and raw["chapters"]["c"]["zz"] == 9


def test_story_brief_sampling_keeps_context_within_budget() -> None:
    novel = "www.example.org\n内容简介：边城与星海。\n第一卷 边城\n"
    for i in range(1, 101):
        if i == 45:
            novel += "第二卷 星海\n"
        novel += f"第{i}章 出航\n“寒暄。”\n"
        if i != 2:
            novel += "旧港的灯塔照亮了海面。" * 5 + "\n【系统启动】\n"
        novel += "“舰队已经出发。”\n" * 90
    samples = _source_samples(ingest_text(novel, IngestConfig(allow_long=True)))
    assert sum(len(value) for s in samples for value in s.values()) <= SOURCE_SAMPLE_LIMIT
    assert "第一卷 边城" in samples[0]["outline"] and "第二卷 星海" in samples[0]["outline"]
    assert samples[1]["preface"] == "内容简介：边城与星海。"
    assert [s["chapter"] for s in samples[2:]] == [
        f"第{i}章 出航" for i in (1, 2, 3, 4, 16, 36, 61, 86)
    ]
    assert samples[2]["text"].startswith("旧港") and "【系统启动】" in samples[2]["text"]
    assert "舰队已经出发" in samples[3]["text"]
    single = ingest_text("初夏。" * 3000 + "深冬。" * 1000)
    assert "深冬" in _source_samples(single)[-1]["text"]


def _brief_model(svc, monkeypatch, draft, *, rates=(None, None), usage=None, **style):
    messages: dict[str, list[str]] = {}
    endpoint = LLMEndpoint(
        name="mock",
        base_url="http://localhost/v1",
        model="test",
        locality="local",
        price_per_mtok_in=rates[0],
        price_per_mtok_out=rates[1],
    )

    def respond(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        name = payload["response_format"]["json_schema"]["name"]
        messages.setdefault(name, []).append(payload["messages"][1]["content"])
        response = {}
        if name == "_BriefResponse" and draft:
            response = {"story_brief": draft, **style}
        elif name == "S3ScenesResponse":
            line = messages[name][-1].split("<source>\n", 1)[1].splitlines()[0]
            pid, _, text = line.split(" ", 2)
            response = {
                "scenes": [dict(start_paragraph=pid.strip("[]"), title=text, evidence_text=text)]
            }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(response)}}], "usage": usage}
        )

    def make_client(*_args) -> LLMClient:
        return LLMClient(endpoint, transport=httpx.MockTransport(respond), max_repair_attempts=0)

    monkeypatch.setattr(svc, "_llm_factory", make_client)
    return messages, make_client


@pytest.mark.parametrize(
    ("evidence", "accepted"),
    [("渡口已有埋伏", True), ("渡口已无埋伏", False), ("古刹", False)],
)
def test_art_suggestion_reuses_brief_call_and_never_overwrites_a_choice(
    env, monkeypatch, evidence, accepted
):
    _, svc, pid, _ = env
    chosen = "柔和粉彩与靛色阴影"
    svc.update_settings({"locality": "local"})
    svc.set_asset_plan_content(pid, {"visual_style": chosen})
    suggested = "冷调细线，金色边缘光"
    messages, _ = _brief_model(
        svc, monkeypatch, "古典群像", visual_style=suggested, style_evidence=evidence
    )
    job = svc.generate_chapters(pid, [0, 1, 2], cumulative=True)
    done = svc.jobs.wait(job.job_id, timeout=40)
    assert done.status == "succeeded", done.error
    assert len(messages["_BriefResponse"]) == 1
    data = svc.list_content_packs(pid)
    assert data["suggested_visual_style"] == (suggested if accepted else "")
    assert data["active"]["visual_style"] == chosen


def test_story_brief_draft_is_independent_and_saved_edits_reach_adaptation(
    env, monkeypatch
) -> None:
    base, svc, pid, _ = env
    project = f"/api/studio/projects/{pid}"
    draft = "冷峻武侠，山寺与渡口是反复出现的空间。"
    edited = "架空王朝的江湖公案，沿江渡口是主要舞台。"
    messages, make_client = _brief_model(svc, monkeypatch, draft)
    assert _call(base, "PUT", f"{project}/work", {"privacy": {"local_only": True}})[0] == 200
    assert _call(base, "POST", f"{project}/jobs", {"kind": "extract_characters"})[0] == 403
    assert _call(base, "POST", f"{project}/jobs", {"kind": "draft_story_brief"})[0] == 403
    assert not messages
    svc.update_settings({"locality": "local"})

    def run_job(kind: str) -> dict[str, Any]:
        status, job = _call(base, "POST", f"{project}/jobs", {"kind": kind})
        assert status == 202, job
        completed = svc.jobs.wait(job["job_id"], timeout=10)
        assert completed is not None and completed.status == "succeeded", completed
        return completed.summary

    svc.reingest_project(pid, ReingestRequest(selected_chapter_indices=[0]))
    assert run_job("draft_story_brief")["story_brief"] == draft
    assert list(messages) == ["_BriefResponse"]
    sample = messages["_BriefResponse"][0]
    assert all(text in sample for text in ("雪夜", "古刹", "渡口已有埋伏"))
    run_job("extract_characters")
    assert len(messages["_BriefResponse"]) == 1
    assert _call(base, "GET", f"{project}/work")[1]["story_brief"] is None

    run_job("full_build")
    assert "雪夜" in messages["_BriefResponse"][-1]
    assert "渡口已有埋伏" not in messages["_BriefResponse"][-1]
    assert _call(base, "GET", f"{project}/work")[1]["story_brief"] == draft
    ws = load_workspace(svc._project_dir(pid))
    with make_client() as client:
        build_workspace(ws, llm=client, to_stage="s6_direction")
        assert draft in messages["S3ScenesResponse"][-1]
        assert draft in messages["LLMDirectionResponse"][-1]

        assert _call(base, "PUT", f"{project}/work", {"story_brief": f"  {edited}  "})[0] == 200
        build_workspace(ws, llm=client, to_stage="s6_direction")
        assert edited in messages["S3ScenesResponse"][-1]
        assert edited in messages["ContinuityResponse"][-1]
        assert edited in messages["LLMDirectionResponse"][-1]

    run_job("full_build")
    assert len(messages["_BriefResponse"]) == 2
    assert run_job("draft_story_brief")["story_brief"] == draft
    assert _call(base, "GET", f"{project}/work")[1]["story_brief"] == edited


@pytest.mark.parametrize("cumulative", [False, True])
def test_first_online_selection_never_samples_unselected_chapters(
    env, monkeypatch, cumulative
) -> None:
    _, svc, _, _ = env
    novel = NOVEL + "第四章 远山\n" + "山中松林覆雪。" * 900
    pid = svc.import_project(ImportProjectRequest(text_content=novel, title="全书取样"))[
        "project_id"
    ]
    svc.reingest_project(pid, ReingestRequest(selected_chapter_indices=[0]))
    svc.update_settings({"locality": "local"})
    messages, _ = _brief_model(svc, monkeypatch, "江湖")
    estimate = svc.estimate_chapters(pid, [0, 2])
    assert estimate["estimate"]["units"] == estimate["char_count"]
    assert estimate["brief_chars"] == 0
    assert svc.estimate_chapters(pid, [0, 1, 2, 3])["brief_chars"] == SOURCE_SAMPLE_LIMIT
    job = svc.generate_chapters(pid, [0, 2], cumulative=cumulative)
    result = svc.jobs.wait(job.job_id, timeout=30)
    assert result.status == "succeeded", result
    assert messages and "_BriefResponse" not in messages
    assert result.generation["requests"] == sum(map(len, messages.values()))
    assert result.generation["unmetered_requests"] == result.generation["requests"]
    assert result.generation["estimated_cost_cny"] is None
    assert [c["cost_incomplete"] for c in svc.get_chapters(pid)["chapters"]] == [
        True,
        False,
        True,
        False,
    ]
    prompts = json.dumps(messages, ensure_ascii=False)
    assert "古刹" not in prompts and "山中松林覆雪" not in prompts
    assert svc.get_work(pid)["story_brief"] is None
    assert svc.estimate_chapters(pid, [1])["brief_chars"] == 0
    job = svc.generate_chapters(pid, [1], cumulative=cumulative)
    assert svc.jobs.wait(job.job_id, timeout=30).status == "succeeded"
    assert "_BriefResponse" not in messages
    assert "山中松林覆雪" not in json.dumps(messages, ensure_ascii=False)


@pytest.mark.parametrize("rates, metered", [((2, 5), True), ((2, None), True), ((2, 5), False)])
def test_final_usage_covers_disjoint_ranges_and_marks_unknown_prices(
    env, monkeypatch, rates, metered
):
    _, svc, pid, _ = env
    svc.update_settings({"locality": "local"})
    usage = {"prompt_tokens": 50, "completion_tokens": 30} if metered else None
    messages, _ = _brief_model(svc, monkeypatch, "概览", rates=rates, usage=usage)
    job = svc.generate_chapters(pid, [0, 2], cumulative=False)
    result = svc.jobs.wait(job.job_id, timeout=30)
    assert result.status == "succeeded"
    totals = result.summary["generation"]
    count = sum(map(len, messages.values()))
    assert totals["requests"] == count > 1
    assert totals["prompt_tokens"] == (50 * count if metered else 0)
    assert totals["completion_tokens"] == (30 * count if metered else 0)
    rows = svc.get_chapters(pid)["chapters"]
    known = metered and rates[1] is not None
    assert [r["cost_incomplete"] for r in rows] == [not known, False, not known]
    if known:
        assert result.cost_cny == totals["estimated_cost_cny"] == pytest.approx(0.00025 * count)
        assert svc.ledger.work_spent(pid) == pytest.approx(result.cost_cny)
    else:
        assert totals["estimated_cost_cny"] is None


@pytest.mark.parametrize("garbage", ["{not json", "[]", '"x"', '{"chapters": 5}', ""])
def test_work_corrupt_file_degrades_to_defaults_without_overwriting(
    tmp_path: Path, garbage: str
) -> None:
    ws = tmp_path / "p.n2s"
    ws.mkdir()
    work_path(ws).write_text(garbage, encoding="utf-8")
    assert load_work(ws).privacy.local_only
    assert work_path(ws).read_text(encoding="utf-8") == garbage


def test_damaged_settings_restore_previous_values_without_reenabling_remote(tmp_path):
    patch_work(tmp_path, {"story_brief": "旧街桥边", "budget": {"limit": 8}})
    patch_work(tmp_path, {"privacy": {"local_only": True}})
    work_path(tmp_path).write_bytes(b"{broken")
    restored = load_work(tmp_path)
    assert restored.story_brief == "旧街桥边" and restored.budget.limit == 8
    assert restored.privacy.local_only
    patch_work(tmp_path, {"genre_preset": "wuxia"})
    assert next(tmp_path.glob("work.damaged-*.json")).read_bytes() == b"{broken"
    assert load_work(tmp_path).privacy.local_only


def test_patch_work_deep_merges_objects_and_never_downgrades_schema(tmp_path: Path) -> None:
    ws = tmp_path / "p.n2s"
    ws.mkdir()
    patch_work(ws, {"privacy": {"local_only": True}, "genre_preset": "wuxia"})
    out = patch_work(ws, {"budget": {"limit": 5.0}, "schema_version": 0})
    assert out.privacy.local_only is True and out.budget.limit == 5.0
    assert out.genre_preset == "wuxia" and out.schema_version == 1


def test_work_rejects_negative_budget_and_invalid_importance(tmp_path: Path) -> None:
    ws = tmp_path / "p.n2s"
    ws.mkdir()
    with pytest.raises(ValueError):
        patch_work(ws, {"budget": {"limit": -1}})
    with pytest.raises(ValueError):
        patch_work(ws, {"characters": {"c1": {"importance": "god"}}})


def test_inbox_translation_marks_types_actions_and_pages() -> None:
    issues = [
        {
            "id": "iss_entity_0001",
            "category": "entity_merge",
            "level": "warning",
            "message": "疑似同人",
            "candidate_a": "char_a",
            "candidate_b": "苏姑娘",
        },
        {
            "id": "iss_seg_x",
            "category": "annotation",
            "level": "error",
            "message": "缺少说话人",
            "segment_id": "p1.s1",
            "scene_id": "sc_0001",
        },
        {
            "id": "iss_brand_new",
            "category": "something_new",
            "level": "weird",
            "message": "未来类别",
        },
    ]
    items = inbox_from_review_issues(issues)
    by_id = {i["id"]: i for i in items}
    assert by_id["iss_entity_0001"]["type"] == "character"
    assert {a["id"] for a in by_id["iss_entity_0001"]["actions"]} == {"merge", "keep_separate"}
    assert by_id["iss_entity_0001"]["page"] == "characters"
    assert by_id["iss_seg_x"]["ref"]["segment_id"] == "p1.s1"
    assert by_id["iss_brand_new"]["type"] == "something_new"
    assert by_id["iss_brand_new"]["actions"] == [{"id": "dismiss", "label": "已处理"}]


def test_build_inbox_filters_dismissed_dedups_and_sorts_by_severity() -> None:
    issues = [
        {"id": "a", "category": "scene", "level": "warning", "message": "w"},
        {"id": "b", "category": "annotation", "level": "error", "message": "e"},
        {"id": "a", "category": "scene", "level": "warning", "message": "dup"},
        {"id": "c", "category": "scene", "level": "info", "message": "i"},
    ]
    work = WorkConfig()
    work.dismiss("c")
    items = build_inbox(issues, work)
    assert [i["id"] for i in items] == ["b", "a"]


def test_provider_items_are_namespaced_validated_and_isolated() -> None:
    def good(_ctx: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {
                "id": "check1",
                "text": "素材许可证缺失",
                "level": "warning",
                "type": "license",
                "actions": [{"id": "fix", "label": "修复"}],
                "page": "assets",
            },
            {"id": "", "text": "无 id"},
            {"id": "x", "text": ""},
            {"id": "has space", "text": "bad"},
            "not a dict",
        ]

    def boom(_ctx: dict[str, Any]) -> list[dict[str, Any]]:
        raise RuntimeError("provider crashed")

    def wrong_type(_ctx: dict[str, Any]) -> Any:
        return "nope"

    builtin = [{"id": "check1", "category": "scene", "level": "warning", "message": "内置"}]
    items = build_inbox(
        builtin, WorkConfig(), providers={"modA": good, "modB": boom, "modC": wrong_type}
    )
    ids = [i["id"] for i in items]
    assert "check1" in ids and "modA:check1" in ids and len(ids) == 2
    ext = next(i for i in items if i["id"] == "modA:check1")
    assert ext["owner"] == "modA" and ext["actions"] == [{"id": "fix", "label": "修复"}]


def test_provider_cannot_clobber_builtin_ids_via_prefix() -> None:
    assert normalize_provider_item({"id": "iss_seg_1", "text": "x"}, "m")["id"] == "m:iss_seg_1"
    assert (
        normalize_provider_item({"id": "ok", "text": "t", "level": "nope"}, "m")["level"] == "info"
    )
    clipped = normalize_provider_item(
        {"id": "ok", "text": "x" * 999, "actions": [{"id": f"a{i}"} for i in range(9)]}, "m"
    )
    assert len(clipped["text"]) == 200 and len(clipped["actions"]) == 4


def test_chapter_rows_state_priority_and_cache_aware_estimate() -> None:
    chapters = [
        {
            "index": 0,
            "id": "c0",
            "title": "一",
            "char_count": 500_000,
            "quote_count": 3,
            "selected": True,
        },
        {
            "index": 1,
            "id": "c1",
            "title": "二",
            "char_count": 500_000,
            "quote_count": 1,
            "selected": False,
        },
        {
            "index": 2,
            "id": "c2",
            "title": "三",
            "char_count": 500_000,
            "quote_count": 0,
            "selected": False,
        },
    ]
    work = WorkConfig()
    work.set_chapter_state("c2", "failed", error="超时")
    rows = chapter_rows(
        chapters,
        work,
        generated_chapter_ids={"c0"},
        needs_review_chapter_ids={"c0", "c1"},
        price_per_million_chars=2.0,
    )
    assert [r["state"] for r in rows] == ["warn", "warn", "failed"]
    assert rows[2]["last_error"] == "超时" and rows[2]["estimate"] == 0.0
    rows2 = chapter_rows(
        chapters,
        WorkConfig(),
        generated_chapter_ids={"c0"},
        needs_review_chapter_ids=set(),
        price_per_million_chars=2.0,
        cached_chars=750_000,
    )
    assert [r["state"] for r in rows2] == ["done", "none", "none"]
    assert rows2[1]["estimate"] == pytest.approx(0.0)
    assert rows2[2]["estimate"] == pytest.approx(0.25 * 2.0)


@pytest.mark.parametrize(
    ("phase", "inbox", "total", "done", "page"),
    [
        ("initialized", 0, 0, 0, "overview"),
        ("imported", 0, 3, 0, "chapters"),
        ("characters_ready", 4, 3, 1, "overview"),
        ("story_ready", 0, 3, 1, "chapters"),
        ("story_ready", 0, 3, 3, "publish"),
        ("some_future_phase", 0, 0, 0, "publish"),
    ],
)
def test_overview_next_step_is_server_decided(
    phase: str, inbox: int, total: int, done: int, page: str
) -> None:
    step = overview_next_step(phase, inbox, total, done)
    assert step["page"] == page and step["title"] and step["cta"]


def test_endpoints_work_inbox_chapters_roundtrip(env) -> None:
    base, _svc, pid, _tmp = env
    code, work = _call(base, "GET", f"/api/studio/projects/{pid}/work")
    assert code == 200 and work["schema_version"] == 1
    code, work = _call(
        base,
        "PUT",
        f"/api/studio/projects/{pid}/work",
        {"genre_preset": "wuxia", "privacy": {"local_only": True}, "auto_exploration": True},
    )
    assert work["genre_preset"] == "wuxia" and work["privacy"]["local_only"] is True
    assert _call(base, "GET", f"/api/studio/projects/{pid}/overview")[1]["work"]["auto_exploration"]
    code, _bad = _call(base, "PUT", f"/api/studio/projects/{pid}/work", {"budget": {"limit": -3}})
    assert code == 400

    code, inbox = _call(base, "GET", f"/api/studio/projects/{pid}/inbox")
    assert code == 200 and inbox["count"] == 0 and inbox["items"] == []

    code, ch = _call(base, "GET", f"/api/studio/projects/{pid}/chapters")
    assert code == 200 and ch["total"] == 3
    assert next(c["title"] for c in ch["chapters"]).startswith("第一章")
    assert all(c["state"] == "none" for c in ch["chapters"])
    assert ch["next_step"]["page"] == "chapters"
    assert ch["price_note"] == "按手填单价估算"

    code, _miss = _call(base, "GET", "/api/studio/projects/nope/chapters")
    assert code == 404


def test_quick_start_preserves_source_order_and_selection(env) -> None:
    _, svc, _, _ = env
    novel = "序章 雨\n风起了。\n第一幕 夜\n灯灭了。\n第一章 晨\n鸟鸣了。"
    pid = svc.import_project(ImportProjectRequest(text_content=novel))["project_id"]
    assert svc.quick_start_plan(pid)["chapter_indices"] == [0]
    svc.reingest_project(pid, ReingestRequest(selected_chapter_indices=[1, 2]))
    assert svc.quick_start_plan(pid)["chapter_indices"] == [1]


def test_existing_workspace_keeps_chapter_ids_until_reingest(env) -> None:
    _, svc, _, tmp_path = env
    novel = "Chapter 1\n天晴。\nChapter 2\n下雨。"
    pid = svc.import_project(ImportProjectRequest(text_content=novel))["project_id"]
    root = tmp_path / "ws" / f"{pid}.n2s"
    config = root / "n2s.toml"
    config.write_text(
        config.read_text(encoding="utf-8").replace("chapter_rules = 2", ""), encoding="utf-8"
    )
    ws = load_workspace(root)
    build_workspace(ws, force=True, to_stage="s0_ingest")
    assert len(json.loads((ws.artifacts_dir / "00_source.json").read_bytes())["chapters"]) == 1
    assert svc.get_chapters(pid)["total"] == 1
    assert svc.quick_start_plan(pid)["total_chapters"] == 1
    svc.reingest_project(pid, ReingestRequest())
    assert svc.quick_start_plan(pid)["total_chapters"] == 2


def test_quick_start_quotes_only_chapters_outside_project(env) -> None:
    base, svc, pid, _ = env
    first = svc.quick_start_plan(pid)
    assert first["total_chapters"] == 3
    assert first["total_chars"] == svc.get_chapters(pid)["total_chars"] > first["text"]["units"]
    assert first["chapter_indices"] == [0] and first["starter_title"].startswith("第一章")
    assert first["brief_chars"] == 0
    assert first["art_plan"] == {"chapter_count": 0}
    assert first["text"] == svc.estimate_chapters(pid, [0], cumulative=True)["estimate"]
    job = svc.generate_chapters(pid, [1], cumulative=True, offline=True)
    assert svc.jobs.wait(job.job_id, timeout=60).status == "succeeded"
    code, plan = _call(base, "GET", f"/api/studio/projects/{pid}/quick-start")
    assert code == 200 and plan["chapter_indices"] == [0, 2]
    assert plan["art_plan"]["chapter_count"] == 1
    assert plan["art_plan"]["default_price"]
    assert plan["text"] == svc.estimate_chapters(pid, [0, 1, 2], cumulative=True)["estimate"]
    assert "redo_chapters" not in plan
    job = svc.generate_chapters(pid, [0, 2], cumulative=True, offline=True)
    assert svc.jobs.wait(job.job_id, timeout=60).status == "succeeded"
    plan = svc.quick_start_plan(pid)
    assert not plan["chapter_indices"]
    assert plan["redo_chapters"]["chapter_indices"] == [0, 1, 2]
    full = svc.estimate_chapters(pid, [0, 1, 2], cumulative=True, force=True)
    assert plan["redo_chapters"]["text"] == full["estimate"]


def test_chapter_art_quotes_bind_generation_to_selected_scenes(env) -> None:
    base, svc, pid, _ = env
    route = f"/api/studio/projects/{pid}"
    fake = FakeImageBackend()
    svc.set_image_backend_factory(lambda _: fake)
    job = svc.generate_chapters(pid, [0, 1, 2], cumulative=True, offline=True)
    assert svc.jobs.wait(job.job_id, timeout=60).status == "succeeded"
    a, b, c = [row["id"] for row in svc.get_chapters(pid)["chapters"]]
    for invalid in ([], [b, b], ["missing"], [1], None):
        assert _call(base, "POST", route + "/quick-start", {"chapter_ids": invalid})[0] == 400
    code, plan = _call(base, "POST", route + "/quick-start", {"chapter_ids": [b]})
    assert code == 200 and plan["chapter_indices"] == [] and "redo_chapters" not in plan
    assert plan["text"]["amount"] == 0
    masters, art = plan["masters"], plan["art_plan"]
    assert masters["chapter_ids"] == [b] and masters["character_names"] == ["沈舟"]
    assert art["chapters"] == ["第二章 古刹"] and not art["targets"]["item"]
    first = svc.quick_start_plan(pid, chapter_ids=[a])["art_plan"]
    item = next(iter(first["targets"]["item"]))
    union = svc.quick_start_plan(pid, chapter_ids=[c, a])["art_plan"]
    assert union["categories"]["portrait"]["total"] == 2
    assert union["categories"]["background"]["total"] == 1
    assert union["estimate"]["amount"] == first["estimate"]["amount"]
    assert not fake.calls
    stale = dict(masters, chapter_ids=[c])
    assert _call(base, "POST", route + "/assets/masters", stale)[0] == 400
    quote = dict(
        backend=masters["backend"],
        model=masters["model"],
        unit_price=masters["estimate"]["unit_price"],
        count=1,
        chapter_ids=[b],
    )
    target = {"locations": [item], "quote": quote}
    code, result = _call(base, "POST", route + "/assets/illustrations", target)
    assert code == 400 and "所选章节" in result["error"] and not fake.calls
    assert (
        svc.jobs.wait(svc.generate_masters(pid, masters).job_id, timeout=30).status == "succeeded"
    )
    assert len(fake.calls) == 1
    cached = svc.quick_start_plan(pid, chapter_ids=[b])["art_plan"]
    assert cached["categories"]["portrait"]["missing"] == 0
    assert cached["saved_amount"] == masters["estimate"]["amount"]
    assert svc.quick_start_plan(pid, chapter_ids=[c])["masters"]["character_names"] == ["苏晚晴"]
    target["locations"] = list(art["targets"]["background"])
    code, result = _call(base, "POST", route + "/assets/illustrations", target)
    assert code == 202, result
    assert svc.jobs.wait(result["job_id"], timeout=30).status == "succeeded"
    assert len(fake.calls) == 2


def test_estimate_chapters_scales_with_selection_and_price(env) -> None:
    base, _svc, pid, _ = env
    _call(base, "PUT", "/api/studio/settings", {"unit_prices": {"text": 1000000.0}})
    code, one = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/chapters",
        {"chapter_indices": [0], "estimate_only": True},
    )
    code, all3 = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/chapters",
        {"chapter_indices": [0, 1, 2], "estimate_only": True},
    )
    assert code == 200
    assert all3["char_count"] > one["char_count"] > 0
    assert all3["estimate"]["amount"] > one["estimate"]["amount"] > 0
    assert all3["estimate"]["note"] == "估算"
    code, none_ = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/chapters",
        {"chapter_indices": [99], "estimate_only": True},
    )
    assert none_["char_count"] == 0


def test_generate_chapters_validates_selection_and_gates(env) -> None:
    base, svc, pid, _ = env
    code, err = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/chapters",
        {"chapter_indices": [42], "offline": True},
    )
    assert code == 400
    _call(base, "PUT", "/api/studio/settings", {"monthly_budget_cny": 1.0, "allow_remote": True})
    svc.record_spend(pid, 1.0)
    code, err = _call(
        base, "POST", f"/api/studio/projects/{pid}/chapters", {"chapter_indices": [0]}
    )
    assert code == 402 and err["error_type"] == "BudgetBlocked"
    _call(base, "PUT", f"/api/studio/projects/{pid}/work", {"privacy": {"local_only": True}})
    _call(base, "PUT", "/api/studio/settings", {"monthly_budget_cny": None})
    code, err = _call(
        base, "POST", f"/api/studio/projects/{pid}/chapters", {"chapter_indices": [0]}
    )
    assert code == 403 and err["error_type"] == "LocalOnlyViolation"


def test_trial_boundaries_preserve_s0_and_stop_before_a_later_reveal():
    before = "第七章 船票\n\n" + "访客说：“我叫阿蓝。”\n" * 240
    doc = ingest_text(before + "“其实来客叫夏至。”" * 45 + "\n第八章 抵达\n已经到了。")
    source = doc.model_dump_json()
    excerpt = trial_excerpt(doc, 0)
    assert 2600 < len(excerpt) <= 3000
    assert excerpt == before.rstrip() and "夏至" not in excerpt
    assert trial_excerpt(doc, 1) == "第八章 抵达\n已经到了。"
    assert doc.model_dump_json() == source
    with pytest.raises(ValueError):
        trial_excerpt(doc, -1)


def test_trial_giant_paragraph_never_uses_a_forced_line_break():
    for source in ("“尚未。”新句。" * 508, "启程。\n" + "“到。”收信。" * 700):
        doc = ingest_text(source)
        result = trial_excerpt(doc, 0)
        assert 2990 < len(result) <= 3000
        assert result == doc.text[: len(result)]
        assert len(result) in {s.char_end for s in doc.segments}
    assert trial_excerpt(ingest_text("启程。\n" + "风向稳定。" * 700), 0) == "启程。"
    for source in ("广播结束。" * 659, "第一章 序言\n" + "长" * 3001 + "。"):
        with pytest.raises(ValueError, match="完整生成"):
            trial_excerpt(ingest_text(source), 0)


def test_trial_does_not_split_continued_dialogue():
    opening = "序章。\n“" + "风" * 2930 + "。\n"
    whole = opening + "“近了。”"
    assert trial_excerpt(ingest_text(whole), 0) == whole
    assert trial_excerpt(ingest_text(opening + "“" + "甲" * 90 + "。”"), 0) == "序章。"


def test_quick_trial_only_sends_excerpt_and_never_updates_original(env, monkeypatch):
    base, svc, _, _ = env
    first = "第一章 旧案\n前史绝密。\n"
    opening = "第二章 入场\n\n" + ("记者答道：“我是青鸟。”\n" * 225)
    last = "未公开的真名是方晨。" * 40 + "\n第三章 真相\n谜底揭晓。"
    pid = svc.import_project(
        ImportProjectRequest(
            text_content=first + opening + last, title="方晨传", quality_tier="fast"
        )
    )["project_id"]
    svc.reingest_project(pid, ReingestRequest(selected_chapter_indices=[0]))
    svc.update_settings({"locality": "local"})
    svc.update_work(pid, {"story_brief": "青鸟就是方晨。"})
    original = svc.projects._project_dir(pid)
    messages, _ = _brief_model(svc, monkeypatch, "方晨")

    def snapshot():
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes()) for p in original.rglob("*") if p.is_file()
        }

    saved = snapshot()
    packs = set()
    for offline in (False, True):
        code, job = _call(
            base,
            "POST",
            f"/api/studio/projects/{pid}/chapters",
            {
                "chapter_indices": [2, 1],
                "quick_trial": True,
                "offline": offline,
            },
        )
        assert code == 202, job
        done = svc.jobs.wait(job["job_id"], timeout=30)
        assert done.status == "succeeded", done.error
        assert done.summary["quick_trial"]
        pack = Path(done.summary["pack_dir"])
        trial = load_workspace(pack.parent.parent)
        assert not trial.root.is_relative_to(svc.workspace_root)
        assert load_work(trial.root).quality_tier == "fast"
        expected = opening.rstrip()
        assert trial.source_file.read_text(encoding="utf-8") == expected
        assert done.summary["char_count"] == len(expected)
        package = load_package(pack)
        restored = "".join(
            reconstruct_verbatim_text(b)
            for scene in sorted(package.scenes.values(), key=lambda s: s.source_span.from_)
            for b in scene.blocks
            if b.type in ("narration", "dialogue", "thought")
        )
        assert restored == expected
        assert snapshot() == saved
        assert all("方晨" not in p.read_text(encoding="utf-8") for p in trial.root.rglob("*.json"))
        packs.add(pack)
    assert len(packs) == 2
    sent = json.dumps(messages, ensure_ascii=False)
    assert "青鸟" in sent and "S3ScenesResponse" in messages
    assert not any(s in sent for s in ("方晨", "前史绝密", "谜底揭晓"))
    full = svc.generate_chapters(pid, [1], offline=True, cumulative=True)
    done = svc.jobs.wait(full.job_id, timeout=30)
    assert done.status == "succeeded", done.error
    assert "方晨" in (original / "artifacts/00_source.json").read_text(encoding="utf-8")


def test_quick_trial_respects_local_only(env, monkeypatch):
    _, svc, pid, _ = env
    svc.update_settings({"locality": "remote", "allow_remote": True})
    svc.update_work(pid, {"privacy": {"local_only": True}})
    messages, _ = _brief_model(svc, monkeypatch, "不会出现")
    job = svc.generate_chapters(pid, [0], quick_trial=True)
    result = svc.jobs.wait(job.job_id, timeout=10)
    assert result.status == "failed" and not messages


@pytest.mark.parametrize("cumulative", [True, False])
def test_studio_keeps_legacy_exploration_without_scheduling_new_calls(env, monkeypatch, cumulative):
    from n2s.pipeline.steps import performance

    _, svc, pid, _ = env
    svc.update_settings({"locality": "local"})
    svc.update_work(pid, {"auto_exploration": True})
    messages, _ = _brief_model(svc, monkeypatch, "")
    calls = []
    plan = performance.plan_automatic_exploration

    def observe(*args, **kwargs):
        calls.append(kwargs["llm"])
        return plan(*args, **kwargs)

    monkeypatch.setattr(performance, "plan_automatic_exploration", observe)
    job = svc.generate_chapters(pid, [0], cumulative=cumulative)
    result = svc.jobs.wait(job.job_id, timeout=30)
    assert result.status == "succeeded" and messages
    assert calls and all(client is None for client in calls)
    assert svc.get_work(pid)["auto_exploration"]


def test_generate_chapters_offline_updates_state_and_cost_in_work_json(env) -> None:
    base, svc, pid, _ = env
    code, job = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/chapters",
        {"chapter_indices": [0], "offline": True},
    )
    assert code == 202
    final = svc.jobs.wait(job["job_id"], timeout=60)
    assert final is not None
    for _ in range(100):
        code, work = _call(base, "GET", f"/api/studio/projects/{pid}/work")
        if all(c["state"] != "queued" for c in work["chapters"].values()):
            break
        threading.Event().wait(0.1)
    assert work["chapters"], "queued chapter state should have been recorded"
    assert work["story_brief"] is None
    state = next(iter(work["chapters"].values()))["state"]
    assert state in ("done", "failed")
    if state == "failed":
        assert state and next(iter(work["chapters"].values()))["last_error"]


def test_resolve_inbox_item_validates_action_and_records_dismissal(env) -> None:
    base, svc, pid, _tmp = env
    svc.register_inbox_provider(
        "modx", lambda _c: [{"id": "n1", "text": "提示", "actions": [{"id": "ack", "label": "好"}]}]
    )
    code, inbox = _call(base, "GET", f"/api/studio/projects/{pid}/inbox")
    assert [i["id"] for i in inbox["items"]] == ["modx:n1"]
    item = urllib.parse.quote("modx:n1", safe="")
    code, _err = _call(
        base, "POST", f"/api/studio/projects/{pid}/inbox/{item}/resolve", {"action": "merge"}
    )
    assert code == 400
    code, ok = _call(
        base, "POST", f"/api/studio/projects/{pid}/inbox/{item}/resolve", {"action": "ack"}
    )
    assert code == 200 and ok["applied"] is False
    code, inbox = _call(base, "GET", f"/api/studio/projects/{pid}/inbox")
    assert inbox["count"] == 0
    code, _err = _call(
        base, "POST", f"/api/studio/projects/{pid}/inbox/missing/resolve", {"action": "ack"}
    )
    assert code == 404


def test_register_inbox_provider_rejects_bad_owner(tmp_path: Path) -> None:
    svc = StudioService(tmp_path / "ws", settings_path=tmp_path / "s.json", token=TOKEN)
    try:
        for bad in ("", "a:b", "has space"):
            assert svc.register_inbox_provider(bad, lambda _c: []) is False
        assert svc.register_inbox_provider("good", lambda _c: []) is True
    finally:
        svc.close()


def test_broken_artifacts_do_not_break_workshop_endpoints(env) -> None:
    base, _svc, pid, tmp = env
    ws_dir = tmp / "ws" / f"{pid}.n2s"
    (ws_dir / "artifacts" / "20_entities.json").write_text("{broken", encoding="utf-8")
    code, inbox = _call(base, "GET", f"/api/studio/projects/{pid}/inbox")
    assert code == 200 and inbox["items"] == []
    code, _ch = _call(base, "GET", f"/api/studio/projects/{pid}/chapters")
    assert code == 200


def _issue(
    iid: str, category: str, code: str, level: str = "warning", msg: str = "m：详情"
) -> dict:
    return {"id": iid, "category": category, "code": code, "level": level, "message": msg}


def test_diagnostics_are_kept_out_of_author_inbox() -> None:
    from n2s.studio.workshop import is_diagnostic, split_issues

    issues = [
        _issue("a", "pipeline", "S4_SEGMENT_MISSING"),
        _issue("b", "pipeline", "S1_CHUNK_FALLBACK"),
        _issue("c", "pipeline", "S6_LLM_FALLBACK"),
        _issue("d", "pipeline", "S4_WINDOW_FAILED"),
        _issue("e", "pipeline", "SOME_NEW_VALIDATION_RULE", "error"),
        _issue("f", "annotation", "S4_LOW_CONFIDENCE"),
    ]
    assert [is_diagnostic(i) for i in issues] == [True, True, True, True, False, False]
    author, diag = split_issues(issues)
    assert [i["id"] for i in author] == ["e", "f"]
    assert [i["id"] for i in diag] == ["a", "b", "c", "d"]
    assert {i["id"] for i in inbox_from_review_issues(issues)} == {"e", "f"}


def test_unknown_pipeline_codes_are_not_swallowed() -> None:
    from n2s.studio.workshop import is_diagnostic

    assert is_diagnostic(_issue("x", "pipeline", "VAL_UNDEFINED_VARIABLE", "error")) is False
    assert is_diagnostic(_issue("y", "pipeline", "")) is False
    assert is_diagnostic({}) is False


def test_author_text_uses_plain_language_and_keeps_detail() -> None:
    items = inbox_from_review_issues(
        [
            _issue(
                "a",
                "annotation",
                "S4_LOW_CONFIDENCE",
                msg="说话人/类型标注置信度较低 (0.50)：他走了",
            ),
            _issue("b", "scene", "S3_SCENE_NEEDS_REVIEW", msg="场景 sc_0001（客栈）切分较低"),
            _issue("c", "annotation", "BRAND_NEW_CODE", msg="原样保留的消息"),
        ]
    )
    by_id = {i["id"]: i["text"] for i in items}
    assert by_id["a"].startswith("这句的说话人或语气不太确定") and "他走了" in by_id["a"]
    assert "切分或时间地点" in by_id["b"]
    assert by_id["c"] == "原样保留的消息"


def test_group_inbox_folds_large_same_kind_but_never_character_merges() -> None:
    from n2s.studio.workshop import GROUP_MIN_SIZE, group_inbox

    many = [_issue(f"s{i}", "annotation", "S4_LOW_CONFIDENCE") for i in range(GROUP_MIN_SIZE)]
    few = [_issue(f"t{i}", "scene", "S3_SCENE_NEEDS_REVIEW") for i in range(GROUP_MIN_SIZE - 1)]
    chars = [
        {**_issue(f"c{i}", "entity_merge", "S2_MERGE_NEEDS_REVIEW"), "candidate_a": "x"}
        for i in range(GROUP_MIN_SIZE + 2)
    ]
    items = inbox_from_review_issues(many + few + chars)
    grouped = group_inbox(items)
    groups = [g for g in grouped if g.get("group")]
    assert len(groups) == 1 and groups[0]["count"] == GROUP_MIN_SIZE
    assert groups[0]["actions"] == [{"id": "dismiss", "label": "这类都已看过"}]
    assert [m["id"] for m in groups[0]["members"]] == [f"s{i}" for i in range(GROUP_MIN_SIZE)]
    singles = [g["id"] for g in grouped if not g.get("group")]
    assert {f"t{i}" for i in range(GROUP_MIN_SIZE - 1)} <= set(singles)
    assert all(f"c{i}" in singles for i in range(GROUP_MIN_SIZE + 2))
    assert group_inbox([]) == []


def test_resolving_a_group_dismisses_all_members_and_diagnostics_endpoint(env) -> None:
    base, svc, pid, _tmp = env

    def provider(_ctx: dict) -> list[dict]:
        return [
            {"id": f"n{i}", "text": f"提示{i}", "type": "extension", "level": "info"}
            for i in range(4)
        ]

    svc.register_inbox_provider("modg", provider)
    code, inbox = _call(base, "GET", f"/api/studio/projects/{pid}/inbox")
    assert code == 200 and "diagnostic_count" in inbox
    group = next(i for i in inbox["items"] if i.get("group"))
    assert group["count"] == 4 and len(group["member_ids"]) == 4
    code, diag = _call(base, "GET", f"/api/studio/projects/{pid}/diagnostics")
    assert code == 200 and "items" in diag

    gid = urllib.parse.quote(group["id"], safe="")
    code, _bad = _call(
        base, "POST", f"/api/studio/projects/{pid}/inbox/{gid}/resolve", {"action": "merge"}
    )
    assert code == 400
    code, ok = _call(
        base, "POST", f"/api/studio/projects/{pid}/inbox/{gid}/resolve", {"action": "dismiss"}
    )
    assert code == 200 and ok["applied"] is False
    code, inbox = _call(base, "GET", f"/api/studio/projects/{pid}/inbox")
    assert inbox["count"] == 0 and inbox["items"] == []


def test_resolving_one_group_member_leaves_the_rest(env) -> None:
    base, svc, pid, _tmp = env
    svc.register_inbox_provider(
        "modh",
        lambda _c: [
            {"id": f"n{i}", "text": f"提示{i}", "type": "extension", "level": "info"}
            for i in range(4)
        ],
    )
    member = urllib.parse.quote("modh:n0", safe="")
    code, _ok = _call(
        base, "POST", f"/api/studio/projects/{pid}/inbox/{member}/resolve", {"action": "dismiss"}
    )
    assert code == 200
    code, inbox = _call(base, "GET", f"/api/studio/projects/{pid}/inbox")
    assert inbox["count"] == 3


@pytest.mark.parametrize("total", [199, 200, 201, 260])
def test_inbox_counts_and_dismissal_use_all_pending_members(env, monkeypatch, total):
    base, svc, pid, tmp_path = env
    ws = load_workspace(tmp_path / "ws" / f"{pid}.n2s")
    build_workspace(ws)
    ids = [f"s{i:04}" for i in range(total)]
    issues = [_issue(i, "annotation", "S4_LOW_CONFIDENCE") for i in ids]
    issues.extend([issues[0], _issue("retry", "pipeline", "S4_WINDOW_FAILED")])
    issues.append(_issue("done", "annotation", "S4_LOW_CONFIDENCE"))
    patch_work(ws.root, {"inbox_dismissed": ["done"]})
    monkeypatch.setattr(svc.reviews, "_review_issues", lambda _: issues)
    route = f"/api/studio/projects/{pid}"

    code, overview = _call(base, "GET", f"{route}/overview")
    assert code == 200
    inbox = overview["inbox"]
    assert inbox == _call(base, "GET", f"{route}/inbox")[1]
    assert inbox["count"] == total and inbox["diagnostic_count"] == 1
    assert str(total) in overview["chapters"]["next_step"]["title"]
    checks = _call(base, "GET", f"{route}/publish-checks")[1]["checks"]
    assert checks == overview["publish"]["checks"]
    assert str(total) in next(c["text"] for c in checks if c["id"] == "inbox")
    (group,) = inbox["items"]
    assert group["count"] == total and f"共 {total} 处" in group["text"]
    assert group["member_ids"] == ids
    assert [m["id"] for m in group["members"]] == ids[:MAX_INBOX_ITEMS]

    gid = urllib.parse.quote(group["id"], safe="")
    code, _ = _call(base, "POST", f"{route}/inbox/{gid}/resolve", {"action": "dismiss"})
    assert code == 200
    assert set(ids) <= set(load_work(ws.root).inbox_dismissed)
    refreshed = svc.get_workshop_overview(pid)
    assert refreshed["inbox"]["count"] == 0 and refreshed["inbox"]["items"] == []
    assert any(c["id"] == "inbox_clear" for c in refreshed["publish"]["checks"])


def test_chapter_warnings_follow_pending_issues_before_inbox_truncation(tmp_path, monkeypatch):
    studio = StudioService(tmp_path / "projects", settings_path=tmp_path / "settings.json")
    project = studio.import_project(ImportProjectRequest(text_content=NOVEL))
    pid = project["project_id"]
    ws = load_workspace(Path(project["workspace_dir"]))
    build_workspace(ws)
    by_chapter = {cid: key for key, cid in studio._scene_chapters(ws.root).items()}
    first, second, third = by_chapter.values()
    issues = [
        dict(_issue(f"s{i:04}", "annotation", "S4_LOW_CONFIDENCE"), scene_key=first)
        for i in range(MAX_INBOX_ITEMS)
    ]
    issues.extend(
        [
            dict(_issue("tail", "annotation", "S4_LOW_CONFIDENCE"), scene_key=second),
            dict(_issue("retry", "pipeline", "S4_WINDOW_FAILED"), scene_key=third),
            dict(_issue("other", "pipeline", "NEW_VALIDATION_RULE"), scene_key=first),
        ]
    )
    monkeypatch.setattr(studio.reviews, "_review_issues", lambda _: issues)

    def states():
        return [row["state"] for row in studio.get_chapters(pid)["chapters"]]

    group = next(row for row in studio.get_inbox(pid)["items"] if row.get("group"))
    assert "tail" not in {m["id"] for m in group["members"]}
    assert states() == ["warn", "warn", "done"]
    studio.resolve_inbox_item(pid, "tail", "dismiss")
    assert states() == ["warn", "done", "done"]
    studio.resolve_inbox_item(pid, group["id"], "dismiss")
    assert states() == ["warn", "done", "done"]
    studio.resolve_inbox_item(pid, "other", "dismiss")
    assert states() == ["done", "done", "done"]
    assert studio.get_inbox(pid)["count"] == 0
    studio.close()


def test_resolve_beyond_member_and_top_level_limits(env, monkeypatch):
    base, svc, pid, _ = env
    route = f"/api/studio/projects/{pid}/inbox"
    issues = [_issue(f"a{i:04}", "scene", "S3_SCENE_NEEDS_REVIEW") for i in range(260)]
    issues.extend(_issue(f"c{i:04}", "entity_merge", "S2_MERGE_NEEDS_REVIEW") for i in range(201))
    monkeypatch.setattr(svc.reviews, "_review_issues", lambda _: issues)
    inbox = svc.get_inbox(pid)
    assert inbox["count"] == 461 and len(inbox["items"]) == MAX_INBOX_ITEMS
    assert "a0259" not in {m["id"] for m in inbox["items"][0]["members"]}
    assert "c0200" not in {i["id"] for i in inbox["items"]}

    assert _call(base, "POST", f"{route}/c0200/resolve", {"action": "dismiss"})[0] == 400
    assert _call(base, "POST", f"{route}/c0200/resolve", {"action": "keep_separate"})[0] == 200
    assert _call(base, "POST", f"{route}/a0259/resolve", {"action": "dismiss"})[0] == 200
    remaining = svc.get_inbox(pid)
    assert remaining["count"] == 459
    group = remaining["items"][0]
    assert group["count"] == 259 and "a0259" not in group["member_ids"]
    svc.resolve_inbox_item(pid, group["id"], "dismiss")
    assert [i["id"] for i in svc.get_inbox(pid)["items"]] == [f"c{i:04}" for i in range(200)]


def test_inbox_groups_share_detail_limit_and_only_dismiss_eligible_items(env, monkeypatch):
    _, svc, pid, _ = env
    issues = [_issue(f"s{i:04}", "annotation", "S4_LOW_CONFIDENCE") for i in range(2000)]
    monkeypatch.setattr(svc.reviews, "_review_issues", lambda _: issues)
    svc.register_inbox_provider(
        "art",
        lambda _: [
            {"id": "approve", "text": "待采纳", "actions": [{"id": "approve"}]},
            *[{"id": str(i), "text": "待核对"} for i in range(4)],
        ],
    )
    inbox = svc.get_inbox(pid)
    assert inbox["count"] == 2005
    groups = [row for row in inbox["items"] if row.get("group")]
    assert [g["count"] for g in groups] == [2000, 4]
    assert all(g["members"] and len(g["member_ids"]) == g["count"] for g in groups)
    assert sum(len(g["members"]) for g in groups) <= MAX_INBOX_ITEMS
    for group in groups:
        svc.resolve_inbox_item(pid, group["id"], "dismiss")
    remaining = svc.get_inbox(pid)
    assert remaining["count"] == 1 and remaining["items"][0]["id"] == "art:approve"


def test_publish_checks_levels_and_pages() -> None:
    from n2s.studio.workshop import publish_checks

    blocked = publish_checks(playable=False, inbox_count=0, chapter_total=3, chapter_done=0)
    assert [c["level"] for c in blocked] == ["error"] and blocked[0]["page"] == "chapters"
    ok = publish_checks(playable=True, inbox_count=0, chapter_total=3, chapter_done=3)
    assert all(c["level"] == "ok" for c in ok)
    mixed = publish_checks(playable=True, inbox_count=5, chapter_total=3, chapter_done=1)
    levels = {c["id"]: c["level"] for c in mixed}
    assert levels["inbox"] == "warning" and levels["partial"] == "info"
    assert all(set(c) >= {"id", "level", "text", "page"} for c in mixed)


def test_publish_checks_endpoint(env) -> None:
    base, _svc, pid, _ = env
    code, res = _call(base, "GET", f"/api/studio/projects/{pid}/publish-checks")
    assert code == 200 and res["playable"] is False
    assert res["checks"][0]["id"] == "not_built"
    code, _ = _call(base, "GET", "/api/studio/projects/nope/publish-checks")
    assert code == 404


def test_overview_builds_review_and_inbox_once(env, monkeypatch) -> None:
    base, svc, pid, tmp_path = env
    ws = load_workspace(tmp_path / "ws" / f"{pid}.n2s")
    build_workspace(ws)
    original_review = svc.reviews._review_issues
    reviews = []

    def record_review(workspace):
        reviews.append(workspace)
        return original_review(workspace)

    monkeypatch.setattr(svc.reviews, "_review_issues", record_review)
    route = f"/api/studio/projects/{pid}"
    code, overview = _call(base, "GET", f"{route}/overview")
    assert code == 200
    assert len(reviews) == 1
    assert reviews[0].samefile(ws.root)
    assert overview["chapters"]["total"] == 3
    assert overview["publish"]["playable"]
    assert overview["publish"] == _call(base, "GET", f"{route}/publish-checks")[1]
    assert overview["inbox"] == _call(base, "GET", f"{route}/inbox")[1]


def test_chapter_index_survives_restart_and_source_edits(tmp_path, monkeypatch) -> None:
    from n2s.studio.operations import projects

    original_ingest = projects.ingest
    ingested = []

    def record_ingest(path, cfg):
        ingested.append(path)
        return original_ingest(path, cfg)

    monkeypatch.setattr(projects, "ingest", record_ingest)
    svc = StudioService(tmp_path / "ws", settings_path=tmp_path / "settings.json")
    try:
        result = svc.import_project(ImportProjectRequest(text_content=NOVEL, title="工坊测试"))
        pid = result["project_id"]
        ws = load_workspace(Path(result["workspace_dir"]))
        original = svc.get_chapters(pid)
        assert original["total"] == 3
        assert ingested == []
    finally:
        svc.close()

    reopened = StudioService(ws.root.parent, settings_path=tmp_path / "reopened-settings.json")
    try:
        assert reopened.get_chapters(pid)["chapters"] == original["chapters"]
        assert ingested == []
        with ws.source_file.open("a", encoding="utf-8") as source:
            source.write("\n\n第四章 来客\n\n门外忽然来了一位客人。\n")
        assert reopened.get_chapters(pid)["total"] == 4
        reopened._write_studio_meta(ws.root, {"chapter_mode": "single"})
        assert reopened.get_chapters(pid)["total"] == 1
        assert ingested == [ws.source_file, ws.source_file]
    finally:
        reopened.close()


WORKSHOP_DIR = Path("runtimes/godot-player/scripts/workshop")


def test_workshop_pages_registry_protects_core_pages_and_limits_extensions() -> None:
    src = (WORKSHOP_DIR / "workshop_pages.gd").read_text(encoding="utf-8")
    assert "MAX_EXTENSION_PAGES" in src and "unregister_owner" in src
    assert '"%s:%s" % [owner, page_id]' in src
    assert "Callable" not in src and "GDScript" not in src and "load(" not in src


def test_workshop_client_is_phase_agnostic_and_theme_driven() -> None:
    import re

    for name in ("overview_page.gd", "chapters_page.gd", "publish_page.gd", "page_bar.gd"):
        src = (WORKSHOP_DIR / name).read_text(encoding="utf-8")
        assert not re.search(r"Color\(\s*[\d.]+\s*,", src), f"{name}: hardcoded color"
        for phase in ("characters_ready", "story_ready", "imported"):
            assert f'"{phase}"' not in src, f"{name}: must not hardcode phase {phase}"
        assert "UITheme" in src and ("refresh_theme" in src or src.startswith("extends UIPanel\n"))
        assert "request_json" not in src, f"{name}: pages must stay presentation-only"


def test_workshop_client_renders_unknown_types_and_states_gracefully() -> None:
    overview = (WORKSHOP_DIR / "overview_page.gd").read_text(encoding="utf-8")
    assert "TYPE_LABEL.get(type_id, type_id" in overview
    chapters = (WORKSHOP_DIR / "chapters_page.gd").read_text(encoding="utf-8")
    assert "STATE_TEXT.get(state, [state" in chapters
    publish = (WORKSHOP_DIR / "publish_page.gd").read_text(encoding="utf-8")
    assert 'LEVEL_ICON.get(level, "info")' in publish


def test_studio_view_wires_workshop_pages_and_hides_pipeline_jargon() -> None:
    src = Path("runtimes/godot-player/scripts/studio/studio_view.gd").read_text(encoding="utf-8")
    for token in ("open_page", "_register_core_pages", "/overview", "/inbox", "/chapters"):
        assert token in src
    labels = src.split("const STAGE_LABELS", 1)[1].split("}", 1)[0]
    import re

    assert not re.search(r"\bS[0-9]\b", labels), "stage labels must use author language"


def test_p7_legacy_stepper_and_dead_panels_removed() -> None:
    import re

    for dead in (
        "runtimes/godot-player/scripts/ui/ui_stepper.gd",
        "runtimes/godot-player/scripts/studio/s0_ingest_panel.gd",
        "runtimes/godot-player/scripts/studio/settings_dialog.gd",
    ):
        assert not Path(dead).exists(), f"dead file still exists: {dead}"

    sv = Path("runtimes/godot-player/scripts/studio/studio_view.gd").read_text(encoding="utf-8")
    assert "UIStepper" not in sv and "s0_ingest_panel" not in sv and "s0_panel" not in sv
    for gd in Path("runtimes/godot-player/scripts").rglob("*.gd"):
        text = gd.read_text(encoding="utf-8")
        assert not re.search(r"\bS[0-9]\b", text), f"pipeline jargon found in {gd.as_posix()}"


def test_pomiao_case_characters_inbox_and_debug_portrait_preview(tmp_path: Path) -> None:
    pomiao = (
        "第一章 破庙夜审\n\n"
        "腊月廿九，子时。暴风雪裹着枯枝拍打着山神庙残破的窗棂，殿内唯有一盏青铜残灯在寒风中摇曳。\n\n"
        "灰衣僧人苦竹盘膝坐在供桌旁，手里慢条斯理地拨弄着一串乌木念珠。\n\n"
        "门扉“吱呀”一声被推开，沈青霜反手震落斗笠上的积雪，按着腰间雁翎刀踏入庙中。"
        "她目光如刀，径直锁住供桌旁的老僧：“苦竹大师，十年前雁门关那封密信，当真不在你手里？”\n\n"
        "苦竹连眼皮都未抬一下，苍老的嗓音在空旷的破庙里回荡：“女施主深夜踏雪而来，杀气太重，不妨先饮一杯热茶。”\n\n"
        "“我不喝茶。”\n\n"
        "“茶凉了，可就再也暖不回来了。”\n\n"
        "话音未落，梁上忽然传来一声轻笑：“大师这茶里，怕是掺了鹤顶红吧！”\n\n"
        "黑影一晃，绰号“玉面狐”的陆少游摇着折扇从横梁翻身跃下，稳稳落在两人之间。"
        "这位名动江南的陆公子一身白衣纤尘不染，嘴角挂着几分戏谑，朝沈青霜拱了拱手："
        "“青霜妹子，别来无恙？你一人独闯虎穴，也不叫上在下一同看戏。”\n\n"
        "他心里却暗暗叫苦：怎么偏偏今晚撞上这女煞星，若是让她发现了怀里的密信残页，今晚谁也别想活着走出这扇门。\n\n"
        "就在此时，苦竹指尖的念珠骤然崩断！数颗乌木珠如暗器般破空射向陆少游面门，铜灯瞬间被劲风扑灭。\n\n"
        "黑暗中只听刀刃出鞘的铮鸣，沈青霜冷喝一声：“找死！”\n\n"
        "三息之后，火折子重新亮起。庙门大敞，风雪倒灌，苦竹已不见踪影，只剩供桌上留着半截烧焦的信笺。\n\n"
        "第二章 荒原追凶\n\n"
        "次日清晨，风雪初歇。苍茫的北地荒原上白茫茫一片，脚印很快被浮雪掩埋。\n\n"
        "沈青霜展开那半截焦黑的信笺，上面的字迹早已模糊不清，唯独落款处的朱砂印记格外刺眼。\n\n"
        "跟在身后的陆少游收起了平日的嬉皮笑脸，罕见地叹了口气：“看来这趟浑水，咱们是想抽身也难了。”\n\n"
        "沈青霜将残信收入怀中，转身望向风雪尽头的幽州城方向：“走吧，去会会那位幕后之人。”\n"
    )
    from n2s.studio.models import JobSubmitRequest

    svc = StudioService(tmp_path / "ws", settings_path=tmp_path / "s.json", token=TOKEN)
    try:
        proj = svc.import_project(ImportProjectRequest(text_content=pomiao, title="破庙夜审"))
        pid = proj["project_id"]
        # 尚未生成人物时访问 entities 不抛异常
        pre_ent = svc.get_project_entities(pid)
        assert pre_ent["ready"] is False
        ch_info = svc.get_chapters(pid)
        assert ch_info["total"] == 2 and ch_info["total_chars"] > 700
        assert "model_info" in ch_info and ch_info["total_quotes"] == 11

        job = svc.submit_job(pid, JobSubmitRequest(kind="full_build", offline=True, force=True))
        done = svc.jobs.wait(job.job_id, timeout=60)
        assert done is not None and done.status == "succeeded"
        assert done.logs and any("完成" in ln for ln in done.logs)

        ent = svc.get_project_entities(pid)
        assert ent["ready"] is True
        char_names = {
            c["display_name"]: set(c["aliases"])
            for c in ent["effective"]["characters"]
            if c["id"] not in ("char_unknown", "char_crowd")
        }
        assert {"苦竹", "沈青霜", "陆少游"} <= set(char_names)
        assert "苦竹大师" in char_names["苦竹"]
        assert "青霜妹子" in char_names["沈青霜"]
        assert {"玉面狐", "陆公子"} <= char_names["陆少游"]

        inbox = svc.get_inbox(pid)
        # 旁白与行内引语（“吱呀”、“玉面狐”）绝不进入说话人待确认
        for it in inbox["items"]:
            for m in it.get("members", [it]):
                assert "“吱呀”" not in m["text"]
                assert "“玉面狐”" not in m["text"]
                assert "腊月廿九" not in m["text"]

        # 默认调试立绘预览在未配置外部生图后端时也可直接返回合法 PNG
        png = svc.read_character_portrait_preview(pid, "char_shenqingshuang", "angry")
        assert png is not None and png[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        svc.close()
