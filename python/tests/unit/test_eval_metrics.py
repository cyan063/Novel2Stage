from n2s.eval.align import match_characters
from n2s.eval.metrics import SpeakerResolver, score_block_types, score_boundaries, score_speakers
from n2s.eval.models import (
    Character,
    GoldDocument,
    GoldSegment,
    PredictedSegment,
    PredictionDocument,
)


def gold_document() -> GoldDocument:
    return GoldDocument(
        normalized_sha256="h",
        characters=[Character(id="char_a", names=["甲"]), Character(id="char_b", names=["乙"])],
        scene_starts=["p_000002"],
        segments=[
            GoldSegment(segment_id="p_000001.s01", block_type="narration"),
            GoldSegment(
                segment_id="p_000001.s02",
                block_type="dialogue",
                speaker="char_a",
                explicitness="explicit",
            ),
            GoldSegment(
                segment_id="p_000002.s01",
                block_type="dialogue",
                speaker="char_b",
                explicitness="implicit",
            ),
            GoldSegment(
                segment_id="p_000002.s02",
                block_type="thought",
                speaker="char_a",
                explicitness="implicit",
            ),
        ],
    )


def prediction() -> PredictionDocument:
    return PredictionDocument(
        endpoint="test",
        normalized_sha256="h",
        characters=[Character(id="c1", names=["甲"])],
        scene_starts=["p_000003"],
        segments=[
            PredictedSegment(segment_id="p_000001.s01", block_type="narration"),
            PredictedSegment(segment_id="p_000001.s02", block_type="dialogue", speaker="甲"),
            PredictedSegment(segment_id="p_000002.s01", block_type="dialogue", speaker="甲"),
            PredictedSegment(segment_id="p_000002.s02", block_type="dialogue", speaker=None),
        ],
    )


def test_speaker_accuracy_by_explicitness() -> None:
    gold = gold_document()
    guess = prediction()
    resolver = SpeakerResolver(gold, match_characters(gold.characters, guess.characters))
    result = score_speakers(gold, guess, resolver)

    assert (result.all.correct, result.all.total) == (1, 3)
    assert (result.explicit.correct, result.explicit.total) == (1, 1)
    assert (result.implicit.correct, result.implicit.total) == (0, 2)
    assert result.all.accuracy == 1 / 3


def test_missing_prediction_counts_as_wrong() -> None:
    gold = gold_document()
    empty = PredictionDocument(endpoint="empty", normalized_sha256="h")
    result = score_speakers(gold, empty, SpeakerResolver(gold, {}))
    assert (result.all.correct, result.all.total) == (0, 3)


def test_block_type_confusion() -> None:
    result = score_block_types(gold_document(), prediction())
    assert (result.correct, result.total) == (3, 4)
    assert result.missing == 0
    assert result.confusion == {
        "dialogue->dialogue": 2,
        "narration->narration": 1,
        "thought->dialogue": 1,
    }


def test_block_type_missing_is_reported() -> None:
    result = score_block_types(gold_document(), PredictionDocument(endpoint="empty"))
    assert result.missing == 4
    assert result.accuracy == 0.0


def test_boundaries_with_tolerance() -> None:
    order = ["p_000001", "p_000002", "p_000003"]
    strict = score_boundaries(order, ["p_000002"], ["p_000003"], tolerance=0)
    loose = score_boundaries(order, ["p_000002"], ["p_000003"], tolerance=1)
    assert (strict.precision, strict.recall, strict.f1) == (0.0, 0.0, 0.0)
    assert (loose.precision, loose.recall, loose.f1) == (1.0, 1.0, 1.0)


def test_boundaries_ignore_unknown_paragraphs() -> None:
    result = score_boundaries(["p_000001"], ["p_000001"], ["p_999999"], tolerance=1)
    assert result.predicted == 0
    assert result.recall == 0.0


def test_boundaries_unevaluated_when_both_empty() -> None:
    result = score_boundaries(["p_000001"], [], [], tolerance=0)
    assert not result.evaluated
