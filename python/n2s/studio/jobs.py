"""桌面创作工坊后台异步任务执行器（设计文档 6.15 节）。"""

import queue
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from n2s.pipeline.runner import STAGE_ORDER, resolve_stage_index
from n2s.studio.image_gen import ImageGenError
from n2s.studio.models import JobKind, JobRecord

JOB_STAGE_RANGES: dict[str, tuple[str, str]] = {
    "extract_characters": ("s1_entities", "s2_merge"),
    "build_story": ("s3_scenes", "s9_validate"),
    "rebuild_assets": ("s7_assets", "s9_validate"),
    "apply_exploration": ("s8_assemble", "s9_validate"),
    "full_build": ("s0_ingest", "s9_validate"),
}

STAGE_CN_NAMES: dict[str, str] = {
    "s0_ingest": "读取并分章",
    "s1_entities": "认识人物与地点",
    "s2_merge": "归并称谓与人设",
    "s3_scenes": "划分幕次与时空",
    "s4_annotate": "理解说话人与情绪",
    "exploration": "编排探索入口与人物对话",
    "s5_staging": "安排站位与走位",
    "s6_direction": "设计视听与转场",
    "s7_assets": "更新故事包素材",
    "s8_assemble": "合成可玩的故事包",
    "s9_validate": "检查故事包",
}


class StudioJobRunner:
    """单工作线程 FIFO 队列执行器，串行调度耗时 LLM 阶段并实时更新进度快照。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._control = threading.Condition(self._lock)
        self._jobs: dict[str, JobRecord] = {}
        self._done_events: dict[str, threading.Event] = {}
        self._queue: queue.Queue[
            tuple[str, Callable[[Callable[[dict[str, Any]], None]], dict[str, Any]]] | None
        ] = queue.Queue()
        self._worker = threading.Thread(
            target=self._run_loop, name="n2s-studio-worker", daemon=True
        )
        self._worker.start()

    def submit(
        self,
        project_id: str,
        kind: JobKind,
        task_fn: Callable[[Callable[[dict[str, Any]], None]], dict[str, Any]],
    ) -> JobRecord:
        job_id = f"job_{datetime.now(UTC).strftime('%H%M%S')}_{secrets.token_hex(4)}"
        rec = JobRecord(job_id=job_id, project_id=project_id, kind=kind)
        ev = threading.Event()
        with self._lock:
            self._jobs[job_id] = rec
            self._done_events[job_id] = ev
        self._queue.put((job_id, task_fn))
        return rec.model_copy(deep=True)

    def control(self, job_id: str, action: str) -> JobRecord:
        """Cooperate with the build at stage and request boundaries."""
        with self._control:
            job = self._jobs.get(job_id)
            if job is None or job.kind not in JOB_STAGE_RANGES:
                raise ValueError("找不到对应的生成任务")
            if job.status not in ("queued", "running") or job.cancel_requested:
                raise ValueError("任务已结束或正在取消")
            if action not in ("pause", "resume", "cancel"):
                raise ValueError("无效的任务操作")
            job.paused = action == "pause"
            job.cancel_requested = action == "cancel"
            self._control.notify_all()
            return job.model_copy(deep=True)

    def get(self, job_id: str) -> JobRecord | None:
        with self._lock:
            rec = self._jobs.get(job_id)
            return rec.model_copy(deep=True) if rec is not None else None

    def active_job_for_project(self, project_id: str) -> JobRecord | None:
        with self._lock:
            for r in reversed(list(self._jobs.values())):
                if r.project_id == project_id and r.status in ("queued", "running"):
                    return r.model_copy(deep=True)
        return None

    def list_jobs(self, project_id: str | None = None) -> list[JobRecord]:
        with self._lock:
            items = [
                r.model_copy(deep=True)
                for r in self._jobs.values()
                if project_id is None or r.project_id == project_id
            ]
        return list(reversed(items))

    def wait(self, job_id: str, timeout: float = 30.0) -> JobRecord | None:
        with self._lock:
            ev = self._done_events.get(job_id)
        if ev is not None:
            ev.wait(timeout=timeout)
        return self.get(job_id)

    def shutdown(self, timeout: float = 2.0) -> None:
        with self._control:
            for job in self._jobs.values():
                if job.status in ("queued", "running"):
                    job.paused = False
                    job.cancel_requested = True
            self._control.notify_all()
        self._queue.put(None)
        self._worker.join(timeout=timeout)

    def _run_loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                break
            job_id, task_fn = item
            self._execute_one(job_id, task_fn)
            self._queue.task_done()

    def _execute_one(
        self,
        job_id: str,
        task_fn: Callable[[Callable[[dict[str, Any]], None]], dict[str, Any]],
    ) -> None:
        t0 = time.monotonic()
        with self._lock:
            rec = self._jobs[job_id]
            rec.status = "running"
            rec.started_at = datetime.now(UTC).isoformat()
            job_kind = rec.kind
        expected_stages: list[str] = []
        if job_kind == "rebuild_assets":
            expected_stages = list(JOB_STAGE_RANGES[job_kind])
        elif job_kind in JOB_STAGE_RANGES:
            start_st, end_st = JOB_STAGE_RANGES[job_kind]
            idx_start = resolve_stage_index(start_st, default=0)
            idx_end = resolve_stage_index(end_st, default=len(STAGE_ORDER) - 1)
            expected_stages = list(STAGE_ORDER[idx_start : idx_end + 1])
        total = max(1, len(expected_stages))

        def _append_log(cur: JobRecord, line: str) -> None:
            if not line:
                return
            ts = datetime.now().strftime("%H:%M:%S")
            entry = f"[{ts}] {line}"
            if not cur.logs or cur.logs[-1] != entry:
                cur.logs.append(entry)
                if len(cur.logs) > 200:
                    cur.logs = cur.logs[-200:]

        def _on_progress(event: dict[str, Any]) -> None:
            stage = str(event.get("stage", ""))
            st_status = str(event.get("status", ""))
            stage_cn = STAGE_CN_NAMES.get(stage, stage or "处理中")
            with self._lock:
                cur = self._jobs[job_id]
                if receipt := event.get("image_receipt"):
                    cur.summary.update(receipt=receipt, spent=receipt["amount"])
                    cur.cost_cny = round(cur.cost_cny + receipt["amount"], 6)
                    return
                if st_status in ("checkpoint", "running"):
                    self._control.wait_for(lambda: not cur.paused)
                    if cur.cancel_requested:
                        raise InterruptedError("生成已取消，已完成的请求可在下次生成时复用。")
                if event.get("generation"):
                    cur.generation.update(event["generation"])
                if st_status == "text_receipt":
                    cur.cost_cny = round(event["cost_cny"], 6)
                    cur.summary["generation"] = cur.generation.copy()
                    return
                cur.elapsed_s = round(time.monotonic() - t0, 1)
                if stage:
                    cur.current_stage = stage
                finished = st_status in ("completed", "cached")
                if "stage_progress" in event:
                    cur.generation["stage_detail"] = event["detail"]
                elif st_status == "running" or finished:
                    cur.generation.pop("stage_detail", None)
                if "progress" in event:
                    cur.progress = round(min(0.99, max(0.0, float(event["progress"]))), 3)
                elif stage in expected_stages and (
                    finished or st_status in ("running", "progress")
                ):
                    pos = expected_stages.index(stage)
                    within = 1.0 if finished else event.get("stage_progress", 0.0)
                    build_fraction = (pos + within) / total
                    ranges = event.get("range_count", 1)
                    fraction = (event.get("range_index", 0) + build_fraction) / ranges
                    cur.progress = round(min(0.99, max(cur.progress, fraction)), 3)
                if event.get("log"):
                    _append_log(cur, str(event["log"]))
                elif st_status == "running" and stage:
                    step_info = (
                        f"（阶段 {expected_stages.index(stage) + 1}/{total}）"
                        if stage in expected_stages
                        else ""
                    )
                    _append_log(cur, f"▶ 正在执行：{stage_cn}{step_info}…")
                if finished:
                    if stage and stage not in cur.stages_completed:
                        cur.stages_completed.append(stage)
                    cur.cost_cny = round(cur.cost_cny + float(event.get("cost_cny", 0.0)), 6)
                    dur_ms = int(event.get("duration_ms", 0))
                    detail = str(event.get("detail", "")).strip()
                    tag = (
                        "⚡ 缓存复用"
                        if st_status == "cached"
                        else f"✓ 完成（{dur_ms / 1000.0:.1f}s）"
                    )
                    _append_log(
                        cur,
                        f"{tag}：{stage_cn}" + (f" — {detail}" if detail else ""),
                    )
                if "progress_indeterminate" in event:
                    cur.progress_indeterminate = bool(event["progress_indeterminate"])

        try:
            _on_progress({"status": "checkpoint"})
            summary = task_fn(_on_progress)
            with self._lock:
                rec = self._jobs[job_id]
                rec.elapsed_s = round(time.monotonic() - t0, 1)
                rec.status = "succeeded"
                rec.progress = 1.0
                rec.progress_indeterminate = False
                rec.summary = summary
                if rec.generation:
                    rec.summary["generation"] = rec.generation.copy()
                    if rec.generation.get("unsupported_controls") or rec.generation.get(
                        "output_limit_overruns"
                    ):
                        _append_log(rec, "网关未完全执行输出限制，请核对本次推理用量。")
                rec.finished_at = datetime.now(UTC).isoformat()
                _append_log(rec, f"★ 全部任务已完成（总耗时 {rec.elapsed_s:.1f}s）")
        except Exception as exc:
            with self._lock:
                rec = self._jobs[job_id]
                rec.elapsed_s = round(time.monotonic() - t0, 1)
                rec.status = (
                    "cancelled"
                    if rec.cancel_requested and isinstance(exc, InterruptedError)
                    else "failed"
                )
                rec.progress_indeterminate = False
                rec.error = (
                    str(exc) if isinstance(exc, ImageGenError) else f"{type(exc).__name__}: {exc}"
                )
                rec.error_type = exc.kind if isinstance(exc, ImageGenError) else type(exc).__name__
                rec.finished_at = datetime.now(UTC).isoformat()
                if rec.status == "cancelled":
                    _append_log(rec, "已取消生成。再次生成时可复用已保存的请求。")
                else:
                    _append_log(rec, f"✖ 任务失败：{rec.error}")
        finally:
            with self._lock:
                ev = self._done_events.get(job_id)
            if ev is not None:
                ev.set()
