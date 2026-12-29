"""引号片段切分（FR-ING-5，设计文档 6.3 节“引号片段切分算法”）。

每个段落被切成交替出现的叙述片段和引号片段，保证两条不变式：

- **覆盖**：同一段落的片段按顺序拼接后等于段落原文；
- **对齐**：``全文[char_start:char_end] == segment.text``。

算法逐字符扫描并维护一个引号栈：

- 栈为空时遇到开引号：结束当前叙述片段，开始引号片段；
- 遇到栈顶对应的闭引号：出栈；栈变空时结束引号片段（片段包含两侧引号）；
- 栈非空时遇到其他开引号：只入栈，不切分；同形引号须给外层留出闭合符；
- 遇到与栈顶不匹配、但与更外层匹配的闭引号：视为内层引号漏闭合，弹出到该层；
- 遇到完全不匹配的闭引号：忽略并记录问题。

段落结束时引号仍未闭合，而下一段以同一种开引号开头，就是中文小说常见的
“多段连续对白只在最后一段闭合”的写法，下一段的首个引号片段记
``continues_from``，S4 会继承上一片段的说话人。
"""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field

from n2s.core.ids import segment_id
from n2s.core.models_internal import Issue, Paragraph, Segment, SegmentKind
from n2s.ingest.config import QuoteConfig

SEGMENTER_VERSION = "5"


@dataclass
class _ParagraphScan:
    """单个段落的扫描结果，偏移相对于段落起点。"""

    spans: list[tuple[SegmentKind, str | None, int, int]] = field(default_factory=list)
    open_at_end: str | None = None
    problems: list[tuple[str, str, int]] = field(default_factory=list)


def _mark_positions(text: str, marks: set[str]) -> Iterator[int]:
    escaped = False
    for i, char in enumerate(text):
        if char in marks and not (escaped and char in "\"'"):
            # 有大小写的字母之间可用撇号，汉字紧邻闭引号则很常见。
            if not (
                char in "'’"
                and 0 < i < len(text) - 1
                and text[i - 1].lower() != text[i - 1].upper()
                and text[i + 1].lower() != text[i + 1].upper()
            ):
                yield i
        escaped = char == "\\" and not escaped


def _scan(text: str, closers: dict[str, str]) -> _ParagraphScan:
    """扫描一个段落，返回片段区间、段尾未闭合的外层开引号和发现的问题。"""
    scan = _ParagraphScan()
    positions = list(_mark_positions(text, set(closers) | set(closers.values())))
    # 先给后文完整的异形引号预留闭合符，避免残缺内层吞掉下一段引语。
    remaining: Counter[str] = Counter()
    unpaired = set()
    for i in reversed(positions):
        char = text[i]
        close = closers.get(char, char)
        if close == char:
            remaining[char] += 1
        elif remaining[close]:
            remaining[close] -= 1
        else:
            unpaired.add(i)
    pending: Counter[str] = Counter()
    stack: list[str] = []
    span_start = 0

    def end_span(kind: SegmentKind, style: str | None, end: int) -> None:
        nonlocal span_start
        if end > span_start:
            scan.spans.append((kind, style, span_start, end))
        span_start = end

    for index in positions:
        char = text[index]
        close = closers.get(char, char)
        if close == char:
            remaining[char] -= 1
        elif index not in unpaired:
            remaining[close] += 1
        if char in closers and (
            not pending[char]
            or (
                char != closers[stack[-1]]
                and remaining[char] > pending[char]
                and remaining[closers[stack[-1]]] >= pending[closers[stack[-1]]]
            )
        ):
            if not stack:
                end_span("narration", None, index)
            stack.append(char)
            pending[closers[char]] += 1
            continue
        if not pending[char]:
            scan.problems.append(("ING_QUOTE_UNMATCHED_CLOSE", char, index))
            continue
        while closers[stack[-1]] != char:
            scan.problems.append(("ING_QUOTE_INNER_UNCLOSED", stack[-1], index))
            pending[closers[stack.pop()]] -= 1
        pending[char] -= 1
        stack.pop()
        if not stack:
            end_span("quote", text[span_start], index + 1)

    if stack:
        for inner in stack[1:]:
            scan.problems.append(("ING_QUOTE_INNER_UNCLOSED", inner, len(text)))
        # 未闭合部分一直延伸到段尾，仍按引号片段处理；是否续接由调用方结合下一段判断。
        scan.open_at_end = stack[0]
        end_span("quote", stack[0], len(text))
    else:
        end_span("narration", None, len(text))
    return scan


def _unclosed_issue(open_char: str, segment: Segment) -> Issue:
    return Issue(
        level="warning",
        code="ING_QUOTE_UNCLOSED",
        message=f"quote opened with {open_char!r} is not closed in its paragraph",
        location=segment.id,
    )


def split_segments(
    paragraphs: list[Paragraph], cfg: QuoteConfig | None = None
) -> tuple[list[Segment], list[Issue]]:
    """把段落切分为片段，返回 ``(片段列表, 问题列表)``。

    片段 ID 为“段落 ID + 段内序号”。偏移换算为全文偏移。
    """
    closers = (cfg or QuoteConfig()).closers()
    segments: list[Segment] = []
    issues: list[Issue] = []
    pending: tuple[str, Segment] | None = None

    for paragraph in paragraphs:
        scan = _scan(paragraph.text, closers)
        paragraph_segments = [
            Segment(
                id=segment_id(paragraph.id, number),
                paragraph_id=paragraph.id,
                kind=kind,
                quote_style=style,
                char_start=paragraph.char_start + start,
                char_end=paragraph.char_start + end,
                text=paragraph.text[start:end],
            )
            for number, (kind, style, start, end) in enumerate(scan.spans, start=1)
        ]

        if pending is not None:
            open_char, previous = pending
            first = paragraph_segments[0] if paragraph_segments else None
            if first is not None and first.kind == "quote" and first.quote_style == open_char:
                first.continues_from = previous.id
            else:
                issues.append(_unclosed_issue(open_char, previous))

        issues.extend(
            Issue(
                level="warning",
                code=code,
                message=f"unbalanced quote mark {char!r} at paragraph offset {offset}",
                location=paragraph.id,
            )
            for code, char, offset in scan.problems
        )

        pending = (scan.open_at_end, paragraph_segments[-1]) if scan.open_at_end else None
        segments.extend(paragraph_segments)

    if pending is not None:
        issues.append(_unclosed_issue(*pending))
    return segments, issues
