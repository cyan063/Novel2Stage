"""Diagnostics must distinguish naming ambiguity, a wrong speaker and an abstention."""

import json
import sys
from pathlib import Path

import pytest

from n2s.ingest import ingest_text


@pytest.fixture
def quality(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "eval/tools"))
    import cast_quality
    import quote_probe

    return cast_quality, quote_probe


def test_speaking_roles_exclude_extras_and_identify_both_directions(quality):
    cast, _ = quality
    report = cast.identities(
        {"a": {"A", "a"}, "b": {"B"}, "c": {"C"}, "d": {"D"}, "e": {"E"}},
        {"one": {"A"}, "two": {"a"}, "three": {"B", "C"}, "four": {"D"}, "extra": {"F"}},
    )
    assert report["multiple"] == ["a"]
    assert report["shared"] == {"three": ["b", "c"]}
    assert report["missing"] == ["e"]
    assert report["unique"] == ["d"]


def test_join_scores_keeps_unflagged_conflicts_separate(quality, tmp_path, monkeypatch):
    cast, _ = quality
    monkeypatch.setattr(cast.dialogue_cases, "CASES", tmp_path)
    for group in ("dev", "holdout"):
        (tmp_path / group).mkdir()
    case = tmp_path / "dev" / "test"
    case.mkdir()
    doc = ingest_text("林雪说：“好。”")
    (case / "source.txt").write_text(doc.text, encoding="utf-8")
    (case / "expected.json").write_text(json.dumps({"quotes": [["dialogue", "林雪", "好。"]]}))
    sid = next(t.id for t in doc.segments if t.kind == "quote")
    result = dict(
        case="test",
        split="dev",
        valid=True,
        reviewed=False,
        model="offline",
        replay=False,
        pipeline_hash="test",
        corpus_hash=cast.dialogue_cases.corpus_state()[0],
        request_issues=0,
        rule_fallbacks=0,
        continuity_issues=0,
        missing_segments=0,
        diagnostics=[
            dict(
                segment=sid,
                expected_type="dialogue",
                actual_type="dialogue",
                expected="林雪",
                actual="a",
                alias_conflict=False,
                outcome="wrong",
            )
        ],
    )
    (tmp_path / "result.json").write_text(json.dumps(result))
    art = tmp_path / "work.n2s/artifacts"
    art.mkdir(parents=True)
    (art / "00_source.json").write_bytes(doc.model_dump_json().encode())
    (art / "20_entities.json").write_text(
        json.dumps({"characters": [dict(id="a", display_name="小文", aliases=[])]})
    )
    flags = [dict(segment_id=sid, block_type="dialogue", speaker="a", needs_review=False)]
    file = art / "40_annotations.json"
    file.write_text(json.dumps({"annotations": flags}))
    data = cast.package(tmp_path)
    assert data["wrong"] == data["silent_wrong"] == 1
    assert data["needs_review"] == 0 and data["early_nameplates"] is None
    assert data["identities"]["missing"] == ["林雪"]
    file.write_text(json.dumps({"annotations": flags * 2}))
    with pytest.raises(ValueError, match="未对齐"):
        cast.package(tmp_path)


def test_consensus_denominators_and_strict_alignment(quality, tmp_path):
    _, probe = quality
    doc = ingest_text("林雪走来。" + "\n".join(f"她说：“{i}。”" for i in range(8)))
    ids = [s.id for s in doc.segments if s.kind == "quote"]

    def run(model, answers):
        return dict(
            model=model,
            normalized_sha256=doc.normalized_sha256,
            rows=dict(zip(ids, answers, strict=True)),
        )

    a = run("A", ["林雪/小雪", "林雪", "林雪", "林雪", "林雪", "-", "-", "凭空"])
    b = run("B", ["林雪", "林雪", "林雪", "林雪", "?", "-", "-", "凭空"])
    pred = run(
        "C",
        [
            dict(segment_id=sid, block_type=kind, speaker=speaker, needs_review=False)
            for sid, kind, speaker in zip(
                ids,
                ["dialogue"] * 3 + ["thought", "dialogue", "thought", "dialogue", "dialogue"],
                ["p", "z", "char_unknown", "p", "p", "p", "p", "p"],
                strict=True,
            )
        ],
    )
    chars = [
        dict(id=k, display_name=n, aliases=[])
        for k, n in [("p", "林雪"), ("z", "小雪"), ("char_unknown", "未知")]
    ]
    (tmp_path / "s2.json").write_text(json.dumps(dict(characters=chars)))
    chars.append(dict(id="q", display_name="林雪", aliases=[]))
    (tmp_path / "final.json").write_text(json.dumps(dict(characters=chars)))
    scores = probe.score(tmp_path, doc, pred, [a, b])
    assert [t["outcome"] for t in scores["diagnostics"]] == [
        "multiple",
        "different",
        "unknown",
        "type_error",
        "excluded",
        "non_dialogue",
        "false_dialogue",
        "excluded",
    ]
    assert scores["counts"]["named"] == 4 and scores["counts"]["multiple_before_s4"] == 0
    assert not scores["repeated_names"]
    pred["rows"][ids[1]]["speaker"] = "q"
    assert probe.score(tmp_path, doc, pred, [a, b])["repeated_names"] == {"林雪": {"p": 1, "q": 1}}
    with pytest.raises(ValueError, match="独立标注"):
        probe.score(tmp_path, doc, pred, [a, a])
    with pytest.raises(ValueError, match="指纹"):
        probe.score(tmp_path, doc, dict(pred, normalized_sha256="stale"), [a, b])
    del b["rows"][ids[0]]
    with pytest.raises(ValueError, match="引语"):
        probe.score(tmp_path, doc, pred, [a, b])


def test_pinned_references_and_offline_default(quality, monkeypatch, tmp_path):
    _, probe = quality
    works = probe.read(probe.DATA / "manifest.json")
    for key, meta in works.items():
        a, b = probe.references(probe.DATA / f"{key}.tsv", meta)
        assert a["model"] != b["model"] and a["rows"].keys() == b["rows"].keys()
    with pytest.raises(ValueError, match="版本"):
        probe.manuscript(b"changed", meta)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "probe",
            key,
            "missing",
            "--out",
            str(tmp_path / "out"),
            "--allow-remote",
            "--model",
            "model",
            "--cache",
            "dir",
        ],
    )
    with pytest.raises(SystemExit) as err:
        probe.main()
    assert err.value.code == 2 and not (tmp_path / "out").exists()
