"""Connection operations for Studio."""

import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from n2s.core.io import atomic_write_json
from n2s.llm import (
    CacheMode,
    LLMClient,
    RequestCache,
)
from n2s.llm.models import LLMEndpoint, RenderedPrompt
from n2s.studio.backends import (
    BACKEND_NONE,
    CAPABILITIES,
    BackendSpec,
    missing_required_fields,
)
from n2s.studio.budget import (
    check_budget,
    check_privacy,
    estimate_cost,
    month_key,
    remaining_for_client,
)
from n2s.studio.image_gen import (
    ComfyUIBackend,
    DebugPlaceholderImageBackend,
    HttpImageBackend,
    ImageBackend,
    ImageGenError,
    ImageRequest,
)
from n2s.studio.image_jobs import (
    GenReport,
    GenTarget,
    report_image_progress,
)
from n2s.studio.matting import infer_character_height_cm, resolve_matting_runtime
from n2s.studio.models import (
    MASKED_KEY_SENTINEL,
    JobRecord,
    StudioSettings,
)
from n2s.studio.operations.runtime import StudioRuntime

_MODEL_PRICE_RULES: tuple[tuple[tuple[str, ...], float, str], ...] = (
    (
        (
            "deepseek-flash",
            "mimo-v2.6-flash",
            "qwen3.5-flash",
            "flash",
            "mini",
            "lite",
            "7b",
            "8b",
            "13b",
        ),
        0.8,
        "≈ ¥0.8/百万字",
    ),
    (("deepseek-r1", "r1-", "qwq", "o1", "o3"), 6.0, "≈ ¥6.0/百万字"),
    (
        ("deepseek-v3", "deepseek-chat", "qwen3-235b", "qwen-235b", "qwen2.5-72b", "minimax"),
        2.0,
        "≈ ¥2.0/百万字",
    ),
    (("gpt-4o", "claude-3-5", "claude-3.7"), 15.0, "≈ ¥15.0/百万字"),
)


def infer_reference_model_price(model_id: str) -> tuple[float, str]:
    low = (model_id or "").lower()
    for keywords, price, label in _MODEL_PRICE_RULES:
        if any(k in low for k in keywords):
            return price, label
    return 2.0, "≈ ¥2.0/百万字"


def _model_sort_key(model_id: str) -> tuple[list[str | Decimal], str]:
    parts = re.split(r"(\d+)", model_id.casefold())
    return [Decimal(part) if part.isdecimal() else part for part in parts], model_id


def _model_capability(item: dict[str, Any], model_id: str) -> str:
    kind = str(item.get("model_type") or "").strip().lower()
    endpoints = item.get("supported_endpoint_types")
    routes = (
        {str(route).strip().lower().lstrip("/") for route in endpoints}
        if isinstance(endpoints, list)
        else set()
    )
    # 网关也把上传、异步操作和仅支持对话接口的绘图模型标为“图像”。
    if routes & {
        "image-generation",
        "images-generations",
        "images/generations",
        "dall-e-3",
        "openai-绘图",
    }:
        return "image"
    if kind in {"图像", "图片", "绘画", "image", "image-generation", "text-to-image"}:
        return "" if routes else "image"
    if routes and not routes & {"openai", "chat/completions", "chat-completions"}:
        return ""
    if kind:
        return "text" if kind in {"对话", "文本", "聊天", "llm", "chat", "text"} else ""
    low = model_id.lower()
    if any(k in low for k in ("embedding", "rerank", "computer-use", "whisper", "tts", "video")):
        return ""
    if any(k in low for k in ("image", "seedream", "flux", "dall-e", "nano-banana")):
        return "image"
    return "text"


class _PingSchema(BaseModel):
    ok: bool = True


@dataclass
class ConnectionService:
    state: StudioRuntime

    def _save_ledger(self) -> None:
        atomic_write_json(self.state.ledger_path, self.state.ledger.to_dict())

    def _is_api_key_configured(self) -> bool:
        if self.state._settings.api_key:
            return True
        if self.state._use_default_settings_path and not os.environ.get("PYTEST_CURRENT_TEST"):
            env_name = self.state._settings.api_key_env or "N2S_API_KEY"
            return bool(os.environ.get(env_name) or os.environ.get("API_KEY"))
        return False

    def get_settings(self) -> dict[str, Any]:
        data = self.state._settings.to_public_dict()
        if self._is_api_key_configured():
            data["api_key_configured"] = True
        neural_ok = resolve_matting_runtime() is not None
        data["matting_status"] = {
            "neural_ready": neural_ok,
            "engine": "isnet-anime (1024x1024 零白边分割)" if neural_ok else "内置抗溢色色幕抠图",
        }
        return data

    def _check_text_key(self, patch: dict[str, Any]) -> None:
        settings = self.state._settings
        url = str(patch.get("base_url", settings.base_url)).strip().rstrip("/")
        key = str(patch.get("api_key") or "").strip()
        if (
            url != settings.base_url.rstrip("/")
            and self._is_api_key_configured()
            and (not key or MASKED_KEY_SENTINEL in key)
        ):
            raise ValueError("接口地址已更改，请重新输入密钥")

    def update_settings(
        self, patch: dict[str, Any], *, confirmed_backend: str = ""
    ) -> dict[str, Any]:
        self._check_text_key(patch)
        merged = self.state._settings.model_dump(mode="json")
        raw_key = patch.get("api_key", MASKED_KEY_SENTINEL)
        for k, v in patch.items():
            if k == "api_key":
                continue
            if k in merged:
                merged[k] = v
        if raw_key is None or (isinstance(raw_key, str) and MASKED_KEY_SENTINEL in raw_key):
            merged["api_key"] = self.state._settings.api_key
        elif raw_key == "":
            merged["api_key"] = None
        else:
            merged["api_key"] = str(raw_key)
        merged["backend_config"] = self._merge_backend_config(patch.get("backend_config"))
        for key, values in merged["backend_config"].items():
            old = self.state._settings.backend_config.get(key, {})
            changed = str(old.get("base_url", "")).rstrip("/") != str(
                values.get("base_url", "")
            ).rstrip("/")
            if (
                changed
                and key != confirmed_backend
                and self.state._settings.remote_confirmed.get(key)
            ):
                merged["remote_confirmed"].pop(key, None)
        self.state._settings = StudioSettings.model_validate(merged)
        self.state._settings.active_theme = self.state.plugins_registry.resolve_saved_theme_id(
            self.state._settings.active_theme
        )
        atomic_write_json(self.state.settings_path, self.state._settings)
        return self.state._settings.to_public_dict()

    def _merge_backend_config(self, patch_cfg: Any) -> dict[str, dict[str, Any]]:
        """逐后端、逐字段合并；密钥字段为空或脱敏占位时保留旧值，显式空串才清除。"""
        current = {k: dict(v) for k, v in self.state._settings.backend_config.items()}
        if not isinstance(patch_cfg, dict):
            return current
        for key, values in patch_cfg.items():
            if not isinstance(values, dict):
                continue
            slot = current.setdefault(str(key), {})
            if key == "image/image_cloud" and slot.get("api_key"):
                self._image_credentials(values)
            for name, value in values.items():
                if name.endswith("_configured"):
                    continue
                is_secret = any(s in name.lower() for s in ("api_key", "token", "secret"))
                if is_secret and (
                    value is None or (isinstance(value, str) and MASKED_KEY_SENTINEL in value)
                ):
                    continue
                if is_secret and value == "":
                    slot.pop(name, None)
                    continue
                slot[name] = value
        return current

    def backend_catalog(self) -> dict[str, Any]:
        """连接中心的表单声明与各能力当前选择（公开视图，不含密钥）。"""
        selected = {
            cap: self.state._settings.backends.get(cap, self.state.backends.default_backend(cap))
            for cap in CAPABILITIES
        }
        return {
            "capabilities": self.state.backends.describe(),
            "selected": selected,
            "image_unit_price": self.state._settings.unit_prices.get("image"),
        }

    def _backend_values(self, capability: str, backend_id: str) -> dict[str, Any]:
        if capability == "text":
            s = self.state._settings
            return {"base_url": s.base_url, "api_key": s.api_key, "model": s.model}
        return dict(self.state._settings.backend_config.get(f"{capability}/{backend_id}", {}))

    def get_budget_status(self, project_id: str | None = None) -> dict[str, Any]:
        s = self.state._settings
        return {
            "currency": "CNY",
            "month_spent": round(self.state.ledger.month_spent(), 4),
            "month_unpriced_images": self.state.ledger.extra.get("unpriced_images", {}).get(
                month_key(), 0
            ),
            "monthly_budget": s.monthly_budget_cny,
            "work_spent": round(self.state.ledger.work_spent(project_id), 4)
            if project_id
            else None,
            "note": "生图优先使用人民币回执，缺少回执和单价的图片未计入金额。",
        }

    def estimate_job(
        self, capability: str, units: float, *, cached_units: float = 0.0
    ) -> dict[str, Any]:
        settings = self.state._settings
        prices = settings.unit_prices
        if capability == "image" and settings.backends.get("image") == "debug_placeholder":
            prices = {"image": 0.0}
        est = estimate_cost(capability, units, prices, cached_units=cached_units)
        return est.to_dict()

    def preflight(
        self,
        project_id: str,
        capability: str,
        projected_amount: float | None,
        *,
        local_only: bool = False,
        work_budget: float | None = None,
        backend_id: str | None = None,
    ) -> dict[str, Any]:
        """提交会花钱或发送远程内容的任务前调用：先隐私、后预算；失败抛出明确异常。"""
        selected_backend = backend_id or self.state._settings.backends.get(
            capability, self.state.backends.default_backend(capability)
        )
        spec = self.state.backends.get(capability, selected_backend)
        if spec is not None and (backend_id is not None or not self.state._settings.demo_mode):
            confirmed = dict(self.state._settings.remote_confirmed)
            if capability == "text" and self.state._settings.allow_remote:
                confirmed[f"{capability}/{selected_backend}"] = True
            check_privacy(
                locality=self.state._settings.locality if capability == "text" else spec.locality,
                capability=capability,
                backend_id=selected_backend,
                local_only=local_only,
                confirmed=confirmed,
            )
        monthly_budget = self.state._settings.monthly_budget_cny
        if projected_amount is None and ((monthly_budget or 0) > 0 or (work_budget or 0) > 0):
            raise ValueError("已设置预算上限，请先在连接中心的「预算与单价」填写生图单价")
        check_budget(
            self.state.ledger,
            project_id,
            projected_amount or 0.0,
            global_limit=monthly_budget,
            work_limit=work_budget,
        )
        return {"ok": True, "capability": capability, "backend": selected_backend}

    def record_spend(self, project_id: str, amount: float) -> None:
        if amount > 0:
            self.state.ledger.record(project_id, amount)
            self._save_ledger()

    def record_image_spend(
        self,
        project_id: str,
        result: GenReport | dict[str, Any],
        unit_price: float | None,
        on_progress: Callable[[dict[str, Any]], None] | None,
    ) -> dict[str, Any]:
        if isinstance(result, GenReport):
            summary = {"asset_report": result.to_dict()}
            charges = result.charges
            cached = len(result.skipped_existing)
        else:
            summary = result
            charges = [row.get("cost_cny") for row in result["candidates"]]
            charges.extend(row.get("cost_cny") for row in result["failed"] if row.get("spent"))
            cached = 0
        missing = charges.count(None)
        estimates = missing if unit_price is not None else 0
        reported = sum(value for value in charges if value is not None)
        estimated = estimates * unit_price if unit_price is not None else 0.0
        amount = round(reported + estimated, 6)
        receipt = {
            "reported_units": len(charges) - missing,
            "reported_cny": round(reported, 6),
            "estimated_units": estimates,
            "estimated_cny": round(estimated, 6),
            "unpriced_units": missing - estimates,
            "cached_units": cached,
            "saved_cny": round(cached * unit_price, 6) if unit_price is not None else None,
            "unit_price": unit_price,
            "amount": amount,
        }
        if charges:
            ledger = self.state.ledger
            totals = ledger.extra.setdefault("image_totals", {}).setdefault(project_id, {})
            for key in ("reported_units", "reported_cny", "estimated_units", "estimated_cny"):
                totals[key] = round(totals.get(key, 0) + receipt[key], 6)
            if receipt["unpriced_units"]:
                totals["unpriced_units"] = totals.get("unpriced_units", 0) + missing
                months = ledger.extra.setdefault("unpriced_images", {})
                month = month_key()
                months[month] = months.get(month, 0) + missing
            ledger.record(project_id, amount)
            self._save_ledger()
        summary.update(receipt=receipt, spent=amount)
        if on_progress:
            on_progress({"image_receipt": receipt})
        return summary

    def confirm_remote(
        self,
        capability: str,
        backend_id: str,
        confirmed: bool = True,
        values: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        spec = self.state.backends.get(capability, backend_id)
        if spec is None:
            raise KeyError(f"Unknown backend: {capability}/{backend_id}")
        merged = dict(self.state._settings.remote_confirmed)
        key = f"{capability}/{backend_id}"
        merged[key] = confirmed
        patch: dict[str, Any] = {"remote_confirmed": merged}
        if confirmed and values is not None:
            if not isinstance(values, dict) or not set(values).issubset(
                f.name for f in spec.fields
            ):
                raise ValueError("无效的后端配置")
            if not str(values.get("base_url") or "").strip():
                raise ValueError("请先填写服务地址")
            patch["backend_config"] = {key: values}
            patch["backends"] = {**self.state._settings.backends, capability: backend_id}
        return self.update_settings(patch, confirmed_backend=key)

    def _effective_text_api_key(self, candidate: Any = None) -> str:
        if (
            isinstance(candidate, str)
            and candidate.strip()
            and MASKED_KEY_SENTINEL not in candidate
        ):
            return candidate.strip()
        if self.state._settings.api_key:
            return self.state._settings.api_key
        if self.state._use_default_settings_path and not os.environ.get("PYTEST_CURRENT_TEST"):
            env_name = self.state._settings.api_key_env or "N2S_API_KEY"
            return os.environ.get(env_name) or os.environ.get("API_KEY") or ""
        return ""

    def sync_image_backend_from_text(
        self, override_patch: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """只复制网关配置，发送内容的授权由作者单独确认。"""
        patch = override_patch or {}
        self._check_text_key(patch)
        base_url = str(patch.get("base_url") or self.state._settings.base_url or "").strip()
        if not base_url and self.state._use_default_settings_path:
            base_url = os.environ.get("BASE_URL", "").strip()
        api_key = self._effective_text_api_key(patch.get("api_key"))
        cur_img = dict(self.state._settings.backend_config.get("image/image_cloud", {}))
        model_val = str(patch.get("image_model", cur_img.get("model")) or "").strip()
        if base_url.rstrip("/") != str(cur_img.get("base_url") or "").strip().rstrip(
            "/"
        ) and model_val == cur_img.get("model"):
            model_val = ""
        lic_val = str(cur_img.get("model_license") or "Proprietary-Eval").strip()

        new_backends = dict(self.state._settings.backends)
        new_backends["image"] = "image_cloud"
        img_slot: dict[str, Any] = {
            "base_url": base_url,
            "model": model_val,
            "model_license": lic_val,
        }
        if api_key:
            img_slot["api_key"] = api_key
        updated = self.update_settings(
            {
                "backends": new_backends,
                "backend_config": {"image/image_cloud": img_slot},
            }
        )
        updated["matting_status"] = self.get_settings()["matting_status"]
        return updated

    def _image_credentials(self, patch: dict[str, Any]) -> tuple[str, str]:
        saved = self._backend_values("image", "image_cloud")
        text_url = self.state._settings.base_url.rstrip("/")
        saved_url = str(saved.get("base_url") or "").strip().rstrip("/")
        url = str(patch.get("base_url", saved_url or text_url) or "").strip().rstrip("/")
        key = str(patch.get("api_key") or "").strip()
        if key and MASKED_KEY_SENTINEL not in key:
            return url, key
        if saved.get("api_key"):
            if url != saved_url:
                raise ValueError("生图接口地址已更改，请重新输入密钥")
            return url, str(saved["api_key"])
        return url, self._effective_text_api_key() if url == text_url else ""

    def list_remote_image_models(
        self, override_patch: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self._list_remote_models("image", override_patch or {})

    def _sandbox_plan(self, body: dict[str, Any]) -> tuple[str, float | None]:
        settings = self.state._settings
        backend_id = str(body.get("backend") or settings.backends.get("image", "image_cloud"))
        if backend_id == "debug_placeholder":
            return backend_id, 0.0
        if backend_id not in ("comfyui", "image_cloud"):
            raise ValueError("请选择可试生的图像服务")
        price = settings.unit_prices.get("image")
        if body.get("unit_price", price) != price:
            raise ValueError("生图单价已变化，请重新打开连接中心核对")
        if backend_id == "image_cloud":
            saved = settings.backend_config.get("image/image_cloud", {})
            url = str(saved.get("base_url") or "").strip().rstrip("/")
            if not url or str(body.get("base_url", url)).strip().rstrip("/") != url:
                raise ValueError("请先保存并确认要发送至的生图服务地址")
        self.preflight("_image_sandbox", "image", price, backend_id=backend_id)
        return backend_id, price

    def run_image_sandbox_test(
        self,
        payload: dict[str, Any] | None = None,
        *,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """设置页免进工程直接试生 1 张定妆照样张，验证网关、零白边抠图与 1700px 身高标尺。"""
        from n2s.studio.image_gen import measure_portrait_metrics
        from n2s.studio.image_jobs import build_prompt

        body = payload or {}
        cur_img = dict(self.state._settings.backend_config.get("image/image_cloud", {}))
        backend_id, price = self._sandbox_plan(body)
        appearance = (
            str(body.get("appearance") or "").strip()
            or "二十岁清冷女剑客，微侧身松弛站姿，右手轻搭腰侧剑穗，穿玄青交领劲装与窄袖护腕及长裙"
        )
        height_cm = infer_character_height_cm(
            int(body["height_cm"]) if isinstance(body.get("height_cm"), int) else None,
            appearance,
        )
        t0 = time.monotonic()
        if backend_id == "debug_placeholder":
            backend: ImageBackend = DebugPlaceholderImageBackend()
        elif backend_id == "comfyui":
            cur_cf = dict(self.state._settings.backend_config.get("image/comfyui", {}))
            backend = ComfyUIBackend(
                str(body.get("base_url") or cur_cf.get("base_url") or "http://127.0.0.1:8188"),
                str(body.get("workflow") or cur_cf.get("workflow") or ""),
            )
        else:
            try:
                base_url, api_key = self._image_credentials(body)
            except ValueError as exc:
                return {"ok": False, "error_type": "config", "error": str(exc)}
            model_name = str(body.get("model", cur_img.get("model")) or "").strip()
            backend = HttpImageBackend(base_url, api_key, model_name)

        prompt_txt = build_prompt(GenTarget("sandbox", "neutral"), appearance)
        try:
            report_image_progress(on_progress, "准备定妆照试生")
            res = backend.generate(
                ImageRequest(
                    prompt=prompt_txt,
                    seed=int(body.get("seed", 42)),
                    label="sandbox/neutral",
                    height_cm=height_cm,
                    on_stage=lambda stage: report_image_progress(on_progress, stage),
                )
            )
        except ImageGenError as exc:
            billing = self.record_image_spend(
                "_image_sandbox",
                GenReport(charges=[exc.cost_cny] if exc.spent else []),
                price,
                on_progress,
            )
            return {
                "ok": False,
                "error_type": exc.kind,
                "error": str(exc),
                "receipt": billing["receipt"],
                "latency_ms": int((time.monotonic() - t0) * 1000),
            }
        billing = self.record_image_spend(
            "_image_sandbox",
            GenReport(charges=[res.cost_cny] if backend_id != "debug_placeholder" else []),
            price,
            on_progress,
        )
        report_image_progress(on_progress, "保存定妆照案例")
        self.state._sandbox_preview_png = res.png
        metrics = measure_portrait_metrics(res.png) or {}
        neural_ok = resolve_matting_runtime() is not None
        latency_ms = int((time.monotonic() - t0) * 1000)
        case_id = ""
        try:
            case = self.state.portrait_cases.record(
                res.png,
                title=str(body.get("title") or "定妆照试生"),
                model=res.model,
                height_cm=height_cm,
                latency_ms=latency_ms,
            )
            case_id = case["id"]
        except OSError:
            pass
        return {
            "ok": True,
            "case_id": case_id,
            "spent": billing["spent"],
            "receipt": billing["receipt"],
            "model": res.model,
            "height_cm": height_cm,
            "latency_ms": latency_ms,
            "matting_engine": "isnet-anime" if neural_ok else "builtin-chroma",
            "metrics": metrics,
        }

    def submit_image_sandbox_test(self, payload: dict[str, Any]) -> JobRecord:
        self._sandbox_plan(payload)

        def render(on_progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
            result = self.run_image_sandbox_test(payload, on_progress=on_progress)
            if not result["ok"]:
                raise ImageGenError(result["error"], kind=result["error_type"])
            return result

        return self.state.jobs.submit("_image_sandbox", "run_tool", render)

    def read_image_sandbox_preview(self) -> bytes | None:
        return getattr(self.state, "_sandbox_preview_png", None)

    def test_backend(
        self, capability: str, override: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """各能力的“测试连接”。文本沿用 LLM 探针；其余只做配置完整性与可达性检查，不发送内容。"""
        if capability not in CAPABILITIES:
            raise KeyError(f"Unknown capability: {capability}")
        if capability == "text":
            return self.test_llm_connection(override)
        backend_id = (override or {}).get("backend") or self.state._settings.backends.get(
            capability, self.state.backends.default_backend(capability)
        )
        spec = self.state.backends.get(capability, backend_id)
        if spec is None:
            return {"ok": False, "error_type": "UnknownBackend", "error": str(backend_id)}
        if not spec.testable:
            return {"ok": True, "backend": backend_id, "detail": "无需连接"}
        values = {
            **self._backend_values(capability, backend_id),
            **((override or {}).get("values") or {}),
        }
        missing = missing_required_fields(spec, values)
        if missing:
            return {
                "ok": False,
                "backend": backend_id,
                "error_type": "MissingConfig",
                "error": "缺少必填项：" + "、".join(missing),
                "missing": missing,
            }
        settings = self.state._settings
        if spec.sends_content_remotely and not (
            settings.allow_remote or settings.remote_confirmed.get(f"{capability}/{backend_id}")
        ):
            return {
                "ok": False,
                "backend": backend_id,
                "error_type": "PrivacyBlocked",
                "error": "尚未允许远程调用，请先在隐私设置中授权",
            }
        return self._probe_http(spec, values)

    def _probe_http(self, spec: BackendSpec, values: dict[str, Any]) -> dict[str, Any]:
        import urllib.error
        import urllib.request

        url = str(values.get("base_url", "")).strip()
        t0 = time.monotonic()
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=5) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        except Exception as exc:
            return {
                "ok": False,
                "backend": spec.id,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
        return {
            "ok": True,
            "backend": spec.id,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "detail": f"地址可达（HTTP {status}），未验证密钥或模型，未发送作品内容。",
        }

    def _effective_max_cost(self, project_id: str | None) -> float | None:
        """硬上限取“用户设置的单次上限”与“预算剩余额度”的较小者。"""
        s = self.state._settings
        remaining = remaining_for_client(
            self.state.ledger,
            project_id or "",
            global_limit=s.monthly_budget_cny,
            work_limit=None,
        )
        caps = [c for c in (s.max_cost_cny, remaining) if c is not None]
        return min(caps) if caps else None

    def make_llm_client(
        self,
        cache_dir: Path | None = None,
        *,
        offline: bool = False,
        project_id: str | None = None,
    ) -> LLMClient | None:
        if offline and (cache_dir is None or not any(cache_dir.glob("*/*.json"))):
            return None
        if self.state._llm_factory is not None:
            return self.state._llm_factory(self.state._settings, cache_dir, offline)
        s = self.state._settings
        if offline and s.locality == "remote" and not s.allow_remote:
            return None
        eff_model = (
            "xiaomi/deepseek-v3.1"
            if ("mioffice.cn" in s.base_url and "/" not in s.model)
            else s.model
        )
        eff_key_env = s.api_key_env
        if (
            not s.api_key
            and self.state._use_default_settings_path
            and not os.environ.get("PYTEST_CURRENT_TEST")
            and not os.environ.get(eff_key_env or "")
            and os.environ.get("API_KEY")
        ):
            eff_key_env = "API_KEY"
        ep = LLMEndpoint(
            name="studio_default",
            base_url=s.base_url,
            model=eff_model,
            provider=s.provider,
            api_key_env=eff_key_env,
            locality=s.locality,
            price_per_mtok_in=s.price_per_mtok_in,
            price_per_mtok_out=s.price_per_mtok_out,
            reasoning_effort=s.reasoning_effort,
            supports_max_tokens=s.supports_max_tokens,
            concurrency=s.concurrency,
        )
        req_cache = (
            RequestCache(cache_dir, CacheMode.READ_ONLY if offline else CacheMode.READ_WRITE)
            if cache_dir is not None
            else None
        )
        return LLMClient(
            ep,
            api_key=s.api_key,
            allow_remote=s.allow_remote,
            cache=req_cache,
            mode="replay" if offline else "live",
            max_cost_cny=self._effective_max_cost(project_id),
        )

    def test_llm_connection(self, override_patch: dict[str, Any] | None = None) -> dict[str, Any]:
        temp_settings = self.state._settings
        if override_patch:
            try:
                self._check_text_key(override_patch)
            except ValueError as exc:
                return {"ok": False, "error_type": "ValueError", "error": str(exc)}
            merged = self.state._settings.model_dump(mode="json")
            for k, v in override_patch.items():
                if k == "api_key" and isinstance(v, str) and MASKED_KEY_SENTINEL in v:
                    continue
                if k in merged:
                    merged[k] = v
            temp_settings = StudioSettings.model_validate(merged)
        t0 = time.monotonic()
        client = (
            self.state._llm_factory(temp_settings, None, False)
            if self.state._llm_factory is not None
            else LLMClient(
                LLMEndpoint(
                    name="studio_probe",
                    base_url=temp_settings.base_url,
                    model=temp_settings.model,
                    provider=temp_settings.provider,
                    api_key_env=temp_settings.api_key_env,
                    locality=temp_settings.locality,
                ),
                api_key=temp_settings.api_key,
                allow_remote=temp_settings.allow_remote,
                timeout_s=20.0,
                max_retries=1,
            )
        )
        try:
            prompt = RenderedPrompt(
                system='Return JSON {"ok": true}.',
                user="ping",
                schema_name="PingSchema",
                json_schema=_PingSchema.model_json_schema(),
            )
            res = client.complete_structured(
                stage="studio_probe", prompt=prompt, output_model=_PingSchema
            )
            return {
                "ok": bool(res.parsed.ok),
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "model": client.endpoint.model,
                "provider": client.endpoint.effective_provider,
            }
        except Exception as exc:
            return {
                "ok": False,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
        finally:
            client.close()

    def list_remote_models(self, override_patch: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._list_remote_models("text", override_patch or {})

    def _list_remote_models(self, capability: str, patch: dict[str, Any]) -> dict[str, Any]:
        import urllib.request

        models: dict[str, dict[str, Any]] = {}
        error = ""
        try:
            if capability == "image":
                base_url, api_key = self._image_credentials(patch)
            else:
                self._check_text_key(patch)
                base_url = str(patch.get("base_url", self.state._settings.base_url) or "")
                base_url = base_url.strip().rstrip("/")
                api_key = self._effective_text_api_key(patch.get("api_key"))
            if not base_url:
                raise ValueError("请填写接口地址")
            req = urllib.request.Request(
                f"{base_url}/models", headers={"Accept": "application/json"}
            )
            if api_key:
                req.add_unredirected_header("Authorization", f"Bearer {api_key}")
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            items = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(items, list):
                raise ValueError("接口未返回模型列表")
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                mid = item["id"].strip()
                if not mid or _model_capability(item, mid) != capability:
                    continue
                owned = str(item.get("owned_by") or "").strip()
                if owned and "/" not in mid and req.host.endswith(".mioffice.cn"):
                    mid = f"{owned}/{mid}"
                if capability == "image":
                    backend = HttpImageBackend(base_url, "", mid)
                    models[mid] = {
                        "id": mid,
                        "supports_reference": backend.supports_reference_images,
                    }
                elif mid not in models:
                    price, label = infer_reference_model_price(mid)
                    models[mid] = {
                        "id": mid,
                        "owned_by": owned or "default",
                        "ref_price": price,
                        "price_label": label,
                    }
        except Exception as exc:
            error = str(exc)[:160] or type(exc).__name__

        result = {
            "ok": not error,
            "error": error,
            "count": len(models),
            "models": [models[mid] for mid in sorted(models, key=_model_sort_key)],
        }
        if capability == "text":
            result["note"] = "参考价格根据公开模型规格折算，仅供预算估算参考，请以实际账单为准"
        return result

    def set_image_backend_factory(
        self, factory: Callable[[dict[str, Any]], ImageBackend | None] | None
    ) -> None:
        """测试或扩展注入生图后端；返回 None 表示使用内置装配。"""
        self.state._image_backend_factory = factory

    def _image_backend_config(self) -> tuple[str, dict[str, Any]]:
        backend_id = self.state._settings.backends.get("image", BACKEND_NONE)
        values = dict(self.state._settings.backend_config.get(f"image/{backend_id}", {}))
        return backend_id, values

    def make_image_backend(self) -> ImageBackend | None:
        """按连接中心配置装配生图后端；“仅占位”或配置不全返回 None。"""
        backend_id, values = self._image_backend_config()
        if self.state._image_backend_factory is not None:
            injected = self.state._image_backend_factory({"backend": backend_id, **values})
            if injected is not None:
                return injected
        if backend_id == "comfyui":
            return ComfyUIBackend(
                str(values.get("base_url", "")),
                str(values.get("workflow", "")),
                model_license=str(values.get("model_license", "")),
            )
        if backend_id == "image_cloud":
            img_url = str(values.get("base_url", "")).strip()
            img_key = str(values.get("api_key", "")).strip()
            if (
                not img_key
                and img_url
                and img_url.rstrip("/") == self.state._settings.base_url.rstrip("/")
            ):
                img_key = self._effective_text_api_key()
            return HttpImageBackend(
                img_url,
                img_key,
                str(values.get("model", "")),
            )
        if backend_id == "debug_placeholder":
            return DebugPlaceholderImageBackend()
        return None

    def _declared_image_license(self) -> str:
        backend_id, values = self._image_backend_config()
        if backend_id == "debug_placeholder":
            return "CC0-1.0"
        return str(values.get("model_license", "")).strip()
