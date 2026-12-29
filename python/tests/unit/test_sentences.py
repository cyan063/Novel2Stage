import itertools

import pytest
from hypothesis import given
from hypothesis import strategies as st

from n2s.ingest.sentences import split_sentences


def pieces(text: str, max_chars: int = 120) -> list[str]:
    return [text[start:end] for start, end in split_sentences(text, max_chars)]


def test_sentence_end_punctuation() -> None:
    assert pieces("天冷了。我回去了！真的吗？") == ["天冷了。", "我回去了！", "真的吗？"]


def test_trailing_marks_stay_with_sentence() -> None:
    assert pieces("他说“好了。”然后走了……！就这样。") == [
        "他说“好了。”",
        "然后走了……！",
        "就这样。",
    ]


def test_long_sentence_breaks_at_commas() -> None:
    assert pieces("一二三，四五六，七八九。", max_chars=7) == ["一二三，", "四五六，", "七八九。"]


def test_continuation_after_ellipsis_and_hard_wrap_before_punctuation() -> None:
    assert pieces("等了许久……，门还关着。雨停了。") == ["等了许久……，门还关着。", "雨停了。"]
    result = pieces("木牌上写着归途，门却关着。", max_chars=7)
    assert "".join(result) == "木牌上写着归途，门却关着。"
    assert all(len(p) <= 7 and not p.startswith(("，", "。")) for p in result)


def test_comma_pieces_are_merged_greedily() -> None:
    assert pieces("一，二，三，四。", max_chars=5) == ["一，二，", "三，四。"]


def test_hard_split_without_break_points() -> None:
    assert pieces("一二三四五六七", max_chars=3) == ["一二三", "四五六", "七"]


def test_empty_and_invalid() -> None:
    assert split_sentences("") == []
    with pytest.raises(ValueError):
        split_sentences("甲", 0)


@given(
    st.text(alphabet=st.sampled_from(list("甲乙丙。！？…，；”」")), max_size=200),
    st.integers(min_value=1, max_value=30),
)
def test_sentences_cover_text_and_respect_limit(text: str, max_chars: int) -> None:
    spans = split_sentences(text, max_chars)
    assert "".join(text[start:end] for start, end in spans) == text
    assert all(0 < end - start <= max_chars for start, end in spans)
    assert all(left[1] == right[0] for left, right in itertools.pairwise(spans))
