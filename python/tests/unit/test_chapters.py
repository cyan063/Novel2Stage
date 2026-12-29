import itertools

import pytest

from n2s.ingest import ingest_text
from n2s.ingest.chapters import split_chapters
from n2s.ingest.config import ChapterConfig, IngestConfig
from n2s.ingest.normalize import normalize
from n2s.ingest.paragraphs import split_paragraphs
from n2s.pipeline.chapter_cache import raw_chapters


def chapters_of(text: str, cfg: ChapterConfig | None = None):
    paragraphs = split_paragraphs(text)
    return paragraphs, split_chapters(paragraphs, cfg)


def test_no_heading_means_single_untitled_chapter() -> None:
    paragraphs, chapters = chapters_of("甲。\n乙。")
    assert [(c.id, c.title, c.paragraph_ids) for c in chapters] == [
        ("ch_0001", None, ["p_000001", "p_000002"])
    ]
    assert all(p.chapter_id == "ch_0001" and not p.is_heading for p in paragraphs)


def test_chinese_and_markdown_headings() -> None:
    paragraphs, chapters = chapters_of(
        "题记。\n第一章 起\n正文一。\n## 第二部分\n正文二。\n尾声\n完。"
    )
    assert [(c.title, c.heading_paragraph_id, len(c.paragraph_ids)) for c in chapters] == [
        (None, None, 1),
        ("第一章 起", "p_000002", 2),
        ("第二部分", "p_000004", 2),
        ("尾声", "p_000006", 2),
    ]
    assert [p.is_heading for p in paragraphs] == [False, True, False, True, False, True, False]


def test_long_line_is_not_heading() -> None:
    _, chapters = chapters_of("第一回来到这里的时候，天色已经很晚了，路上没有一个行人，只有风。")
    assert chapters[0].title is None


def test_numbered_list_in_long_untitled_manuscript_keeps_one_chapter() -> None:
    paragraphs, chapters = chapters_of("清单如下。\n1. 买米\n2. 取信\n" + "他走了一天。\n" * 2000)
    assert len(chapters) == 1 and chapters[0].title is None
    assert len(chapters[0].paragraph_ids) == len(paragraphs) == 2003


def test_common_titles_and_numbered_chapters_with_body_text() -> None:
    for pair in [
        ("正文 第一章 初见", "正文 第 2 章 归途"),
        ("Chapter 1", "CHAPTER 2: Home"),
        ("1. 初见", "2. 归途"),
        ("１．初见", "２．归途"),
    ]:
        text = f"{pair[0]}\n雨落了。\n{pair[1]}\n天晴了。"
        _, chapters = chapters_of(text)
        assert [c.title for c in chapters] == list(pair)
        assert len(chapters_of(text, ChapterConfig(patterns=[]))[1]) == 1
    for text in [
        "1. 买米\n2. 取信\n回家。",
        "正文。\n1. 买米\n要买两袋。\n2. 取信\n别忘了。",
        "1.5 公斤米\n够了。\n2.5 公斤面\n买不起。",
        "Chapter 1 was missing.\nHe waited.",
    ]:
        assert not any(p.is_heading for p in chapters_of(text)[0])


@pytest.mark.parametrize(
    ("intro", "inline", "end"),
    [
        ("第一章：启程", "第一回见他时，他还很小。", "后记于六月初九"),
        ("正文 第 2 节 海图", "第 3 章的表格已经寄出；", "尾声仍在耳畔"),
        ("第九回孤舟远去", "第二幕，我不再登台。", "后记：请转交同行人。"),
    ],
)
def test_body_and_signoff_do_not_inherit_a_heading_prefix(intro, inline, end):
    text = f"{intro}\n{inline}\n来信人\n{end}\n2025.11.21\n后记\n另附一页。"
    paragraphs, chapters = chapters_of(text)
    assert [p.text for p in paragraphs if p.is_heading] == [intro, "后记"]
    assert [c.title for c in chapters] == [intro, "后记"]


def test_legacy_and_custom_rules_keep_their_own_heading_boundaries():
    text = "序章片段。\n内容。\n后记于冬日"
    for config in (ChapterConfig.from_workspace({}), ChapterConfig(patterns=["^序章", "^后记"])):
        assert [ch.title for ch in chapters_of(text, config)[1]] == ["序章片段。", "后记于冬日"]
    assert [ch.title for ch in chapters_of("## 第三章失踪了。\n正文。")[1]] == ["第三章失踪了。"]


@pytest.mark.parametrize("sep", [".", "．", "、"])
def test_local_lists_do_not_cancel_numbered_sections(sep):
    a, b = f"1{sep} 晨雾", f"2{sep} 暮色"
    items = f"1{sep} 车票\n2{sep} 地图"
    text = f"{a}\n行前须知。\n{items}\n请收好。\n{b}\n清单。\n{items}"
    paragraphs, chapters = chapters_of(text)
    assert [c.title for c in chapters] == [a, b]
    assert [p.text for p in paragraphs if p.is_heading] == [a, b]
    assert not any(p.is_heading for p in chapters_of(items + "\n正文。\n" + items)[0])
    assert not any(p.is_heading for p in chapters_of(f"{a}\n正文。\n{items}\n收件人")[0])


def test_split_by_character_target_preserves_whole_paragraphs() -> None:
    ps, chapters = chapters_of("甲乙\n丙丁\n戊己庚辛壬\n癸", ChapterConfig(target_chars=4))
    assert [c.paragraph_ids for c in chapters] == [[ps[0].id, ps[1].id], [ps[2].id], [ps[3].id]]
    assert all(not p.is_heading for p in ps)


def test_target_chapters_round_trip_every_original_line_and_segment():
    target = 4096
    rows = ["甲" * (target - 2), "🌱乙", "超" * (target * 8 + 1), "尾"]
    rows += ["\u200bCafe\u0301\t「雪」\u200d终", "Ｘ　文", "“海。”潮。"] * 170
    breaks = itertools.cycle(["\r", "\r\n\r\n", "\n\n \n"])
    raw = "\ufeff\n" + "".join("\u3000" + s + " \u00a0" + next(breaks) for s in rows)
    cfg = IngestConfig(allow_long=True, chapters=ChapterConfig(target_chars=target))
    doc = ingest_text(raw, cfg)
    assert doc == ingest_text(raw, cfg)
    assert [len(c.paragraph_ids) for c in doc.chapters[:2]] == [2, 1]
    assert [pid for c in doc.chapters for pid in c.paragraph_ids] == [p.id for p in doc.paragraphs]
    assert all(c.title is None and not c.heading_paragraph_id for c in doc.chapters)
    chunks = raw_chapters(raw.encode(), doc)
    assert "".join(chunks) == raw
    paragraphs = {p.id: p for p in doc.paragraphs}
    for ch, chunk in zip(doc.chapters, chunks, strict=True):
        parts = [paragraphs[pid].text for pid in ch.paragraph_ids]
        assert len(parts) == 1 or sum(map(len, parts)) <= target
        start = paragraphs[ch.paragraph_ids[0]].char_start
        end = paragraphs[ch.paragraph_ids[-1]].char_end
        assert normalize(chunk).text == doc.text[start:end]
    groups = itertools.groupby(doc.segments, key=lambda s: s.paragraph_id)
    for p, offset, (pid, group) in zip(doc.paragraphs, doc.offset_map, groups, strict=True):
        assert p.id == pid and not p.is_heading
        assert (offset.norm_start, offset.norm_end) == (p.char_start, p.char_end)
        assert normalize(raw[offset.raw_start : offset.raw_end]).text == p.text
        assert doc.text[offset.norm_start : offset.norm_end] == p.text
        segments = list(group)
        assert "".join(s.text for s in segments) == p.text
        assert all(doc.text[s.char_start : s.char_end] == s.text for s in segments)


def test_custom_patterns() -> None:
    _, chapters = chapters_of("Chapter 1\n正文。", ChapterConfig(patterns=[r"^Chapter \d+"]))
    assert chapters[0].title == "Chapter 1"
