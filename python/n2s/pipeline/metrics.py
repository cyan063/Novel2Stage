"""Progress callbacks, usage accounting and stage run records."""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from n2s.core.io import atomic_write_json
from n2s.core.models import StageRunRecord
from n2s.llm import LLMClient
from n2s.pipeline.workspace import Workspace

_GENERATION_STEPS = (
    ("识别人物与称谓", ("s0_ingest", "s1_entities", "s2_merge")),
    ("分析场景与人物关系", ("s3_scenes",)),
    ("识别对白与说话人", ("s4_annotate",)),
    (
        "编排舞台演出",
        ("exploration", "s5_staging", "s6_direction", "s7_assets", "s8_assemble", "s9_validate"),
    ),
)


class _StageMetricsTracker:
    """跟踪单个阶段的耗时、LLM token 用量、费用与缓存命中率。"""

    def __init__(
        self,
        stage: str,
        llm: LLMClient | None,
        prompt_version: str | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.stage = stage
        self.llm = llm
        self.prompt_version = prompt_version
        self._on_progress = on_progress
        self._last_milestone = None
        self._last_progress_log = 0.0
        if isinstance(llm, LLMClient) and on_progress:
            llm.on_usage = lambda usage: on_progress(
                {"stage": stage, "status": "usage", "generation": usage}
            )
            llm.before_request = lambda: on_progress({"stage": stage, "status": "checkpoint"})
        if self._on_progress is not None:
            self._on_progress({"stage": stage, "status": "running"})
        self.t0 = time.monotonic()
        self.calls0 = llm.calls if llm else 0
        self.hits0 = llm.cache_hits if llm else 0
        self.in0 = llm.usage.prompt_tokens if llm else 0
        self.out0 = llm.usage.completion_tokens if llm else 0
        self.cost0 = llm.spent_cny if llm else 0.0

    def progress(
        self, label: str, done: int, total: int, unit: str, *, stage_progress: float | None = None
    ) -> None:
        if not total or self._on_progress is None:
            return
        percent = (done * 1000 // total) / 10
        detail = f"{label} · {done}/{total} {unit}（{percent:g}%）"
        event = {
            "stage": self.stage,
            "status": "progress",
            "stage_progress": done / total if stage_progress is None else stage_progress,
            "detail": detail,
        }
        # Keep every update in the live view, but share the 200-line log across stages.
        milestone = (label, percent // 5, done == 0)
        now = time.monotonic()
        if milestone != self._last_milestone or now - self._last_progress_log >= 30:
            event["log"] = detail
            self._last_milestone = milestone
            self._last_progress_log = now
        self._on_progress(event)

    def _emit_done(
        self, rec: StageRunRecord, *, stage_cached: bool, detail: str = ""
    ) -> StageRunRecord:
        if self._on_progress is not None:
            self._on_progress(
                {
                    "stage": self.stage,
                    "status": "cached" if stage_cached else "completed",
                    "duration_ms": rec.duration_ms,
                    "cost_cny": rec.cost_cny,
                    "detail": detail,
                }
            )
        return rec

    def finish(self, *, stage_cached: bool, detail: str = "") -> StageRunRecord:
        dur_ms = max(0, int((time.monotonic() - self.t0) * 1000))
        if stage_cached:
            return self._emit_done(
                StageRunRecord(
                    stage=self.stage,
                    model=self.llm.endpoint.model if self.llm else "deterministic",
                    prompt_version=self.prompt_version,
                    duration_ms=dur_ms,
                    cache_hit_rate=1.0,
                ),
                stage_cached=True,
                detail=detail,
            )
        calls_delta = (self.llm.calls - self.calls0) if self.llm else 0
        hits_delta = (self.llm.cache_hits - self.hits0) if self.llm else 0
        total_reqs = calls_delta + hits_delta
        hit_rate = (hits_delta / total_reqs) if total_reqs > 0 else 0.0
        return self._emit_done(
            StageRunRecord(
                stage=self.stage,
                model=self.llm.endpoint.model if self.llm else "deterministic",
                prompt_version=self.prompt_version,
                temperature=0.0 if self.llm else None,
                prompt_tokens=(self.llm.usage.prompt_tokens - self.in0) if self.llm else 0,
                completion_tokens=(self.llm.usage.completion_tokens - self.out0) if self.llm else 0,
                cost_cny=round((self.llm.spent_cny - self.cost0) if self.llm else 0.0, 6),
                duration_ms=dur_ms,
                cache_hit_rate=round(hit_rate, 4),
            ),
            stage_cached=False,
            detail=detail,
        )


def build_progress(
    ws: Workspace, runs_dir: Path, llm: LLMClient | None, on_progress: Callable | None
):
    if isinstance(llm, LLMClient):
        llm.stop_on_refusal = True
        llm.on_usage = None
        llm.on_blocked = None
        llm.before_request = None
    initial_metrics = llm.metrics() if isinstance(llm, LLMClient) else {}
    observer = on_progress
    build_counts = {}
    active_stage = ""

    def report_progress(event: dict[str, Any]) -> None:
        nonlocal active_stage
        stage = event.get("stage")
        if stage and event.get("status") == "running":
            active_stage = stage
        generation = {**build_counts, **event.get("generation", {})}
        if event.get("status") == "usage":
            generation.update(
                {
                    k: v - initial_metrics[k] if v is not None else None
                    for k, v in event["generation"].items()
                }
            )
        for index, (label, stages) in enumerate(_GENERATION_STEPS, 1):
            if stage in stages:
                generation.update(step=index, step_label=label, step_count=len(_GENERATION_STEPS))
                break
        if observer is not None:
            observer({**event, "generation": generation})

    if observer is not None or isinstance(llm, LLMClient):
        on_progress = report_progress
    if isinstance(llm, LLMClient):
        # A failed chapter transaction discards its staging directory. Keep the
        # interruption summary alongside the persistent request cache.
        log_dir = ws.root / "runs" if ws.scratch else runs_dir
        interruption = log_dir / f"interrupted_{time.time_ns()}.json"

        def record_block(reason: str) -> None:
            detail = {
                **build_counts,
                **{
                    k: v - initial_metrics[k] if v is not None else None
                    for k, v in llm.metrics().items()
                },
                "blocked_stage": active_stage,
                "resumable": True,
                "reason": reason,
            }
            atomic_write_json(
                interruption,
                {**detail, "request_log": llm.request_log(initial_metrics["requests"])},
            )
            report_progress({"stage": active_stage, "status": "blocked", "generation": detail})

        llm.on_blocked = record_block
    return on_progress, build_counts, initial_metrics
