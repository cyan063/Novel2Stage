import itertools

import pytest
from hypothesis import given
from hypothesis import strategies as st

from n2s.ingest.config import QuoteConfig
from n2s.ingest.paragraphs import split_paragraphs
from n2s.ingest.segments import split_segments


def run(text: str):
    paragraphs = split_paragraphs(text)
    segments, issues = split_segments(paragraphs)
    return paragraphs, segments, issues


def shape(segments):
    return [(segment.kind, segment.text) for segment in segments]


def test_paragraph_ids_and_offsets() -> None:
    paragraphs = split_paragraphs("甲\n\n乙丙")
    assert [(p.id, p.char_start, p.char_end, p.text) for p in paragraphs] == [
        ("p_000001", 0, 1, "甲"),
        ("p_000002", 3, 5, "乙丙"),
    ]


def test_narration_and_quotes() -> None:
    _, segments, issues = run("他说：“你来了。”我点点头。")
    assert shape(segments) == [
        ("narration", "他说："),
        ("quote", "“你来了。”"),
        ("narration", "我点点头。"),
    ]
    assert [segment.id for segment in segments] == ["p_000001.s01", "p_000001.s02", "p_000001.s03"]
    assert segments[1].quote_style == "“"
    assert issues == []


@pytest.mark.parametrize("pair", ["“”", "「」", "『』", '""'])
def test_quote_styles(pair: str) -> None:
    _, segments, _ = run(f"甲{pair[0]}乙{pair[1]}丙")
    assert shape(segments) == [
        ("narration", "甲"),
        ("quote", f"{pair[0]}乙{pair[1]}"),
        ("narration", "丙"),
    ]


def test_nested_quotes_do_not_split() -> None:
    _, segments, issues = run("他道：“她说‘别走’，我就留下了。”")
    assert shape(segments) == [("narration", "他道："), ("quote", "“她说‘别走’，我就留下了。”")]
    assert issues == []


@pytest.mark.parametrize(
    ("quote", "tail"),
    [
        ("‘It’s Noé’s turn.’", " O’Neil nodded."),
        ("“L’été「c’est fini」！”", "散会。"),
        ("‘南岸’", "以北。"),
        ("‘Port’", "的编号。"),
        ('"A「B"C"」D"', "再见。"),
        (r'"A \"note\" and 『B』."', " Fin."),
    ],
)
def test_word_apostrophes_and_inner_marks_preserve_the_outer_boundary(quote, tail):
    _, segments, issues = run(quote + tail)
    assert shape(segments) == [("quote", quote), ("narration", tail)]
    assert not issues


@pytest.mark.parametrize("quote", ['"南岸「未完"', '"A『missing"'])
def test_symmetric_outer_close_recovers_without_eating_the_next_turn(quote):
    _, segments, issues = run(quote + '尾声。"Next."')
    assert shape(segments) == [
        ("quote", quote),
        ("narration", "尾声。"),
        ("quote", '"Next."'),
    ]
    assert [(i.code, i.location) for i in issues] == [("ING_QUOTE_INNER_UNCLOSED", "p_000001")]


@pytest.mark.parametrize("marks", ["「」", "『』", "“”", "‘’"])
@pytest.mark.parametrize("complete", [False, True])
def test_later_pairs_cannot_lend_their_closer_to_a_broken_inner_quote(marks, complete):
    left, right = marks
    first = f'"甲{left}乙"Yes"{right}丙"' if complete else f'"甲{left}乙"'
    last = f'"后{left}独立{right}。"'
    text = first + "到站。" + last
    _, segments, issues = run(text)
    assert shape(segments) == [("quote", first), ("narration", "到站。"), ("quote", last)]
    assert all(text[s.char_start : s.char_end] == s.text for s in segments)
    assert [i.code for i in issues] == ([] if complete else ["ING_QUOTE_INNER_UNCLOSED"])


def test_an_unclosed_later_turn_does_not_steal_an_earlier_nested_closer():
    quote = '"North 「they said "no"」 first."'
    _, segments, issues = run(quote + "随即。「未完")
    assert shape(segments) == [("quote", quote), ("narration", "随即。"), ("quote", "「未完")]
    assert [i.code for i in issues] == ["ING_QUOTE_UNCLOSED"]


def test_inner_error_survives_outer_continuation():
    _, segments, issues = run("“甲「乙\n“丙”丁")
    assert segments[1].continues_from == segments[0].id
    assert [i.code for i in issues] == ["ING_QUOTE_INNER_UNCLOSED"]
    assert shape(segments)[-1] == ("narration", "丁")


def test_custom_single_quotes_keep_apostrophes_and_even_escape_runs():
    paragraphs = split_paragraphs(r"She'll say 'I can't\\' again.")
    segments, issues = split_segments(paragraphs, QuoteConfig(pairs=[("'", "'")]))
    assert shape(segments) == [
        ("narration", "She'll say "),
        ("quote", r"'I can't\\'"),
        ("narration", " again."),
    ]
    assert not issues


def test_quotes_at_paragraph_edges() -> None:
    _, segments, _ = run("“甲。”“乙。”")
    assert shape(segments) == [("quote", "“甲。”"), ("quote", "“乙。”")]


def test_cross_paragraph_continuation() -> None:
    _, segments, issues = run("“第一段，\n“第二段。”他说。")
    assert shape(segments) == [
        ("quote", "“第一段，"),
        ("quote", "“第二段。”"),
        ("narration", "他说。"),
    ]
    assert segments[1].continues_from == "p_000001.s01"
    assert issues == []


def test_unclosed_quote_without_continuation() -> None:
    _, segments, issues = run("他说：“没说完\n下一段叙述。")
    assert shape(segments) == [
        ("narration", "他说："),
        ("quote", "“没说完"),
        ("narration", "下一段叙述。"),
    ]
    assert segments[2].continues_from is None
    assert [(issue.code, issue.location) for issue in issues] == [
        ("ING_QUOTE_UNCLOSED", "p_000001.s02")
    ]


def test_unclosed_quote_at_document_end() -> None:
    _, _, issues = run("“最后一句")
    assert [issue.code for issue in issues] == ["ING_QUOTE_UNCLOSED"]


def test_stray_closing_quote() -> None:
    _, segments, issues = run("叙述”继续")
    assert shape(segments) == [("narration", "叙述”继续")]
    assert [issue.code for issue in issues] == ["ING_QUOTE_UNMATCHED_CLOSE"]


def test_outer_close_recovers_from_unclosed_inner() -> None:
    _, segments, issues = run("“外‘内”后")
    assert shape(segments) == [("quote", "“外‘内”"), ("narration", "后")]
    assert [issue.code for issue in issues] == ["ING_QUOTE_INNER_UNCLOSED"]


def test_custom_quote_pairs() -> None:
    paragraphs = split_paragraphs("甲《乙》丙")
    segments, _ = split_segments(paragraphs, QuoteConfig(pairs=[("《", "》")]))
    assert shape(segments) == [("narration", "甲"), ("quote", "《乙》"), ("narration", "丙")]


def test_invalid_quote_config() -> None:
    with pytest.raises(ValueError):
        QuoteConfig(pairs=[("“", "”"), ("”", "“")])


paragraph_text = st.text(
    alphabet=st.sampled_from(list('甲乙éaZ，。“”「」『』‘’"\\\n')), max_size=100
)


@given(paragraph_text)
def test_segments_cover_and_align(text: str) -> None:
    paragraphs, segments, _ = run(text)
    for paragraph in paragraphs:
        own = [segment for segment in segments if segment.paragraph_id == paragraph.id]
        assert own
        assert "".join(segment.text for segment in own) == paragraph.text
        assert own[0].char_start == paragraph.char_start
        assert own[-1].char_end == paragraph.char_end
        for left, right in itertools.pairwise(own):
            assert left.char_end == right.char_start
    for segment in segments:
        assert segment.text
        assert text[segment.char_start : segment.char_end] == segment.text


@given(paragraph_text)
def test_segmentation_is_deterministic(text: str) -> None:
    assert run(text) == run(text)
