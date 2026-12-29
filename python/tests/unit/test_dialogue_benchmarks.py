"""The dialogue benchmark must not conflate valid assets, valid replies and accuracy."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from n2s.core.loader import load_package
from n2s.core.models import CharacterSpec, DialogueBlock, NarrationBlock, SourceRef, ThoughtBlock
from n2s.ingest import ingest


@pytest.fixture
def benchmark(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "eval/tools"))
    import dialogue_cases

    return dialogue_cases


def test_latency_ignores_failed_and_truncated_responses_but_counts_all_attempts(benchmark):
    log = [
        dict(stage="s3", reason=reason, status=status, truncated=cut, elapsed_ms=ms)
        for reason, status, cut, ms in [
            ("initial", 503, False, 10),
            ("transport_retry", 200, False, 400),
            ("initial", 200, True, 2000),
            ("initial", 200, False, 500),
            ("json_repair", 200, False, 700),
        ]
    ]
    stats = benchmark.request_stats(log, 30)
    assert (stats["p50_ms"], stats["p95_ms"]) == (500, 700)
    assert stats["attempts_per_minute"] == 10
    assert stats["by_stage"] == {"s3": 5}
    assert stats["by_reason"]["json_repair"] == 1
    assert benchmark.request_stats([], 10)["p50_ms"] is None


def test_http_limit_applies_to_whole_suite(benchmark, tmp_path, monkeypatch):
    limits = []

    def run_case(folder, dest, args, revision, remaining):
        limits.append(remaining)
        return True, min(3, remaining)

    monkeypatch.setattr(benchmark, "run_case", run_case)
    monkeypatch.setattr(
        sys, "argv", ["cases", "--split", "classics", "--out", str(tmp_path), "--max-requests", "4"]
    )
    benchmark.main()
    assert limits == [4, 1]


@pytest.mark.parametrize("issue", [None, "false_dialogue", "missing_dialogue", "early_nameplates"])
def test_formal_check_keeps_speaker_errors_visible(benchmark, tmp_path, monkeypatch, issue):
    def run_case(folder, dest, args, revision, remaining):
        result = dict(
            correct=7,
            wrong=1,
            unknown=2,
            requests=1,
            false_dialogue=0,
            missing_dialogue=0,
            thoughts=0,
            thought_type_correct=0,
            thought_correct=0,
            alias_conflicts=0,
            early_nameplates=0,
            missing_segments=0,
            continuity_issues=0,
            failed_requests=0,
            prompt_tokens=0,
            completion_tokens=0,
            reasoning_tokens=0,
        )
        if issue:
            result[issue] = 1
        (dest / "result.json").write_text(json.dumps(result), encoding="utf-8")
        return True, 1

    monkeypatch.setattr(benchmark, "CASES", tmp_path / "cases")
    (benchmark.CASES / "dev" / "example").mkdir(parents=True)
    monkeypatch.setattr(benchmark, "run_case", run_case)
    monkeypatch.setattr(benchmark, "corpus_state", lambda split: ("corpus", []))
    monkeypatch.setattr(benchmark, "fingerprint", lambda: "revision")
    args = "cases --formal --model test --allow-remote"
    args += " --frozen-hash revision --frozen-corpus corpus --out"
    monkeypatch.setattr(sys, "argv", [*args.split(), str(tmp_path)])
    if issue:
        with pytest.raises(SystemExit) as exc:
            benchmark.main()
        assert exc.value.code == 1
    else:
        benchmark.main()
    summary = json.loads((tmp_path / "dev" / "summary.json").read_bytes())
    assert summary["dialogue_gate_passed"] == (issue is None)
    assert summary["speaker_accuracy"] == 0.7
    assert (summary["wrong"], summary["unknown"]) == (1, 2)


def test_long_benchmark_rejects_changed_text_before_using_labels(benchmark):
    from long_dialogue import prepare

    with pytest.raises(ValueError, match="前 18 回"):
        prepare("第一回 仅有一章")
    with pytest.raises(ValueError, match="固定版本"):
        prepare("第一回 测试回目\n\n正文\n\n" * 19)


def test_long_identity_agreement_keeps_unmatched_and_unknown_turns(benchmark):
    from long_dialogue import compare_identities

    first = {"1": "char_a", "2": "char_unknown", "3": "char_a", "4": "char_b"}
    last = {"1": "char_a", "2": "char_unknown", "3": "char_b", "5": "char_unknown"}
    assert compare_identities(first, last) == {
        "known_id_agreement": [1, 5],
        "changed_ids": ["3", "4", "5"],
        "both_unknown": 1,
        "dialogue_set_difference": ["4", "5"],
    }
    assert compare_identities({"1": None}, {"1": "char_unknown", "2": None})["changed_ids"] == ["2"]


def test_stage_differences_locate_non_speaker_changes_by_source_id(benchmark):
    from long_dialogue import compare_stages

    first = {"s4": {"p1": {"speaker": "a", "target": "b"}, "p2": {"actor": "c"}}}
    last = {"s4": {"p2": {"actor": "d"}, "p1": {"speaker": "a"}, "p3": {}}}
    assert compare_stages(first, last) == {
        "s4.actor": ["p2"],
        "s4.added": ["p3"],
        "s4.target": ["p1"],
    }


def test_matching_ids_can_still_be_wrong_in_both_builds(benchmark):
    from long_dialogue import compare_samples

    rows = [
        dict(segment="a", expected="张三", outcome="wrong"),
        dict(segment="b", expected="张三", outcome="wrong"),
        dict(segment="c", expected="张三", outcome="unknown"),
        dict(segment="d", expected="张三", outcome="unknown", expected_type="thought"),
    ]
    full = dict(sample=dict(diagnostics=rows), speaker_ids={"a": "x", "b": "x"})
    appended = dict(full, speaker_ids={"a": "x", "b": "y"})
    assert compare_samples(full, appended) == {
        "both_wrong": ["a", "b"],
        "same_wrong_id": ["a"],
        "both_unknown": ["c"],
    }


@pytest.mark.parametrize(
    "code",
    [
        "S4_QUOTE_ROLE",
        "S4_SPEAKER_REQUEST",
        "S4_WINDOW_FAILED",
        "S4_SEGMENT_MISSING",
        "S3_FALLBACK",
        "S3_CONTINUITY",
        "S3_CONTINUITY_GAP",
    ],
)
def test_long_model_test_detects_missing_requests_and_fallback(benchmark, code):
    from long_dialogue import complete_build

    row = dict(
        valid=True, verbatim_match=True, aligned_annotations=True, http_requests=0, issues={code: 1}
    )
    assert not complete_build(row, model=True)
    row["issues"] = {"S4_SPEAKER_MISSING": 1}  # Ambiguous, but the call itself succeeded.
    assert complete_build(row, model=True)


def test_append_preserves_uncertainty_and_source_for_follow_ups(benchmark, tmp_path):
    from long_dialogue import benchmark as run_serial

    case = benchmark.CASES / "webnovel" / "empty_link"
    assert run_serial(case / "source.txt", tmp_path, case=case)
    result = json.loads((tmp_path / "result.json").read_bytes())
    assert result["retained"] == [result["prefix"]["segments"]] * 2
    assert not result["changed_ids"] and not result["changed_nameplates"]
    for mode, slug in (("full", "full"), ("after_append", "batch")):
        row = result[mode]
        assert row["valid"] and row["verbatim_match"] and row["http_requests"] == 0
        assert row["sample"]["wrong"] == 0
        art = tmp_path / f"{slug}.n2s" / "artifacts"
        changes = json.loads((art / "41_speaker_memory.json").read_bytes())["changes"]
        raw, effective = [
            {
                item["segment_id"]: item
                for item in json.loads((art / name).read_bytes())["annotations"]
            }
            for name in ("40_annotations.raw.json", "40_annotations.json")
        ]
        inferred = [sid for sid, c in changes.items() if c["basis"] == "follow_up"]
        assert inferred
        for sid in inferred:
            assert raw[sid]["speaker"] == "char_unknown"
            assert effective[sid]["speaker"] != "char_unknown"
            assert effective[sid]["needs_review"] and not effective[sid]["speaker_can_anchor"]
            assert changes[sid]["source"] not in changes
            assert changes[sid]["support"] not in changes


def test_webnovel_role_stays_local_after_append(benchmark, tmp_path):
    from long_dialogue import benchmark as run_serial

    case = benchmark.CASES / "webnovel" / "summer_league"
    assert run_serial(case / "source.txt", tmp_path, case=case)
    result = json.loads((tmp_path / "result.json").read_bytes())
    assert result["retained"] == [result["prefix"]["segments"]] * 2
    assert not result["changed_ids"] and not result["changed_nameplates"]
    for mode in ("full", "after_append"):
        row = result[mode]
        assert row["valid"] and row["verbatim_match"] and not row["http_requests"]
        assert not row["sample"]["early_nameplates"]
        captains = [r for r in row["sample"]["diagnostics"] if r["nameplate"] == "队长"]
        assert len(captains) == 2 and len({r["actual"] for r in captains}) == 2
        assert all(r["outcome"] == "correct" for r in captains)


def test_webnovel_build_and_append_preserve_original_and_previous_annotations(benchmark, tmp_path):
    from long_dialogue import benchmark as run_serial

    case = benchmark.CASES / "webnovel" / "last_train"
    source = case / "source.txt"
    doc = ingest(source)
    assert len(doc.chapters) == 5
    assert not doc.issues
    assert run_serial(source, tmp_path, case=case)
    result = json.loads((tmp_path / "result.json").read_bytes())
    assert result["corpus_hash"] == benchmark.corpus_state("webnovel")[0]
    assert result["prefix"]["chapters"] == 2
    assert result["model_scope"] == "none"
    assert result["known_id_agreement"][1] == 74
    assert (
        result["known_id_agreement"][0] + result["both_unknown"] + len(result["changed_ids"]) == 74
    )
    assert result["dialogue_set_difference"] == []
    assert set(result["full"]["nameplates"]) == set(result["full"]["speaker_ids"])
    prior = result["prefix"]["segments"]
    assert prior > 0 and result["retained"] == [prior, prior]
    for mode, workspace in (("full", "full.n2s"), ("after_append", "batch.n2s")):
        row = result[mode]
        assert row["chapters"] == 5 and row["quotes"] == 75
        assert row["valid"] and row["verbatim_match"] and row["http_requests"] == 0
        assert row["speaker_memory"]["http_attempts"] == row["speaker_memory"]["checked"] == 0
        sample = row["sample"]
        assert sum(sample[k] for k in ("correct", "wrong", "unknown")) == 74
        assert sample["alias_conflicts"] <= sample["wrong"]
        assert len(sample["diagnostics"]) == 75
        assert sum(d["outcome"] == "thought" for d in sample["diagnostics"]) == 1
        assert (
            sample["thoughts"] == sample["thought_type_correct"] == sample["thought_correct"] == 1
        )
        assert sample["early_nameplates"] == 0
        pkg = load_package(tmp_path / workspace / "build/source.storypack")
        notices = [
            b
            for scene in pkg.scenes.values()
            for b in scene.blocks
            if "【" in getattr(b, "text", "")
        ]
        assert len(notices) == 6 and all(b.type == "narration" for b in notices)


def test_thought_type_alone_does_not_prove_the_identity(benchmark, tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("林雪想：“走吧。”", encoding="utf-8")
    segment = ingest(source).segments[-1]
    ws = SimpleNamespace(source_file=source, artifacts_dir=tmp_path)
    (tmp_path / "issues.json").write_text('{"issues":[]}', encoding="utf-8")
    labels = {"reviewed": False, "quotes": [["thought", "林雪", "走吧。"]]}
    (tmp_path / "expected.json").write_text(json.dumps(labels), encoding="utf-8")
    line = ThoughtBlock(
        id="b_1",
        speaker="char_unknown",
        text=segment.text,
        source_refs=[
            SourceRef(segment=segment.id, char_start=segment.char_start, char_end=segment.char_end)
        ],
    )
    pack = SimpleNamespace(
        characters=[CharacterSpec(id="char_lin", display_name="林雪")],
        scenes={"scene": SimpleNamespace(blocks=[line])},
    )
    for speaker in ("char_unknown", "char_yu", "char_lin"):
        line.speaker = speaker
        row = benchmark.score(tmp_path, ws, pack)
        assert row["thoughts"] == row["thought_type_correct"] == 1
        assert row["thought_correct"] == int(speaker == "char_lin")
        assert row["correct"] == row["wrong"] == row["false_dialogue"] == 0
    scene = pack.scenes["scene"]
    scene.blocks = [NarrationBlock(id="b_2", text=line.text, source_refs=line.source_refs)]
    assert benchmark.score(tmp_path, ws, pack)["diagnostics"][0]["actual_type"] == "narration"
    scene.blocks.clear()
    assert benchmark.score(tmp_path, ws, pack)["diagnostics"][0]["actual_type"] == "missing"


def test_serial_scoring_separates_early_disclosure_and_split_identity(benchmark, tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("红帽子说：“到了。”\n红帽子摘下帽子。林雪说：“走吧。”", encoding="utf-8")
    doc = ingest(source)
    ws = SimpleNamespace(source_file=source, artifacts_dir=tmp_path)
    (tmp_path / "issues.json").write_text('{"issues":[]}', encoding="utf-8")
    labels = {
        "reviewed": False,
        "normalized_sha256": doc.normalized_sha256,
        "aliases": {"林雪": ["红帽子"]},
        "hidden_until_named": [["林雪"]],
        "quotes": [["dialogue", "林雪", "到了。"], ["dialogue", "林雪", "走吧。"]],
    }
    (tmp_path / "expected.json").write_text(json.dumps(labels), encoding="utf-8")
    blocks = [
        DialogueBlock(
            id=f"b_{i}",
            speaker="char_lin",
            text=s.text,
            source_refs=[SourceRef(segment=s.id, char_start=s.char_start, char_end=s.char_end)],
        )
        for i, s in enumerate(doc.segments)
        if s.kind == "quote"
    ]
    pack = SimpleNamespace(
        characters=[CharacterSpec(id="char_lin", display_name="林雪")],
        scenes={"scene": SimpleNamespace(blocks=blocks)},
    )
    row = benchmark.score(tmp_path, ws, pack)
    assert row["correct"] == 2 and row["early_nameplates"] == 1
    assert row["diagnostics"][0]["early_nameplate"]
    blocks[0].display_name_override = "红帽子"
    row = benchmark.score(tmp_path, ws, pack)
    assert row["correct"] == 2 and row["early_nameplates"] == 0
    pack.characters.append(CharacterSpec(id="char_hat", display_name="红帽子"))
    row = benchmark.score(tmp_path, ws, pack)
    assert row["correct"] == 0 and row["wrong"] == row["alias_conflicts"] == 2
    source.write_text("改过的旁白。\n" + doc.text, encoding="utf-8")
    with pytest.raises(ValueError, match="原文与标注指纹不匹配"):
        benchmark.score(tmp_path, ws, pack)
