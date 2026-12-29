import pytest
from hypothesis import given
from hypothesis import strategies as st

from n2s.ingest.normalize import NORMALIZER_VERSION, normalize


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("\ufeff第一章\r\n正文", "第一章\n正文"),
        ("a\rb", "a\nb"),
        ("\u3000\u3000段首缩进。\u00a0 ", "段首缩进。"),
        ("一\n\n\n\n二", "一\n\n二"),
        ("\n\n开头\n\n", "开头"),
        ("零\u200b宽\u200c字\u200d符\ufeff", "零宽字符"),
        ("e\u0301", "\u00e9"),
        ("全角，标点！“引号”", "全角，标点！“引号”"),
        ("ＡＢＣ１２３", "ＡＢＣ１２３"),
        ("", ""),
    ],
)
def test_normalize_rules(raw: str, expected: str) -> None:
    assert normalize(raw).text == expected


def test_metadata() -> None:
    result = normalize("你好")
    assert result.normalizer_version == NORMALIZER_VERSION
    assert result.sha256 == "670d9743542cae3ea7ebe36af56bd53648b0a1126162e78d81a32934a711302e"


def test_offset_map_points_back_to_raw_text() -> None:
    raw = "\u3000\u3000第一行\r\n\r\n\r\n  第二行  \n"
    result = normalize(raw)
    assert result.text == "第一行\n\n第二行"
    for entry in result.offset_map:
        assert (
            result.text[entry.norm_start : entry.norm_end] == raw[entry.raw_start : entry.raw_end]
        )


text_strategy = st.text(
    alphabet=st.sampled_from(list("甲乙丙，。“”「」 \u3000\u00a0\t\r\n\u200b\ufeffae\u0301")),
    max_size=80,
)


@given(text_strategy)
def test_normalize_is_idempotent(raw: str) -> None:
    once = normalize(raw).text
    assert normalize(once).text == once


@given(text_strategy)
def test_normalized_lines_have_no_edge_whitespace(raw: str) -> None:
    text = normalize(raw).text
    assert "\n\n\n" not in text
    assert "\r" not in text
    for line in text.split("\n"):
        assert line == line.strip()
