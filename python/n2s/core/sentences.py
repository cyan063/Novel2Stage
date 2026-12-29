"""口径统一的原文句界，不含面向屏幕的强制分行。"""

import itertools
from collections.abc import Iterator

_SENTENCE_END = frozenset("。！？!?…")
_TRAILING = frozenset('。！？!?…”」』’"）)】》')
SOFT_BREAK = frozenset("，；,;")
_CONTINUATION = SOFT_BREAK | frozenset("、：:")
NO_LINE_START = _CONTINUATION | _TRAILING


def break_after(text: str, start: int, end: int, marks: frozenset[str]) -> list[int]:
    """返回 ``[start, end)`` 内的切分点（切分点之后开始新的一段），不含 ``end``。"""
    points: list[int] = []
    index = start
    while index < end:
        if text[index] in marks:
            index += 1
            while index < end and text[index] in _TRAILING:
                index += 1
            if index < end and text[index] not in _CONTINUATION:
                points.append(index)
        else:
            index += 1
    return points


def sentence_spans(text: str) -> Iterator[tuple[int, int]]:
    if text:
        bounds = [0, *break_after(text, 0, len(text), _SENTENCE_END), len(text)]
        yield from itertools.pairwise(bounds)
