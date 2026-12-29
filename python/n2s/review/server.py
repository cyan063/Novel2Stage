"""M4 本地审核 HTTP 服务（设计文档 6.10 节）。

- 只监听 ``127.0.0.1``；
- 启动时生成随机 token（可通过 ``X-N2S-Token`` 请求头或 ``?token=`` 传递），
  防止本地其他网页跨站调用；
- 同源挂载 ``/player``、``/api/package``、``/assets/<rel_path>`` 与 ``/api/resolve-save``，
  使三栏审核台右栏内嵌的 ``player.html`` 无需跨端口即可实时预览与热重载。
"""

import json
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from n2s.core.loader import _PackageReader, is_safe_relative_posix_path
from n2s.llm import LLMClient
from n2s.pipeline.runner import Workspace
from n2s.player.runner import SaveSystem
from n2s.player.web import _MIME_BY_EXT, _serialize_pkg, load_player_html
from n2s.review.service import AnchorConflictError, OverrideNotFoundError, ReviewService


def create_review_server(
    workspace_or_dir: Workspace | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    token: str | None = None,
    require_token: bool = True,
    llm: LLMClient | None = None,
) -> tuple[ThreadingHTTPServer, ReviewService]:
    service = ReviewService(workspace_or_dir, token=token, llm=llm)
    review_html_path = Path(__file__).with_name("static") / "review.html"

    class _ReviewHandler(BaseHTTPRequestHandler):
        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _check_auth(self, query_params: dict[str, list[str]]) -> bool:
            if not require_token:
                return True
            header_tok = self.headers.get("X-N2S-Token") or ""
            query_tok = (query_params.get("token") or [""])[0]
            if header_tok == service.token or query_tok == service.token:
                return True
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": "Invalid or missing security token"},
            )
            return False

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(data, dict):
                raise ValueError("Request body must be a JSON object")
            return data

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            route = unquote(parsed.path)
            qs = parse_qs(parsed.query)

            # 1. 静态审核页面与内嵌播放器页面
            if route in ("/", "/index.html"):
                html_text = review_html_path.read_text(encoding="utf-8")
                html_bytes = html_text.replace("__N2S_REVIEW_TOKEN__", service.token).encode(
                    "utf-8"
                )
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
                return

            if route == "/player":
                p_bytes = load_player_html()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(p_bytes)))
                self.end_headers()
                self.wfile.write(p_bytes)
                return

            # 2. 内嵌播放器读取故事包与资产
            if route == "/api/package":
                pkg = service.load_story_package()
                body = _serialize_pkg(pkg)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if route.startswith("/assets/"):
                rel_asset = route.lstrip("/")
                if not is_safe_relative_posix_path(rel_asset):
                    self.send_error(HTTPStatus.FORBIDDEN, "Unsafe asset path")
                    return
                pack_root = service.ws.default_pack_dir
                if not pack_root.exists():
                    self.send_error(HTTPStatus.NOT_FOUND, "Package not built")
                    return
                reader = _PackageReader(pack_root)
                try:
                    if not reader.exists(rel_asset):
                        self.send_error(HTTPStatus.NOT_FOUND, f"Asset not found: {rel_asset}")
                        return
                    data = reader.read_bytes(rel_asset)
                finally:
                    reader.close()
                ext = Path(rel_asset).suffix.lower()
                mime = _MIME_BY_EXT.get(ext, "application/octet-stream")
                try:
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", mime)
                    self.send_header("Cache-Control", "public, max-age=300")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    pass
                return

            # 3. 受 Token 保护的审核 REST API
            if not self._check_auth(qs):
                return

            try:
                if route == "/api/project":
                    self._send_json(HTTPStatus.OK, service.get_project_summary())
                    return

                if route == "/api/source":
                    from_p = (qs.get("from") or [None])[0]
                    to_p = (qs.get("to") or [None])[0]
                    self._send_json(
                        HTTPStatus.OK,
                        service.get_source(from_paragraph=from_p, to_paragraph=to_p),
                    )
                    return

                if route == "/api/entities":
                    self._send_json(HTTPStatus.OK, service.get_entities())
                    return

                if route == "/api/scenes":
                    self._send_json(HTTPStatus.OK, service.list_scenes())
                    return

                if route.startswith("/api/scenes/"):
                    sub = route.removeprefix("/api/scenes/").strip("/")
                    if sub.endswith("/snapshot"):
                        sc_key = sub.removesuffix("/snapshot").strip("/")
                        blk_id = (qs.get("block_id") or [None])[0]
                        seg_id = (qs.get("segment_id") or [None])[0]
                        cross_sc = (qs.get("cross_scene") or ["false"])[0].lower() in (
                            "1",
                            "true",
                            "yes",
                        )
                        self._send_json(
                            HTTPStatus.OK,
                            service.get_stage_snapshot(
                                sc_key,
                                block_id=blk_id,
                                segment_id=seg_id,
                                cross_scene=cross_sc,
                            ),
                        )
                        return
                    self._send_json(HTTPStatus.OK, service.get_scene_detail(sub))
                    return

                if route == "/api/issues":
                    sort_by = (qs.get("sort") or ["severity"])[0]
                    self._send_json(HTTPStatus.OK, {"issues": service.get_issues(sort=sort_by)})
                    return

                if route == "/api/overrides":
                    self._send_json(HTTPStatus.OK, service.get_overrides())
                    return

                if route.startswith("/api/runs/"):
                    run_id = route.removeprefix("/api/runs/").strip("/")
                    self._send_json(HTTPStatus.OK, service.get_run(run_id))
                    return

            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                return
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {route}"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            route = unquote(parsed.path)
            qs = parse_qs(parsed.query)

            if route == "/api/resolve-save":
                try:
                    save_data = self._read_json_body()
                    pkg = service.load_story_package()
                    sc_id, blk_idx, mode = SaveSystem.resolve_resume_position(pkg, save_data)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "scene_id": sc_id,
                            "block_index": blk_idx,
                            "resolution_mode": mode,
                        },
                    )
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            if not self._check_auth(qs):
                return

            try:
                body = self._read_json_body()
                if route == "/api/overrides":
                    auto_rebuild = bool(body.pop("auto_rebuild", True))
                    res = service.add_override(body, auto_rebuild=auto_rebuild)
                    self._send_json(HTTPStatus.CREATED, res)
                    return

                if route == "/api/rebuild":
                    from_stage = body.get("from_stage")
                    to_stage = body.get("to_stage")
                    scenes = body.get("scenes")
                    res = service.rebuild(
                        from_stage=from_stage,
                        to_stage=to_stage,
                        scenes=scenes,
                    )
                    self._send_json(HTTPStatus.OK, res)
                    return

                if route == "/api/play":
                    scene_id_arg = body.get("scene_id") or body.get("scene")
                    res = service.trigger_play(scene_id_arg=scene_id_arg)
                    self._send_json(HTTPStatus.OK, res)
                    return

            except AnchorConflictError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
                return
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                return
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {route}"})

        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            route = unquote(parsed.path)
            qs = parse_qs(parsed.query)

            if not self._check_auth(qs):
                return

            if route.startswith("/api/overrides/"):
                ovr_id = route.removeprefix("/api/overrides/").strip("/")
                auto_rebuild = (qs.get("auto_rebuild") or ["true"])[0].lower() != "false"
                try:
                    res = service.delete_override(ovr_id, auto_rebuild=auto_rebuild)
                    self._send_json(HTTPStatus.OK, res)
                except OverrideNotFoundError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {route}"})

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer((host, port), _ReviewHandler)
    return server, service


def serve_review(
    workspace_or_dir: Workspace | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    llm: LLMClient | None = None,
) -> str:
    server, service = create_review_server(workspace_or_dir, host=host, port=port, llm=llm)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/?token={service.token}"
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return url
