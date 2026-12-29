"""端到端：本地假 OpenAI 服务 → n2s eval predict → n2s eval run。

假服务按 Prompt 里出现的片段 ID 回一句固定答案，用来验证整条链路（窗口切分、Prompt
渲染、结构化解析、名字映射、置信度、报告）而不是模型的智能程度。
"""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from typer.testing import CliRunner

from n2s.cli.main import app
from n2s.eval.draft import build_gold
from n2s.ingest import ingest

TEXT = "闰土说：“老爷！”\n“你来了。”母亲说。\n“我来了。”\n他说：“走吧。”\n"

SEGMENT = re.compile(r"^(p_\d{6}\.s\d{2}) \[(引号|叙述)\]")


def _answer(user_text: str) -> dict:
    """根据 Prompt 里的片段行编一个答案：有引号的判对白，引号外的判叙述。"""
    segments = []
    in_unit = False
    for line in user_text.splitlines():
        if line.startswith("需要标注的片段"):
            in_unit = True
            continue
        if not in_unit:
            continue
        match = SEGMENT.match(line)
        if not match:
            continue
        segment_id, kind = match.groups()
        if kind == "叙述":
            segments.append(
                {
                    "segment_id": segment_id,
                    "block_type": "narration",
                    "speaker": None,
                    "self_confidence": 0.9,
                }
            )
        else:
            speaker = "闰土" if "老爷" in line or "走吧" in line else "母亲"
            segments.append(
                {
                    "segment_id": segment_id,
                    "block_type": "dialogue",
                    "speaker": speaker,
                    "self_confidence": 0.9,
                }
            )
    return {"segments": segments}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length))
        user_text = payload["messages"][-1]["content"]
        body = json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(_answer(user_text), ensure_ascii=False),
                        }
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
            ensure_ascii=False,
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def fake_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def isolated_env(monkeypatch, tmp_path):
    """不让开发者本机的 .env 影响测试：切到临时目录并清掉相关变量。"""
    monkeypatch.chdir(tmp_path)
    for name in ("BASE_URL", "API_KEY", "N2S_MODEL", "MODEL", "N2S_ALLOW_REMOTE"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def test_predict_then_evaluate(isolated_env, fake_server) -> None:
    tmp_path = isolated_env
    work = tmp_path / "demo"
    work.mkdir()
    source = work / "story.txt"
    source.write_text(TEXT, encoding="utf-8")
    document = ingest(source)
    (work / "source.txt").write_text(document.text, encoding="utf-8")
    (work / "00_source.json").write_text(document.model_dump_json(indent=2), encoding="utf-8")

    gold = build_gold(document)
    (work / "gold.json").write_text(gold.model_dump_json(indent=2), encoding="utf-8")

    prediction_path = tmp_path / "pred.json"
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "eval",
            "predict",
            str(work / "00_source.json"),
            "--base-url",
            fake_server,
            "--model",
            "fake",
            "--allow-remote",
            "-o",
            str(prediction_path),
            "--window-paragraphs",
            "2",
        ],
        env={"NO_COLOR": "1"},
    )
    assert result.exit_code == 0, result.output
    prediction = json.loads(prediction_path.read_text(encoding="utf-8"))
    assert prediction["endpoint"] == "s4:fake"
    assert prediction["normalized_sha256"] == document.normalized_sha256
    assert len(prediction["segments"]) == len(document.segments)

    report_path = tmp_path / "report.json"
    result = runner.invoke(
        app,
        [
            "eval",
            "run",
            str(work),
            "--predictions",
            str(prediction_path),
            "-o",
            str(report_path),
        ],
        env={"NO_COLOR": "1"},
    )
    assert result.exit_code == 0, result.output
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["alignment"]["missing_segments"] == []
    assert report["alignment"]["unexpected_segments"] == []
    assert report["block_type"]["accuracy"] == 1.0
    assert report_path.with_suffix(".md").exists()


def test_predict_refuses_remote_without_flag(isolated_env) -> None:
    """回环地址自动按本地处理；公网地址必须显式 --allow-remote。"""
    tmp_path = isolated_env
    document_path = tmp_path / "00_source.json"
    document_path.write_text(ingest_text_json(TEXT), encoding="utf-8")
    result = CliRunner().invoke(
        app,
        [
            "eval",
            "predict",
            str(document_path),
            "--base-url",
            "http://api.example.com/v1",
            "--model",
            "fake",
            "--api-key-env",
            "N2S_TEST_KEY",
            "--dry-run",
        ],
        env={"NO_COLOR": "1"},
    )
    # --dry-run 不触发任何请求，先确认它不报错；随后去掉 --dry-run 验证隐私闸门。
    assert result.exit_code == 0
    result = CliRunner().invoke(
        app,
        [
            "eval",
            "predict",
            str(document_path),
            "--base-url",
            "http://api.example.com/v1",
            "--model",
            "fake",
            "--api-key-env",
            "N2S_TEST_KEY",
        ],
        env={"NO_COLOR": "1", "N2S_TEST_KEY": "sk-test"},
    )
    assert result.exit_code == 4
    assert "allow-remote" in result.output


def test_predict_requires_api_key_for_remote(isolated_env) -> None:
    tmp_path = isolated_env
    document_path = tmp_path / "00_source.json"
    document_path.write_text(ingest_text_json(TEXT), encoding="utf-8")
    result = CliRunner().invoke(
        app,
        [
            "eval",
            "predict",
            str(document_path),
            "--base-url",
            "http://api.example.com/v1",
            "--model",
            "fake",
            "--api-key-env",
            "N2S_UNSET_KEY",
            "--allow-remote",
        ],
        env={"NO_COLOR": "1"},
    )
    assert result.exit_code == 3
    assert "N2S_UNSET_KEY" in result.output


def ingest_text_json(text: str) -> str:
    from n2s.ingest import ingest_text

    return ingest_text(text).model_dump_json(indent=2)
