"""长叙述分句（FR-ING-7，设计文档 6.3 节“分句”）。

分句只决定对话框里的显示单位，**一个字都不改**：返回的区间按顺序拼接后严格
等于输入文本。规则：

1. 在句末标点 ``。！？…`` 处切分，紧跟其后的句末标点和闭引号、闭括号归入前一句；
2. 仍超过 ``max_chars`` 的句子，在 ``，；`` 处再切，并贪心合并相邻小段，使每段尽量长
   但不超过上限；
3. 没有可切位置的超长部分，按 ``max_chars`` 硬切。
"""

import itertools

from n2s.core.sentences import NO_LINE_START, SOFT_BREAK, break_after, sentence_spans


def _pack(
    text: str, start: int, end: int, points: list[int], max_chars: int
) -> list[tuple[int, int]]:
    """在候选切分点中贪心选择，使每段不超过 ``max_chars``；单段过长时硬切。"""
    pieces: list[tuple[int, int]] = []
    bounds = [start, *points, end]
    piece_start = start
    for previous, current in itertools.pairwise(bounds):
        if current - piece_start > max_chars and previous > piece_start:
            pieces.append((piece_start, previous))
            piece_start = previous
        while current - piece_start > max_chars:
            cut = piece_start + max_chars
            while cut > piece_start + 1 and text[cut] in NO_LINE_START:
                cut -= 1
            pieces.append((piece_start, cut))
            piece_start = cut
    if piece_start < end:
        pieces.append((piece_start, end))
    return pieces


def split_sentences(text: str, max_chars: int = 120) -> list[tuple[int, int]]:
    """把 ``text`` 切成显示单位，返回相对偏移 ``(start, end)`` 列表；空文本返回空列表。"""
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    if not text:
        return []
    result: list[tuple[int, int]] = []
    for start, end in sentence_spans(text):
        if end - start <= max_chars:
            result.append((start, end))
        else:
            soft_points = break_after(text, start, end, SOFT_BREAK)
            result.extend(_pack(text, start, end, soft_points, max_chars))
    return result
