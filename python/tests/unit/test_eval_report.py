import pytest

from n2s.eval.models import PredictionDocument
from n2s.eval.report import evaluate, render_markdown, write_report
from tests.unit.test_eval_metrics import gold_document, prediction


def test_evaluate_builds_full_result() -> None:
    result = evaluate(gold_document(), prediction(), work_id="demo")
    assert result.work_id == "demo"
    assert result.endpoint == "test"
    assert result.alignment.source_sha256_matches
    assert result.speaker.all.total == 3
    assert result.block_type.total == 4
    assert set(result.boundaries) == {"k=0", "k=1"}
    assert any(
        match.predicted == "c1" and match.gold == "char_a" for match in result.character_matches
    )


def test_evaluate_rejects_changed_source() -> None:
    prediction_model = prediction().model_copy(update={"normalized_sha256": "other"})
    with pytest.raises(ValueError, match="different source text"):
        evaluate(gold_document(), prediction_model, work_id="demo")


def test_markdown_contains_key_numbers() -> None:
    markdown = render_markdown(evaluate(gold_document(), prediction(), work_id="demo"))
    assert "# 评测报告：demo / test" in markdown
    assert "| 全部 | 1 | 3 | 33.3% |" in markdown
    assert "thought->dialogue" in markdown


def test_write_report_writes_json_and_markdown(tmp_path) -> None:
    result = evaluate(gold_document(), prediction(), work_id="demo")
    target = tmp_path / "reports" / "run.json"
    write_report(result, target)
    assert target.exists()
    assert target.with_suffix(".md").exists()
    assert PredictionDocument.model_validate_json(target.read_text(encoding="utf-8"))
