"""本地标注服务（`n2s eval annotate`）。

只监听 127.0.0.1，不对外暴露。页面是单文件 HTML，无构建步骤；所有读写走 JSON 接口。
每次修改立即原子写入 ``gold.json``，浏览器崩溃或误关也不会丢标注。

接口：

- ``GET  /``            标注页面
- ``GET  /api/state``   原文片段、角色、当前标注和规则提示
- ``POST /api/segment`` 更新一个片段的标注
- ``GET  /api/gold``    下载 gold.json
"""

import json
import os
import webbrowser
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from n2s.core.ids import character_id
from n2s.core.models_internal import SourceDocument
from n2s.eval.models import Character, GoldDocument, GoldSegment

STATIC = Path(__file__).parent / "static" / "annotate.html"
VALID_BLOCK_TYPES = {"dialogue", "thought", "narration"}
VALID_EXPLICITNESS = {None, "explicit", "implicit"}


@dataclass
class AnnotationState:
    """服务端持有的全部状态。修改后立即写盘。"""

    work_dir: Path
    document: SourceDocument
    gold: GoldDocument
    hints: dict[str, dict[str, str]]

    @classmethod
    def load(cls, work_dir: Path) -> "AnnotationState":
        document_path = work_dir / "00_source.json"
        if not document_path.exists():
            raise FileNotFoundError(f"{document_path} not found; run `n2s eval draft` first")
        document = SourceDocument.model_validate_json(document_path.read_text(encoding="utf-8"))

        gold_path = work_dir / "gold.json"
        source = gold_path if gold_path.exists() else work_dir / "gold.draft.json"
        if not source.exists():
            raise FileNotFoundError(f"neither gold.json nor gold.draft.json exists in {work_dir}")
        gold = GoldDocument.model_validate_json(source.read_text(encoding="utf-8"))

        hints: dict[str, dict[str, str]] = {}
        for segment in document.segments:
            if segment.kind != "quote":
                continue
            cue = next((cue for cue in segment.attribution_cues if cue.mention_text), None)
            if cue is not None and cue.mention_text:
                hints[segment.id] = {
                    "name": cue.mention_text,
                    "source": cue.mention_source or "",
                }
        return cls(work_dir, document, gold, hints)

    def _name_of(self, speaker_id: str | None) -> str:
        for character in self.gold.characters:
            if character.id == speaker_id:
                return character.names[0] if character.names else character.id
        return ""

    def _characters_payload(self) -> list[dict[str, Any]]:
        return [
            {"id": character.id, "names": character.names} for character in self.gold.characters
        ]

    def payload(self) -> dict[str, Any]:
        labels = {
            segment.segment_id: {
                "block_type": segment.block_type,
                "speaker": segment.speaker,
                "speaker_name": self._name_of(segment.speaker),
                "explicitness": segment.explicitness,
            }
            for segment in self.gold.segments
            if segment.block_type != "narration"
        }
        quotes = [segment for segment in self.document.segments if segment.kind == "quote"]
        labelled = sum(1 for segment in quotes if labels.get(segment.id, {}).get("speaker"))
        return {
            "work_id": self.work_dir.name,
            "segments": [
                {
                    "id": segment.id,
                    "paragraph_id": segment.paragraph_id,
                    "kind": segment.kind,
                    "text": segment.text,
                }
                for segment in self.document.segments
            ],
            "characters": self._characters_payload(),
            "labels": labels,
            "hints": self.hints,
            "counts": {"quotes": len(quotes), "labelled": labelled},
        }

    def _character_for(self, name: str) -> str:
        """按名称查角色；不存在就新建一个（ID 用拼音生成）。"""
        name = name.strip()
        for character in self.gold.characters:
            if name in character.names:
                return character.id
        taken = {character.id for character in self.gold.characters}
        character = Character(id=character_id(name, taken), names=[name])
        self.gold.characters.append(character)
        return character.id

    def set_segment(
        self,
        segment_id: str,
        *,
        block_type: str,
        speaker_name: str,
        explicitness: str | None,
    ) -> dict[str, Any]:
        """更新一个片段并立即保存。参数非法时抛 ``ValueError``。"""
        if block_type not in VALID_BLOCK_TYPES:
            raise ValueError(f"invalid block_type: {block_type!r}")
        if explicitness not in VALID_EXPLICITNESS:
            raise ValueError(f"invalid explicitness: {explicitness!r}")

        speaker = self._character_for(speaker_name) if speaker_name.strip() else None
        if block_type == "narration":
            speaker, explicitness = None, None
        updated = GoldSegment(
            segment_id=segment_id,
            block_type=block_type,  # type: ignore[arg-type]
            speaker=speaker,
            explicitness=explicitness,  # type: ignore[arg-type]
        )
        for index, segment in enumerate(self.gold.segments):
            if segment.segment_id == segment_id:
                self.gold.segments[index] = updated
                break
        else:
            raise KeyError(segment_id)

        self.save()
        return {
            "segment": {
                "block_type": updated.block_type,
                "speaker": updated.speaker,
                "speaker_name": self._name_of(updated.speaker),
                "explicitness": updated.explicitness,
            },
            "characters": self._characters_payload(),
            "counts": self.payload()["counts"],
        }

    def save(self) -> None:
        """原子写入 gold.json：先写临时文件再替换，避免中途崩溃留下半个文件。"""
        target = self.work_dir / "gold.json"
        temporary = target.with_suffix(".json.tmp")
        temporary.write_text(self.gold.model_dump_json(indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, target)


def _make_handler(state: AnnotationState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            """安静模式：标注时不需要每个请求都打印日志。"""

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                self._send(HTTPStatus.OK, STATIC.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self._json(state.payload())
            elif self.path == "/api/gold":
                body = (state.gold.model_dump_json(indent=2) + "\n").encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="gold.json"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            if self.path != "/api/segment":
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                self._json({"error": "invalid json"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                result = state.set_segment(
                    data["segment_id"],
                    block_type=data.get("block_type", "dialogue"),
                    speaker_name=data.get("speaker_name", ""),
                    explicitness=data.get("explicitness"),
                )
            except (KeyError, ValueError) as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
                return
            self._json(result)

    return Handler


def serve(work_dir: Path, port: int = 8765, open_browser: bool = True) -> None:
    """启动标注服务，直到 Ctrl+C。"""
    state = AnnotationState.load(work_dir)
    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(state))
    url = f"http://127.0.0.1:{port}/"
    print(f"annotating {work_dir} at {url} (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
