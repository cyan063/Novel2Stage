"""连接中心后端：后端注册表、预算与隐私闸门、设置兼容性（设计文档 6.16.4）。"""

import json
import threading
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from n2s.studio import StudioService, StudioSettings, create_studio_server
from n2s.studio.backends import (
    BACKEND_NONE,
    BackendField,
    BackendRegistry,
    BackendSpec,
    mask_secret_fields,
    missing_required_fields,
)
from n2s.studio.budget import (
    BudgetBlocked,
    Ledger,
    LocalOnlyViolation,
    RemoteNotConfirmed,
    check_budget,
    check_privacy,
    estimate_cost,
    remaining_for_client,
)

TOKEN = "cc-token"


def _call(
    base: str, method: str, path: str, body: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{base}{path}", data=data, method=method)
    req.add_header("X-N2S-Token", TOKEN)
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=utf-8")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


@pytest.fixture()
def env(tmp_path: Path):
    svc = StudioService(tmp_path / "ws", settings_path=tmp_path / "settings.json", token=TOKEN)
    server, _ = create_studio_server(tmp_path / "ws", port=0, service=svc)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", svc, tmp_path
    finally:
        server.shutdown()
        server.server_close()
        svc.close()


def test_registry_covers_all_capabilities_and_has_none_fallback() -> None:
    reg = BackendRegistry()
    described = reg.describe()
    assert set(described) == {"text", "image", "music", "voice"}
    for cap in ("image", "music", "voice"):
        assert reg.get(cap, BACKEND_NONE) is not None
        assert reg.default_backend(cap) == BACKEND_NONE
    assert reg.default_backend("text") == "text"


def test_registry_accepts_extension_backend_but_cannot_override_builtin() -> None:
    custom = BackendSpec(
        "my_tts", "voice", "社区 TTS", fields=(BackendField("base_url", "端点", "url"),)
    )
    reg = BackendRegistry([custom])
    assert reg.get("voice", "my_tts") is custom
    hijack = BackendSpec("comfyui", "image", "劫持", locality="local")
    assert reg.register(hijack) is False
    assert reg.get("image", "comfyui").label == "本地 ComfyUI"


@pytest.mark.parametrize(
    ("capability", "backend_id"),
    [("unknown_cap", "x"), ("image", ""), ("image", "has space")],
)
def test_registry_rejects_malformed_extension_specs(capability: str, backend_id: str) -> None:
    reg = BackendRegistry()
    assert reg.register(BackendSpec(backend_id, capability, "bad")) is False


def test_generation_backends_require_license_declaration() -> None:
    reg = BackendRegistry()
    spec = reg.get("image", "comfyui")
    assert spec.requires_license_declaration
    missing = missing_required_fields(spec, {"base_url": "http://127.0.0.1:8188"})
    assert missing == ["model_license"]
    ok = missing_required_fields(
        spec, {"base_url": "http://127.0.0.1:8188", "model_license": "CreativeML-OpenRAIL-M"}
    )
    assert ok == []


def test_mask_secret_fields_never_returns_secret_value() -> None:
    spec = BackendRegistry().get("voice", "tts_openai")
    masked = mask_secret_fields(spec, {"base_url": "u", "api_key": "sk-secret-123456"})
    assert masked["api_key"] is None and masked["api_key_configured"] is True
    assert "sk-secret-123456" not in json.dumps(masked)


def test_estimate_text_uses_per_million_chars_and_excludes_cached() -> None:
    prices = {"text": 2.0}
    full = estimate_cost("text", 500_000, prices)
    assert full.amount == pytest.approx(1.0)
    half = estimate_cost("text", 500_000, prices, cached_units=250_000)
    assert half.amount == pytest.approx(0.5)
    assert half.to_dict()["note"] == "估算"
    over_cached = estimate_cost("image", 3, {"image": 0.1}, cached_units=10)
    assert over_cached.amount == 0.0


def test_estimate_uses_default_price_for_unknown_capability() -> None:
    assert estimate_cost("something_new", 5, {}).amount == 0.0


def test_missing_image_price_is_distinct_from_cached_or_zero_rate(env) -> None:
    base, svc, _ = env
    unknown = svc.estimate_job("image", 3, cached_units=1)
    assert unknown["unit_price"] is None and unknown["amount"] is None
    assert "未知" in unknown["note"]
    assert svc.backend_catalog()["image_unit_price"] is None
    assert svc.estimate_job("image", 2, cached_units=2)["amount"] == 0
    svc.preflight("p", "image", None)
    with pytest.raises(ValueError, match="生图单价"):
        svc.preflight("p", "image", None, work_budget=3)
    svc.update_settings({"monthly_budget_cny": 5})
    status, error = _call(
        base,
        "POST",
        "/api/studio/settings/test-image-render",
        {"backend": "comfyui", "unit_price": None},
    )
    assert status == 400 and "生图单价" in error["error"]
    svc.update_settings({"unit_prices": {"image": 0.0}})
    zero = svc.estimate_job("image", 3)
    assert zero["amount"] == zero["unit_price"] == 0
    svc.preflight("p", "image", zero["amount"], work_budget=3)
    svc.update_settings({"unit_prices": {}, "backends": {"image": "debug_placeholder"}})
    assert svc.estimate_job("image", 3)["amount"] == 0


def test_ledger_roundtrip_keeps_unknown_fields() -> None:
    ledger = Ledger.from_dict({"months": {"2026-12": 1.5}, "works": {"a": 0.5}, "future": {"x": 1}})
    ledger.record("a", 1.0, datetime(2026, 12, 3, tzinfo=UTC))
    data = ledger.to_dict()
    assert data["future"] == {"x": 1}
    assert data["months"]["2026-12"] == pytest.approx(2.5)
    assert data["works"]["a"] == pytest.approx(1.5)


def test_ledger_from_garbage_degrades_to_empty() -> None:
    assert Ledger.from_dict(None).months == {}
    assert Ledger.from_dict({}).works == {}


def test_check_budget_blocks_global_and_work_scopes() -> None:
    now = datetime(2026, 12, 3, tzinfo=UTC)
    ledger = Ledger()
    ledger.record("w", 4.0, now)
    with pytest.raises(BudgetBlocked) as g:
        check_budget(ledger, "w", 2.0, global_limit=5.0, work_limit=None, now=now)
    assert g.value.scope == "global"
    with pytest.raises(BudgetBlocked) as w:
        check_budget(ledger, "w", 2.0, global_limit=None, work_limit=5.0, now=now)
    assert w.value.scope == "work"
    check_budget(ledger, "w", 0.5, global_limit=5.0, work_limit=5.0, now=now)
    check_budget(ledger, "w", 999.0, global_limit=None, work_limit=None, now=now)
    check_budget(ledger, "w", 999.0, global_limit=0, work_limit=0, now=now)


def test_budget_resets_across_months() -> None:
    ledger = Ledger()
    ledger.record("w", 9.0, datetime(2026, 11, 30, tzinfo=UTC))
    check_budget(
        ledger, "w", 5.0, global_limit=10.0, work_limit=None, now=datetime(2026, 12, 1, tzinfo=UTC)
    )


def test_remaining_for_client_takes_smaller_remaining_quota() -> None:
    now = datetime(2026, 12, 3, tzinfo=UTC)
    ledger = Ledger()
    ledger.record("w", 3.0, now)
    assert remaining_for_client(
        ledger, "w", global_limit=10.0, work_limit=4.0, now=now
    ) == pytest.approx(1.0)
    assert remaining_for_client(ledger, "w", global_limit=None, work_limit=None, now=now) is None
    assert remaining_for_client(
        ledger, "w", global_limit=2.0, work_limit=None, now=now
    ) == pytest.approx(0.0)


def test_privacy_gate_order_and_local_passthrough() -> None:
    check_privacy(
        locality="local", capability="image", backend_id="comfyui", local_only=True, confirmed={}
    )
    check_privacy(
        locality="none", capability="image", backend_id="none", local_only=True, confirmed={}
    )
    with pytest.raises(LocalOnlyViolation):
        check_privacy(
            locality="remote",
            capability="voice",
            backend_id="tts_openai",
            local_only=True,
            confirmed={"voice/tts_openai": True},
        )
    with pytest.raises(RemoteNotConfirmed) as exc:
        check_privacy(
            locality="remote",
            capability="voice",
            backend_id="tts_openai",
            local_only=False,
            confirmed={},
        )
    assert exc.value.capability == "voice"
    check_privacy(
        locality="remote",
        capability="voice",
        backend_id="tts_openai",
        local_only=False,
        confirmed={"voice/tts_openai": True},
    )


@pytest.mark.parametrize("key", ["monthly_budget_cny", "price_per_mtok_in", "price_per_mtok_out"])
def test_unknown_and_zero_prices_are_distinct_and_invalid_edits_are_atomic(tmp_path, key):
    path = tmp_path / "rates.json"
    svc = StudioService(tmp_path / "projects", settings_path=path)
    try:
        assert svc.get_settings()[key] is None
        assert svc.update_settings({key: 0})[key] == 0
        assert svc.update_settings({key: 2.75})[key] == 2.75
        for value in (-1, float("inf"), float("nan")):
            with pytest.raises(ValueError):
                svc.update_settings({key: value})
            assert svc.get_settings()[key] == json.loads(path.read_bytes())[key] == 2.75
        assert svc.update_settings({key: None})[key] is None
    finally:
        svc.close()


def test_old_settings_file_still_loads_with_new_defaults(tmp_path: Path) -> None:
    legacy = {
        "base_url": "https://x/v1",
        "model": "m",
        "api_key": "sk-legacy",
        "allow_remote": True,
        "active_theme": "xuanzhi_light",
        "totally_unknown_future_field": {"a": 1},
    }
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    svc = StudioService(tmp_path / "ws", settings_path=path, token=TOKEN)
    try:
        pub = svc.get_settings()
        assert pub["base_url"] == "https://x/v1" and pub["active_theme"] == "xuanzhi_light"
        assert pub["quality_tier"] == "balanced" and pub["demo_mode"] is False
        assert pub["backends"] == {} and pub["monthly_budget_cny"] is None
        assert "totally_unknown_future_field" not in pub
        assert pub["api_key"] != "sk-legacy"
    finally:
        svc.close()


def test_backend_secrets_are_masked_and_preserved_on_resave(env) -> None:
    base, svc, _tmp_path = env
    code, saved = _call(
        base,
        "PUT",
        "/api/studio/settings",
        {
            "backends": {"voice": "tts_openai"},
            "backend_config": {
                "voice/tts_openai": {"base_url": "https://tts/v1", "api_key": "sk-tts-secret-9"}
            },
        },
    )
    assert code == 200
    cfg = saved["backend_config"]["voice/tts_openai"]
    assert cfg["api_key"] is None and cfg["api_key_configured"] is True
    assert "sk-tts-secret-9" not in json.dumps(saved)

    code, again = _call(
        base,
        "PUT",
        "/api/studio/settings",
        {"backend_config": {"voice/tts_openai": {"base_url": "https://tts2/v1", "api_key": None}}},
    )
    assert again["backend_config"]["voice/tts_openai"]["api_key_configured"] is True
    assert svc._settings.backend_config["voice/tts_openai"]["api_key"] == "sk-tts-secret-9"
    assert svc._settings.backend_config["voice/tts_openai"]["base_url"] == "https://tts2/v1"

    code, cleared = _call(
        base,
        "PUT",
        "/api/studio/settings",
        {"backend_config": {"voice/tts_openai": {"api_key": ""}}},
    )
    assert cleared["backend_config"]["voice/tts_openai"]["api_key_configured"] is False


def test_backend_catalog_endpoint_lists_forms_and_selection(env) -> None:
    base, _svc, _ = env
    code, cat = _call(base, "GET", "/api/studio/backends")
    assert code == 200
    assert set(cat["capabilities"]) == {"text", "image", "music", "voice"}
    assert cat["selected"] == {
        "text": "text",
        "image": "none",
        "music": "none",
        "voice": "none",
    }
    comfy = next(b for b in cat["capabilities"]["image"] if b["id"] == "comfyui")
    assert any(f["name"] == "model_license" for f in comfy["fields"])
    assert all(
        "api_key" not in json.dumps(b.get("default", "")) for b in cat["capabilities"]["voice"]
    )


def test_test_backend_reports_missing_privacy_and_unreachable(env) -> None:
    base, _svc, _ = env
    code, res = _call(base, "POST", "/api/studio/settings/test/image", {"backend": "comfyui"})
    assert code == 200 and res["ok"] is False and res["error_type"] == "MissingConfig"
    assert "model_license" in res["missing"]

    code, res = _call(base, "POST", "/api/studio/settings/test/voice", {"backend": "none"})
    assert res["ok"] is True

    code, res = _call(
        base,
        "POST",
        "/api/studio/settings/test/voice",
        {"backend": "tts_openai", "values": {"base_url": "http://127.0.0.1:9/x"}},
    )
    assert res["ok"] is False and res["error_type"] == "PrivacyBlocked"

    _call(base, "PUT", "/api/studio/settings", {"allow_remote": True})
    code, res = _call(
        base,
        "POST",
        "/api/studio/settings/test/voice",
        {"backend": "tts_openai", "values": {"base_url": "http://127.0.0.1:9/x"}},
    )
    assert res["ok"] is False and res["error_type"] != "PrivacyBlocked"

    code, res = _call(base, "POST", "/api/studio/settings/test/bogus", {})
    assert code == 404


def test_estimate_and_budget_endpoints(env) -> None:
    base, svc, _ = env
    assert _call(base, "PUT", "/api/studio/settings", {"unit_prices": {"image": -2}})[0] == 400
    _call(
        base,
        "PUT",
        "/api/studio/settings",
        {"unit_prices": {"image": 0.5}, "monthly_budget_cny": 3.0},
    )
    code, est = _call(base, "GET", "/api/studio/estimate?capability=image&units=4&cached_units=1")
    assert code == 200 and est["amount"] == pytest.approx(1.5) and est["note"] == "估算"
    svc.record_spend("demo", 1.25)
    code, st = _call(base, "GET", "/api/studio/budget?project_id=demo")
    assert st["month_spent"] == pytest.approx(1.25) and st["work_spent"] == pytest.approx(1.25)
    assert st["monthly_budget"] == 3.0


def test_ledger_persists_across_service_restart(tmp_path: Path) -> None:
    sp = tmp_path / "s.json"
    first = StudioService(tmp_path / "ws", settings_path=sp, token=TOKEN)
    first.record_spend("p", 0.75)
    first.close()
    second = StudioService(tmp_path / "ws", settings_path=sp, token=TOKEN)
    try:
        assert second.ledger.work_spent("p") == pytest.approx(0.75)
    finally:
        second.close()


def test_confirm_remote_then_preflight_gates(env) -> None:
    base, svc, _ = env
    _call(base, "PUT", "/api/studio/settings", {"backends": {"voice": "tts_openai"}})
    with pytest.raises(RemoteNotConfirmed):
        svc.preflight("p", "voice", 0.1)
    code, _ = _call(
        base,
        "POST",
        "/api/studio/settings/confirm-remote",
        {"capability": "voice", "backend": "tts_openai"},
    )
    assert code == 200
    assert svc.preflight("p", "voice", 0.1)["ok"] is True
    with pytest.raises(LocalOnlyViolation):
        svc.preflight("p", "voice", 0.1, local_only=True)
    code, _err = _call(
        base,
        "POST",
        "/api/studio/settings/confirm-remote",
        {"capability": "voice", "backend": "nope"},
    )
    assert code == 404


def test_demo_mode_skips_remote_confirmation_gate(env) -> None:
    base, svc, _ = env
    _call(
        base,
        "PUT",
        "/api/studio/settings",
        {"backends": {"image": "image_cloud"}, "demo_mode": True},
    )
    assert svc.preflight("p", "image", 0.0)["ok"] is True


def test_job_submit_blocked_by_budget_returns_402_and_does_not_enqueue(env) -> None:
    base, svc, _ = env
    code, proj = _call(
        base,
        "POST",
        "/api/studio/projects/import",
        {"text_content": "第一章 雪夜\n\n沈舟说道：“风雪太急。”\n", "title": "预算测试"},
    )
    assert code == 201
    pid = proj["project_id"]
    _call(base, "PUT", "/api/studio/settings", {"monthly_budget_cny": 1.0, "allow_remote": True})
    svc.record_spend(pid, 1.0)
    before = len(svc.jobs.list_jobs(pid))
    code, err = _call(
        base, "POST", f"/api/studio/projects/{pid}/jobs", {"kind": "extract_characters"}
    )
    assert code == 402 and err["error_type"] == "BudgetBlocked" and err["scope"] == "global"
    assert len(svc.jobs.list_jobs(pid)) == before
    code, _ok = _call(
        base,
        "POST",
        f"/api/studio/projects/{pid}/jobs",
        {"kind": "extract_characters", "offline": True},
    )
    assert code == 202


def test_effective_max_cost_combines_user_cap_and_remaining_budget(tmp_path: Path) -> None:
    svc = StudioService(tmp_path / "ws", settings_path=tmp_path / "s.json", token=TOKEN)
    try:
        assert svc._effective_max_cost("p") is None
        svc.update_settings({"max_cost_cny": 5.0})
        assert svc._effective_max_cost("p") == pytest.approx(5.0)
        svc.update_settings({"monthly_budget_cny": 2.0})
        svc.record_spend("p", 0.5)
        assert svc._effective_max_cost("p") == pytest.approx(1.5)
    finally:
        svc.close()


def test_studio_settings_model_defaults_are_independent_instances() -> None:
    a, b = StudioSettings(), StudioSettings()
    a.backends["image"] = "comfyui"
    assert b.backends == {}


def test_text_capability_requires_allow_remote_not_separate_confirmation(env) -> None:
    base, svc, _ = env
    with pytest.raises(RemoteNotConfirmed):
        svc.preflight("p", "text", 0.0)
    _call(base, "PUT", "/api/studio/settings", {"allow_remote": True})
    assert svc.preflight("p", "text", 0.0)["ok"] is True


CONNECTION_CENTER_GD = Path("runtimes/godot-player/scripts/studio/connection_center.gd")


def test_client_connection_center_is_declaration_driven_and_keeps_legacy_api() -> None:
    src = CONNECTION_CENTER_GD.read_text(encoding="utf-8")
    for token in (
        "save_requested",
        "probe_requested",
        "load_from_dict",
        "collect_patch",
        "set_status",
        "status_label",
        "base_url_edit",
        "api_key_edit",
        "allow_remote_chk",
    ):
        assert token in src, f"legacy settings API missing: {token}"
    assert "request_json" not in src and "HTTPRequest" not in src
    assert "set_catalog" in src and '"capabilities"' in src


def test_client_connection_center_never_hardcodes_backend_ids_or_colors() -> None:
    import re

    src = CONNECTION_CENTER_GD.read_text(encoding="utf-8")
    for backend_id in ("comfyui", "tts_openai", "image_cloud", "music_cloud"):
        assert backend_id not in src, f"backend id {backend_id} must come from the catalog"
    assert not re.search(r"Color\(\s*[\d.]+\s*,", src)
    assert "UITheme" in src and "refresh_theme" in src


def test_client_secret_fields_are_sent_as_null_when_unchanged() -> None:
    src = CONNECTION_CENTER_GD.read_text(encoding="utf-8")
    assert "out[fname] = null" in src
    assert "secret = " in src


def test_studio_view_uses_connection_center_and_new_endpoints() -> None:
    src = Path("runtimes/godot-player/scripts/studio/studio_view.gd").read_text(encoding="utf-8")
    assert "connection_center.gd" in src
    for route in (
        "/api/studio/backends",
        "/api/studio/budget",
        "/api/studio/settings/test/",
        "/api/studio/settings/confirm-remote",
    ):
        assert route in src
    assert "model_state_changed" in src


def test_list_models_failure_has_no_builtin_fallback(env) -> None:
    base, _svc, _ = env
    code, res = _call(
        base,
        "POST",
        "/api/studio/settings/list-models",
        {"base_url": "http://127.0.0.1:9/v1"},
    )
    assert code == 200
    assert "请以实际" in res["note"]
    assert not res["ok"] and res["models"] == []


def test_list_models_uses_only_gateway_ids(env, monkeypatch) -> None:
    from io import BytesIO

    _, svc, _ = env
    svc.update_settings({"base_url": "https://gateway.test/v1", "api_key": "test-secret"})

    def models(req, timeout):
        assert req.full_url == "https://gateway.test/v1/models"
        assert req.get_header("Authorization") == "Bearer test-secret"
        data = [{"id": str(i)} for i in reversed(range(121))]
        data.extend([{"id": "0"}, {"id": None}, {"id": "paint", "model_type": "image"}])
        return BytesIO(json.dumps({"data": data}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", models)
    res = svc.list_remote_models({"api_key": svc.get_settings()["api_key"]})
    assert res["ok"] and [m["id"] for m in res["models"]] == [str(i) for i in range(121)]
    changed = {"base_url": "https://other.test", "api_key": svc.get_settings()["api_key"]}
    assert not svc.list_remote_models(changed)["ok"]
    assert not svc.test_llm_connection(changed)["ok"]
    with pytest.raises(ValueError, match="重新输入密钥"):
        svc.update_settings(changed)
    first = res["models"][0]
    assert "id" in first and "ref_price" in first and "¥" in first["price_label"]


def test_image_sync_does_not_carry_old_model_to_another_gateway(env) -> None:
    _, svc, _ = env
    svc.update_settings({"base_url": "https://old.test/v1", "api_key": "old"})
    svc.sync_image_backend_from_text({"image_model": "old/model"})
    same = svc.sync_image_backend_from_text()
    assert same["backend_config"]["image/image_cloud"]["model"] == "old/model"
    svc.update_settings({"base_url": "https://new.test/v1", "api_key": "new"})
    changed = svc.sync_image_backend_from_text({"image_model": "old/model"})
    assert changed["backend_config"]["image/image_cloud"]["model"] == ""


def test_gateway_model_types_and_routes(env, monkeypatch) -> None:
    from io import BytesIO

    _, svc, _ = env
    svc.update_settings({"base_url": "https://gateway.test/v1", "api_key": "shared"})
    data = [
        {"id": "Other-10", "model_type": "文本"},
        {"id": "other-2", "model_type": "文本"},
        {"id": "Other-2", "model_type": "文本"},
        {"id": "deepseek-v4.1-flash", "model_type": "对话", "supported_endpoint_types": ["openai"]},
        {"id": "paint", "model_type": "图像"},
        {"id": "paint", "model_type": "image"},
        {"id": "another", "supported_endpoint_types": ["image-generation"]},
        {"id": "gpt-image-2"},
        {"id": "doubao-seedream-5-0-pro-260628", "supported_endpoint_types": ["image-generation"]},
        {
            "id": "kling-image-recognize",
            "model_type": "chat",
            "supported_endpoint_types": ["Image recognition"],
        },
        {"id": "mj_upload", "model_type": "图像", "supported_endpoint_types": ["MJ action"]},
        {"id": "wan-image2video", "model_type": "音视频"},
    ]

    def models(req, timeout):
        assert req.full_url == "https://gateway.test/v1/models"
        assert req.get_header("Authorization") == "Bearer shared"
        assert "Authorization" not in req.headers
        return BytesIO(json.dumps({"data": data}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", models)
    assert [m["id"] for m in svc.list_remote_models()["models"]] == [
        "deepseek-v4.1-flash",
        "Other-2",
        "other-2",
        "Other-10",
    ]
    images = svc.list_remote_image_models({"api_key": None})
    assert [m["id"] for m in images["models"]] == [
        "another",
        "doubao-seedream-5-0-pro-260628",
        "gpt-image-2",
        "paint",
    ]
    assert [m["id"] for m in images["models"] if m["supports_reference"]] == [
        "doubao-seedream-5-0-pro-260628"
    ]
    svc.sync_image_backend_from_text()
    changed = {"base_url": "https://other.test/v1", "api_key": None}
    assert "重新输入密钥" in svc.list_remote_image_models(changed)["error"]
    with pytest.raises(ValueError, match="重新输入密钥"):
        svc.update_settings({"backend_config": {"image/image_cloud": changed}})
