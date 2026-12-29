"""章节识别（FR-ING-3，设计文档 6.3 节“章节规则”）。"""

import re

from n2s.core.ids import chapter_id
from n2s.core.models_internal import Chapter, Paragraph
from n2s.ingest.config import DEFAULT_CHAPTER_PATTERNS, ChapterConfig

_MARKDOWN_HEADING = re.compile(r"^#{1,6}\s+")
_NUMBERED = re.compile(r"^(\d{1,5})[.．、]\s*[^\s\d].*(?<![。.!！?？；;])$")


def _numbered_headings(paragraphs: list[Paragraph], limit: int) -> set[int]:
    # 只在开篇即编号、编号连续且每节都有正文时启用，避免误切正文中的清单。
    if not paragraphs or len(paragraphs[0].text) > limit or not _NUMBERED.match(paragraphs[0].text):
        return set()
    numbers = {
        i: int(match[1])
        for i, p in enumerate(paragraphs)
        if len(p.text) <= limit and (match := _NUMBERED.match(p.text))
    }
    # 连续几行递增的编号只属于局部清单，不参与全书章序。
    starts = [
        i for i, n in numbers.items() if numbers.get(i - 1) != n - 1 and numbers.get(i + 1) != n + 1
    ]
    if len(starts) < 2 or starts[0] != 0 or starts[-1] == len(paragraphs) - 1:
        return set()
    if any(numbers[i] != n for n, i in enumerate(starts, 1)):
        return set()
    return set(starts)


def _title_boundary(match: re.Match[str]) -> bool:
    suffix = match.string[match.end() :]
    if not suffix or _MARKDOWN_HEADING.match(match.string):
        return True
    if suffix[0] in "，,。；;" or suffix[-1] in "，,。；;.":
        return False
    # 非编号标题与副标题之间需要明确的分隔。
    return (
        any(c.isnumeric() for c in match[0])
        or suffix[0].isspace()
        or suffix[0].isnumeric()
        or suffix[0] in "：:—-·（(【["
    )


def _heading_title(text: str) -> str:
    """从标题段提取章节标题：去掉 Markdown 的 ``#`` 前缀。"""
    return _MARKDOWN_HEADING.sub("", text).strip()


def split_chapters(paragraphs: list[Paragraph], cfg: ChapterConfig | None = None) -> list[Chapter]:
    """按标题段把段落划分为章节，并原地填写段落的 ``chapter_id`` 和 ``is_heading``。

    - 标题段本身保留在段落列表里，归属它开启的章节；
    - 第一个标题之前的正文归入一个无标题章节（例如序言或作品题记）；
    - 自动模式下一个标题也没有时，整篇作为一个无标题章节；
    - 指定字数时忽略标题，按完整段落分组，超长单段独立成章。
    """
    cfg = cfg or ChapterConfig()
    try:
        patterns = [re.compile(pattern) for pattern in cfg.patterns] if not cfg.target_chars else []
    except re.error as exc:
        raise ValueError(f"章回正则无效，{exc}") from exc
    default = not cfg.target_chars and cfg.patterns == DEFAULT_CHAPTER_PATTERNS
    numbered = _numbered_headings(paragraphs, cfg.max_heading_chars) if default else set()
    chapters: list[Chapter] = []
    size = 0
    for i, paragraph in enumerate(paragraphs):
        is_heading = i in numbered or (
            len(paragraph.text) <= cfg.max_heading_chars
            and any(
                (match := pattern.search(paragraph.text))
                and (not default or _title_boundary(match))
                for pattern in patterns
            )
        )
        if (
            is_heading
            or not chapters
            or (cfg.target_chars and size + len(paragraph.text) > cfg.target_chars)
        ):
            size = 0
            chapters.append(
                Chapter(
                    id=chapter_id(len(chapters) + 1),
                    title=_heading_title(paragraph.text) if is_heading else None,
                    heading_paragraph_id=paragraph.id if is_heading else None,
                )
            )
        paragraph.is_heading = is_heading
        paragraph.chapter_id = chapters[-1].id
        chapters[-1].paragraph_ids.append(paragraph.id)
        size += len(paragraph.text)
    return chapters
