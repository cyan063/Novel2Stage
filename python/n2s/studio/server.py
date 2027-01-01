"""桌面创作工坊本地 HTTP 守护服务（设计文档 6.15 节）。

仅监听 ``127.0.0.1``，强制校验 ``X-N2S-Token``（或 ``?token=``），零新增外部 Web 框架依赖。
"""

import json
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from mimetypes import guess_type
from pathlib import Path
from threading import Lock, Thread
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from pydantic import ValidationError

from n2s.core.models import SPEC_VERSION
from n2s.ingest import IngestError
from n2s.pipeline.runner import load_workspace
from n2s.player.web import create_web_player_server
from n2s.review.service import AnchorConflictError, OverrideNotFoundError, ReviewService
from n2s.studio.budget import BudgetBlocked, LocalOnlyViolation, RemoteNotConfirmed
from n2s.studio.models import (
    ExportStandaloneRequest,
    ImportProjectRequest,
    JobSubmitRequest,
    ReingestRequest,
)
from n2s.studio.service import StudioService


def create_studio_server(
    workspace_root: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    token: str | None = None,
    require_token: bool = True,
    settings_path: Path | None = None,
    plugins_dir: Path | None = None,
    service: StudioService | None = None,
) -> tuple[ThreadingHTTPServer, StudioService]:
    svc = service or StudioService(
        workspace_root,
        settings_path=settings_path,
        plugins_dir=plugins_dir,
        token=token,
    )

    previews: dict[Path, ThreadingHTTPServer] = {}
    preview_lock = Lock()

    def preview_url(pid: str) -> str:
        pack = load_workspace(svc._project_dir(pid)).default_pack_dir
        if not (pack / "manifest.json").is_file():
            raise ValueError("请先生成可玩的故事包")
        with preview_lock:
            if pack not in previews:
                player = create_web_player_server(pack, standalone=True)
                Thread(target=player.serve_forever, args=(0.1,), daemon=True).start()
                previews[pack] = player
            return f"http://127.0.0.1:{previews[pack].server_port}/"

    class _StudioServer(ThreadingHTTPServer):
        def server_close(self) -> None:
            super().server_close()
            with preview_lock:
                for player in previews.values():
                    player.shutdown()
                    player.server_close()
                previews.clear()

    class _StudioHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, status: int, data: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _check_auth(self, query_params: dict[str, list[str]]) -> bool:
            if not require_token:
                return True
            hdr = self.headers.get("X-N2S-Token") or ""
            qry = (query_params.get("token") or [""])[0]
            if hdr == svc.token or qry == svc.token:
                return True
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing security token"})
            return False

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw) if raw.strip() else {}
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qp = parse_qs(parsed.query)
            if not self._check_auth(qp):
                return
            path = parsed.path.rstrip("/") or "/"
            try:
                if path == "/api/studio/health":
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "status": "ok",
                            "version": SPEC_VERSION,
                            "workspace_root": str(svc.workspace_root),
                        },
                    )
                elif path == "/api/studio/export-options":
                    self._send_json(
                        HTTPStatus.OK, {"windows": svc.catalog.player_shell() is not None}
                    )
                elif path == "/api/studio/settings":
                    self._send_json(HTTPStatus.OK, svc.get_settings())
                elif path == "/api/studio/settings/portrait-cases":
                    self._send_json(HTTPStatus.OK, {"cases": svc.portrait_cases.list()})
                elif path.startswith("/api/studio/settings/portrait-cases/"):
                    case_id = path.removeprefix("/api/studio/settings/portrait-cases/")
                    png = svc.portrait_cases.read(case_id)
                    if png is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Portrait case not found"})
                    else:
                        self._send_bytes(HTTPStatus.OK, png, "image/png")
                elif path == "/api/studio/settings/image-sandbox-preview":
                    sb_png = svc.read_image_sandbox_preview()
                    if sb_png is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "No sandbox preview yet"})
                    else:
                        self._send_bytes(HTTPStatus.OK, sb_png, "image/png")
                elif path == "/api/studio/plugins":
                    self._send_json(HTTPStatus.OK, svc.list_plugins())
                elif path == "/api/studio/packs":
                    pack_pid = (qp.get("project_id") or [None])[0]
                    self._send_json(HTTPStatus.OK, svc.list_content_packs(pack_pid))
                elif path == "/api/studio/backends":
                    self._send_json(HTTPStatus.OK, svc.backend_catalog())
                elif path == "/api/studio/libraries":
                    lib_pid = (qp.get("project_id") or [None])[0]
                    self._send_json(HTTPStatus.OK, svc.list_libraries(lib_pid))
                elif path == "/api/studio/libraries/items":
                    page = svc.browse_library_tag(
                        qp.get("library", []),
                        qp.get("tag", [""])[0],
                        qp.get("q", [""])[0],
                        max(0, int(qp.get("offset", ["0"])[0])),
                    )
                    self._send_json(HTTPStatus.OK, page)
                elif path.startswith("/api/studio/libraries/"):
                    key, _, action = path.removeprefix("/api/studio/libraries/").partition("/")
                    library = unquote(key)
                    if action == "items":
                        offset = max(0, int(qp.get("offset", ["0"])[0]))
                        page = svc.browse_library(library, qp.get("q", [""])[0], offset)
                        self._send_json(HTTPStatus.OK, page)
                    elif action == "preview":
                        file = qp.get("file", [""])[0]
                        data = svc.read_library_item(None, library, file)
                        self._send_bytes(
                            HTTPStatus.OK, data, guess_type(file)[0] or "application/octet-stream"
                        )
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown library route"})
                elif path == "/api/studio/budget":
                    pid_q = (qp.get("project_id") or [None])[0]
                    self._send_json(HTTPStatus.OK, svc.get_budget_status(pid_q))
                elif path == "/api/studio/estimate":
                    cap_q = (qp.get("capability") or ["text"])[0]
                    units_q = float((qp.get("units") or ["0"])[0])
                    cached_q = float((qp.get("cached_units") or ["0"])[0])
                    self._send_json(
                        HTTPStatus.OK, svc.estimate_job(cap_q, units_q, cached_units=cached_q)
                    )
                elif path == "/api/studio/projects":
                    self._send_json(HTTPStatus.OK, {"projects": svc.list_projects()})
                elif path == "/api/studio/jobs":
                    pid = (qp.get("project_id") or [None])[0]
                    jobs = [j.model_dump(mode="json") for j in svc.jobs.list_jobs(pid)]
                    self._send_json(HTTPStatus.OK, {"jobs": jobs})
                elif path.startswith("/api/studio/jobs/"):
                    job_id = unquote(path.removeprefix("/api/studio/jobs/"))
                    rec = svc.jobs.get(job_id)
                    if rec is None:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Job not found: {job_id}"})
                    else:
                        self._send_json(HTTPStatus.OK, rec.model_dump(mode="json"))
                elif path.startswith("/api/studio/projects/"):
                    parts = [
                        unquote(p)
                        for p in path.removeprefix("/api/studio/projects/").split("/")
                        if p
                    ]
                    pid = parts[0]
                    if len(parts) == 1:
                        self._send_json(HTTPStatus.OK, svc.get_project(pid))
                    elif parts[1] == "cover" and len(parts) == 2:
                        cov_bytes = svc.read_project_cover(pid)
                        if cov_bytes is None:
                            self._send_json(HTTPStatus.NOT_FOUND, {"error": "No cover"})
                        else:
                            self._send_bytes(HTTPStatus.OK, cov_bytes, "image/png")
                    elif parts[1] == "work" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_work(pid))
                    elif parts[1] == "overview" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_workshop_overview(pid))
                    elif parts[1:] == ["quick-start"]:
                        self._send_json(HTTPStatus.OK, svc.quick_start_plan(pid))
                    elif parts[1] == "inbox" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_inbox(pid))
                    elif parts[1] == "assets" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_assets(pid, include_preview=True))
                    elif parts[1] == "media" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_media(pid))
                    elif parts[1] == "backgrounds" and len(parts) == 3:
                        self._send_json(HTTPStatus.OK, svc.get_background_editor(pid, parts[2]))
                    elif parts[1] == "backgrounds" and (
                        (len(parts) == 4 and parts[3] == "preview")
                        or (len(parts) == 5 and parts[3] == "candidates")
                    ):
                        image = svc.read_background_preview(
                            pid, parts[2], parts[4] if len(parts) == 5 else ""
                        )
                        if image is None:
                            self._send_json(
                                HTTPStatus.NOT_FOUND, {"error": "Preview not available"}
                            )
                        else:
                            content_type = "image/png"
                            if image.startswith(b"\xff\xd8"):
                                content_type = "image/jpeg"
                            elif image[8:12] == b"WEBP":
                                content_type = "image/webp"
                            self._send_bytes(HTTPStatus.OK, image, content_type)
                    elif parts[1:] == ["assets", "style-reference"]:
                        image = svc.catalog.style_preview(pid, qp.get("sha256", [""])[0])
                        if image is None:
                            self._send_json(HTTPStatus.NOT_FOUND, {"error": "请重新选择作品参考图"})
                        else:
                            self._send_bytes(HTTPStatus.OK, image, "image/png")
                    elif parts[1:] == ["assets", "library-items"]:
                        self._send_json(
                            HTTPStatus.OK,
                            svc.list_library_items(
                                pid,
                                qp.get("kind", [""])[0],
                                qp.get("q", [""])[0],
                                max(0, int(qp.get("offset", ["0"])[0])),
                            ),
                        )
                    elif parts[1:] == ["assets", "library-preview"]:
                        file = qp.get("file", [""])[0]
                        data = svc.read_library_item(pid, qp.get("library", [""])[0], file)
                        self._send_bytes(
                            HTTPStatus.OK, data, guess_type(file)[0] or "application/octet-stream"
                        )
                    elif parts[1:] == ["assets", "voice-lines"]:
                        self._send_json(
                            HTTPStatus.OK,
                            svc.list_voice_lines(
                                pid,
                                qp.get("q", [""])[0],
                                max(0, int(qp.get("offset", ["0"])[0])),
                            ),
                        )
                    elif parts[1] == "portraits" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_portraits(pid))
                    elif len(parts) == 5 and parts[1] == "portraits" and parts[3] == "versions":
                        image = svc.get_portrait_version(
                            pid,
                            parts[2],
                            qp.get("variant", ["default"])[0],
                            qp.get("expression", ["neutral"])[0],
                            parts[4],
                        )
                        self._send_bytes(HTTPStatus.OK, image, "image/png")
                    elif parts[1] == "portraits" and len(parts) == 4 and parts[2] == "framing-ref":
                        image = svc.read_portrait_framing_reference(pid, parts[3])
                        if image is None:
                            self._send_json(HTTPStatus.NOT_FOUND, {"error": "构图参考不存在"})
                        else:
                            self._send_bytes(HTTPStatus.OK, image, "image/png")
                    elif parts[1] == "portraits" and len(parts) == 4 and parts[3] == "preview":
                        expr_q = (qp.get("expression") or ["neutral"])[0]
                        var_q = (qp.get("variant") or ["default"])[0]
                        image = svc.read_character_portrait_preview(
                            pid, parts[2], expr_q, variant=var_q, exact=qp.get("exact") == ["1"]
                        )
                        if image is None:
                            self._send_json(
                                HTTPStatus.NOT_FOUND, {"error": "Preview not available"}
                            )
                        else:
                            content_type = "image/png"
                            if image.startswith(b"\xff\xd8"):
                                content_type = "image/jpeg"
                            elif image[8:12] == b"WEBP":
                                content_type = "image/webp"
                            self._send_bytes(HTTPStatus.OK, image, content_type)
                    elif parts[1] == "portraits" and len(parts) == 4 and parts[3] == "scene":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.find_portrait_scene(
                                pid,
                                parts[2],
                                (qp.get("variant") or ["default"])[0],
                                (qp.get("expression") or [""])[0],
                            ),
                        )
                    elif parts[1] == "portraits" and len(parts) == 5 and parts[3] == "candidates":
                        png = svc.read_portrait_candidate(pid, parts[2], parts[4])
                        if png is None:
                            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Candidate not found"})
                        else:
                            self._send_bytes(HTTPStatus.OK, png, "image/png")
                    elif parts[1:] == ["exploration-map"]:
                        self._send_json(
                            HTTPStatus.OK,
                            svc.get_exploration_map(
                                pid, qp.get("candidate", [""])[0], qp.get("area", ["root"])[0]
                            ),
                        )
                    elif parts[1:] == ["exploration-map", "preview"]:
                        png = svc.read_exploration_map(
                            pid, qp.get("candidate", [""])[0], qp.get("area", ["root"])[0]
                        )
                        if png is None:
                            self._send_json(HTTPStatus.NOT_FOUND, {"error": "还没有地图底图"})
                        else:
                            self._send_bytes(HTTPStatus.OK, png, "image/png")
                    elif parts[1] == "publish-checks" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_publish_checks(pid))
                    elif parts[1] == "diagnostics" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_diagnostics(pid))
                    elif parts[1] == "chapters" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_chapters(pid))
                    elif parts[1] == "import-settings" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.projects.import_settings(pid))
                    elif parts[1] == "source" and len(parts) == 2:
                        ch_id = (qp.get("chapter_id") or [None])[0]
                        self._send_json(
                            HTTPStatus.OK, svc.get_project_source_view(pid, chapter_id=ch_id)
                        )
                    elif parts[1] == "entities" and len(parts) == 2:
                        if qp.get("view") == ["workshop"]:
                            scope = qp.get("preview", [""])[0]
                            self._send_json(HTTPStatus.OK, svc.get_workshop_entities(pid, scope))
                        else:
                            self._send_json(HTTPStatus.OK, svc.get_project_entities(pid))
                    elif parts[1] == "overrides" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_project_overrides(pid))
                    elif parts[1] == "scenes" and len(parts) == 2:
                        self._send_json(HTTPStatus.OK, svc.get_project_scenes_overview(pid))
                    elif parts[1] == "scenes" and len(parts) == 4 and parts[3] == "snapshot":
                        seg_id = (qp.get("segment_id") or [None])[0]
                        blk_id = (qp.get("block_id") or [None])[0]
                        self._send_json(
                            HTTPStatus.OK,
                            svc.get_project_scene_snapshot(
                                pid, parts[2], segment_id=seg_id, block_id=blk_id
                            ),
                        )
                    elif parts[1] == "scenes" and len(parts) == 3:
                        rsvc = ReviewService(
                            svc._project_dir(pid), token=svc.token, auto_init=False
                        )
                        self._send_json(HTTPStatus.OK, rsvc.get_scene_detail(parts[2]))
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown project route"})
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            if not self._check_auth(parse_qs(parsed.query)):
                return
            path = parsed.path.rstrip("/")
            try:
                body = self._read_json_body()
                if path == "/api/studio/settings":
                    self._send_json(HTTPStatus.OK, svc.update_settings(body))
                elif path.startswith("/api/studio/projects/") and path.endswith("/work"):
                    wpid = unquote(path.removeprefix("/api/studio/projects/").split("/")[0])
                    self._send_json(HTTPStatus.OK, svc.update_work(wpid, body))
                elif path.startswith("/api/studio/projects/"):
                    parts_put = [
                        unquote(p)
                        for p in path.removeprefix("/api/studio/projects/").split("/")
                        if p
                    ]
                    if len(parts_put) == 1:
                        self._send_json(HTTPStatus.OK, svc.update_project_meta(parts_put[0], body))
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except (ValidationError, ValueError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if not self._check_auth(parse_qs(parsed.query)):
                return
            path = parsed.path.rstrip("/")
            try:
                body = self._read_json_body()
                if path.startswith("/api/studio/jobs/"):
                    job_id, _, action = path.removeprefix("/api/studio/jobs/").partition("/")
                    job = svc.jobs.control(unquote(job_id), action)
                    self._send_json(HTTPStatus.OK, job.model_dump(mode="json"))
                elif path == "/api/studio/settings/test-llm":
                    self._send_json(HTTPStatus.OK, svc.test_llm_connection(body or None))
                elif path == "/api/studio/settings/list-models":
                    self._send_json(HTTPStatus.OK, svc.list_remote_models(body or None))
                elif path == "/api/studio/settings/list-image-models":
                    self._send_json(HTTPStatus.OK, svc.list_remote_image_models(body or None))
                elif path == "/api/studio/settings/sync-image-from-text":
                    self._send_json(HTTPStatus.OK, svc.sync_image_backend_from_text(body or None))
                elif path == "/api/studio/settings/test-image-render":
                    if body.get("async") is True:
                        job = svc.submit_image_sandbox_test(body)
                        self._send_json(HTTPStatus.ACCEPTED, job.model_dump(mode="json"))
                    else:
                        self._send_json(HTTPStatus.OK, svc.run_image_sandbox_test(body or None))
                elif path.startswith("/api/studio/settings/test/"):
                    cap = unquote(path.removeprefix("/api/studio/settings/test/"))
                    self._send_json(HTTPStatus.OK, svc.test_backend(cap, body or None))
                elif path == "/api/studio/libraries/preview":
                    self._send_json(
                        HTTPStatus.OK, svc.preview_library_import(str(body.get("source_dir", "")))
                    )
                elif path == "/api/studio/libraries/import":
                    self._send_json(HTTPStatus.CREATED, svc.import_library_dir(body))
                elif path == "/api/studio/libraries/enabled":
                    self._send_json(
                        HTTPStatus.OK,
                        svc.set_libraries_enabled(body.get("libraries", []), body.get("enabled")),
                    )
                elif path.startswith("/api/studio/libraries/") and path.endswith("/enabled"):
                    lib_id = unquote(path.removeprefix("/api/studio/libraries/").split("/")[0])
                    self._send_json(
                        HTTPStatus.OK,
                        svc.set_library_enabled(lib_id, bool(body.get("enabled", True))),
                    )
                elif path == "/api/studio/settings/confirm-remote":
                    self._send_json(
                        HTTPStatus.OK,
                        svc.confirm_remote(
                            str(body.get("capability", "")),
                            str(body.get("backend", "")),
                            body.get("confirmed", True) is True,
                            body.get("values"),
                        ),
                    )
                elif path == "/api/studio/projects/import-preview":
                    req = ImportProjectRequest.model_validate(body)
                    self._send_json(HTTPStatus.OK, svc.projects.preview_import(req))
                elif path == "/api/studio/projects/import":
                    req = ImportProjectRequest.model_validate(body)
                    if body.get("async") is True:
                        job = svc.submit_import(req)
                        self._send_json(HTTPStatus.ACCEPTED, job.model_dump(mode="json"))
                    else:
                        self._send_json(HTTPStatus.CREATED, svc.import_project(req))
                elif path.startswith("/api/studio/projects/"):
                    parts = [
                        unquote(p)
                        for p in path.removeprefix("/api/studio/projects/").split("/")
                        if p
                    ]
                    pid = parts[0]
                    if len(parts) == 2 and parts[1] == "import-settings":
                        self._send_json(HTTPStatus.OK, svc.projects.save_import_settings(pid, body))
                    elif len(parts) == 2 and parts[1] == "reingest":
                        rreq = ReingestRequest.model_validate(body)
                        self._send_json(HTTPStatus.OK, svc.reingest_project(pid, rreq))
                    elif len(parts) == 2 and parts[1] == "jobs":
                        jreq = JobSubmitRequest.model_validate(body)
                        rec = svc.submit_job(pid, jreq)
                        self._send_json(HTTPStatus.ACCEPTED, rec.model_dump(mode="json"))
                    elif len(parts) == 2 and parts[1] == "overrides":
                        self._send_json(HTTPStatus.OK, svc.add_project_override(pid, body))
                    elif len(parts) == 3 and parts[1] == "assets" and parts[2] == "libraries":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.set_asset_plan_libraries(
                                pid, [str(x) for x in body.get("libraries", [])]
                            ),
                        )
                    elif parts[1:] == ["assets", "library-select"]:
                        self._send_json(HTTPStatus.OK, svc.select_library_item(pid, body))
                    elif len(parts) == 3 and parts[1] == "assets" and parts[2] == "packs":
                        self._send_json(HTTPStatus.OK, svc.set_asset_plan_content(pid, body))
                    elif len(parts) == 3 and parts[1] == "assets" and parts[2] == "preset":
                        self._send_json(
                            HTTPStatus.OK, svc.apply_preset(pid, str(body.get("preset", "")))
                        )
                    elif len(parts) == 3 and parts[1] == "assets" and parts[2] == "estimate":
                        self._send_json(
                            HTTPStatus.OK, svc.estimate_assets(pid, int(body.get("units", 0)))
                        )
                    elif parts[1:] == ["assets", "masters"]:
                        arec = svc.generate_masters(pid, body)
                        self._send_json(HTTPStatus.ACCEPTED, arec.model_dump(mode="json"))
                    elif len(parts) == 3 and parts[1] == "assets" and parts[2] == "generate":
                        arec = svc.generate_assets(
                            pid,
                            str(body.get("character", "")),
                            expressions=[str(e) for e in body.get("expressions", [])],
                            fill_gaps=bool(body.get("fill_gaps", False)),
                            overwrite=bool(body.get("overwrite", False)),
                            variant=str(body.get("variant") or "default"),
                            custom_prompt=str(body.get("prompt") or ""),
                        )
                        self._send_json(HTTPStatus.ACCEPTED, arec.model_dump(mode="json"))
                    elif len(parts) == 3 and parts[1] == "assets" and parts[2] == "rebuild":
                        rrec = svc.rebuild_assets(
                            pid,
                            scope=body.get("asset_scope", "all"),
                            target=body.get("asset_target", ""),
                            rematch=body.get("rematch", False),
                        )
                        self._send_json(HTTPStatus.ACCEPTED, rrec.model_dump(mode="json"))
                    elif parts[1:] == ["exploration-map", "window"]:
                        self._send_json(HTTPStatus.OK, svc.save_exploration_window(pid, body))
                    elif parts[1:] == ["exploration-map", "areas"]:
                        self._send_json(HTTPStatus.OK, svc.create_exploration_area(pid, body))
                    elif parts[1:] == ["exploration-map", "organize"]:
                        self._send_json(HTTPStatus.OK, svc.organize_exploration_map(pid, body))
                    elif parts[1:] == ["exploration-map", "generate"]:
                        record = svc.generate_exploration_map(pid, body)
                        self._send_json(HTTPStatus.ACCEPTED, record.model_dump(mode="json"))
                    elif parts[1:] == ["exploration-map", "layout"]:
                        positions = body.get("positions")
                        if not isinstance(positions, dict):
                            raise ValueError("需要按地点提供坐标")
                        self._send_json(
                            HTTPStatus.OK,
                            svc.save_exploration_map_layout(
                                pid,
                                str(body.get("sha256", "")),
                                positions,
                                str(body.get("candidate") or ""),
                                replace_positions=body.get("replace_positions") is True,
                                area_id=str(body.get("area") or "root"),
                            ),
                        )
                    elif parts[1:] == ["quick-start"]:
                        ids = body.get("chapter_ids")
                        if not isinstance(ids, list) or not ids:
                            raise ValueError("请选择已加入作品的章节")
                        self._send_json(HTTPStatus.OK, svc.quick_start_plan(pid, chapter_ids=ids))
                    elif parts[1:] == ["assets", "illustrations"]:
                        locations = body.get("locations")
                        quote = body.get("quote")
                        if (
                            not isinstance(locations, list)
                            or not isinstance(quote, dict)
                            or not all(isinstance(k, str) for k in locations)
                        ):
                            raise ValueError("缺少素材制作计划")
                        record = svc.backgrounds.make_background_candidates(
                            pid,
                            locations[0] if len(locations) == 1 else locations,
                            production=quote,
                        )
                        self._send_json(HTTPStatus.ACCEPTED, record.model_dump(mode="json"))
                    elif parts[1:] == ["backgrounds", "candidates"]:
                        locations = body.get("locations")
                        if not isinstance(locations, list):
                            raise ValueError("需要提供背景地点列表")
                        record = svc.make_background_candidates(pid, locations)
                        self._send_json(HTTPStatus.ACCEPTED, record.model_dump(mode="json"))
                    elif len(parts) == 4 and parts[1] == "backgrounds" and parts[3] == "candidates":
                        record = svc.make_background_candidates(
                            pid,
                            parts[2],
                            count=int(body.get("count", 2)),
                            description=str(body["description"]) if "description" in body else None,
                            style=str(body["style"]) if "style" in body else None,
                            use_reference=body.get("use_reference") is not False,
                            reference_choice=body.get("reference"),
                        )
                        self._send_json(HTTPStatus.ACCEPTED, record.model_dump(mode="json"))
                    elif len(parts) == 4 and parts[1] == "backgrounds" and parts[3] == "adopt":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.adopt_background(pid, parts[2], str(body.get("candidate_id", ""))),
                        )
                    elif len(parts) == 4 and parts[1] == "backgrounds" and parts[3] == "reference":
                        self._send_json(
                            HTTPStatus.OK, svc.choose_background_reference(pid, parts[2])
                        )
                    elif len(parts) == 4 and parts[1] == "portraits" and parts[3] == "outfits":
                        self._send_json(HTTPStatus.OK, svc.change_outfit(pid, parts[2], body))
                    elif len(parts) == 4 and parts[1] == "portraits" and parts[3] == "search":
                        job = svc.search_portrait_candidates(pid, parts[2], body)
                        self._send_json(HTTPStatus.ACCEPTED, job.model_dump(mode="json"))
                    elif len(parts) == 4 and parts[1] == "portraits" and parts[3] == "candidates":
                        raw_h = body.get("height_cm")
                        result = svc.make_portrait_candidates(
                            pid,
                            parts[2],
                            count=int(body.get("count", 4)),
                            round_index=int(body.get("round", 0)),
                            variant=str(body.get("variant") or "default"),
                            custom_prompt=str(body.get("prompt") or ""),
                            height_cm=int(raw_h) if isinstance(raw_h, (int, float)) else None,
                            model_override=str(body.get("model_override") or ""),
                            style_override=str(body.get("style_override") or ""),
                            reference_choice=body.get("reference"),
                            expression=str(body.get("expression") or "neutral"),
                            enqueue=body.get("async") is True,
                        )
                        if isinstance(result, dict):
                            self._send_json(HTTPStatus.OK, result)
                        else:
                            self._send_json(HTTPStatus.ACCEPTED, result.model_dump(mode="json"))
                    elif len(parts) == 4 and parts[1] == "portraits" and parts[3] == "stature":
                        raw_h2 = body.get("height_cm")
                        self._send_json(
                            HTTPStatus.OK,
                            svc.set_character_height_cm(
                                pid,
                                parts[2],
                                int(raw_h2) if isinstance(raw_h2, (int, float)) else None,
                            ),
                        )
                    elif len(parts) == 4 and parts[1] == "portraits" and parts[3] == "adopt":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.adopt_portrait_candidate(
                                pid,
                                parts[2],
                                str(body.get("candidate_id", "")),
                                variant=str(body["variant"]) if "variant" in body else None,
                                expression=str(body["expression"])
                                if "expression" in body
                                else None,
                                calibration=body.get("calibration"),
                                portrait_sha256=str(body.get("portrait_sha256") or ""),
                            ),
                        )
                    elif len(parts) == 4 and parts[1] == "portraits" and parts[3] == "facing":
                        self._send_json(
                            HTTPStatus.OK, svc.portraits.set_portrait_facing(pid, parts[2], body)
                        )
                    elif len(parts) == 4 and parts[1] == "portraits" and parts[3] == "versions":
                        self._send_json(
                            HTTPStatus.OK, svc.select_portrait_version(pid, parts[2], body)
                        )
                    elif len(parts) == 4 and parts[1] == "portraits" and parts[3] == "framing-ref":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.save_portrait_framing_reference(
                                pid,
                                parts[2],
                                str(body.get("variant", "")),
                                body.get("marks"),
                                str(body.get("portrait_sha256", "")),
                            ),
                        )
                    elif (
                        len(parts) == 4
                        and parts[1] == "portraits"
                        and parts[3] == "framing-preview"
                    ):
                        self._send_json(
                            HTTPStatus.OK, svc.review_portrait_framing(pid, parts[2], body)
                        )
                    elif len(parts) == 4 and parts[1] == "portraits" and parts[3] == "prompt":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.save_portrait_prompt(
                                pid,
                                parts[2],
                                str(body.get("key", "neutral")),
                                str(body.get("prompt", "")),
                            ),
                        )
                    elif len(parts) == 4 and parts[1] == "portraits" and parts[3] == "importance":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.set_character_importance(
                                pid, parts[2], str(body.get("importance", ""))
                            ),
                        )
                    elif len(parts) == 2 and parts[1] == "chapters":
                        indices = [int(i) for i in body.get("chapter_indices", [])]
                        cumulative = bool(body.get("cumulative", False))
                        force = bool(body.get("force", False))
                        if body.get("estimate_only"):
                            self._send_json(
                                HTTPStatus.OK,
                                svc.estimate_chapters(
                                    pid, indices, cumulative=cumulative, force=force
                                ),
                            )
                        else:
                            grec = svc.generate_chapters(
                                pid,
                                indices,
                                offline=bool(body.get("offline", False)),
                                force=force,
                                cumulative=cumulative,
                                reuse_preview_only=bool(body.get("reuse_preview_only", False)),
                                quick_trial=bool(body.get("quick_trial", False)),
                            )
                            self._send_json(HTTPStatus.ACCEPTED, grec.model_dump(mode="json"))
                    elif len(parts) == 4 and parts[1] == "inbox" and parts[3] == "resolve":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.resolve_inbox_item(pid, parts[2], str(body.get("action", ""))),
                        )
                    elif len(parts) == 2 and parts[1] == "cover":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.set_project_cover(pid, str(body.get("source_path", ""))),
                        )
                    elif len(parts) == 2 and parts[1] == "web-preview":
                        self._send_json(HTTPStatus.OK, {"url": preview_url(pid)})
                    elif len(parts) == 2 and parts[1] == "export":
                        ereq = ExportStandaloneRequest.model_validate(body)
                        self._send_json(HTTPStatus.OK, svc.export_standalone(pid, ereq))
                    else:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except BudgetBlocked as exc:
                self._send_json(
                    HTTPStatus.PAYMENT_REQUIRED,
                    {
                        "error": str(exc),
                        "error_type": "BudgetBlocked",
                        "scope": exc.scope,
                        "limit": exc.limit,
                        "projected": round(exc.projected, 4),
                    },
                )
            except RemoteNotConfirmed as exc:
                self._send_json(
                    HTTPStatus.CONFLICT,
                    {
                        "error": str(exc),
                        "error_type": "RemoteNotConfirmed",
                        "capability": exc.capability,
                        "backend": exc.backend_id,
                    },
                )
            except LocalOnlyViolation as exc:
                self._send_json(
                    HTTPStatus.FORBIDDEN, {"error": str(exc), "error_type": "LocalOnlyViolation"}
                )
            except (ValidationError, ValueError, IngestError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except AnchorConflictError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            if not self._check_auth(parse_qs(parsed.query)):
                return
            path = parsed.path.rstrip("/")
            try:
                if path.startswith("/api/studio/libraries/"):
                    lib_id = unquote(path.removeprefix("/api/studio/libraries/"))
                    self._send_json(HTTPStatus.OK, svc.remove_library(lib_id))
                    return
                if path.startswith("/api/studio/projects/"):
                    parts = [
                        unquote(p)
                        for p in path.removeprefix("/api/studio/projects/").split("/")
                        if p
                    ]
                    if len(parts) == 1:
                        self._send_json(HTTPStatus.OK, svc.delete_project(parts[0]))
                        return
                    if len(parts) == 3 and parts[1] == "overrides":
                        self._send_json(
                            HTTPStatus.OK, svc.delete_project_override(parts[0], parts[2])
                        )
                        return
                    if len(parts) == 5 and parts[1] == "portraits" and parts[3] == "candidates":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.delete_portrait_candidate(parts[0], parts[2], parts[4]),
                        )
                        return
                    if len(parts) == 5 and parts[1] == "backgrounds" and parts[3] == "candidates":
                        self._send_json(
                            HTTPStatus.OK,
                            svc.delete_background_candidate(parts[0], parts[2], parts[4]),
                        )
                        return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except (OverrideNotFoundError, KeyError) as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    server = _StudioServer((host, port), _StudioHandler)
    return server, svc


def serve_studio(
    workspace_root: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    plugins_dir: Path | None = None,
    settings_path: Path | None = None,
    handshake_file: Path | None = None,
    owner_pid: int | None = None,
) -> None:
    server, svc = create_studio_server(
        workspace_root,
        host=host,
        port=port,
        plugins_dir=plugins_dir,
        settings_path=settings_path,
    )
    actual_port = server.server_address[1]
    handshake = {
        "event": "studio_ready",
        "host": host,
        "port": actual_port,
        "url": f"http://{host}:{actual_port}",
        "token": svc.token,
    }
    if handshake_file is not None:
        handshake_file.parent.mkdir(parents=True, exist_ok=True)
        handshake_file.write_text(json.dumps(handshake, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(handshake, ensure_ascii=False), flush=True)
    try:
        if os.name == "nt" and owner_pid is not None:
            import _winapi

            # The venv launcher can be our direct parent. Watch Godot's handle even after a crash.
            owner = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, owner_pid)
            try:
                server.timeout = 0.5
                while _winapi.WaitForSingleObject(owner, 0) == _winapi.WAIT_TIMEOUT:
                    server.handle_request()
            finally:
                _winapi.CloseHandle(owner)
        else:
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        svc.close()
