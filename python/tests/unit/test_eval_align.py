from n2s.eval.align import _hungarian_max, check_alignment, match_characters
from n2s.eval.models import Character, GoldDocument, GoldSegment


def test_hungarian_picks_diagonal() -> None:
    assert _hungarian_max([[2, 0], [0, 2]]) == [0, 1]


def test_hungarian_prefers_total_weight() -> None:
    # 行 0 取列 1、行 1 取列 0 的总权重 2，大于对角线的 1。
    assert _hungarian_max([[1, 1], [1, 0]]) == [1, 0]


def test_hungarian_rectangular() -> None:
    assert _hungarian_max([[0, 5, 1], [3, 0, 0]]) == [1, 0]


def test_hungarian_zero_rows_are_unmatched() -> None:
    assert _hungarian_max([[0, 0]]) == [None]
    assert _hungarian_max([]) == []


def test_match_characters_by_names_not_ids() -> None:
    gold = [
        Character(id="char_runtu", names=["闰土"]),
        Character(id="char_yang", names=["杨二嫂", "豆腐西施"]),
    ]
    predicted = [Character(id="c1", names=["杨二嫂"]), Character(id="c2", names=["闰土"])]
    assert match_characters(gold, predicted) == {"c1": "char_yang", "c2": "char_runtu"}


def test_match_characters_prefers_overlap() -> None:
    gold = [Character(id="g1", names=["甲"]), Character(id="g2", names=["乙", "丙"])]
    predicted = [Character(id="p1", names=["乙"])]
    assert match_characters(gold, predicted) == {"p1": "g2"}


def test_match_characters_without_names() -> None:
    assert match_characters([], [Character(id="p1", names=[])]) == {}


def test_match_characters_merges_alias_variants() -> None:
    """同一个人的不同称呼（四婶 / 四嫂）应该并入同一个金标角色。"""
    gold = [Character(id="char_aishen", names=["四婶", "四嫂"])]
    predicted = [
        Character(id="p1", names=["四婶"]),
        Character(id="p2", names=["四嫂"]),
    ]
    assert match_characters(gold, predicted) == {"p1": "char_aishen", "p2": "char_aishen"}


def test_match_characters_keeps_unrelated_names_unmatched() -> None:
    gold = [Character(id="g1", names=["甲"])]
    predicted = [Character(id="p1", names=["乙"])]
    assert match_characters(gold, predicted) == {"p1": None}


def _gold() -> GoldDocument:
    return GoldDocument(
        normalized_sha256="abc",
        segments=[GoldSegment(segment_id="p_000001.s01", block_type="narration")],
    )


def test_check_alignment_reports_extra_and_missing() -> None:
    report = check_alignment(_gold(), sha256="abc", predicted_ids=["p_000001.s01", "p_000002.s01"])
    assert report.source_sha256_matches
    assert report.missing_segments == []
    assert report.unexpected_segments == ["p_000002.s01"]


def test_check_alignment_flags_changed_source() -> None:
    report = check_alignment(_gold(), sha256="def", predicted_ids=[])
    assert not report.source_sha256_matches
    assert report.missing_segments == ["p_000001.s01"]
