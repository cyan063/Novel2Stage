import json
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from n2s.eval.annotate import AnnotationState, _make_handler
from n2s.eval.draft import build_gold
from n2s.eval.models import GoldDocument
from n2s.ingest import ingest_text


@pytest.fixture
def server(tmp_path):
    work = tmp_path / "demo"
    work.mkdir()
    document = ingest_text("他说：“好。”\n“嗯。”闰土说。")
    (work / "00_source.json").write_text(document.model_dump_json(indent=2), encoding="utf-8")
    (work / "gold.draft.json").write_text(
        build_gold(document).model_dump_json(indent=2), encoding="utf-8"
    )
    state = AnnotationState.load(work)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", work
    finally:
        httpd.shutdown()
        httpd.server_close()


def _post(base: str, payload: dict) -> dict:
    request = Request(
        base + "/api/segment",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request) as response:
        return json.load(response)


def test_state_lists_quotes_and_hints(server) -> None:
    base, _ = server
    with urlopen(base + "/api/state") as response:
        state = json.load(response)
    assert state["work_id"] == "demo"
    assert state["counts"]["quotes"] == 2
    hints = [hint["name"] for hint in state["hints"].values()]
    assert "他" in hints


def test_post_updates_and_saves_gold(server) -> None:
    base, work = server
    quote = "p_000001.s02"
    with urlopen(base + "/api/state") as response:
        before = json.load(response)["counts"]["labelled"]
    result = _post(
        base,
        {
            "segment_id": quote,
            "block_type": "dialogue",
            "speaker_name": "孔乙己",
            "explicitness": "explicit",
        },
    )
    assert result["segment"]["speaker"] == "char_kongyiji"
    assert result["segment"]["speaker_name"] == "孔乙己"
    assert result["counts"]["labelled"] == before + 1

    saved = GoldDocument.model_validate_json((work / "gold.json").read_text(encoding="utf-8"))
    labelled = next(item for item in saved.segments if item.segment_id == quote)
    assert (labelled.speaker, labelled.explicitness) == ("char_kongyiji", "explicit")

    # 再次提交同一名字不会重复建角色。
    _post(
        base,
        {
            "segment_id": "p_000002.s01",
            "block_type": "dialogue",
            "speaker_name": "孔乙己",
            "explicitness": "implicit",
        },
    )
    with urlopen(base + "/api/state") as response:
        state = json.load(response)
    assert [character["id"] for character in state["characters"]].count("char_kongyiji") == 1


def test_narration_clears_speaker(server) -> None:
    base, _ = server
    result = _post(
        base,
        {
            "segment_id": "p_000001.s02",
            "block_type": "narration",
            "speaker_name": "孔乙己",
            "explicitness": "explicit",
        },
    )
    assert result["segment"]["speaker"] is None
    assert result["segment"]["explicitness"] is None


def test_invalid_payload_is_rejected(server) -> None:
    base, _ = server
    with pytest.raises(HTTPError) as error:
        _post(base, {"segment_id": "p_000001.s02", "block_type": "singing"})
    assert error.value.code == 400
    with pytest.raises(HTTPError) as error:
        _post(base, {"segment_id": "p_999999.s01", "block_type": "dialogue"})
    assert error.value.code == 400


def test_page_and_gold_download(server) -> None:
    base, _ = server
    with urlopen(base + "/") as response:
        page = response.read().decode("utf-8")
    assert "<html" in page and "/api/state" in page
    with urlopen(base + "/api/gold") as response:
        assert response.headers["Content-Disposition"].startswith("attachment")
        assert json.load(response)["segments"]
