"""素材需求清单、生图后端、素材生成任务与定妆照（设计文档 6.16.3）。全部离线。"""

import base64
import hashlib
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import httpx
import pytest

from n2s.core.exploration_map import MAP_ASSET_ID, save_map, selected_map
from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package
from n2s.core.models import AssetRequest, CharacterSpec, Scene
from n2s.llm import LLMClient, LLMEndpoint
from n2s.pipeline.runner import build_workspace, init_workspace, load_workspace
from n2s.resolvers.local_library import LocalLibraryResolver, ResolverChain
from n2s.resolvers.sprite_bank import measure_png_sprite_metrics
from n2s.stages.det.assembly_assets import AssemblyAssets
from n2s.studio import StudioService, create_studio_server
from n2s.studio.assets_view import (
    build_requirements,
    chapter_art,
    coverage_of,
    entry_state,
    expressions_for,
    gap_ids,
    pinned_asset_ids,
    portrait_grid,
)
from n2s.studio.exploration_map import map_request
from n2s.studio.image_gen import (
    ComfyUIBackend,
    FakeImageBackend,
    HttpImageBackend,
    ImageGenError,
    ImageRequest,
    decode_png_rgba,
    encode_png_rgba,
    is_png,
    make_debug_portrait_png,
    png_size,
    prepare_style_reference,
    substitute_workflow,
    validate_output,
)
from n2s.studio.image_jobs import (
    GenTarget,
    adopt_candidate,
    build_prompt,
    candidate_dir,
    expression_description,
    generate_targets,
    generated_root,
    list_candidates,
    make_candidates,
    read_candidate,
    read_reference,
    set_portrait_facing,
    stable_seed,
)
from n2s.studio.portrait_cases import PortraitCaseStore
from n2s.studio.portrait_search import _portrait_png, search_portraits

TOKEN = "asset-token"
REPO = Path(__file__).resolve().parents[3]


def _call(
    base: str, method: str, path: str, body: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{base}{path}", data=data, method=method)
    req.add_header("X-N2S-Token", TOKEN)
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=utf-8")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


@pytest.fixture()
def built_ws(tmp_path: Path) -> Path:
    ws_dir = tmp_path / "kongyiji.n2s"
    init_workspace(REPO / "eval" / "gold" / "kongyiji" / "source.txt", ws_dir, title="孔乙己")
    build_workspace(load_workspace(ws_dir), llm=None)
    return ws_dir


@pytest.fixture()
def env(tmp_path: Path):
    ws_root = tmp_path / "ws"
    ws_root.mkdir()
    init_workspace(
        REPO / "eval" / "gold" / "kongyiji" / "source.txt", ws_root / "kongyiji.n2s", title="孔乙己"
    )
    build_workspace(load_workspace(ws_root / "kongyiji.n2s"), llm=None)
    svc = StudioService(ws_root, settings_path=tmp_path / "settings.json", token=TOKEN)
    fake = FakeImageBackend()
    svc.set_image_backend_factory(lambda _cfg: fake)
    server, _ = create_studio_server(ws_root, port=0, service=svc)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base, svc, fake, ws_root / "kongyiji.n2s"
    finally:
        server.shutdown()
        server.server_close()
        svc.close()


def test_selected_art_counts_visible_variants_and_branches_only() -> None:
    package = load_package(REPO / "examples/minimal")
    owner = next(person for person in package.characters if person.asset_ids)
    ref = next(iter(owner.asset_ids.values()))
    package.characters = [
        owner,
        CharacterSpec(id="alias", display_name="安", asset_ids={"neutral": ref}),
        CharacterSpec(id="visitor", display_name="顾遥"),
        CharacterSpec(id="editor", display_name="陆明"),
    ]
    chapter = package.chapters[0].id
    package.scenes = {
        "studio": Scene.model_validate(
            dict(
                id="studio",
                chapter_id=chapter,
                title="播音间",
                source_span={"from": "s", "to": "s"},
                character_variants={"alias": "formal"},
                blocks=[
                    dict(type="command", id="a", command="show", character="alias", position="L1"),
                    dict(
                        type="command",
                        id="b",
                        command="show",
                        character="visitor",
                        position="R1",
                        backstage=True,
                    ),
                    dict(
                        type="dialogue",
                        id="c",
                        speaker="visitor",
                        text="准备好了。",
                        expression="sad",
                        extensions={
                            "n2s.direction": {
                                "performances": [
                                    dict(
                                        actor="alias",
                                        after_text="准备",
                                        after_chars=2,
                                        steps=[{"expression": "happy"}],
                                    ),
                                    dict(
                                        actor="visitor",
                                        after_text="准备",
                                        after_chars=2,
                                        steps=[{"expression": "happy"}],
                                    ),
                                ]
                            }
                        },
                    ),
                    dict(
                        type="choice",
                        id="branch",
                        options=[
                            dict(
                                text="排练",
                                blocks=[
                                    dict(type="command", id="d", command="hide", character="alias"),
                                    dict(
                                        type="command",
                                        id="e",
                                        command="item_popup",
                                        asset="item.clock",
                                    ),
                                ],
                            )
                        ],
                    ),
                    dict(
                        type="dialogue",
                        id="f",
                        speaker="alias",
                        text="准备好了。",
                        expression="sad",
                    ),
                    dict(
                        type="command",
                        id="g",
                        command="background",
                        asset="cg.studio",
                        extensions={"n2s.event_cg": True, "n2s.cg_characters": ["editor"]},
                    ),
                ],
            )
        )
    }
    scope = chapter_art(package, [chapter])
    assert set(scope.portraits) == {owner.id, "editor"}
    assert set(scope.portraits[owner.id]) == {"default", "formal"}
    assert scope.portraits[owner.id]["formal"] == {"neutral", "happy", "sad"}
    assert scope.assets == {"cg.studio", "item.clock"}


def test_entry_state_priority_and_unknown_resolver() -> None:
    lib = {"id": "a", "resolver": "local_library", "extensions": {}}
    gen = {"id": "b", "resolver": "local_library", "extensions": {"generated": True}}
    ph = {"id": "c", "resolver": "placeholder"}
    other = {"id": "d", "resolver": "some_future_resolver"}
    assert entry_state(lib, set()) == "lib" and entry_state(gen, set()) == "gen"
    assert entry_state(ph, set()) == "placeholder" and entry_state(other, set()) == "gen"
    assert entry_state(ph, {"c"}) == "pinned"


def test_pinned_ids_come_from_set_asset_only() -> None:
    ovr = {
        "entries": [
            {"op": "set_asset", "target": "ch.a.happy", "value": "ch.a.happy2"},
            {"op": "rename_character", "target": "x"},
            "garbage",
        ]
    }
    assert pinned_asset_ids(ovr) == {"ch.a.happy", "ch.a.happy2"}
    assert pinned_asset_ids(None) == set() and pinned_asset_ids({"entries": 5}) == set()


def test_requirements_degrade_to_empty_on_missing_or_broken_pack(tmp_path: Path) -> None:
    assert build_requirements(tmp_path / "nope", {})["total"] == 0
    (tmp_path / "story").mkdir()
    (tmp_path / "story" / "assets.json").write_text("{broken", encoding="utf-8")
    assert build_requirements(tmp_path, {})["items"] == []


def test_portrait_grid_separates_gaps_from_unused_expressions() -> None:
    items = [
        {"kind": "portrait", "character": "c", "expression": "neutral", "state": "lib", "id": "i1"},
        {
            "kind": "portrait",
            "character": "c",
            "expression": "sad",
            "state": "placeholder",
            "id": "i2",
        },
        {
            "kind": "portrait",
            "character": "c",
            "expression": "angry",
            "state": "pinned",
            "id": "i4",
        },
        {"kind": "background", "character": None, "expression": None, "state": "lib", "id": "i3"},
    ]
    grid = portrait_grid(
        items, "c", "key", ["neutral", "sad", "angry", "happy", "shy"], generated={"shy"}
    )
    by = {g["expression"]: g for g in grid}
    assert by["neutral"]["state"] == "lib" and by["neutral"]["used"] is True
    assert by["sad"]["state"] == "placeholder" and by["angry"]["state"] == "pinned"
    assert by["happy"]["state"] == "unused" and by["happy"]["used"] is False
    assert by["happy"]["fallback"] in ("neutral", "sad", "angry", "shy")
    assert by["shy"]["state"] == "gen" and by["shy"]["used"] is False
    assert gap_ids(grid) == ["sad"], "only story-used placeholders are gaps"
    assert expressions_for("extra", ["neutral", "happy"]) == []
    assert len(expressions_for("key", [f"e{i}" for i in range(30)] + ["neutral"])) <= 8
    assert expressions_for("lead", ["a", "b", "c"]) == ["a", "b", "c"]
    assert expressions_for("nonsense", ["neutral", "happy"])


def test_coverage_counts_real_sources_only_and_ignores_unused() -> None:
    cov = coverage_of(
        [{"state": s} for s in ("lib", "gen", "pinned", "placeholder", "missing", "unused")]
    )
    assert cov["total"] == 5 and cov["real"] == 3
    assert cov["placeholder"] == 1 and cov["missing"] == 1
    assert coverage_of([])["ratio"] == 0.0


def test_fake_backend_is_deterministic_and_validates_png() -> None:
    fake = FakeImageBackend()
    a = fake.generate(ImageRequest(prompt="p", seed=1))
    b = fake.generate(ImageRequest(prompt="p", seed=1))
    c = fake.generate(ImageRequest(prompt="p", seed=2))
    assert a.png == b.png and a.png != c.png and is_png(a.png) and png_size(a.png) == (32, 48)


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"usage": {"cost_cny": "0.2179"}}, 0.2179),
        ({"cost_cny": 0}, 0),
        ({"usage": {"cost": "0.32", "currency": "CNY"}}, 0.32),
        ({"cost": 0.6, "currency": "CNY"}, 0.6),
        ({"usage": {"cost": 0.32}}, None),
        ({"usage": {"cost": 9, "currency": "USD"}}, None),
        ({"cost_cny": -2}, None),
        ({"cost_cny": True}, None),
        ({"cost_cny": "nan"}, None),
        ({"cost_cny": "1e900"}, None),
    ],
)
def test_image_receipt_requires_explicit_cny(monkeypatch, fields, expected):
    req = ImageRequest(prompt="ink on paper", seed=3)
    img = base64.b64encode(FakeImageBackend().generate(req).png).decode()
    body = json.dumps({"data": [{"b64_json": img}], **fields}).encode()
    monkeypatch.setattr("n2s.studio.image_gen._http", lambda *a, **kw: body)
    backend = HttpImageBackend("https://example.invalid", TOKEN, "model", auto_remove_bg=False)
    result = backend.generate(req)
    assert result.cost_cny == expected
    assert not result.extra


def test_missing_image_price_keeps_unreported_units_out_of_charges(env, monkeypatch):
    _, svc, fake, _ = env
    pid = "kongyiji"
    svc.update_settings({"backends": {"image": "comfyui"}})
    art = svc.quick_start_plan(pid)["art_plan"]
    assert art["missing"] and art["estimate"]["amount"] is None
    assert art["full_amount"] is None
    original = fake.generate

    def draw(req):
        result = original(req)
        result.cost_cny = 0.32 if req.label.endswith("_0") else None
        return result

    monkeypatch.setattr(fake, "generate", draw)
    key = svc.get_media(pid)["backgrounds"][0]["location"]
    job = svc.make_background_candidates(pid, key, count=2)
    done = svc.jobs.wait(job.job_id, timeout=15)
    receipt = done.summary["receipt"]
    assert receipt["reported_units"] == receipt["unpriced_units"] == 1
    assert receipt["estimated_units"] == 0 and receipt["unit_price"] is None
    assert done.cost_cny == svc.ledger.work_spent(pid) == 0.32
    assert svc.get_budget_status()["month_unpriced_images"] == 1
    totals = svc.quick_start_plan(pid)["art_plan"]["image_totals"]
    assert totals["unpriced_units"] == 1
    assert json.loads(svc.ledger_path.read_bytes())["image_totals"][pid] == totals


def test_mixed_image_receipts_survive_postprocessing_failure_and_reuse(env, monkeypatch):
    base, svc, fake, ws_dir = env
    pid = "kongyiji"
    svc.update_settings({"backends": {"image": "comfyui"}, "unit_prices": {"image": 0.5}})
    original = fake.generate

    def draw(req):
        result = original(req)
        result.cost_cny = 0.125 if req.label.endswith("_0") else None
        return result

    monkeypatch.setattr(fake, "generate", draw)
    key = svc.get_media(pid)["backgrounds"][0]["location"]
    route = f"/api/studio/projects/{pid}/backgrounds/{key}/candidates"
    status, job = _call(base, "POST", route, {"count": 2})
    assert status == 202
    done = svc.jobs.wait(job["job_id"], timeout=15)
    assert done.cost_cny == done.summary["spent"] == 0.625
    receipt = done.summary["receipt"]
    assert receipt["reported_units"] == receipt["estimated_units"] == 1
    assert receipt["reported_cny"] == 0.125 and receipt["estimated_cny"] == 0.5

    def fail_after_render(*args):
        return {"kind": "output", "error": "保存失败"}

    monkeypatch.setattr("n2s.studio.image_jobs.save_candidate", fail_after_render)
    _, job = _call(base, "POST", route, {"count": 1})
    failed = svc.jobs.wait(job["job_id"], timeout=15)
    assert failed.status == "failed"
    assert failed.cost_cny == failed.summary["receipt"]["reported_cny"] == 0.125
    generate_targets(ws_dir, FakeImageBackend(), [GenTarget("char_kongyiji", "neutral")])
    skipped = svc.generate_assets(pid, "char_kongyiji", expressions=["neutral"])
    done = svc.jobs.wait(skipped.job_id, timeout=15)
    assert done.cost_cny == 0 and done.summary["receipt"]["saved_cny"] == 0.5
    assert svc.ledger.work_spent(pid) == 0.75 and len(fake.calls) == 3
    totals = svc.quick_start_plan(pid)["art_plan"]["image_totals"]
    assert totals == {
        "reported_units": 2,
        "reported_cny": 0.25,
        "estimated_units": 1,
        "estimated_cny": 0.5,
    }
    assert json.loads(svc.ledger_path.read_bytes())["image_totals"][pid] == totals


@pytest.mark.parametrize("bad", [b"", b"not a png at all, definitely", b"\x89PNG\r\n\x1a\n"])
def test_validate_output_rejects_non_png_and_empty(bad: bytes) -> None:
    with pytest.raises(ImageGenError) as exc:
        validate_output(bad)
    assert exc.value.kind == "output"


def test_validate_output_rejects_oversized() -> None:
    big = b"\x89PNG\r\n\x1a\n" + b"0" * (17 * 1024 * 1024)
    with pytest.raises(ImageGenError):
        validate_output(big)


def test_validate_output_rejects_a_truncated_png() -> None:
    complete = FakeImageBackend().generate(ImageRequest(prompt="test")).png
    with pytest.raises(ImageGenError, match="PNG 图片不完整"):
        validate_output(complete[:-12])


def test_workflow_substitution_keeps_types_and_recurses() -> None:
    wf = {
        "3": {"inputs": {"seed": "{{seed}}", "text": "a {{prompt}} b", "size": ["{{width}}", 8]}},
        "keep": 5,
    }
    out = substitute_workflow(wf, {"{{seed}}": 42, "{{prompt}}": "cat", "{{width}}": 512})
    assert out["3"]["inputs"]["seed"] == 42 and isinstance(out["3"]["inputs"]["seed"], int)
    assert out["3"]["inputs"]["text"] == "a cat b" and out["3"]["inputs"]["size"] == [512, 8]
    assert out["keep"] == 5 and wf["3"]["inputs"]["seed"] == "{{seed}}"


def test_comfyui_backend_config_errors_are_human_readable(tmp_path: Path) -> None:
    with pytest.raises(ImageGenError) as exc:
        ComfyUIBackend("http://127.0.0.1:9", str(tmp_path / "missing.json")).generate(
            ImageRequest(prompt="x")
        )
    assert exc.value.kind == "config" and "工作流" in str(exc.value)
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    with pytest.raises(ImageGenError) as exc2:
        ComfyUIBackend("http://127.0.0.1:9", str(bad)).generate(ImageRequest(prompt="x"))
    assert exc2.value.kind == "config"
    good = tmp_path / "wf.json"
    good.write_text('{"1": {"inputs": {"t": "{{prompt}}"}}}', encoding="utf-8")
    with pytest.raises(ImageGenError) as exc3:
        ComfyUIBackend("http://127.0.0.1:9", str(good), timeout_s=1).generate(
            ImageRequest(prompt="x")
        )
    assert exc3.value.kind == "network"


def test_http_backend_requires_key_and_reports_network_failure(monkeypatch) -> None:
    with pytest.raises(ImageGenError) as exc:
        HttpImageBackend("http://127.0.0.1:9/v1", "", "m").generate(ImageRequest(prompt="x"))
    assert exc.value.kind == "config"

    def refused(_request, *, timeout):
        raise urllib.error.URLError(ConnectionRefusedError())

    monkeypatch.setattr("urllib.request.urlopen", refused)
    with pytest.raises(ImageGenError) as exc2:
        HttpImageBackend("http://127.0.0.1:9/v1", "k", "m", timeout_s=1).generate(
            ImageRequest(prompt="x")
        )
    assert exc2.value.kind == "network"


def test_cloud_image_404_distinguishes_generation_from_download(monkeypatch) -> None:
    def missing(req, *, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", missing)
    backend = HttpImageBackend("https://gateway.test/v1", "key", "doubao-seedream-5-0-pro-260628")
    with pytest.raises(ImageGenError, match=r"生图模型.*images/generations.*404"):
        backend.generate(ImageRequest(prompt="x"))
    with pytest.raises(ImageGenError, match=r"下载失败.*404") as exc:
        backend._extract_image_bytes({"data": [{"url": "https://images.test/a?token=private"}]})
    assert "private" not in str(exc.value)


def test_comfyui_reports_workflow_error_without_waiting_for_timeout(tmp_path, monkeypatch) -> None:
    workflow = tmp_path / "workflow.json"
    workflow.write_text("{}", encoding="utf-8")
    replies = iter(
        (b'{"prompt_id":"failed"}', b'{"failed":{"status":{"status_str":"error"},"outputs":{}}}')
    )
    monkeypatch.setattr("n2s.studio.image_gen._http", lambda *_, **_kw: next(replies))
    backend = ComfyUIBackend("http://example.invalid", str(workflow), timeout_s=300)
    with pytest.raises(ImageGenError, match="工作流执行失败"):
        backend.generate(ImageRequest(prompt="x"))


def test_image_backend_errors_distinguish_timeout_rate_limit_and_missing_output(
    monkeypatch,
) -> None:
    backend = HttpImageBackend("http://example.invalid/v1", "key", "m", timeout_s=2)
    with monkeypatch.context() as scoped:

        def urlopen(_req, *, timeout):
            raise TimeoutError("expired")

        scoped.setattr("urllib.request.urlopen", urlopen)
        with pytest.raises(ImageGenError, match="超时") as exc:
            backend.generate(ImageRequest(prompt="x"))
        assert exc.value.kind == "timeout"

    with monkeypatch.context() as scoped:

        def urlopen(_req, *, timeout):
            raise urllib.error.HTTPError("http://example.invalid", 429, "", {}, None)

        scoped.setattr("urllib.request.urlopen", urlopen)
        with pytest.raises(ImageGenError, match=r"限流.*429"):
            backend.generate(ImageRequest(prompt="x"))

    monkeypatch.setattr("n2s.studio.image_gen._http", lambda *_, **_kw: b'{"candidates":[]}')
    with pytest.raises(ImageGenError, match="结果中没有图片") as exc:
        backend.generate(ImageRequest(prompt="x"))
    assert exc.value.kind == "output"


def test_comfyui_roundtrip_against_a_local_fake_server(tmp_path: Path) -> None:
    from http.server import BaseHTTPRequestHandler, HTTPServer

    png = FakeImageBackend().generate(ImageRequest(prompt="p", seed=3)).png
    seen: dict[str, Any] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_a: Any) -> None:
            return

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen["graph"] = body["prompt"]
            self._json({"prompt_id": "abc"})

        def do_GET(self) -> None:
            if self.path.startswith("/history/abc"):
                self._json(
                    {
                        "abc": {
                            "outputs": {"9": {"images": [{"filename": "o.png", "type": "output"}]}}
                        }
                    }
                )
            elif self.path.startswith("/view"):
                self.send_response(200)
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)
            else:
                self.send_response(404)
                self.end_headers()

        def _json(self, obj: Any) -> None:
            raw = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    wf = tmp_path / "wf.json"
    wf.write_text('{"1": {"inputs": {"text": "{{prompt}}", "seed": "{{seed}}"}}}', encoding="utf-8")
    try:
        backend = ComfyUIBackend(
            f"http://127.0.0.1:{srv.server_address[1]}",
            str(wf),
            model_license="CC0-1.0",
            poll_interval_s=0.05,
            timeout_s=10,
        )
        res = backend.generate(ImageRequest(prompt="hero", seed=77))
        assert res.png == png and res.workflow and res.model == "CC0-1.0"
        assert seen["graph"]["1"]["inputs"] == {"text": "hero", "seed": 77}
    finally:
        srv.shutdown()
        srv.server_close()


def test_stable_seed_and_prompt_composition() -> None:
    assert stable_seed("a", "b") == stable_seed("a", "b") != stable_seed("a", "c")
    assert stable_seed("a", salt=1) != stable_seed("a", salt=2)
    prompt = build_prompt(GenTarget("c", "sad", prompt="长衫"), "瘦高", base_prompt="定妆")
    assert prompt.startswith("定妆") and "瘦高" in prompt and "长衫" in prompt and "sad" in prompt


def test_project_style_and_face_rendering_agree_for_batch_and_candidate(tmp_path):
    backend = FakeImageBackend()
    target = GenTarget("char_ning", "neutral")
    appearance = "剧团经理，短发，藏青色正装"
    style = "木刻插画，以交叉排线塑造体积"
    reference = backend.generate(ImageRequest(prompt="palette", seed=5)).png
    generate_targets(
        tmp_path,
        backend,
        [target],
        appearance=appearance,
        base_prompt=appearance,
        visual_style=style,
        style_reference=reference,
    )
    make_candidates(
        tmp_path,
        backend,
        "char_ning",
        appearance=appearance,
        count=1,
        visual_style=style,
        style_reference=reference,
    )
    batch, candidate = backend.calls[-2:]
    assert batch.prompt == candidate.prompt and batch.negative == candidate.negative
    assert batch.prompt.count(appearance) == batch.prompt.count(style) == 1
    assert batch.reference == candidate.reference == reference
    assert "facial stylization" in batch.prompt and "Do not copy" in batch.prompt
    assert "cross-hatching" not in batch.negative and "cropped head" in batch.negative
    assert "same person" not in batch.prompt
    default = build_prompt(GenTarget("other", "neutral"), "档案员，卷发")
    assert "facial stylization" not in default and "2D" in default


def test_portrait_style_override_keeps_framing_without_forcing_default_art(tmp_path):
    backend = FakeImageBackend()
    make_candidates(
        tmp_path,
        backend,
        "lin",
        appearance="青衫",
        count=1,
        style_override="黑白素描",
        visual_style="水彩画",
    )
    [request] = backend.calls
    assert "黑白素描" in request.prompt and "青衫" in request.prompt
    assert "水彩画" not in request.prompt and "2D" not in request.prompt
    assert "KNEES-UP" in request.prompt and "#4B5262" in request.prompt
    assert "cross-hatching" not in request.negative and "cropped head" in request.negative
    variant = build_prompt(
        GenTarget("lin", "neutral", "youth"), "青衫", has_reference=True, style_override="油画"
    )
    assert "油画" in variant and "exact framing" in variant and "linework and colors" not in variant


@pytest.mark.parametrize("workers", [1, 2])
def test_image_batches_limit_workers_and_wait_for_masters(tmp_path, workers):
    barrier = threading.Barrier(workers, timeout=5)
    threads = {"master": set(), "expression": set(), "candidate": set()}

    class Backend(FakeImageBackend):
        def generate(self, req):
            kind = "candidate" if "/candidate/" in req.label else "master"
            if req.expression_edit:
                kind = "expression"
                assert req.reference == read_reference(tmp_path, req.label.split("/")[0])
            threads[kind].add(threading.current_thread())
            barrier.wait()
            return super().generate(req)

    backend = Backend()
    masters = [GenTarget(cid, "neutral") for cid in "abcd"]
    expressions = [GenTarget("a", expr) for expr in ("happy", "angry", "sad", "awkward")]
    events = []
    report = generate_targets(
        tmp_path, backend, expressions + masters, concurrency=workers, on_progress=events.append
    )
    assert report.generated == [target.key for target in masters + expressions]
    assert report.spent_units == 8
    assert len(json.loads((generated_root(tmp_path) / "library.json").read_bytes())["assets"]) == 8
    progress = [event["progress"] for event in events]
    assert progress == sorted(progress) and progress[-1] == 1
    make_candidates(tmp_path, backend, "c", appearance="", count=4, concurrency=workers)
    assert all(len(group) == workers for group in threads.values())


def test_generate_targets_skips_locked_existing_and_isolates_failures(tmp_path: Path) -> None:
    fake = FakeImageBackend(fail_on={"c/default/angry"})
    generate_targets(tmp_path, fake, [GenTarget("c", "neutral")])
    targets = [GenTarget("c", e) for e in ("happy", "angry", "sad", "shy")]
    rep = generate_targets(
        tmp_path, fake, targets, locked_files={"ch.c.shy"}, declared_license="CC0-1.0"
    )
    assert rep.generated == ["c/default/happy", "c/default/sad"]
    assert rep.skipped_locked == ["c/default/shy"]
    assert rep.failed and rep.failed[0]["kind"] == "server" and "angry" in rep.failed[0]["target"]
    again = generate_targets(tmp_path, FakeImageBackend(), [GenTarget("c", "happy")])
    assert again.skipped_existing == ["c/default/happy"] and not again.generated


def test_overwrite_archives_the_previous_file_for_rollback(tmp_path: Path) -> None:
    fake = FakeImageBackend()
    target = GenTarget("c", "happy")
    generate_targets(tmp_path, fake, [GenTarget("c", "neutral"), target])
    first = (generated_root(tmp_path) / target.rel_file).read_bytes()
    generate_targets(
        tmp_path, FakeImageBackend(), [GenTarget("c", "happy", prompt="变")], overwrite=True
    )
    hist = list((generated_root(tmp_path) / ".history").glob("*.png"))
    assert len(hist) == 1 and hist[0].read_bytes() == first


def test_batch_cannot_publish_an_expression_if_master_changes_mid_render(tmp_path: Path) -> None:
    fake = FakeImageBackend()
    masters = make_candidates(tmp_path, fake, "c", appearance="瘦高", count=2)["candidates"]
    adopt_candidate(tmp_path, "c", masters[0]["id"])
    target = GenTarget("c", "happy")
    generate_targets(tmp_path, fake, [target])
    output = generated_root(tmp_path) / target.rel_file
    original = output.read_bytes()

    class SwitchMasterBackend(FakeImageBackend):
        def generate(self, req: ImageRequest):
            result = super().generate(req)
            adopt_candidate(tmp_path, "c", masters[1]["id"])
            return result

    report = generate_targets(tmp_path, SwitchMasterBackend(), [target], overwrite=True)
    assert not report.generated and report.spent_units == 1
    assert "定妆照已更换" in report.failed[0]["error"]
    assert not output.exists()
    adopt_candidate(tmp_path, "c", masters[0]["id"])
    assert output.read_bytes() == original


def test_master_switch_is_atomic_and_scoped_to_the_outfit(tmp_path, monkeypatch):
    fake = FakeImageBackend()
    root = generated_root(tmp_path)
    masters = make_candidates(tmp_path, fake, "c", appearance="", count=2)["candidates"]
    adopt_candidate(tmp_path, "c", masters[0]["id"])
    targets = [GenTarget("c", "neutral", "youth"), GenTarget("c", "happy", "youth")]
    targets += [GenTarget("c", "happy"), GenTarget("c", "sad")]
    assert not generate_targets(tmp_path, fake, targets).failed
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}

    def fail_save(*args):
        raise OSError("manifest write failed")

    with monkeypatch.context() as patch:
        patch.setattr("n2s.studio.image_jobs._write_manifest", fail_save)
        with pytest.raises(OSError, match="manifest write failed"):
            adopt_candidate(tmp_path, "c", masters[1]["id"])
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before
    adopt_candidate(tmp_path, "c", masters[1]["id"], locked_files={targets[-1].asset_id})
    for target in (targets[0], targets[1], targets[-1]):
        path = root / target.rel_file
        assert path.read_bytes() == before[path]
    assert not (root / targets[2].rel_file).exists()


def test_generated_license_unknown_unless_declared(tmp_path: Path) -> None:
    generate_targets(tmp_path, FakeImageBackend(), [GenTarget("c", "neutral")])
    lib = json.loads((generated_root(tmp_path) / "library.json").read_text(encoding="utf-8"))
    lic = next(iter(lib["licenses"].values()))
    assert lic["spdx"] == "unknown" and lic["confirmed_by_user"] is False
    assert lic["generator"]["model"] == "fake-image-v1" and lic["generator"]["workflow"]
    generate_targets(
        tmp_path, FakeImageBackend(), [GenTarget("c", "sad")], declared_license="CC-BY-4.0"
    )
    lib = json.loads((generated_root(tmp_path) / "library.json").read_text(encoding="utf-8"))
    assert {v["spdx"] for v in lib["licenses"].values()} == {"unknown", "CC-BY-4.0"}
    assert len(lib["assets"]) == 2


def test_candidates_are_isolated_until_adopted(tmp_path: Path) -> None:
    fake = FakeImageBackend(fail_on={"c/candidate/r0_2"})
    progress = []
    out = make_candidates(
        tmp_path, fake, "c", appearance="瘦高", count=4, on_progress=progress.append
    )
    assert [c["id"] for c in out["candidates"]] == ["r0_0", "r0_1", "r0_3"] and out["failed"]
    assert progress[0]["progress"] == 0.0 and progress[0]["progress_indeterminate"]
    values = [event["progress"] for event in progress]
    assert values == sorted(values) and set(values) == {0.0, 0.25, 0.5, 0.75, 1.0}
    assert not (generated_root(tmp_path) / "library.json").exists()
    assert read_reference(tmp_path, "c") is None
    assert (
        read_candidate(tmp_path, "c", "../x") is None and read_candidate(tmp_path, "c", "") is None
    )
    assert [c["id"] for c in list_candidates(tmp_path, "c")] == ["r0_0", "r0_1", "r0_3"]
    target = adopt_candidate(tmp_path, "c", "r0_1")
    assert target is not None and target.rel_file == "ch/c/neutral.png"
    assert read_reference(tmp_path, "c") == read_candidate(tmp_path, "c", "r0_1")
    assert adopt_candidate(tmp_path, "c", "missing") is None


def test_variant_trials_publish_only_the_selected_expression(env) -> None:
    base, svc, fake, ws_dir = env
    project = "/api/studio/projects/kongyiji"
    character = "char_kongyiji"
    entities_file = ws_dir / "artifacts" / "20_entities.json"
    entities = json.loads(entities_file.read_bytes())
    next(c for c in entities["characters"] if c["id"] == character)["variants"].append("youth")
    atomic_write_json(entities_file, entities)
    scenes_file = ws_dir / "artifacts" / "30_scenes.json"
    scenes = json.loads(scenes_file.read_text(encoding="utf-8"))
    for scene in scenes["scenes"]:
        if character in scene["characters_present"]:
            scene.setdefault("character_variants", {})[character] = "youth"
    atomic_write_json(scenes_file, scenes)
    default_target = GenTarget(character, "neutral")
    generate_targets(ws_dir, fake, [default_target])
    ws = load_workspace(ws_dir)
    _, report = build_workspace(ws, llm=None, from_stage="s5_staging")
    assert report.ok

    pack = ws.default_pack_dir
    default_path = generated_root(ws_dir) / default_target.rel_file
    default_png = default_path.read_bytes()
    route = f"{project}/portraits/{character}"
    actors = _call(base, "GET", f"{project}/portraits")[1]["characters"]
    actor = next(actor for actor in actors if actor["id"] == character)
    youth = next(variant for variant in actor["variants"] if variant["id"] == "youth")
    expr = next(
        cell["expression"]
        for cell in youth["full_grid"]
        if cell["used"] and cell["expression"] != "neutral"
    )
    params = {"variant": "youth", "expression": expr, "count": 1}
    calls_before = len(fake.calls)
    status, err = _call(base, "POST", f"{route}/candidates", params)
    assert status == 400 and "选定定妆照" in err["error"]
    status, err = _call(
        base,
        "POST",
        f"{project}/assets/generate",
        {"variant": "youth", "expressions": [expr], "character": character},
    )
    assert status == 400 and "选定定妆照" in err["error"]
    assert len(fake.calls) == calls_before
    status, master = _call(base, "POST", f"{route}/candidates", {**params, "expression": "neutral"})
    assert status == 200 and fake.calls[-1].reference == default_png
    master_id = master["candidates"][0]["id"]
    assert _call(base, "POST", f"{route}/adopt", {"candidate_id": master_id})[0] == 200
    youth_png = read_candidate(ws_dir, character, master_id)
    assert youth_png != default_png
    first_status, first = _call(base, "POST", f"{route}/candidates", params)
    assert fake.calls[-1].reference == youth_png and fake.calls[-1].expression_edit
    second_status, second = _call(base, "POST", f"{route}/candidates", params)
    assert first_status == second_status == 200
    first_id = first["candidates"][0]["id"]
    second_id = second["candidates"][0]["id"]
    assert first_id != second_id
    assert fake.calls[-1].label.endswith(second_id)
    target = GenTarget(character, expr, "youth")
    assert not (generated_root(ws_dir) / target.rel_file).exists()
    assert _call(base, "POST", f"{route}/adopt", {**params, "candidate_id": first_id})[0] == 200
    chosen = read_candidate(ws_dir, character, first_id)
    assert chosen != read_candidate(ws_dir, character, second_id)
    assert (
        svc.read_character_portrait_preview(
            "kongyiji", character, expr, variant="youth", exact=True
        )
        == chosen
    )
    before = scenes_file.read_bytes()
    status, job = _call(base, "POST", f"{project}/assets/rebuild", {})
    assert status == 202
    done = svc.jobs.wait(job["job_id"], timeout=30)
    assert done.status == "succeeded" and done.summary["validation_ok"], done
    assert scenes_file.read_bytes() == before
    assert (pack / "assets" / "characters" / character / f"youth_{expr}.png").read_bytes() == chosen
    assert default_path.read_bytes() == default_png
    assert _call(base, "GET", f"{route}/scene?variant=youth&expression={expr}")[1]["scene_id"]


def test_candidate_job_reports_progress_while_other_views_remain_available(env) -> None:
    base, svc, fake, ws_dir = env
    generate_targets(ws_dir, fake, [GenTarget("char_kongyiji", "neutral", "youth")])
    started, returned, matting, finish = [threading.Event() for _ in range(4)]

    class WaitingImageBackend(FakeImageBackend):
        def generate(self, req: ImageRequest):
            req.report("等待生图服务返回")
            started.set()
            if not returned.wait(15):
                raise RuntimeError("Test did not release the image response")
            req.report("正在抠图")
            matting.set()
            if not finish.wait(15):
                raise RuntimeError("Test did not release the image backend")
            return super().generate(req)

    backend = WaitingImageBackend()
    svc.set_image_backend_factory(lambda _cfg: backend)
    project = "/api/studio/projects/kongyiji"
    route = f"{project}/portraits/char_kongyiji/candidates"
    try:
        status, submitted = _call(
            base,
            "POST",
            route,
            {"async": True, "count": 1, "variant": "youth", "expression": "angry"},
        )
        assert status == 202
        job_id = submitted["job_id"]
        assert started.wait(8)
        _, job = _call(base, "GET", f"/api/studio/jobs/{job_id}")
        assert job["status"] == "running" and job["progress"] == 0.0
        assert job["progress_indeterminate"]
        assert "等待生图服务" in job["current_stage"]
        assert _call(base, "GET", f"{project}/assets")[0] == 200
        assert _call(base, "GET", f"{project}/portraits")[0] == 200
        returned.set()
        assert matting.wait(8)
        _, job = _call(base, "GET", f"/api/studio/jobs/{job_id}")
        assert job["current_stage"] == "正在抠图" and job["progress_indeterminate"]
    finally:
        returned.set()
        finish.set()
    completed = svc.jobs.wait(job_id, timeout=10)
    assert completed is not None and completed.status == "succeeded"
    assert completed.progress == 1.0 and not completed.progress_indeterminate
    [candidate] = completed.summary["candidates"]
    assert (candidate["variant"], candidate["expression"]) == ("youth", "angry")


def test_async_image_jobs_expose_failure_and_can_retry(env, monkeypatch) -> None:
    base, svc, _fake, _ws_dir = env
    svc.confirm_remote("image", "image_cloud", values={"base_url": "https://gateway.invalid"})

    def no_image(_backend, req: ImageRequest):
        req.report("等待生图服务返回")
        raise ImageGenError("生图服务已返回，但结果中没有图片", kind="output")

    monkeypatch.setattr(HttpImageBackend, "generate", no_image)

    class MissingImageBackend(FakeImageBackend):
        generate = no_image

    svc.set_image_backend_factory(lambda _cfg: MissingImageBackend())
    candidate_route = "/api/studio/projects/kongyiji/portraits/char_kongyiji/candidates"
    sandbox_route = "/api/studio/settings/test-image-render"
    for route, options in (
        (candidate_route, {"count": 1}),
        (sandbox_route, {"backend": "image_cloud"}),
    ):
        status, response = _call(base, "POST", route, {**options, "async": True})
        assert status == 202
        job_id = response["job_id"]
        svc.jobs.wait(job_id, timeout=8)
        status, job = _call(base, "GET", f"/api/studio/jobs/{job_id}")
        assert status == 200 and job["status"] == "failed"
        assert job["error_type"] == "output" and "没有图片" in job["error"]
        assert not job["progress_indeterminate"] and job["progress"] < 1.0

    status, response = _call(
        base, "POST", sandbox_route, {"backend": "debug_placeholder", "async": True}
    )
    assert status == 202
    job = svc.jobs.wait(response["job_id"], timeout=8)
    assert job is not None and job.status == "succeeded" and job.summary["case_id"]


def test_end_to_end_generation_flows_into_pack_via_local_library(built_ws: Path) -> None:
    before = build_requirements(load_workspace(built_ws).default_pack_dir, {})
    assert {i["state"] for i in before["items"] if i["kind"] == "portrait"} == {"placeholder"}
    rep = generate_targets(
        built_ws,
        FakeImageBackend(),
        [GenTarget("char_kongyiji", e) for e in ("neutral", "happy", "awkward")],
        declared_license="CC0-1.0",
    )
    assert len(rep.generated) == 3
    ws = load_workspace(built_ws)
    assert (ws.root / "generated") in (ws.library_dirs or [])
    build_workspace(ws, llm=None, from_stage="s7_assets")
    after = build_requirements(ws.default_pack_dir, {})
    states = {i["id"]: i["state"] for i in after["items"] if i["kind"] == "portrait"}
    assert states["ch.char_kongyiji.happy"] == "gen"
    assert states["ch.char_kongyiji.awkward"] == "gen"
    assert states["ch.char_kongyiji.neutral"] == "gen"
    entry = next(i for i in after["items"] if i["id"] == "ch.char_kongyiji.happy")
    assert entry["license_ref"]
    png = (ws.default_pack_dir / entry["file"]).read_bytes()
    assert is_png(png)
    assert measure_png_sprite_metrics(png) is not None
    assert entry["sprite_metrics"] is not None, "generated portraits must carry sprite_metrics"
    assert entry["sprite_metrics"]["canvas_width"] == 32


def test_exploration_map_generates_edits_and_bundles_artwork(env) -> None:
    base, svc, fake, ws_dir = env
    path = "/api/studio/projects/kongyiji/exploration-map"
    _call(base, "PUT", "/api/studio/settings", {"backends": {"image": "comfyui"}})
    status, initial = _call(base, "GET", path)
    assert status == 200 and initial["locations"] and not initial["has_image"]
    first = initial["locations"][0]
    status, submitted = _call(base, "POST", path + "/generate", {})
    assert status == 202, submitted
    job = svc.jobs.wait(submitted["job_id"], timeout=15)
    assert job is not None and job.status == "succeeded", job
    assert first["name"] in fake.calls[-1].prompt
    assert "禁止文字" in fake.calls[-1].prompt
    assert is_png(svc.read_exploration_map("kongyiji"))
    status, generated = _call(base, "GET", path)
    assert status == 200 and generated["has_image"] and not generated["applied"]
    assert generated["positions"] == {}
    assert "归一化坐标" not in fake.calls[-1].prompt
    assert "区域鸟瞰" in fake.calls[-1].prompt
    assert fake.calls[-1].reference is None
    coords = [0.21, 0.62]
    status, _ = _call(
        base,
        "POST",
        path + "/layout",
        {"sha256": generated["sha256"], "positions": {first["id"]: coords}},
    )
    assert status == 200
    status, submitted = _call(
        base,
        "POST",
        "/api/studio/projects/kongyiji/assets/rebuild",
        {"asset_scope": "exploration_map"},
    )
    assert status == 202, submitted
    job = svc.jobs.wait(submitted["job_id"], timeout=15)
    assert job is not None and job.status == "succeeded" and job.summary["validation_ok"], job
    pack_dir = load_workspace(ws_dir).default_pack_dir
    package = load_package(pack_dir)
    spec = package.manifest.extensions["exploration_map"]
    assert spec["locations"][first["id"]] == coords
    asset = next(asset for asset in package.assets if asset.id == MAP_ASSET_ID)
    assert (pack_dir / asset.file).read_bytes() == svc.read_exploration_map("kongyiji")
    assert _call(base, "GET", path)[1]["applied"]

    reference = base64.b64encode(svc.read_exploration_map("kongyiji")).decode("ascii")
    status, submitted = _call(
        base,
        "POST",
        path + "/generate",
        {
            "location_ids": [first["id"]],
            "style": "淡墨",
            "geography": "城门临河",
            "reference": {"kind": "file", "id": "reference.png", "image": reference},
            "count": 2,
        },
    )
    assert status == 202, submitted
    job = svc.jobs.wait(submitted["job_id"], timeout=15)
    assert job is not None and job.status == "succeeded", job
    assert len(job.summary["candidates"]) == 2
    assert "淡墨" in fake.calls[-1].prompt and "城门临河" in fake.calls[-1].prompt
    assert is_png(fake.calls[-1].reference)
    _, catalog = _call(base, "GET", path)
    assert catalog["applied"] and catalog["sha256"] == generated["sha256"]
    candidate = job.summary["candidates"][0]["id"]
    status, preview = _call(base, "GET", f"{path}?candidate={candidate}")
    assert status == 200 and not preview["applied"] and preview["positions"] == {}
    assert [location["id"] for location in preview["locations"]] == [first["id"]]
    status, adopted = _call(
        base,
        "POST",
        path + "/layout",
        {
            "sha256": preview["sha256"],
            "positions": {first["id"]: coords},
            "candidate": candidate,
        },
    )
    assert status == 200 and adopted["sha256"] == preview["sha256"]
    assert adopted["positions"] == {first["id"]: coords}
    status, cleared = _call(
        base,
        "POST",
        path + "/layout",
        {"sha256": preview["sha256"], "positions": {}, "replace_positions": True},
    )
    assert status == 200 and cleared["positions"] == {}
    assert (
        _call(
            base,
            "POST",
            path + "/layout",
            {
                "sha256": preview["sha256"],
                "positions": {first["id"]: coords},
            },
        )[0]
        == 200
    )
    status, moved = _call(
        base,
        "POST",
        path + "/areas",
        {
            "name": "沿用原图的区域",
            "reuse_artwork": True,
        },
    )
    assert status == 200
    assert not _call(base, "GET", path)[1]["has_image"]
    _, restored = _call(base, "GET", f"{path}?area={moved['area']}")
    assert restored["sha256"] == preview["sha256"]
    assert restored["positions"] == {first["id"]: coords}


def test_hierarchical_exploration_generates_visual_positions(env, monkeypatch) -> None:
    base, svc, _, ws_dir = env
    path = "/api/studio/projects/kongyiji/exploration-map"
    _call(base, "PUT", "/api/studio/settings", {"backends": {"image": "comfyui"}})
    _, initial = _call(base, "GET", path)
    place = initial["catalog"][0]["id"]
    status, created = _call(
        base, "POST", path + "/areas", {"name": "镇中心", "location_ids": [place]}
    )
    assert status == 200
    region = created["area"]
    calls = []

    def analyze(request: httpx.Request) -> httpx.Response:
        [description, picture] = json.loads(request.content)["messages"][1]["content"]
        raw = picture["image_url"]["url"].split(",", 1)[1]
        assert is_png(base64.b64decode(raw))
        [site] = json.loads(description["text"].split("待识别的地点：", 1)[1])
        calls.append(site["id"])
        reply = {
            "landmarks": [
                {"id": site["id"], "x": 0.4, "y": 0.6, "feature": "街道旁的建筑"},
                {"id": "unknown_id", "x": 0.9, "y": 0.7, "feature": "未知建筑"},
            ]
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})

    endpoint = LLMEndpoint(
        name="vision", base_url="http://127.0.0.1:9/v1", model="test-vision", locality="local"
    )
    monkeypatch.setattr(svc._settings, "locality", "local")
    monkeypatch.setattr(
        svc,
        "_llm_factory",
        lambda _settings, _cache, offline: (
            None
            if offline
            else LLMClient(
                endpoint,
                transport=httpx.MockTransport(analyze),
            )
        ),
    )
    for area, site in [("root", region), (region, place)]:
        status, submitted = _call(
            base, "POST", path + "/generate", {"area": area, "location_ids": [site]}
        )
        assert status == 202, submitted
        job = svc.jobs.wait(submitted["job_id"], timeout=20)
        assert job is not None and job.status == "succeeded", job
        cid = job.summary["candidates"][0]["id"]
        _, preview = _call(base, "GET", f"{path}?area={area}&candidate={cid}")
        assert preview["positions"] == {site: [0.4, 0.6]}
        status, saved = _call(
            base,
            "POST",
            path + "/layout",
            {"area": area, "candidate": cid, "sha256": preview["sha256"], "positions": {}},
        )
        assert status == 200 and saved["positions"] == preview["positions"]
    assert calls == [region, place]
    job = svc.jobs.wait(svc.rebuild_assets("kongyiji").job_id, timeout=20)
    assert job is not None and job.status == "succeeded" and job.summary["validation_ok"], job
    package = load_package(load_workspace(ws_dir).default_pack_dir)
    areas = package.manifest.extensions["exploration_map"]["areas"]
    assert areas["root"]["portals"] == {region: [0.4, 0.6]}
    assert areas[region]["locations"] == {place: [0.4, 0.6]}
    assert place not in areas["root"]["location_ids"]


def test_organize_large_map_preserves_art_and_story_ids(env) -> None:
    from n2s.core.exploration_map import (
        bundle_map,
        load_map_hierarchy,
        map_hierarchy_path,
        validate_map_extension,
    )

    base, _, _, workspace = env
    route = "/api/studio/projects/kongyiji/exploration-map"
    pack = load_workspace(workspace).default_pack_dir
    path = pack / "story" / "locations.json"
    data = json.loads(path.read_bytes())
    for i in range(100):
        data["locations"].append(
            {
                "id": f"site_{i}",
                "display_name": f"Room {i}",
                "extensions": {
                    "map": {
                        "regions": ["North", f"Block {i // 10}"] if i < 90 else [],
                        "landmark": "Hotel" if i in (1, 2) else "",
                    }
                },
            }
        )
    data["locations"][-10]["extensions"]["map"]["regions"] = ["North", "Isolated"]
    data["locations"].extend({"id": f"other_{i}", "display_name": str(i)} for i in range(5))
    atomic_write_json(path, data)
    save_map(
        workspace,
        encode_png_rgba(1, 1, bytearray([1, 2, 3, 255])),
        {
            "locations": [{"id": "site_0"}],
            "positions": {"site_0": [0.1, 0.3]},
            "license": {"spdx": "CC0-1.0", "confirmed_by_user": True},
        },
    )
    package = load_package(pack)
    proposed = bundle_map(package, pack, workspace, automatic=True)
    assert proposed is not None and not map_hierarchy_path(workspace).exists()
    atomic_write_json(map_hierarchy_path(workspace), proposed)
    hierarchy = load_map_hierarchy(workspace)
    block = next(area for area in hierarchy.areas if area.name == "Block 0")
    assert len(block.location_ids) == 9 and "site_0" not in block.location_ids
    assert len(hierarchy.areas) == 11
    assert next(a for a in hierarchy.areas if a.name == "North").location_ids == ["site_90"]
    assert bundle_map(package, pack, workspace, automatic=True) is None
    assert load_map_hierarchy(workspace) == hierarchy

    def read(area="root"):
        status, response = _call(base, "GET", f"{route}?area={area}")
        assert status == 200, response
        return response

    def change(view, action, ids=(), status=200, **args):
        code, result = _call(
            base,
            "POST",
            route + "/organize",
            {
                "action": action,
                "area": view["area"],
                "revision": view["revision"],
                "location_ids": list(ids),
                **args,
            },
        )
        assert code == status, result

    root = read()
    assert root["positions"] == {"site_0": [0.1, 0.3]}
    assert any(row["id"] == "site_99" and row["pending"] for row in root["catalog"])
    assert sum(row["recommended"] for row in root["catalog"]) == 12
    change(root, "undo")
    assert bundle_map(package, pack, workspace, automatic=True) is None
    assert len(load_map_hierarchy(workspace).areas) == 1
    change(read(), "regions")
    view = read(block.id)
    ids = ["site_1", "site_2"]
    assert view["suggestions"] == [{"name": "Hotel", "ids": ids}]
    change(view, "merge", ids)
    change(view, "split", ids, status=400)
    bundle_map(package, pack, workspace)
    spec = package.manifest.extensions["exploration_map"]
    validate_map_extension(spec, package)
    assert spec["areas"][block.id]["groups"] == [ids]
    change(read(block.id), "split", ids[:1])
    assert read(block.id)["suggestions"]
    change(read(block.id), "move", ids, target="root")
    change(read(block.id), "move", ids, target="root", status=400)
    assert set(ids) <= {row["id"] for row in read()["catalog"]}
    change(read(), "undo")
    assert read(block.id)["suggestions"] and json.loads(path.read_bytes()) == data


def test_nested_artwork_survives_long_workspace_path(tmp_path: Path) -> None:
    workspace = tmp_path / ("story_" * 32 + "map.n2s")
    area = "area_123456789abc"
    png = encode_png_rgba(1, 1, bytearray([10, 20, 30, 255]))
    save_map(workspace, png, {"locations": []}, area)
    selected = selected_map(workspace, area)
    assert selected is not None and selected[1].read_bytes() == png


def test_exploration_map_generates_all_locations_with_project_background(env) -> None:
    base, svc, fake, ws_dir = env
    project = "/api/studio/projects/kongyiji"
    path = project + "/exploration-map"
    _call(base, "PUT", "/api/studio/settings", {"backends": {"image": "comfyui"}})
    location = svc.get_media("kongyiji")["backgrounds"][0]["location"]
    route = f"{project}/backgrounds/{location}"
    status, submitted = _call(base, "POST", f"{route}/candidates", {"count": 1})
    assert status == 202
    job = svc.jobs.wait(submitted["job_id"], timeout=10)
    assert job is not None and job.status == "succeeded"
    candidate = job.summary["candidates"][0]["id"]
    assert _call(base, "POST", f"{route}/adopt", {"candidate_id": candidate})[0] == 200

    pack_dir = load_workspace(ws_dir).default_pack_dir
    locations_file = pack_dir / "story" / "locations.json"
    data = json.loads(locations_file.read_bytes())
    data["locations"].extend(
        {"id": f"loc_map_{index}", "display_name": f"测试地点{index:02d}"} for index in range(15)
    )
    atomic_write_json(locations_file, data)
    status, initial = _call(base, "GET", path)
    assert status == 200
    ids = [row["id"] for row in initial["catalog"]]
    assert len(ids) > 12 and len(initial["locations"]) == len(ids)
    status, submitted = _call(base, "POST", path + "/generate", {"location_ids": ids})
    assert status == 202, submitted
    job = svc.jobs.wait(submitted["job_id"], timeout=15)
    assert job is not None and job.status == "succeeded", job
    candidate = job.summary["candidates"][0]
    assert is_png(fake.calls[-1].reference)
    assert candidate["reference"]["reference_id"] == location
    assert "测试地点14" in fake.calls[-1].prompt
    status, preview = _call(base, "GET", f"{path}?candidate={candidate['id']}")
    assert status == 200 and not preview["positions"]
    assert [row["id"] for row in preview["locations"]] == ids


def test_apply_portraits_after_clearing_a_storyboard_action(env) -> None:
    base, svc, fake, ws_dir = env
    project = "/api/studio/projects/kongyiji"
    annotations = ws_dir / "artifacts" / "40_annotations.json"
    data = json.loads(annotations.read_bytes())
    segment = data["annotations"][0]["segment_id"]
    status, result = _call(
        base,
        "POST",
        f"{project}/overrides",
        {"op": "set_block_field", "field": "action", "value": None, "anchor": {"segment": segment}},
    )
    assert status == 200, result
    data = json.loads(annotations.read_bytes())
    edited = next(a for a in data["annotations"] if a["segment_id"] == segment)
    assert edited["action"] == "none"

    # Reproduce the cached effective annotation written by older Studio versions.
    edited["action"] = None
    atomic_write_json(annotations, data)
    pack = load_workspace(ws_dir).default_pack_dir
    targets = [GenTarget("char_kongyiji", expr) for expr in ("neutral", "happy")]
    report = generate_targets(ws_dir, fake, targets)
    assert len(report.generated) == len(targets)
    before = {row["id"]: row for row in build_requirements(pack, None)["items"]}
    for target in targets:
        original = (pack / before[target.asset_id]["file"]).read_bytes()
        assert original != (generated_root(ws_dir) / target.rel_file).read_bytes()

    untouched = [
        annotations,
        ws_dir / "artifacts" / "50_staging.json",
        ws_dir / "artifacts" / "60_direction.json",
        ws_dir / "overrides.json",
        pack / "manifest.json",
        pack / "provenance" / "generation-runs.json",
        *sorted((pack / "story" / "scenes").glob("*.json")),
        *(pack / row["file"] for row in before.values() if row["kind"] != "portrait"),
    ]
    snapshot = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in untouched}
    status, job = _call(base, "POST", f"{project}/assets/rebuild", {})
    assert status == 202
    done = svc.jobs.wait(job["job_id"], timeout=30)
    assert done is not None and done.status == "succeeded", done
    assert done.summary["validation_ok"]
    assert done.stages_completed == ["s7_assets", "s9_validate"]
    assert "编排舞台演出" not in str(done.generation)
    assert snapshot == {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in untouched}
    entries = {row["id"]: row for row in build_requirements(pack, None)["items"]}
    for target in targets:
        entry = entries[target.asset_id]
        assert entry["state"] == "gen"
        packaged = (pack / entry["file"]).read_bytes()
        assert packaged == (generated_root(ws_dir) / target.rel_file).read_bytes()


def test_invalid_asset_update_keeps_published_package_and_pending_changes(env, monkeypatch) -> None:
    from n2s.pipeline import runner

    _, svc, fake, ws_dir = env
    ws = load_workspace(ws_dir)
    generate_targets(ws_dir, fake, [GenTarget("char_kongyiji", "neutral")])
    files = [p for p in ws.default_pack_dir.rglob("*") if p.is_file()]
    files.append(ws.artifacts_dir / ".stage_cache.json")
    before = {p: p.read_bytes() for p in files}
    validate = runner.validate_package

    def reject(*args, **kwargs):
        return validate(*args, **kwargs).model_copy(update={"ok": False})

    monkeypatch.setattr(runner, "validate_package", reject)
    job = svc.jobs.wait(svc.rebuild_assets("kongyiji", scope="portrait").job_id, timeout=20)
    assert not job.summary["validation_ok"]
    assert before == {p: p.read_bytes() for p in files}


def test_pinned_generated_assets_survive_a_forced_rebuild(built_ws: Path) -> None:
    generate_targets(
        built_ws,
        FakeImageBackend(),
        [GenTarget("char_kongyiji", e) for e in ("neutral", "happy")],
        declared_license="CC0-1.0",
    )
    ws = load_workspace(built_ws)
    build_workspace(ws, llm=None, from_stage="s7_assets")
    first = (ws.default_pack_dir / "story" / "assets.json").read_text(encoding="utf-8")
    build_workspace(ws, llm=None, from_stage="s7_assets")
    assert (ws.default_pack_dir / "story" / "assets.json").read_text(encoding="utf-8") == first


def test_service_generate_requires_backend_and_gates(env) -> None:
    base, svc, _fake, _ws_dir = env
    pid = "kongyiji"
    code, res = _call(base, "GET", f"/api/studio/projects/{pid}/portraits")
    assert code == 200 and res["characters"], res
    char = res["characters"][0]
    assert char["importance"] == "lead" and char["grid"] and char["gaps"]
    svc.set_image_backend_factory(None)
    code, err = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/assets/generate",
        {"character": char["id"], "fill_gaps": True},
    )
    assert code == 400 and "生图后端" in err["error"]


def test_art_plan_counts_each_location_once_and_only_prices_gaps(env) -> None:
    base, svc, fake, ws_dir = env
    path = load_workspace(ws_dir).default_pack_dir / "story" / "assets.json"
    doc = json.loads(path.read_bytes())
    bg = next(row for row in doc["assets"] if row["kind"] == "background")
    doc["assets"].append({**bg, "id": bg["id"] + ".night"})
    atomic_write_json(path, doc)
    svc.update_settings({"unit_prices": {"image": 0.375}})
    route = "/api/studio/projects/kongyiji/quick-start"
    art = _call(base, "GET", route)[1]["art_plan"]
    assert art["total"] == art["missing"] == 3
    assert art["categories"]["background"] == {"total": 1, "missing": 1, "amount": 0.375}
    assert art["categories"]["item"] == {"total": 1, "missing": 1, "amount": 0.375}
    assert art["estimate"]["amount"] == art["full_amount"] == 1.125
    assert art["estimate"]["cached_units"] == art["saved_amount"] == 0
    assert not fake.calls and svc.ledger.work_spent("kongyiji") == 0

    generate_targets(ws_dir, fake, [GenTarget("char_kongyiji", "neutral")])
    art = _call(base, "GET", route)[1]["art_plan"]
    assert art["total"] == 3 and art["missing"] == 2
    assert art["estimate"]["amount"] == 0.75 and art["full_amount"] == 1.125
    assert art["estimate"]["cached_units"] == 1 and art["saved_amount"] == 0.375
    assert not art["names"]["portrait"] and len(art["names"]["background"]) == 1
    svc.update_settings({"unit_prices": {"image": 0}})
    assert svc.quick_start_plan("kongyiji")["art_plan"]["estimate"]["amount"] == 0


def test_project_reference_is_local_and_separate_from_identity(env, monkeypatch):
    base, svc, fake, ws_dir = env
    pid = "kongyiji"
    route = f"/api/studio/projects/{pid}/assets"
    old = svc.quick_start_plan(pid)["masters"]
    source = FakeImageBackend().generate(ImageRequest(prompt="palette", seed=44)).png
    encoded = base64.b64encode(source).decode()
    choice = {"kind": "file", "id": "studio/paint.png", "image": encoded}
    code, selection = _call(base, "POST", route + "/packs", {"style_reference": choice})
    assert code == 200, selection
    saved = selection["style_reference"]
    image = prepare_style_reference(source)
    assert saved == {"label": "paint.png", "sha256": hashlib.sha256(image).hexdigest()}
    assert encoded not in (ws_dir / "work.json").read_text(encoding="utf-8")
    assert svc.catalog.style_preview(pid, saved["sha256"]) == image
    assert not svc.catalog.style_preview(pid, "bad")
    assert svc.list_content_packs(pid)["style_reference"] == saved
    assert _call(base, "POST", route + "/masters", old)[0] == 400
    assert not fake.calls
    monkeypatch.setattr(fake, "supports_reference_images", False, raising=False)
    with pytest.raises(ValueError, match="不支持作品参考图"):
        svc.generate_assets(pid, "char_kongyiji", expressions=["neutral"])
    assert not fake.calls
    monkeypatch.delattr(fake, "supports_reference_images")
    plan = svc.quick_start_plan(pid)
    masters = plan["masters"]
    assert masters["style_reference"] == saved
    assert (
        svc.jobs.wait(svc.generate_masters(pid, masters).job_id, timeout=20).status == "succeeded"
    )
    assert fake.calls[-1].reference == image
    assert "style reference" in fake.calls[-1].prompt and "same person" not in fake.calls[-1].prompt
    target = GenTarget("char_kongyiji", "neutral")
    master = (ws_dir / "generated" / target.rel_file).read_bytes()
    assert master != image
    variant = GenTarget("char_kongyiji", "neutral", "outfit_formal")
    generate_targets(ws_dir, fake, [variant], style_reference=image)
    assert fake.calls[-1].reference == master
    assert "same person" in fake.calls[-1].prompt and "style reference" not in fake.calls[-1].prompt
    edits = generate_targets(
        ws_dir, fake, [GenTarget("char_kongyiji", "sad")], style_reference=image
    )
    assert not edits.failed and fake.calls[-1].reference == master

    for kind in ("background", "item"):
        key = next(iter(plan["art_plan"]["targets"][kind]))
        job = svc.make_background_candidates(pid, key, count=1)
        assert svc.jobs.wait(job.job_id, timeout=20).status == "succeeded"
        assert fake.calls[-1].reference is None and not fake.calls[-1].extra_references
        job = svc.make_background_candidates(pid, key, count=1, reference_choice=choice)
        assert svc.jobs.wait(job.job_id, timeout=20).status == "succeeded"
        assert fake.calls[-1].reference == image
    job = svc.make_background_candidates(
        pid, key, count=1, reference_choice=choice, use_reference=False
    )
    assert svc.jobs.wait(job.job_id, timeout=20).status == "succeeded"
    assert fake.calls[-1].reference is None
    job = svc.make_background_candidates(pid, key, count=1, reference_choice={"kind": "none"})
    assert svc.jobs.wait(job.job_id, timeout=20).status == "succeeded"
    assert fake.calls[-1].reference is None
    before = len(fake.calls)
    (ws_dir / "references" / (saved["sha256"] + ".png")).write_bytes(b"changed")
    with pytest.raises(ValueError, match="丢失或已变化"):
        svc.generate_assets(pid, "char_kongyiji", expressions=["neutral"], overwrite=True)
    assert len(fake.calls) == before
    svc.set_asset_plan_content(pid, {"style_reference": {"kind": "none"}})
    assert not svc.catalog.style_preview(pid, saved["sha256"])


def test_work_style_applies_across_cast_and_scenery_without_stale_paid_requests(env):
    base, svc, fake, ws_dir = env
    pid = "kongyiji"
    previous = svc.quick_start_plan(pid)["masters"]
    style = "深蓝铅笔勾线，透明水彩，暖白反光"
    route = f"/api/studio/projects/{pid}/assets"
    response = _call(base, "POST", route + "/packs", {"visual_style": style})[1]
    assert response["visual_style"] == style and not (ws_dir / "style.json").exists()
    assert _call(base, "POST", route + "/masters", previous)[0] == 400
    plan = svc.quick_start_plan(pid)
    key = next(iter(plan["art_plan"]["targets"]["background"]))
    masters = plan["masters"]
    quote = {
        "backend": masters["backend"],
        "model": masters["model"],
        "count": 1,
        "unit_price": masters["estimate"]["unit_price"],
        "visual_style": "",
    }
    payload = {"locations": [key], "quote": quote}
    assert _call(base, "POST", route + "/illustrations", payload)[0] == 400
    assert not fake.calls
    quote["visual_style"] = style
    for suffix, body in [("masters", masters), ("illustrations", payload)]:
        status, job = _call(base, "POST", route + "/" + suffix, body)
        assert status == 202, job
        done = svc.jobs.wait(job["job_id"], timeout=30)
        assert done.status == "succeeded", done.error
    assert len(fake.calls) == 2
    assert all(req.prompt.count(style) == 1 for req in fake.calls)
    assert "muted sophisticated color palette" not in fake.calls[0].prompt
    background = fake.calls[1]
    assert background.reference is None and not background.extra_references
    assert "无人环境" in background.prompt


def test_quick_start_only_generates_confirmed_missing_masters(env, monkeypatch) -> None:
    base, svc, fake, ws_dir = env
    route = "/api/studio/projects/kongyiji"
    entities = svc.get_project_entities("kongyiji")
    entities["effective"]["characters"].extend(
        [
            {"id": "char_a", "description": "红发", "height_cm": 165},
            {"id": "char_b", "description": "白发", "height_cm": 185},
        ]
    )
    monkeypatch.setattr(svc.reviews, "get_project_entities", lambda pid: entities)
    generate_targets(ws_dir, FakeImageBackend(), [GenTarget("char_kongyiji", "neutral")])
    assert not svc.quick_start_plan("kongyiji")["masters"]["characters"]
    for cid in ("char_a", "char_b"):
        svc.set_character_importance("kongyiji", cid, "support")
    svc.update_settings({"backends": {"image": "comfyui"}, "unit_prices": {"image": 0.5}})
    code, plan = _call(base, "GET", f"{route}/quick-start")
    assert code == 200 and not plan["chapter_indices"]
    masters = plan["masters"]
    ids = masters["characters"]
    assert ids == ["char_a", "char_b"]
    assert masters["estimate"]["amount"] == 0.5 * len(ids)
    url = f"{route}/assets/masters"
    assert _call(base, "POST", url, {**masters, "characters": []})[0] == 400
    svc.update_settings({"monthly_budget_cny": 0.75})
    assert _call(base, "POST", url, masters)[0] == 402
    svc.update_settings({"monthly_budget_cny": None})
    assert not fake.calls
    code, job = _call(base, "POST", url, masters)
    assert code == 202, job
    done = svc.jobs.wait(job["job_id"], timeout=60)
    assert done.status == "succeeded", done.error
    assert done.summary["asset_report"]["generated"] == [f"{cid}/default/neutral" for cid in ids]
    assert svc.ledger.work_spent("kongyiji") == pytest.approx(0.5 * len(ids))
    assert _call(base, "POST", url, masters)[0] == 400
    assert len(fake.calls) == len(ids)
    calls = sorted(fake.calls, key=lambda call: call.label)
    assert [call.height_cm for call in calls] == [165, 185]
    assert "红发" in calls[0].prompt and "红发" not in calls[1].prompt

    locked = GenTarget("char_b", "neutral").asset_id
    monkeypatch.setattr(svc.portraits, "_locked_files", lambda ws: {locked})
    completed = _call(base, "GET", f"{route}/quick-start")[1]["masters"]
    assert not completed["characters"]
    redo = completed["redo"]
    assert set(redo["characters"]) == {"char_kongyiji", "char_a"}
    assert redo["estimate"]["amount"] == 1.0
    assert _call(base, "POST", url, completed)[0] == 400
    assert _call(base, "POST", url, {**redo, "versions": {}})[0] == 400
    code, job = _call(base, "POST", url, redo)
    assert code == 202, job
    done = svc.jobs.wait(job["job_id"], timeout=60)
    assert done.status == "succeeded", done.error
    assert len(done.summary["asset_report"]["generated"]) == 2
    assert len(fake.calls) == 4


def test_generate_assets_fill_gaps_only_touches_missing_and_records_spend(env) -> None:
    base, svc, fake, ws_dir = env
    pid = "kongyiji"
    generate_targets(ws_dir, FakeImageBackend(), [GenTarget("char_kongyiji", "neutral")])
    _call(
        base,
        "PUT",
        "/api/studio/settings",
        {"backends": {"image": "comfyui"}, "unit_prices": {"image": 0.5}, "allow_remote": True},
    )
    code, portraits = _call(base, "GET", f"/api/studio/projects/{pid}/portraits")
    char = portraits["characters"][0]
    gaps = list(char["gaps"])
    assert gaps
    code, est = _call(
        base, "POST", f"/api/studio/projects/{pid}/assets/estimate", {"units": len(gaps)}
    )
    assert code == 200 and est["amount"] == pytest.approx(0.5 * len(gaps)) and est["note"] == "估算"
    code, job = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/assets/generate",
        {"character": char["id"], "fill_gaps": True},
    )
    assert code == 202, job
    final = svc.jobs.wait(job["job_id"], timeout=60)
    assert final.status == "succeeded", final.error
    report = final.summary["asset_report"]
    assert sorted(report["generated"]) == sorted(f"{char['id']}/default/{g}" for g in gaps)
    assert svc.ledger.work_spent(pid) == pytest.approx(0.5 * len(gaps))
    assert len(fake.calls) == len(gaps)

    assert not final.summary["asset_report"]["failed"]
    code, rebuilt = _call(base, "POST", f"/api/studio/projects/{pid}/assets/rebuild", {})
    assert code == 202
    done = svc.jobs.wait(rebuilt["job_id"], timeout=90)
    assert done.status == "succeeded", done.error
    code, after = _call(base, "GET", f"/api/studio/projects/{pid}/portraits")
    row = after["characters"][0]
    assert row["gaps"] == [], "every story-used placeholder should now be generated"
    assert {c["state"] for c in row["grid"] if c["used"]} <= {"gen", "lib", "pinned"}


def test_generate_assets_blocked_by_budget_and_local_only(env) -> None:
    base, _svc, fake, ws_dir = env
    pid = "kongyiji"
    generate_targets(ws_dir, FakeImageBackend(), [GenTarget("char_kongyiji", "neutral")])
    _call(
        base,
        "PUT",
        "/api/studio/settings",
        {
            "backends": {"image": "image_cloud"},
            "unit_prices": {"image": 1.0},
            "monthly_budget_cny": 0.5,
        },
    )
    code, portraits = _call(base, "GET", f"/api/studio/projects/{pid}/portraits")
    cid = portraits["characters"][0]["id"]
    body = {"character": cid, "fill_gaps": True}
    code, err = _call(base, "POST", f"/api/studio/projects/{pid}/assets/generate", body)
    assert code in (402, 409), err
    _call(
        base,
        "POST",
        "/api/studio/settings/confirm-remote",
        {"capability": "image", "backend": "image_cloud"},
    )
    code, err = _call(base, "POST", f"/api/studio/projects/{pid}/assets/generate", body)
    assert code == 402 and err["error_type"] == "BudgetBlocked"
    _call(base, "PUT", "/api/studio/settings", {"monthly_budget_cny": None})
    _call(base, "PUT", f"/api/studio/projects/{pid}/work", {"privacy": {"local_only": True}})
    code, err = _call(base, "POST", f"/api/studio/projects/{pid}/assets/generate", body)
    assert code == 403 and err["error_type"] == "LocalOnlyViolation"
    assert fake.calls == []


def test_switching_masters_swaps_expressions_in_preview_gaps_and_pack(env) -> None:
    base, svc, fake, ws_dir = env
    pid, cid = "kongyiji", "char_kongyiji"
    project = f"/api/studio/projects/{pid}"
    route = f"{project}/portraits/{cid}"
    masters = make_candidates(ws_dir, fake, cid, appearance="长衫", count=2)["candidates"]
    adopt_candidate(ws_dir, cid, masters[0]["id"])
    trial = make_candidates(ws_dir, fake, cid, appearance="长衫", count=1, expression="happy")
    candidate = trial["candidates"][0]
    assert candidate["reference_sha256"]
    adopt_candidate(ws_dir, cid, candidate["id"])
    happy = GenTarget(cid, "happy")
    first = read_candidate(ws_dir, cid, candidate["id"])
    assert first and first != read_reference(ws_dir, cid)

    def apply_portraits():
        job = svc.jobs.wait(svc.rebuild_assets(pid, scope="portrait").job_id, timeout=20)
        assert job.status == "succeeded" and job.summary["validation_ok"]
        pack = load_workspace(ws_dir).default_pack_dir
        entry = next(row for row in load_package(pack).assets if row.id == happy.asset_id)
        return (pack / entry.file).read_bytes(), entry.extensions.get("fallback_expression")

    assert apply_portraits() == (first, None)
    adopt_candidate(ws_dir, cid, masters[1]["id"])

    actor = _call(base, "GET", f"{project}/portraits")[1]["characters"][0]
    old = next(cell for cell in actor["full_grid"] if cell["expression"] == "happy")
    assert not old["has_image"] and not old["has_local"] and not old["candidate_id"]
    assert old["state"] == "missing" and "happy" in actor["gaps"]
    assert not old["history"] and candidate["id"] not in {c["id"] for c in actor["candidates"]}
    assert svc.read_character_portrait_preview(pid, cid, "happy", exact=True) is None
    assert svc.read_character_portrait_preview(pid, cid, "happy") == read_reference(ws_dir, cid)
    status, err = _call(base, "POST", f"{route}/adopt", {"candidate_id": candidate["id"]})
    assert status == 400 and "定妆照已更换" in err["error"]
    assert apply_portraits() == (read_reference(ws_dir, cid), "neutral")
    assert "happy" in svc.get_portraits(pid)["characters"][0]["gaps"]

    svc.save_portrait_prompt(pid, cid, "happy", "克制的微笑")
    status, job = _call(
        base, "POST", f"{project}/assets/generate", {"character": cid, "expressions": ["happy"]}
    )
    assert status == 202
    done = svc.jobs.wait(job["job_id"], timeout=20)
    assert done.summary["asset_report"]["generated"] == [f"{cid}/default/happy"]
    assert fake.calls[-1].reference == read_reference(ws_dir, cid)
    assert "克制的微笑" in fake.calls[-1].prompt
    actor = _call(base, "GET", f"{project}/portraits")[1]["characters"][0]
    latest = next(cell for cell in actor["full_grid"] if cell["expression"] == "happy")
    assert latest["has_local"] and not latest.get("candidate_id")
    second = svc.read_character_portrait_preview(pid, cid, "happy", exact=True)
    assert second and second != first
    assert apply_portraits() == (second, None)
    calls = len(fake.calls)
    for master, image in zip(masters, (first, second), strict=True):
        adopt_candidate(ws_dir, cid, master["id"])
        assert svc.read_character_portrait_preview(pid, cid, "happy", exact=True) == image
        assert apply_portraits() == (image, None)
    assert len(fake.calls) == calls


@pytest.mark.parametrize("reference", [None, "old-master"])
def test_legacy_expression_cannot_bypass_binding_or_block_fill_gaps(env, reference):
    _, svc, fake, ws_dir = env
    pid, cid = "kongyiji", "char_kongyiji"
    root = generated_root(ws_dir)
    happy = GenTarget(cid, "happy")
    assert not generate_targets(ws_dir, fake, [GenTarget(cid, "neutral"), happy]).failed
    manifest = json.loads((root / "library.json").read_bytes())
    master, old = manifest["assets"]
    old["id"] = happy.asset_id
    old["restored_for_sha256"] = master["sha256"]
    old["reference_sha256"] = reference
    if reference is None:
        del master["sha256"]
    atomic_write_json(root / "library.json", manifest)
    req = AssetRequest(kind="portrait", character=cid, expression="happy")
    assert LocalLibraryResolver([root]).match(happy.asset_id, req)[0].item.expression == "neutral"
    assert svc.read_character_portrait_preview(pid, cid, "happy", exact=True) is None
    assert "happy" in svc.get_portraits(pid)["characters"][0]["gaps"]
    job = svc.jobs.wait(svc.generate_assets(pid, cid, fill_gaps=True).job_id, timeout=20)
    assert happy.key in job.summary["asset_report"]["generated"]
    assert "happy" not in svc.get_portraits(pid)["characters"][0]["gaps"]


def test_pending_portraits_include_unused_outfits_until_applied(env, monkeypatch) -> None:
    from n2s.pipeline import runner

    _, svc, fake, ws_dir = env
    pid, cid = "kongyiji", "char_kongyiji"

    def outfit():
        char = next(c for c in svc.get_portraits(pid)["characters"] if c["id"] == cid)
        return next(v for v in char["variants"] if v["id"] == "youth")

    actor = next(c for c in svc.get_portraits(pid)["characters"] if c["id"] == cid)
    assert [slot["id"] for slot in actor["variants"]] == ["default"]
    candidates = make_candidates(ws_dir, fake, cid, variant="youth", appearance="", count=1)
    assert not outfit()["used"] and outfit()["pending"] == 0
    adopt_candidate(ws_dir, cid, candidates["candidates"][0]["id"])
    assert outfit()["pending"] == 1
    with monkeypatch.context() as legacy:
        legacy.setattr("n2s.studio.operations.portraits._load_stage_cache", lambda _: {})
        assert outfit()["pending"] == 1
    generate_targets(ws_dir, fake, [GenTarget(cid, "sad", "youth")])
    assert outfit()["pending"] == 2
    job = svc.jobs.wait(svc.rebuild_assets(pid).job_id, timeout=20)
    assert job is not None and job.status == "succeeded" and job.summary["validation_ok"]
    assert outfit()["pending"] == 0
    slot = {"variant": "youth", "expression": "sad"}
    svc.select_portrait_version(pid, cid, slot)
    deleted = outfit()
    assert deleted["pending"] == 1
    with monkeypatch.context() as rejected:
        validate = runner.validate_package

        def fail_validation(*args, **kwargs):
            return validate(*args, **kwargs).model_copy(update={"ok": False})

        rejected.setattr(runner, "validate_package", fail_validation)
        _, report = build_workspace(load_workspace(ws_dir), llm=None, from_stage="s7_assets")
        assert not report.ok and outfit()["pending"] == 1
    version = next(c for c in deleted["full_grid"] if c["expression"] == "sad")["history"][0]
    svc.select_portrait_version(pid, cid, {**slot, "version": version})
    assert outfit()["pending"] == 0


def test_candidates_and_adopt_endpoints(env) -> None:
    base, _svc, _fake, _ws_dir = env
    pid = "kongyiji"
    _call(base, "PUT", "/api/studio/settings", {"backends": {"image": "comfyui"}})
    code, portraits = _call(base, "GET", f"/api/studio/projects/{pid}/portraits")
    cid = portraits["characters"][0]["id"]
    code, out = _call(base, "POST", f"/api/studio/projects/{pid}/portraits/{cid}/candidates", {})
    assert code == 200 and len(out["candidates"]) == 4
    first = out["candidates"][0]["id"]
    req = urllib.request.Request(
        f"{base}/api/studio/projects/{pid}/portraits/{cid}/candidates/{first}",
        headers={"X-N2S-Token": TOKEN},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        assert resp.headers["Content-Type"] == "image/png" and is_png(resp.read())
    code, _miss = _call(base, "GET", f"/api/studio/projects/{pid}/portraits/{cid}/candidates/nope")
    assert code == 404
    code, adopted = _call(
        base, "POST", f"/api/studio/projects/{pid}/portraits/{cid}/adopt", {"candidate_id": first}
    )
    assert code == 200 and adopted["file"].endswith("neutral.png")
    code, after = _call(base, "GET", f"/api/studio/projects/{pid}/portraits")
    assert after["characters"][0]["has_reference"] is True
    code, _bad = _call(
        base, "POST", f"/api/studio/projects/{pid}/portraits/{cid}/adopt", {"candidate_id": "zzz"}
    )
    assert code == 404


def test_portrait_search_requires_confirmation_and_an_unlocked_slot(env, monkeypatch) -> None:
    base, svc, _, ws_dir = env
    project = "/api/studio/projects/kongyiji"
    path = f"{project}/portraits/char_kongyiji/search"
    query = {"query": "孔乙己 立绘", "confirmed": True}
    monkeypatch.setattr(httpx, "Client", lambda **kw: pytest.fail("unexpected network access"))
    assert _call(base, "POST", path, {"query": "孔乙己"})[0] == 409
    assert _call(base, "POST", path, {"query": "孔乙己", "source": "bangumi"})[0] == 409
    for invalid in (
        {"query": " "},
        {"query": "a" * 101},
        {"source": "https://example.org"},
        {"expression": "unknown"},
        {"variant": "missing"},
    ):
        assert _call(base, "POST", path, query | invalid)[0] == 400
    assert _call(base, "POST", path.replace("char_kongyiji", "missing"), query)[0] == 404
    code, err = _call(base, "POST", path, query | {"expression": "happy"})
    assert code == 400 and "选定定妆照" in err["error"]
    svc.update_settings({"demo_mode": True})
    assert _call(base, "POST", path, query)[0] == 403
    svc.update_settings({"demo_mode": False})
    _call(base, "PUT", project + "/work", {"privacy": {"local_only": True}})
    assert _call(base, "POST", path, query)[0] == 403
    _call(base, "PUT", project + "/work", {"privacy": {"local_only": False}})
    lock = {"id": "pin", "op": "set_asset", "target": "ch.char_kongyiji.neutral", "value": "custom"}
    atomic_write_json(ws_dir / "overrides.json", {"entries": [lock]})
    code, err = _call(base, "POST", path, query)
    assert code == 400 and "锁定" in err["error"]


def test_web_expression_only_changes_the_face_of_its_selected_master(env, monkeypatch):
    base, svc, fake, ws = env
    cid = "char_kongyiji"
    path = f"/api/studio/projects/kongyiji/portraits/{cid}"
    master = generated_root(ws) / GenTarget(cid, "neutral").rel_file
    master.parent.mkdir(parents=True, exist_ok=True)
    original = make_debug_portrait_png((200, 128, 64), width=180, height=360)
    master.write_bytes(original)
    happy = make_debug_portrait_png((40, 128, 64), "happy", width=180, height=360)
    url = "https://p1.ssl.qhimgs1.com/t01.png"
    query = {"query": "孔乙己 开心 立绘", "expression": "happy", "confirmed": True}

    def fetch(_transport, request):
        assert not request.content
        if request.url.host == "image.so.com":
            assert dict(request.url.params) == {"q": query["query"], "sn": "0", "pn": "36"}
            return httpx.Response(200, json={"list": [{"thumb": url, "width": 180, "height": 360}]})
        assert str(request.url) == url
        return httpx.Response(200, content=happy)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fetch)
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda image: image)
    status, submitted = _call(base, "POST", path + "/search", query)
    assert status == 202
    job = svc.jobs.wait(submitted["job_id"], timeout=10)
    assert job.status == "succeeded", job.error
    [item] = job.summary["candidates"]
    assert item["expression"] == "happy" and item["source_url"] == url
    assert item["reference_sha256"] == hashlib.sha256(original).hexdigest()
    assert not fake.calls and not svc.ledger.work_spent("kongyiji")
    choice = {"candidate_id": item["id"], "expression": "happy"}
    assert _call(base, "POST", path + "/adopt", choice)[0] == 200
    assert master.read_bytes() == original
    result = master.with_name("happy.png").read_bytes()
    before = decode_png_rgba(original)[2]
    after = decode_png_rgba(result)[2]
    assert before != after and before[3::4] == after[3::4]
    assert before[len(before) // 2 :] == after[len(after) // 2 :]
    master.write_bytes(happy)
    code, err = _call(base, "POST", path + "/adopt", choice)
    assert code == 400 and "定妆照已更换" in err["error"]


def test_web_portrait_rejects_oversized_jpeg_and_empty_matte(monkeypatch):
    def unexpected(_data):
        pytest.fail("oversized JPEG reached the decoder")

    monkeypatch.setattr("n2s.studio.portrait_search.ensure_png_bytes", unexpected)
    with pytest.raises(ImageGenError, match="尺寸"):
        _portrait_png(b"\xff\xd8\xff\xe0\x00\x02\xff\xc0\x00\x11\x08\xff\xff\xff\xff")
    blank = encode_png_rgba(128, 160, bytearray(128 * 160 * 4))
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda _: blank)
    with pytest.raises(ImageGenError, match="可见人物"):
        _portrait_png(blank)
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda _: None)
    pixels = bytearray((20, 60, 100, 255)) * (144 * 200)
    pixels[:4] = bytes((240, 180, 220, 255))
    with pytest.raises(ImageGenError, match="背景"):
        _portrait_png(encode_png_rgba(144, 200, pixels))
    pixels[3::4] = bytes(144 * 200)
    pixels[3 : 4 * 8 : 4] = bytes([255]) * 8
    with pytest.raises(ImageGenError, match=r"过小|可见人物"):
        _portrait_png(encode_png_rgba(144, 200, pixels))
    with pytest.raises(ImageGenError, match="过小"):
        _portrait_png(make_debug_portrait_png((200, 128, 64), width=144, height=200))
    _, _, split = decode_png_rgba(make_debug_portrait_png((200, 128, 64), width=180, height=360))
    split[180 * 130 * 4 : 180 * 190 * 4] = bytes(180 * 60 * 4)
    with pytest.raises(ImageGenError, match="断开"):
        _portrait_png(encode_png_rgba(180, 360, split))


def test_search_ranks_before_downloading_and_replaces_rejected_and_duplicate_images(
    tmp_path, monkeypatch
):
    rows = [
        {
            "thumb": f"https://p0.ssl.qhimgs1.com/t{i:02x}.png",
            "width": 600,
            "height": 960,
            "title": "封面" if i == 0 else "林黛玉 立绘" if i == 7 else "林黛玉",
        }
        for i in range(18)
    ]
    fetched = []

    def fetch(_transport, request):
        if request.url.host == "image.so.com":
            return httpx.Response(200, json={"list": rows})
        index = int(request.url.path[2:4], 16)
        fetched.append(index)
        if index == 1:
            return httpx.Response(200, content=b"broken")
        value = 7 if index == 2 else index
        png = make_debug_portrait_png((value, 128, 64), width=180, height=360)
        return httpx.Response(200, content=png)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fetch)
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda image: image)

    def no_face(*_):
        raise ImageGenError("未定位面部", kind="output")

    monkeypatch.setattr("n2s.studio.portrait_search.FaceEdit", no_face)
    result = search_portraits(tmp_path, "lin", "default", "林黛玉 立绘", 165, lambda _: None)
    assert set(fetched[:2]) == {1, 7}
    assert len(fetched) == 6 and 0 not in fetched
    assert result["candidates"][0]["image_key"] == "t07.png"
    assert len(result["candidates"]) == len(list_candidates(tmp_path, "lin")) == 4
    fetched.clear()
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda _: b"broken")
    with pytest.raises(ImageGenError, match="没有可用"):
        search_portraits(tmp_path, "lin", "youth", "林黛玉", 165, lambda _: None)
    assert len(fetched) == 12
    assert len(list_candidates(tmp_path, "lin")) == 4


def test_bangumi_and_confirmed_identity_redraw_preserve_source(env, monkeypatch):
    base, svc, fake, ws = env
    cid = "char_kongyiji"
    path = f"/api/studio/projects/kongyiji/portraits/{cid}"
    url = "https://lain.bgm.tv/pic/crt/l/c9/86/34177_crt_vVVEQ.jpg?r=1653816316"
    png = make_debug_portrait_png((200, 128, 64), width=180, height=360)
    urls = []

    def fetch(_transport, request):
        urls.append(str(request.url))
        assert "authorization" not in request.headers
        if request.url.host == "api.bgm.tv":
            assert request.method == "POST" and request.url.path == "/v0/search/characters"
            assert json.loads(request.content) == {"keyword": "孔乙己", "filter": {"nsfw": False}}
            assert "Novel2Stage" in request.headers["user-agent"]
            row = {"id": 34177, "type": 1, "images": {"large": url}, "name": "孔乙己"}
            return httpx.Response(
                200,
                json={
                    "data": [
                        row | {"images": None},
                        row | {"type": 3},
                        row | {"images": {"large": url.replace(".tv/", ".tv.example.com/")}},
                        row | {"images": {"large": "https://127.0.0.1/a.png"}},
                        row,
                        row,
                    ]
                },
            )
        assert str(request.url) == url
        return httpx.Response(200, content=png)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fetch)
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda image: image)
    job = svc.search_portrait_candidates(
        "kongyiji",
        cid,
        {
            "query": "孔乙己",
            "source": "bangumi",
            "confirmed": True,
            "prompt": "私人描述",
        },
    )
    [item] = svc.jobs.wait(job.job_id, timeout=10).summary["candidates"]
    assert len(urls) == 2 and item["source_url"] == "https://bgm.tv/character/34177"
    ref = {"kind": "web", "id": item["id"], "purpose": "identity"}
    for invalid in [
        ref,
        ref | {"confirmed": True, "id": "../x"},
        {"kind": "web", "id": item["id"]},
    ]:
        assert _call(base, "POST", path + "/candidates", {"reference": invalid})[0] == 400
    assert not fake.calls
    body = {"count": 1, "reference": ref | {"confirmed": True, "source_url": "https://fake.test"}}
    code, result = _call(base, "POST", path + "/candidates", body)
    assert code == 200
    [redrawn] = result["candidates"]
    assert len(urls) == 2 and fake.calls[-1].reference
    assert "identity" in fake.calls[-1].prompt and "KNEES-UP" in fake.calls[-1].prompt
    assert "style reference" not in fake.calls[-1].prompt
    assert redrawn["identity_reference"]["sha256"] == hashlib.sha256(png).hexdigest()
    assert read_candidate(ws, cid, item["id"]) == png and not read_reference(ws, cid)
    assert _call(base, "DELETE", path + "/candidates/" + item["id"])[0] == 200
    assert _call(base, "POST", path + "/candidates", body)[0] == 400
    assert _call(base, "POST", path + "/adopt", {"candidate_id": redrawn["id"]})[0] == 200
    manifest = json.loads((generated_root(ws) / "library.json").read_bytes())
    [record] = manifest["assets"]
    assert record["identity_reference"] == redrawn["identity_reference"]
    license_ = manifest["licenses"][record["license_ref"]]
    assert license_["source_url"] == item["source_url"] and license_["generator"]["model"]
    assert license_["spdx"] == "unknown" and not license_["confirmed_by_user"]
    metadata = candidate_dir(ws, cid) / (redrawn["id"] + ".json")
    del redrawn["source_url"]
    atomic_write_json(metadata, redrawn)
    code, err = _call(base, "POST", path + "/adopt", {"candidate_id": redrawn["id"]})
    assert code == 400 and "重绘来源" in err["error"]


def test_web_portrait_is_a_local_candidate_until_chosen_and_keeps_its_source(env, monkeypatch):
    base, svc, fake, ws_dir = env
    cid = "char_kongyiji"
    path = f"/api/studio/projects/kongyiji/portraits/{cid}"
    query = {"query": "孔乙己 立绘", "confirmed": True, "prompt": "私密描述"}
    cdn = "https://p1.ssl.qhimgs1.com"
    src = "https://example.org/portrait"
    row = {"thumb": cdn + "/t01.png", "width": "180", "height": 360, "link": src}
    rows = [
        row,
        row,
        row | {"thumb": "https://127.0.0.1/t02.png"},
        row | {"thumb": cdn + ".example.org/t02.png"},
        row | {"thumb": cdn + "/t03.png", "width": 400},
        row | {"thumb": cdn + "/t04.png"},
        row | {"thumb": cdn + "/t05.png"},
    ]
    requests = []
    png = make_debug_portrait_png((200, 128, 64), width=180, height=360)

    def fetch(_transport, request):
        requests.append(request.url)
        assert not request.content and "authorization" not in request.headers
        if request.url.host == "image.so.com":
            assert dict(request.url.params) == {"q": query["query"], "sn": "0", "pn": "36"}
            return httpx.Response(200, json={"list": rows})
        if request.url.path == "/t04.png":
            return httpx.Response(302, headers={"Location": "https://127.0.0.1/"})
        return httpx.Response(200, content=png if request.url.path == "/t01.png" else b"broken")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fetch)
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda image: image)
    assert svc.get_portraits("kongyiji")["title"] == "孔乙己"
    status, submitted = _call(base, "POST", path + "/search", query)
    assert status == 202
    job = svc.jobs.wait(submitted["job_id"], timeout=10)
    assert job.status == "succeeded", job.error
    assert len(requests) == 4 and all(url.host == "p1.ssl.qhimgs1.com" for url in requests[1:])
    assert len(job.summary["failed"]) == 2
    [item] = job.summary["candidates"]
    assert item["source_url"] == src
    assert read_candidate(ws_dir, cid, item["id"]) == png
    assert not read_reference(ws_dir, cid)
    assert not fake.calls and not svc.ledger.work_spent("kongyiji")
    rows[:] = [row]
    retry = svc.search_portrait_candidates("kongyiji", cid, query)
    assert "没有找到" in svc.jobs.wait(retry.job_id, timeout=10).error
    assert len(requests) == 5 and len(list_candidates(ws_dir, cid)) == 1
    svc.update_settings({"backends": {"image": "debug_placeholder"}})
    choice = {"candidate_id": item["id"]}
    assert _call(base, "POST", path + "/adopt", choice | {"variant": "youth"})[0] == 400
    assert _call(base, "POST", path + "/adopt", choice)[0] == 200
    assert _call(base, "DELETE", path + "/candidates/" + item["id"])[0] == 200
    assert read_reference(ws_dir, cid)
    ws = load_workspace(ws_dir)
    build_workspace(ws, llm=None, from_stage="s7_assets")
    licenses = json.loads((ws.default_pack_dir / "licenses/assets.json").read_text("utf-8"))
    license_ = next(lic for lic in licenses["licenses"].values() if lic.get("source_url") == src)
    assert license_["spdx"] == "unknown" and not license_["confirmed_by_user"]
    assert not license_.get("generator")


def test_framing_preview_and_adoption_keep_the_same_head_scale(env, monkeypatch) -> None:
    base, _svc, fake, ws_dir = env
    monkeypatch.setattr("n2s.studio.portrait_framing.RULER_CANVAS_WIDTH", 176)
    monkeypatch.setattr("n2s.studio.portrait_framing.RULER_CANVAS_HEIGHT", 272)
    project = "/api/studio/projects/kongyiji/portraits"
    assert _call(base, "PUT", "/api/studio/settings", {"backends": {"image": "comfyui"}})[0] == 200
    cid = _call(base, "GET", project)[1]["characters"][0]["id"]
    path = f"{project}/{cid}"
    code, out = _call(base, "POST", f"{path}/candidates", {"count": 1})
    assert code == 200
    candidate_id = out["candidates"][0]["id"]
    raw = candidate_dir(ws_dir, cid) / f"{candidate_id}.png"

    def sample(last_row: int) -> bytes:
        pixels = bytearray(180 * 260 * 4)
        for y in range(52, last_row):
            left, right = (62, 117) if y < 105 else (40, 140)
            start = (y * 180 + left) * 4
            pixels[start : start + (right - left) * 4] = bytes((180, 150, 130, 255)) * (
                right - left
            )
        return encode_png_rgba(180, 260, pixels)

    source = sample(237)
    raw.write_bytes(source)
    assert _call(base, "POST", f"{path}/adopt", {"candidate_id": candidate_id})[0] == 200
    sad = GenTarget(cid, "sad")
    assert generate_targets(ws_dir, fake, [sad], appearance="test").generated == [sad.key]
    marks = {"crown": 52 / 260, "chin": 105 / 260}
    code, reference = _call(
        base,
        "POST",
        f"{path}/framing-ref",
        {"marks": marks, "portrait_sha256": hashlib.sha256(source).hexdigest()},
    )
    assert code == 200
    code, _ = _call(base, "POST", f"{path}/framing-ref", {"marks": {**marks, "chin": 230 / 260}})
    assert code == 400
    assert _call(base, "GET", project)[1]["framing_reference"] == reference
    assert reference["marks"]["crop"] == 1.0
    calibration = {"reference_id": reference["id"], "marks": marks}
    payload = {"candidate_id": candidate_id, **calibration}
    raw.write_bytes(sample(200))
    code, bad = _call(base, "POST", f"{path}/framing-preview", payload)
    assert code == 400 and "截断线" in bad["error"]
    assert read_reference(ws_dir, cid) == source
    uncut = encode_png_rgba(180, 260, bytearray((30, 40, 50, 255)) * (180 * 260))
    raw.write_bytes(uncut)
    info = raw.with_suffix(".json")
    info.write_text(json.dumps({**json.loads(info.read_bytes()), "framing_deferred": True}))
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda _: source)
    code, preview = _call(base, "POST", f"{path}/framing-preview", payload)
    assert code == 200
    assert (
        _call(
            base,
            "POST",
            f"{path}/adopt",
            {"candidate_id": candidate_id, "calibration": calibration},
        )[0]
        == 200
    )
    png = read_reference(ws_dir, cid)
    assert png == base64.b64decode(preview["image"]) and png_size(png) == (176, 272)
    _, _, rgba = decode_png_rgba(png)
    assert rgba[((272 - 1) * 176 + 88) * 4 + 3] == 255
    assert raw.read_bytes() == uncut
    neutral = next(
        item
        for item in json.loads((generated_root(ws_dir) / "library.json").read_bytes())["assets"]
        if item.get("id") == f"ch.{cid}.neutral"
    )
    assert neutral["selected"] and neutral["framing"]["marks"] == preview["marks"]
    resolver = LocalLibraryResolver([generated_root(ws_dir)])
    request = AssetRequest(kind="portrait", character=cid, expression="sad")
    assert resolver.selected_asset(sad.asset_id, request).item.expression == "neutral"

    current_calibration = {
        "reference_id": reference["id"],
        "marks": {key: preview["marks"][key] for key in ("crown", "chin")},
    }
    code, current_preview = _call(base, "POST", f"{path}/framing-preview", current_calibration)
    assert code == 200
    assert (
        _call(
            base,
            "POST",
            f"{path}/adopt",
            {
                "calibration": current_calibration,
                "portrait_sha256": hashlib.sha256(png).hexdigest(),
            },
        )[0]
        == 200
    )
    assert read_reference(ws_dir, cid) == base64.b64decode(current_preview["image"])

    from n2s.studio.portrait_framing import FramingMarks, calibrate_portrait

    # Leave enough source coverage to fit both figures at a shared head size.
    source_marks = FramingMarks(0.20, 0.37)
    reference_marks = FramingMarks(0.24, 0.44, 1.0)
    _, short = calibrate_portrait(source, source_marks, reference_marks, 150)
    _, tall = calibrate_portrait(source, source_marks, reference_marks, 190)
    assert short.crown > tall.crown
    assert short.chin - short.crown == pytest.approx(tall.chin - tall.crown)


def test_background_batch_uses_saved_limit_and_charges_successes(env, monkeypatch):
    base, svc, fake, ws_dir = env
    generate_targets(ws_dir, FakeImageBackend(), [GenTarget("char_kongyiji", "neutral")])
    settings = "/api/studio/settings"
    assert _call(base, "GET", settings)[1]["image_concurrency"] == 4
    for invalid in (0, 9, 1.5, True):
        assert _call(base, "PUT", settings, {"image_concurrency": invalid})[0] == 400
    patch = {"image_concurrency": 2, "backends": {"image": "comfyui"}, "unit_prices": {"image": 1}}
    assert _call(base, "PUT", settings, patch)[0] == 200
    assert _call(base, "GET", settings)[1]["image_concurrency"] == 2
    media = svc.get_media("kongyiji")
    locations = ["inn", "lake", "park", "gate"]
    media["backgrounds"] = [
        {**media["backgrounds"][0], "location": key, "name": key} for key in locations
    ]
    monkeypatch.setattr(svc.catalog, "get_media", lambda pid: media)
    route = "/api/studio/projects/kongyiji/backgrounds/candidates"
    assert _call(base, "POST", route, {"locations": ["inn", "inn"]})[0] == 400
    media["backgrounds"][0]["locked"] = True
    assert _call(base, "POST", route, {"locations": locations})[0] == 400
    media["backgrounds"][0]["locked"] = False
    svc.update_settings({"monthly_budget_cny": 3})
    assert _call(base, "POST", route, {"locations": locations})[0] == 402
    svc.update_settings({"monthly_budget_cny": None})
    assert not fake.calls

    barrier = threading.Barrier(2, timeout=5)
    threads = set()
    generate = fake.generate

    def draw(req):
        threads.add(threading.current_thread())
        barrier.wait()
        if req.label.startswith("bg/lake/"):
            raise ImageGenError("failed", kind="server")
        return generate(req)

    monkeypatch.setattr(fake, "generate", draw)
    status, job = _call(base, "POST", route, {"locations": locations})
    assert status == 202
    done = svc.jobs.wait(job["job_id"], timeout=15)
    assert done.status == "succeeded" and len(threads) == 2
    assert [row["location"] for row in done.summary["candidates"]] == ["inn", "park", "gate"]
    assert done.summary["failed"][0]["location"] == "lake"
    assert all(r.reference is None and not r.extra_references for r in fake.calls)
    assert done.summary["receipt"]["estimated_units"] == 3
    assert svc.ledger.work_spent("kongyiji") == 3
    assert len(svc.get_background_editor("kongyiji", "inn")["candidates"]) == 1


def test_background_candidates_switch_reference_and_rebuild(env) -> None:
    base, svc, fake, ws_dir = env
    pid = "kongyiji"
    project = f"/api/studio/projects/{pid}"
    brief = "近代江南，木造店铺沿街而建，衣饰朴素。"
    assert _call(base, "PUT", f"{project}/work", {"story_brief": brief})[0] == 200
    status, portraits = _call(
        base, "POST", f"{project}/portraits/char_kongyiji/candidates", {"count": 1}
    )
    assert status == 200 and portraits["candidates"]
    assert brief in fake.calls[-1].prompt
    generate_targets(ws_dir, fake, [GenTarget("char_kongyiji", "neutral")])
    location = svc.get_media(pid)["backgrounds"][0]["location"]
    route = f"{project}/backgrounds/{location}"
    editor = _call(base, "GET", route)[1]
    assert editor["preview_character"] == "char_kongyiji"
    assert not editor["reference_kind"] and not editor["reference_name"]

    status, job = _call(
        base,
        "POST",
        f"{route}/candidates",
        {"count": 2, "description": "木梁与纸窗", "style": "低饱和软边"},
    )
    assert status == 202
    result = svc.jobs.wait(job["job_id"], timeout=10)
    assert result is not None and result.status == "succeeded", result
    first, second = result.summary["candidates"]
    assert not first.get("reference_kind") and not second.get("reference_kind")
    assert all(req.reference is None and brief not in req.prompt for req in fake.calls[-2:])
    assert "木梁与纸窗" in fake.calls[-1].prompt and "低饱和软边" in fake.calls[-1].prompt
    assert not (ws_dir / "generated" / "bg" / f"{location}.png").exists()

    adopt_status, selected = _call(base, "POST", f"{route}/adopt", {"candidate_id": first["id"]})
    assert adopt_status == 200
    png = (ws_dir / "generated" / selected["file"]).read_bytes()
    assert svc.get_media(pid)["backgrounds"][0]["pending"]
    assert not svc.get_media(pid)["background_reference"]
    assert svc.quick_start_plan(pid)["art_plan"]["categories"]["background"]["missing"] == 0

    svc.choose_background_reference(pid, location)
    assert svc.get_media(pid)["background_reference"] == location
    assert not svc.get_background_editor(pid, location)["reference_kind"]
    status, job = _call(base, "POST", f"{route}/candidates", {"count": 1})
    assert status == 202
    background_trial = svc.jobs.wait(job["job_id"], timeout=10)
    assert background_trial is not None and background_trial.status == "succeeded"
    assert not background_trial.summary["candidates"][0].get("reference_id")
    assert fake.calls[-1].reference is None
    assert "木梁与纸窗" in fake.calls[-1].prompt
    selected_ref = {"kind": "background", "id": location}
    status, job = _call(
        base, "POST", f"{route}/candidates", {"count": 1, "reference": selected_ref}
    )
    assert status == 202
    explicit = svc.jobs.wait(job["job_id"], timeout=10)
    assert explicit.summary["candidates"][0]["reference_id"] == location
    assert fake.calls[-1].reference == prepare_style_reference(png)
    status, _ = _call(base, "DELETE", f"{route}/candidates/{second['id']}")
    assert status == 200 and svc.read_background_preview(pid, location) == png

    pending = svc.get_portraits(pid)["characters"][0]["variants"][0]["pending"]
    assert pending
    for scope in ("portrait", "background"):
        job = svc.rebuild_assets(pid, scope=scope, rematch=True)
        assert svc.jobs.wait(job.job_id, timeout=30).summary["validation_ok"]
    assert svc.get_portraits(pid)["characters"][0]["variants"][0]["pending"] == pending
    assert svc.get_media(pid)["backgrounds"][0]["pending"]
    status, rebuilt = _call(
        base,
        "POST",
        f"{project}/assets/rebuild",
        {"asset_scope": "background", "asset_target": location},
    )
    assert status == 202
    done = svc.jobs.wait(rebuilt["job_id"], timeout=30)
    assert done is not None and done.status == "succeeded", done
    assert not svc.get_media(pid)["backgrounds"][0]["pending"]
    assert svc.get_portraits(pid)["characters"][0]["variants"][0]["pending"] == pending
    pack = load_workspace(ws_dir).default_pack_dir
    for row in svc.get_assets(pid)["by_kind"]["background"]:
        assert row["state"] == "gen"
        assert (pack / row["file"]).read_bytes() == png

    day = f"bg.{location}.afternoon"
    rainy_night = f"bg.{location}.night.rain"
    overridden = f"bg.{location}.dusk"
    other = f"bg.{location}_entrance.afternoon"
    requests = {
        day: AssetRequest(kind="background", location=location, time_of_day="afternoon"),
        rainy_night: AssetRequest(
            kind="background", location=location, time_of_day="night", weather="rain"
        ),
        overridden: AssetRequest(kind="background", location=location, time_of_day="dusk"),
        other: AssetRequest(
            kind="background", location=f"{location}_entrance", time_of_day="afternoon"
        ),
    }
    chain = ResolverChain(library_dirs=[ws_dir / "generated"])
    resolved, _, _ = chain.resolve_all(
        {key: (request, "#404854") for key, request in requests.items()},
        ws_dir / "test_resolution",
        overridden_asset_ids={overridden},
    )
    assets = {entry.id: entry for entry in resolved}
    assert assets[day].sha256 == assets[rainy_night].sha256
    assert assets[overridden].resolver == assets[other].resolver == "placeholder"

    for index, order in enumerate(((day, other), (other, day))):
        slots = AssemblyAssets({}, {other: day, rainy_night: "bg.unrelated"}, chain, ())
        for key in (*order, rainy_night):
            req = requests[key]
            slots.background(req.location, req.time_of_day, req.weather or "unknown", None)
        entries, _ = slots.resolve(ws_dir / f"shared_{index}", issues=[])
        shared = {entry.id: entry for entry in entries}
        assert set(shared) == {day, "bg.unrelated"}
        assert shared[day].request.location == location
        assert shared[day].sha256 == assets[day].sha256
        assert shared["bg.unrelated"].resolver == "placeholder"


def test_delete_portrait_candidate_preserves_adopted_material_and_other_candidates(env) -> None:
    base, _svc, _fake, ws_dir = env
    path = "/api/studio/projects/kongyiji/portraits"
    _call(base, "PUT", "/api/studio/settings", {"backends": {"image": "comfyui"}})
    _, portraits = _call(base, "GET", path)
    character = portraits["characters"][0]["id"]
    candidate_url = f"{path}/{character}/candidates"
    code, out = _call(base, "POST", candidate_url, {"count": 2})
    assert code == 200
    first, second = [item["id"] for item in out["candidates"]]
    directory = candidate_dir(ws_dir, character)
    first_png = directory / f"{first}.png"
    first_metadata = first_png.with_suffix(".json")
    assert first_metadata.is_file()
    legacy = directory / "legacy.png"
    legacy.write_bytes(first_png.read_bytes())
    code, adopted = _call(base, "POST", f"{path}/{character}/adopt", {"candidate_id": first})
    assert code == 200
    root = generated_root(ws_dir)
    material = root / adopted["file"]
    library = root / "library.json"
    material_before = material.read_bytes()
    library_before = library.read_bytes()

    assert _call(base, "DELETE", f"{candidate_url}/{first}") == (200, {"deleted": first})
    assert not first_png.exists() and not first_metadata.exists()
    assert _call(base, "GET", f"{candidate_url}/{first}")[0] == 404
    assert _call(base, "DELETE", f"{candidate_url}/{first}")[0] == 200
    assert _call(base, "DELETE", f"{candidate_url}/legacy")[0] == 200
    assert not legacy.exists()
    assert _call(base, "DELETE", f"{candidate_url}/..%2F{second}")[0] == 400

    _, after = _call(base, "GET", path)
    row = next(item for item in after["characters"] if item["id"] == character)
    assert [item["id"] for item in row["candidates"]] == [second]
    assert material.read_bytes() == material_before
    assert library.read_bytes() == library_before


def test_native_portrait_facing_is_local_to_the_selected_master(env) -> None:
    base, svc, fake, ws_dir = env
    pid, cid = "kongyiji", "char_kongyiji"
    project = f"/api/studio/projects/{pid}"
    url = f"{project}/portraits/{cid}/facing"
    master = GenTarget(cid, "neutral")
    sad = GenTarget(cid, "sad")
    other = GenTarget(cid, "neutral", "outfit_night")
    assert not generate_targets(ws_dir, fake, [master, sad, other]).failed

    def slot():
        return next(c for c in svc.get_portraits(pid)["characters"] if c["id"] == cid)["variants"][
            0
        ]

    def apply():
        status, job = _call(
            base, "POST", project + "/assets/rebuild", {"scope": "portrait", "target": cid}
        )
        assert status == 202
        assert svc.jobs.wait(job["job_id"], timeout=30).status == "succeeded"
        return load_package(load_workspace(ws_dir).default_pack_dir)

    old = apply()
    assert not slot()["pending"]
    payload = dict(variant="default", portrait_sha256=slot()["reference_sha256"], facing="left")
    before = len(fake.calls)
    root = ws_dir / "generated"
    files = {p: p.read_bytes() for p in root.rglob("*.png")}
    for change in ({"variant": "../other"}, {"facing": "front"}, {"portrait_sha256": "0" * 64}):
        assert _call(base, "POST", url, {**payload, **change})[0] == 400
    with pytest.raises(ValueError, match="锁定"):
        set_portrait_facing(ws_dir, master, "left", payload["portrait_sha256"], {sad.asset_id})
    assert slot()["portrait_facing"] == "right"
    assert _call(base, "POST", url, payload) == (200, {"portrait_facing": "left"})
    assert slot()["pending"] and slot()["portrait_facing"] == "left"
    assert len(fake.calls) == before and files == {p: p.read_bytes() for p in root.rglob("*.png")}
    new = apply()
    assert not slot()["pending"] and old.scenes == new.scenes
    assert {a.id: a.sha256 for a in old.assets} == {a.id: a.sha256 for a in new.assets}
    assets = [a for a in new.assets if a.request.character == cid and a.kind == "portrait"]
    assert assets and all(a.extensions["portrait_facing"] == "left" for a in assets)
    assert not generate_targets(ws_dir, fake, [GenTarget(cid, "happy")]).failed
    rows = {a["file"]: a for a in json.loads((root / "library.json").read_bytes())["assets"]}
    assert (
        rows[sad.rel_file]["portrait_facing"]
        == rows[GenTarget(cid, "happy").rel_file]["portrait_facing"]
        == "left"
    )
    assert "portrait_facing" not in rows[other.rel_file]
    fresh = make_candidates(ws_dir, fake, cid, appearance="另一版造型", count=1)["candidates"][0]
    adopt_candidate(ws_dir, cid, fresh["id"])
    assert slot()["portrait_facing"] == "right"
    assert _call(base, "POST", url, payload)[0] == 400
    neutral = next(c for c in slot()["full_grid"] if c["expression"] == "neutral")
    assert (
        _call(
            base, "POST", f"{project}/portraits/{cid}/versions", {"version": neutral["history"][0]}
        )[0]
        == 200
    )
    assert slot()["portrait_facing"] == "left"
    assert _call(base, "POST", url, dict(payload, facing="right"))[0] == 200
    assert slot()["pending"]


def test_remove_only_expression_and_restore_chosen_version(env) -> None:
    base, svc, fake, ws_dir = env
    pid = "kongyiji"
    cid = "char_kongyiji"
    target = GenTarget(cid, "sad")
    root = generated_root(ws_dir)
    path = root / target.rel_file
    generate_targets(ws_dir, fake, [GenTarget(cid, "neutral"), target], declared_license="CC0-1.0")
    first = path.read_bytes()
    route = f"/api/studio/projects/{pid}/portraits/{cid}/versions"
    assert _call(base, "POST", route, {"expression": "sad"})[0] == 200
    assert not path.exists()
    assert svc.read_character_portrait_preview(pid, cid, "sad", exact=True) != first

    generate_targets(ws_dir, fake, [target], base_prompt="流泪", declared_license="MIT")
    second = path.read_bytes()
    assert second != first
    assert _call(base, "POST", route, {"expression": "sad"})[0] == 200
    char = next(row for row in svc.get_portraits(pid)["characters"] if row["id"] == cid)
    cell = next(cell for cell in char["full_grid"] if cell["expression"] == "sad")
    recent, older = cell["history"]
    assert svc.get_portrait_version(pid, cid, "default", "sad", older) == first
    master = make_candidates(ws_dir, fake, cid, appearance="新定妆照", count=1)["candidates"][0]
    adopt_candidate(ws_dir, cid, master["id"])
    status, error = _call(base, "POST", route, {"expression": "sad", "version": older})
    assert status == 400 and "定妆照已更换" in error["error"]
    char = next(row for row in svc.get_portraits(pid)["characters"] if row["id"] == cid)
    by_expr = {cell["expression"]: cell for cell in char["full_grid"]}
    assert not by_expr["sad"]["history"] and not path.exists()
    assert _call(base, "POST", route, {"version": by_expr["neutral"]["history"][0]})[0] == 200
    assert not path.exists()
    assert _call(base, "POST", route, {"expression": "sad", "version": older})[0] == 200
    assert path.read_bytes() == first
    manifest = json.loads((root / "library.json").read_bytes())
    restored = next(entry for entry in manifest["assets"] if entry["file"] == target.rel_file)
    assert manifest["licenses"][restored["license_ref"]]["spdx"] == "CC0-1.0"
    resolver = LocalLibraryResolver([root])
    request = AssetRequest(kind="portrait", character=cid, expression="sad")
    assert resolver.selected_asset(target.asset_id, request).item.sha256 == restored["sha256"]
    assert _call(base, "POST", route, {"expression": "sad", "version": recent})[0] == 200
    assert path.read_bytes() == second


def test_portrait_generation_uses_the_chosen_style_image(env) -> None:
    base, _svc, fake, _ws_dir = env
    cid = "char_kongyiji"
    sample = encode_png_rgba(5, 3, bytes((20, 100, 70, 255)) * 15)
    route = f"/api/studio/projects/kongyiji/portraits/{cid}/candidates"
    code, out = _call(
        base,
        "POST",
        route,
        {
            "count": 1,
            "reference": {
                "kind": "file",
                "id": "style.png",
                "image": base64.b64encode(sample).decode(),
            },
        },
    )
    assert code == 200 and out["candidates"][0]["reference_kind"] == "file"
    assert fake.calls[-1].reference and "style reference" in fake.calls[-1].prompt
    local = {
        "kind": "file",
        "id": "face.png",
        "image": base64.b64encode(sample).decode(),
        "purpose": "identity",
        "confirmed": True,
    }
    code, out = _call(base, "POST", route, {"reference": local, "count": 1})
    assert code == 200 and "identity" in fake.calls[-1].prompt
    assert out["candidates"][0]["identity_reference"] == {
        "kind": "file",
        "id": "face.png",
        "sha256": hashlib.sha256(sample).hexdigest(),
    }


def test_importance_endpoint_validates_and_changes_policy(env) -> None:
    base, _svc, _fake, _ws_dir = env
    pid = "kongyiji"
    code, portraits = _call(base, "GET", f"/api/studio/projects/{pid}/portraits")
    cid = portraits["characters"][0]["id"]
    code, _ok = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/portraits/{cid}/importance",
        {"importance": "extra"},
    )
    assert code == 200
    code, after = _call(base, "GET", f"/api/studio/projects/{pid}/portraits")
    row = next(c for c in after["characters"] if c["id"] == cid)
    assert row["importance"] == "extra" and row["grid"] == [] and row["gaps"] == []
    code, _bad = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/portraits/{cid}/importance",
        {"importance": "god"},
    )
    assert code == 400


def test_assets_endpoint_lists_all_kinds_with_coverage(env) -> None:
    base, _svc, _fake, _ws_dir = env
    code, res = _call(base, "GET", "/api/studio/projects/kongyiji/assets")
    assert code == 200 and res["total"] > 0
    assert {"portrait", "background"} <= set(res["coverage"])
    assert res["importance_policy"]["lead"] == "主角"
    code, _miss = _call(base, "GET", "/api/studio/projects/nope/assets")
    assert code == 404


def test_assets_endpoint_before_any_build_is_empty_not_an_error(tmp_path: Path) -> None:
    svc = StudioService(tmp_path / "ws", settings_path=tmp_path / "s.json", token=TOKEN)
    try:
        created = svc.import_project(
            __import__("n2s.studio", fromlist=["ImportProjectRequest"]).ImportProjectRequest(
                text_content="第一章 雪夜\n\n沈舟说道：“风雪太急。”\n", title="未构建"
            )
        )
        data = svc.get_assets(created["project_id"])
        assert data["total"] == 0 and data["items"] == []
        assert svc.get_portraits(created["project_id"])["characters"] == []
        job = svc.jobs.wait(svc.rebuild_assets(created["project_id"]).job_id, timeout=10)
        assert job.status == "failed" and "请先生成章节" in job.error
        assert not job.stages_completed and not svc.get_project(created["project_id"])["playable"]
    finally:
        svc.close()


ASSETS_PAGE_GD = Path("runtimes/godot-player/scripts/workshop/assets_page.gd")


def test_portrait_grid_lists_story_used_expressions_first() -> None:
    items = [
        {
            "kind": "portrait",
            "character": "c",
            "expression": "happy",
            "state": "placeholder",
            "id": "a",
        },
        {"kind": "portrait", "character": "c", "expression": "sad", "state": "lib", "id": "b"},
    ]
    grid = portrait_grid(items, "c", "lead", ["angry", "happy", "shy", "sad"])
    assert [c["used"] for c in grid] == [True, True, False, False]
    assert {c["expression"] for c in grid[:2]} == {"happy", "sad"}


def test_assets_page_is_presentation_only_and_forward_compatible() -> None:
    import re

    src = ASSETS_PAGE_GD.read_text(encoding="utf-8")
    assert "request_json" not in src and "HTTPRequest" not in src
    assert not re.search(r"Color\(\s*[\d.]+\s*,", src), "use UITheme tokens, not literal colors"
    assert "STATE_META.get(state, [state" in src, "unknown source states must render literally"
    assert "EXPRESSION_CN.get(expr, expr)" in src, "unknown expressions must render literally"
    assert "refresh_theme" in src and "UITheme" in src
    for state in ("lib", "gen", "placeholder", "pinned", "missing", "unused"):
        assert f'"{state}"' in src


def test_assets_page_never_hardcodes_backend_ids() -> None:
    src = ASSETS_PAGE_GD.read_text(encoding="utf-8")
    for backend_id in ("comfyui", "image_cloud", "tts_openai"):
        assert backend_id not in src


def test_studio_view_wires_asset_endpoints() -> None:
    src = Path("runtimes/godot-player/scripts/studio/studio_view.gd").read_text(encoding="utf-8")
    for route in (
        "/portraits",
        "/assets/generate",
        "/assets/estimate",
        "/assets/rebuild",
        "/candidates",
        "/adopt",
        "/importance",
    ):
        assert route in src
    assert "request_texture" in src


def test_daemon_client_texture_loader_only_accepts_bounded_png() -> None:
    src = Path("runtimes/godot-player/scripts/studio/daemon_client.gd").read_text(encoding="utf-8")
    body = src.split("func request_texture", 1)[1]
    assert "load_png_from_buffer" in body and "16 * 1024 * 1024" in body
    assert "return null" in body


def test_generated_library_dir_is_appended_only_when_present(tmp_path: Path) -> None:
    ws_dir = tmp_path / "w.n2s"
    init_workspace(REPO / "eval" / "gold" / "kongyiji" / "source.txt", ws_dir, title="孔乙己")
    ws = load_workspace(ws_dir)
    generated = ws.root / "generated"
    assert generated not in (ws.library_dirs or [])
    generated.mkdir()
    libs = load_workspace(ws_dir).library_dirs or []
    assert libs.count(generated) == 1


def test_build_prompt_dual_track_omits_appearance_when_reference_present() -> None:
    target = GenTarget("c", "bitter", prompt="青衫长剑")
    base_p = build_prompt(target, "浓眉少年，束发高马尾", has_reference=False)
    assert "浓眉少年" in base_p and "青衫长剑" in base_p and "bitter" in base_p
    diff_p = build_prompt(
        target, "浓眉少年，束发高马尾", has_reference=True, story_brief="架空武侠"
    )
    assert "浓眉少年" not in diff_p and "青衫长剑" not in diff_p and "架空武侠" not in diff_p
    assert "Only change the facial expression" in diff_p
    assert "preserve the reference image's exact framing" in diff_p
    assert "bitter" in diff_p
    assert (
        build_prompt(target, "浓眉少年", expression_description("bitter"), has_reference=True)
        == diff_p
    )
    var_p = build_prompt(
        GenTarget("c", "thinking", variant="night_suit", prompt="青衫"),
        "浓眉少年",
        has_reference=True,
    )
    assert "night_suit" not in var_p and "浓眉少年" not in var_p
    assert "preserve" in var_p.lower() and "one hand resting" not in var_p
    override = build_prompt(target, "浓眉少年", "克制的微笑", has_reference=True)
    assert "克制的微笑" in override and "bitter smile" not in override


def test_workshop_expression_descriptions_localize_only_saved_defaults(env) -> None:
    base, svc, _fake, _ws_dir = env
    pid, cid = "kongyiji", "char_kongyiji"
    original = (
        "smile warmly with gentle curved crescent eyes, slightly raised eyebrows, "
        "and a bright genuine smile, keeping both hands relaxed within the frame"
    )
    recent = "fix a solemn gaze forward with firm eyebrows and a straight mouth line"
    authored = "A small uneven smile, with the right corner raised higher."
    svc.save_portrait_prompt(pid, cid, "happy", original)
    svc.save_portrait_prompt(pid, cid, "youth:serious", recent)
    svc.save_portrait_prompt(pid, cid, "bitter", authored)
    status, inventory = _call(base, "GET", f"/api/studio/projects/{pid}/portraits")
    assert status == 200
    actor = next(c for c in inventory["characters"] if c["id"] == cid)
    default = {cell["expression"]: cell["prompt"] for cell in actor["full_grid"]}
    youth = next(slot for slot in actor["variants"] if slot["id"] == "youth")
    youth_descriptions = {cell["expression"]: cell["prompt"] for cell in youth["full_grid"]}
    assert "嘴角上扬" in default["happy"]
    assert "双眉向内压低" in default["angry"]
    assert "目光肃然" in youth_descriptions["serious"]
    assert default["bitter"] == authored
    target = GenTarget(cid, "happy")
    assert build_prompt(target, "", original, has_reference=True) == build_prompt(
        target, "", has_reference=True
    )


def test_remove_solid_background_and_noise_resistant_metrics() -> None:
    from n2s.studio.image_gen import (
        decode_png_rgba,
        encode_png_rgba,
        flatten_png_on_white,
        remove_solid_background_and_pad_edges,
    )

    w, h = 80, 100
    rgba = bytearray(b"\xff\xff\xff\xff" * (w * h))
    for y in range(20, 90):
        for x in range(25, 55):
            idx = (y * w + x) * 4
            rgba[idx : idx + 4] = bytes((40, 80, 120, 255))
    white_bg_png = encode_png_rgba(w, h, rgba)
    cleaned_png = remove_solid_background_and_pad_edges(white_bg_png)
    dec = decode_png_rgba(cleaned_png)
    assert dec is not None
    _, _, out_rgba = dec
    assert out_rgba[3] == 0, "corner background pixel must become transparent"
    center_idx = (50 * w + 40) * 4
    assert out_rgba[center_idx + 3] == 255, "interior character pixel must remain opaque"

    # Add a single stray noise pixel at y=2 to verify 0.5% row/col threshold ignores it
    out_rgba[(2 * w + 40) * 4 + 3] = 180
    noisy_png = encode_png_rgba(w, h, out_rgba)
    metrics = measure_png_sprite_metrics(noisy_png)
    assert metrics is not None
    assert metrics.bbox_top >= 0.19, (
        f"single stray noise pixel should be ignored, got {metrics.bbox_top}"
    )

    flattened = flatten_png_on_white(cleaned_png)
    dec_flat = decode_png_rgba(flattened)
    assert dec_flat is not None and dec_flat[2][0:4] == b"\xff\xff\xff\xff"


@pytest.mark.parametrize("gap", [0, 2])
def test_color_key_preserves_enclosed_clothing_and_weak_contours(gap):
    from PIL import Image, ImageDraw

    from n2s.studio.image_gen import remove_solid_background_and_pad_edges

    image = Image.new("RGBA", (100, 160), (70, 88, 104, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((24, 30, 75, 139), fill=(180, 102, 50))
    draw.rectangle((42, 68, 58, 88), fill=(72, 90, 102))
    if gap:
        draw.rectangle((24, 70, 42, 70 + gap - 1), fill=(72, 90, 102))
    draw.rectangle((24, 94, 55, 113), fill=(72, 90, 102))
    draw.rectangle((25, 116, 56, 126), fill=(72, 90, 102))
    source = encode_png_rgba(*image.size, bytearray(image.tobytes()))
    _, _, rgba = decode_png_rgba(remove_solid_background_and_pad_edges(source))
    assert rgba[(78 * 100 + 50) * 4 + 3] == 255
    assert rgba[(100 * 100 + 50) * 4 + 3] == 0
    assert rgba[(120 * 100 + 25) * 4 + 3] == 255


def test_unusable_matte_keeps_paid_candidate_and_retries_locally(tmp_path, monkeypatch):
    import base64

    width, height = 96, 120
    raw = bytearray((40, 80, 120, 255)) * (width * height)
    raw[:4] = bytes((210, 190, 130, 255))
    original = encode_png_rgba(width, height, raw)
    response = {"data": [{"b64_json": base64.b64encode(original).decode()}], "cost_cny": 0.5}
    calls = []

    def render(*args, **kwargs):
        calls.append(args)
        return json.dumps(response).encode()

    monkeypatch.setattr("n2s.studio.image_gen._http", render)
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda _: None)
    backend = HttpImageBackend("https://example.invalid", TOKEN, "test-model")
    target = GenTarget("actor", "neutral")
    report = generate_targets(tmp_path, backend, [target])
    assert report.failed[0]["kind"] == "output" and report.charges == [0.5]
    assert not read_reference(tmp_path, "actor")
    [pending] = list_candidates(tmp_path, "actor")
    assert pending["matting_pending"] and pending["expression"] == "neutral"
    assert read_candidate(tmp_path, "actor", pending["id"]) == original
    result = make_candidates(tmp_path, backend, "actor", appearance="", count=1)
    [candidate] = result["candidates"]
    assert candidate["matting_pending"] and candidate["cost_cny"] == 0.5
    with pytest.raises(ValueError, match="无法分离"):
        adopt_candidate(tmp_path, "actor", candidate["id"])
    assert not read_reference(tmp_path, "actor")
    clean = make_debug_portrait_png((197, 133, 50), width=width, height=height)
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda _: clean)
    assert adopt_candidate(tmp_path, "actor", pending["id"]) == target
    assert adopt_candidate(tmp_path, "actor", candidate["id"]) == target
    assert read_reference(tmp_path, "actor") == clean
    assert read_candidate(tmp_path, "actor", candidate["id"]) == original
    assert len(calls) == 2


def test_legacy_candidate_recovers_merged_color_without_recutting_native_alpha(monkeypatch):
    from n2s.studio.image_gen import prepare_candidate_matte

    width, height = 80, 100
    old = bytearray((70, 80, 90, 0)) * (width * height)
    for y in range(20, 92):
        for x in range(24, 56):
            idx = (y * width + x) * 4
            old[idx : idx + 4] = bytes((160, 110, 180, 255))
    hole = (50 * width + 35) * 4
    old[hole : hole + 4] = bytes((70, 80, 90, 0))
    old[hole + 4 : hole + 8] = bytes((116, 80, 90, 127))
    source = encode_png_rgba(width, height, old)
    monkeypatch.setattr("n2s.studio.image_gen.run_neural_matting", lambda _: None)
    repaired = prepare_candidate_matte(source, legacy=True)
    assert decode_png_rgba(repaired)[2][hole + 3] == 255
    assert prepare_candidate_matte(source, legacy=False) == source
    old[hole + 4] = 210
    native = encode_png_rgba(width, height, old)
    assert prepare_candidate_matte(native, legacy=True) == native


def test_http_backend_supports_vertex_gemini_with_reference_and_auto_matting() -> None:
    import base64
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from n2s.studio.image_gen import encode_png_rgba

    w, h = 64, 96
    rgba = bytearray(b"\xff\xff\xff\xff" * (w * h))
    for y in range(16, 88):
        for x in range(16, 48):
            idx = (y * w + x) * 4
            rgba[idx : idx + 4] = bytes((30, 90, 140, 255))
    sample_png = encode_png_rgba(w, h, rgba)
    captured: dict[str, Any] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_a: Any) -> None:
            return

        def do_POST(self) -> None:
            captured["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            resp = {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": base64.b64encode(sample_png).decode("ascii"),
                                    }
                                }
                            ],
                        }
                    }
                ]
            }
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        backend = HttpImageBackend(
            f"http://127.0.0.1:{srv.server_address[1]}/v1",
            "test-key",
            "vertex_ai/gemini-2.5-flash-image",
        )
        res = backend.generate(
            ImageRequest(
                prompt="make the character smile", reference=sample_png, label="c/default/happy"
            )
        )
        assert res.workflow == "vertex-ref-i2i"
        parts = captured["body"]["contents"][0]["parts"]
        assert (
            len(parts) == 2
            and "inlineData" in parts[0]
            and parts[1]["text"] == "make the character smile"
        )
        m = measure_png_sprite_metrics(res.png)
        assert m is not None and m.bbox_top > 0.10, "solid white background should be auto-removed"
        edit = backend.generate(
            ImageRequest(prompt="smile", reference=res.png, expression_edit=True)
        )
        assert captured["body"]["generationConfig"]["imageConfig"] == {"aspectRatio": "1:1"}
        assert edit.png == sample_png
    finally:
        srv.shutdown()
        srv.server_close()


def test_infer_height_and_stature_ruler_preserves_height_differences() -> None:
    from n2s.studio.image_gen import encode_png_rgba, normalize_portrait_framing
    from n2s.studio.matting import (
        SLATE_BACKDROP_RGB,
        infer_character_height_cm,
    )

    assert infer_character_height_cm(185, "娇小少女") == 185
    assert infer_character_height_cm(None, "魁梧重装壮汉") > infer_character_height_cm(
        None, "十六岁娇小少女"
    )

    # Build a synthetic 520x780 knees-up transparent sprite
    w, h = 520, 780
    rgba = bytearray(w * h * 4)
    for y in range(110, 760):
        for x in range(180, 340):
            i = (y * w + x) * 4
            rgba[i : i + 4] = bytes((52, 88, 128, 255))
    src_png = encode_png_rgba(w, h, rgba)

    tall_png = normalize_portrait_framing(src_png, height_cm=190)
    petite_png = normalize_portrait_framing(src_png, height_cm=154)
    m_tall = measure_png_sprite_metrics(tall_png)
    m_petite = measure_png_sprite_metrics(petite_png)
    assert m_tall is not None and m_petite is not None
    assert (m_tall.canvas_width, m_tall.canvas_height) == (1100, 1700)
    assert (m_petite.canvas_width, m_petite.canvas_height) == (1100, 1700)
    # Taller character reaches higher on the 1700px ruler (smaller bbox_top), both flush at bottom
    assert m_tall.bbox_top < m_petite.bbox_top - 0.08
    assert m_tall.bbox_bottom >= 0.995 and m_petite.bbox_bottom >= 0.995
    # Stature-ruler sprites must keep visual_scale == 1.0 so petite characters are NOT stretched up!
    assert m_tall.visual_scale == 1.0 and m_petite.visual_scale == 1.0
    assert m_tall.bottom_offset_pct == 0.0 and m_petite.bottom_offset_pct == 0.0
    assert SLATE_BACKDROP_RGB == (75, 82, 98)


def test_http_backend_seedream_routing_and_backdrop_flatten() -> None:
    import base64
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from n2s.studio.image_gen import decode_png_rgba, encode_png_rgba, flatten_png_on_backdrop
    from n2s.studio.matting import SLATE_BACKDROP_RGB

    w, h = 64, 96
    rgba = bytearray(w * h * 4)
    for y in range(20, 90):
        for x in range(20, 44):
            i = (y * w + x) * 4
            rgba[i : i + 4] = bytes((120, 60, 80, 255))
    trans_png = encode_png_rgba(w, h, rgba)
    flat_slate = flatten_png_on_backdrop(trans_png, SLATE_BACKDROP_RGB)
    dec = decode_png_rgba(flat_slate)
    assert dec is not None and tuple(dec[2][0:3]) == SLATE_BACKDROP_RGB

    seen: dict[str, Any] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_a: Any) -> None:
            return

        def do_POST(self) -> None:
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            resp = {"data": [{"b64_json": base64.b64encode(flat_slate).decode("ascii")}]}
            raw_resp = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw_resp)))
            self.end_headers()
            self.wfile.write(raw_resp)

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        backend = HttpImageBackend(
            f"http://127.0.0.1:{srv.server_address[1]}/mioffice/v1",
            "test-key",
            "Doubao-Seedream-5.0-pro",
        )
        res = backend.generate(ImageRequest(prompt="test master portrait", label="ch/a/neutral"))
        assert res.model == "volcengine_maas/Doubao-Seedream-5.0-pro"
        assert seen["body"]["size"] == "1600x2400"
        assert seen["body"]["watermark"] is False
        assert "image" not in seen["body"]
        dec_out = decode_png_rgba(res.png)
        assert dec_out is not None and dec_out[2][3] == 0, "slate backdrop corner should be matted"
        edit = backend.generate(
            ImageRequest(prompt="smile", reference=trans_png, expression_edit=True)
        )
        assert edit.workflow == "seedream-ref-i2i"
        assert seen["body"]["size"] == "2048x2048" and edit.png == flat_slate
        assert seen["body"]["image"] == (
            "data:image/png;base64," + base64.b64encode(flat_slate).decode("ascii")
        )

        stages = []
        request = map_request(
            [{"name": "教学楼", "description": "临操场"}],
            story_brief="校园故事",
            style="低饱和背景",
            reference=trans_png,
        )
        request.on_stage = stages.append
        artwork = backend.generate(request)
        assert seen["body"]["size"] == "2560x1440"
        assert artwork.png == flat_slate
        assert "正在抠图" not in stages
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("calibrated", [False, True])
def test_face_edit_only_publishes_masked_rgb(tmp_path: Path, calibrated: bool) -> None:
    from n2s.studio.image_gen import ImageResult, flatten_png_on_backdrop, render_portrait_transform

    width, height = 180, 300
    pixels = bytearray((15, 20, 35, 0)) * (width * height)
    hair, skin, coat = (32, 28, 46, 255), (240, 203, 182, 255), (13, 88, 97, 255)
    for y in range(30, height):
        for x in range(30, 130):
            if y < 90 and not 44 <= x < 94:
                continue
            color = coat if y >= 90 else skin if 53 <= y < 88 and 53 <= x < 85 else hair
            i = (y * width + x) * 4
            pixels[i : i + 4] = bytes(color)
    mouth = (72 * width + 69) * 4
    eye = (62 * width + 61) * 4
    for y in range(60, 66):
        offset = (y * width + 53) * 4
        pixels[offset : offset + 52] = bytes((38, 31, 21, 255)) * 13
    pixels[mouth : mouth + 4] = bytes((130, 49, 58, 255))
    master = encode_png_rgba(width, height, pixels)
    root = generated_root(tmp_path)
    target = GenTarget("c", "happy", "youth")
    path = root / GenTarget("c", "neutral", "youth").rel_file
    path.parent.mkdir(parents=True)
    path.write_bytes(master)
    sha = hashlib.sha256(master).hexdigest()
    if calibrated:
        entry = {
            "file": path.relative_to(root).as_posix(),
            "sha256": sha,
            "framing": {"marks": {"crown": 0.1, "chin": 0.3}},
        }
        atomic_write_json(root / "library.json", {"assets": [entry], "licenses": {}})

    class CropBackend(FakeImageBackend):
        supports_reference_images = True

        def generate(self, req):
            side, h, rgba = decode_png_rgba(req.reference)
            assert req.expression_edit and req.width == req.height and side == h < width
            assert "square crop" in req.prompt and "knees-up" not in req.prompt
            # Deliberately repaint hair and clothing as well as the face.
            center = rgba.index(pixels[mouth : mouth + 4]) // 4
            for i in range(0, len(rgba), 4):
                rgba[i] = min(255, rgba[i] + 12)
            # Return a larger crop with a shifted mouth and a small zoom.
            for row in range(-2, 3):
                start = (center + row * side - 2) * 4
                rgba[start : start + 20] = bytes((245, 14, 17, 255)) * 5
            patch = render_portrait_transform(
                (side, side, rgba),
                (side * 2, side * 2),
                (side / 2, side / 2),
                (side * 1.05, side * 0.95),
                range(side * 2),
                0.48,
            )
            return ImageResult(flatten_png_on_backdrop(patch), self.model, None, req.seed)

    backend = CropBackend()
    out = make_candidates(
        tmp_path, backend, "c", appearance="", variant="youth", expression="happy", count=1
    )
    assert not out["failed"]
    candidate = out["candidates"][0]
    assert candidate["reference_sha256"] == sha
    preview = read_candidate(tmp_path, "c", candidate["id"])
    assert adopt_candidate(tmp_path, "c", candidate["id"]) == target
    assert (root / target.rel_file).read_bytes() == preview
    report = generate_targets(tmp_path, backend, [target], overwrite=True)
    assert report.generated == [target.key] and report.spent_units == 1
    assert (root / target.rel_file).read_bytes() == preview and path.read_bytes() == master
    w, h, actual = decode_png_rgba(preview)
    assert (w, h) == (width, height) and actual[3::4] == pixels[3::4]
    assert actual[(64 * width + 70) * 4] == 252
    assert actual[(72 * width + 69) * 4 + 1] == 14
    assert actual[eye] > pixels[eye]
    for i in range(0, len(pixels), 4):
        if i != mouth and pixels[i : i + 4] not in (bytes(skin), bytes((38, 31, 21, 255))):
            assert actual[i : i + 4] == pixels[i : i + 4]


def test_face_edit_rejects_missing_face_without_replacing_existing_art(tmp_path: Path) -> None:
    from n2s.studio.image_gen import DebugPlaceholderImageBackend, ImageResult

    class EmptyBackend(FakeImageBackend):
        supports_reference_images = True

        def generate(self, req):
            return ImageResult(encode_png_rgba(64, 64, bytearray(64 * 64 * 4)), self.model, None, 0)

    target = GenTarget("c", "sad")
    report = generate_targets(
        tmp_path, DebugPlaceholderImageBackend(), [GenTarget("c", "neutral"), target]
    )
    assert not report.failed
    dest = generated_root(tmp_path) / target.rel_file
    original = dest.read_bytes()
    master = decode_png_rgba(read_reference(tmp_path, "c"))[2]
    edit = decode_png_rgba(original)[2]
    assert edit != master and edit[66 * 96 * 4 :] == master[66 * 96 * 4 :]
    backend = EmptyBackend()
    report = generate_targets(tmp_path, backend, [target], overwrite=True)
    assert report.failed[0]["kind"] == "output" and report.spent_units == 1
    assert dest.read_bytes() == original
    out = make_candidates(tmp_path, backend, "c", appearance="", expression="sad", count=1)
    assert not out["candidates"] and out["failed"][0]["spent"]
    assert not list_candidates(tmp_path, "c")


def test_expression_framing_uses_master_without_copying_its_pixels() -> None:
    from n2s.studio.image_gen import decode_png_rgba, encode_png_rgba, normalize_portrait_framing

    def sprite(
        width: int, height: int, box: tuple[int, int, int, int], color: tuple[int, int, int]
    ) -> bytes:
        left, top, right, bottom = box
        rgba = bytearray(width * height * 4)
        row = bytes((*color, 255)) * (right - left)
        for y in range(top, bottom):
            start = (y * width + left) * 4
            rgba[start : start + len(row)] = row
        return encode_png_rgba(width, height, rgba)

    master = sprite(200, 300, (42, 80, 142, 290), (170, 20, 30))
    edit = sprite(256, 384, (70, 32, 190, 332), (20, 150, 70))
    result = normalize_portrait_framing(edit, reference=master, height_cm=205)
    decoded = decode_png_rgba(result)
    assert decoded is not None
    width, height, rgba = decoded
    assert (width, height) == (200, 300)
    mid = 92
    assert rgba[(79 * width + mid) * 4 + 3] == 0
    assert rgba[(80 * width + mid) * 4 + 3] == 255
    start = (267 * width + mid) * 4
    assert tuple(rgba[start : start + 4]) == (20, 150, 70, 255)
    assert rgba[(290 * width + mid) * 4 + 3] == 0


@pytest.mark.parametrize("model", ["azure_openai/gpt-image-2", "Doubao-Seedream-3.0-t2i"])
def test_unsupported_cloud_reference_edit_fails_before_network(model: str) -> None:
    backend = HttpImageBackend("http://127.0.0.1:1", "key", model)
    ref = FakeImageBackend().generate(ImageRequest(prompt="master")).png
    with pytest.raises(ImageGenError, match="未接入参考图编辑") as error:
        backend.generate(ImageRequest(prompt="smile", reference=ref, expression_edit=True))
    assert error.value.kind == "config"


def test_sandbox_uses_the_saved_endpoint_budget_and_receipt(env, monkeypatch):
    base, svc, fake, _ = env
    settings = "/api/studio/settings"
    route = settings + "/test-image-render"
    body = {"backend": "image_cloud", "unit_price": 0.6, "async": True}
    slot = "image/image_cloud"
    url = "https://studio.invalid/v1"
    values = {"model": "brush", "base_url": url, "api_key": TOKEN}
    svc.update_settings({"unit_prices": {"image": 0.6}, "backend_config": {slot: values}})

    def draw(backend, req):
        assert backend.base_url == url
        result = fake.generate(req)
        result.cost_cny = 0.28
        return result

    monkeypatch.setattr(HttpImageBackend, "generate", draw)
    assert _call(base, "POST", route, body)[0] == 409
    assert _call(base, "POST", route, {**body, "backend": "unknown"})[0] == 400
    svc.confirm_remote("image", "image_cloud")
    assert _call(base, "POST", route, {**body, "unit_price": 0.1})[0] == 400
    assert _call(base, "POST", route, {**body, "base_url": "https://other.invalid"})[0] == 400
    svc.update_settings({"monthly_budget_cny": 0.50})
    assert _call(base, "POST", route, body)[0] == 402
    assert not fake.calls
    svc.update_settings({"monthly_budget_cny": 0.85})
    status, job = _call(base, "POST", route, body)
    assert status == 202
    done = svc.jobs.wait(job["job_id"], timeout=20)
    assert done.status == "succeeded" and done.summary["receipt"]["reported_cny"] == 0.28
    assert svc.ledger.month_spent() == 0.28
    assert _call(base, "POST", route, body)[0] == 402
    update = {**values, "base_url": "https://other.invalid"}
    svc.update_settings({"backend_config": {slot: update}})
    assert _call(base, "POST", route, body)[0] == 409
    confirmation = {"capability": "image", "backend": "image_cloud", "values": values}
    status, config = _call(base, "POST", settings + "/confirm-remote", confirmation)
    assert status == 200 and config["backend_config"][slot]["base_url"] == url
    assert config["remote_confirmed"][slot] and TOKEN not in json.dumps(config)
    svc.confirm_remote("image", "image_cloud", False)
    assert _call(base, "POST", route, {**body, "async": False})[0] == 409
    assert len(fake.calls) == 1


def test_studio_settings_sync_sandbox_and_portrait_debug_routes(env: Any) -> None:
    base, svc, _fake, _ws_dir = env
    svc.update_settings({"base_url": "http://127.0.0.1:9/mioffice/v1", "api_key": "secret-k1"})

    # 1. One-click sync from text gateway
    st, synced = _call(base, "POST", "/api/studio/settings/sync-image-from-text", {})
    assert st == 200
    assert not synced["allow_remote"] and not synced["remote_confirmed"].get("image/image_cloud")
    assert synced["backends"]["image"] == "image_cloud"
    img_cfg = synced["backend_config"]["image/image_cloud"]
    assert img_cfg["base_url"] == "http://127.0.0.1:9/mioffice/v1"
    assert img_cfg["api_key_configured"] is True
    assert "matting_status" in synced

    # 2. Failed discovery must not advertise built-in IDs.
    assert img_cfg["model"] == ""
    st_m, m_list = _call(base, "POST", "/api/studio/settings/list-image-models", {})
    assert st_m == 200 and not m_list["ok"] and m_list["models"] == []
    assert m_list["error"]
    svc.confirm_remote("image", "image_cloud")
    assert "选择生图模型" in svc.run_image_sandbox_test({"backend": "image_cloud"})["error"]

    # 3. Settings sandbox render & preview bytes
    st_sb, sb_res = _call(
        base,
        "POST",
        "/api/studio/settings/test-image-render",
        {"backend": "debug_placeholder", "appearance": "十六岁娇小少女", "height_cm": 156},
    )
    assert st_sb == 200 and sb_res["ok"] is True and sb_res["height_cm"] == 156
    assert sb_res["spent"] == 0 and svc.ledger.month_spent() == 0
    case_id = sb_res["case_id"]
    case_route = "/api/studio/settings/portrait-cases"
    status, gallery = _call(base, "GET", case_route)
    assert status == 200 and [case["id"] for case in gallery["cases"]] == [case_id]
    saved = PortraitCaseStore(svc.portrait_cases.root)
    assert saved.list()[0]["height_cm"] == 156
    assert saved.read("../settings") is None
    case_request = urllib.request.Request(
        f"{base}{case_route}/{case_id}", headers={"X-N2S-Token": TOKEN}
    )
    with urllib.request.urlopen(case_request, timeout=5) as case_response:
        original = case_response.read()
    assert is_png(original) and saved.read(case_id) == original
    req_png = urllib.request.Request(
        f"{base}/api/studio/settings/image-sandbox-preview",
        headers={"X-N2S-Token": TOKEN},
    )
    with urllib.request.urlopen(req_png, timeout=5) as resp_png:
        assert resp_png.read() == original

    # 4. Project stature & 1-shot candidate debug params
    pid = "kongyiji"
    _, p_info = _call(base, "GET", f"/api/studio/projects/{pid}/portraits")
    cid = p_info["characters"][0]["id"]

    st_h, h_res = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/portraits/{cid}/stature",
        {"height_cm": 184},
    )
    assert st_h == 200 and h_res["height_cm"] == 184

    st_c, c_res = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/portraits/{cid}/candidates",
        {"variant": "default", "count": 1, "height_cm": 162, "prompt": "测试单张试词"},
    )
    assert st_c == 200 and len(c_res["candidates"]) == 1 and c_res["height_cm"] == 162
