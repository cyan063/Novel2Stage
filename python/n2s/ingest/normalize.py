"""原文规范化（设计文档 6.3 节，normalizer_version = "1"）。

规则：
1. 换行统一为 ``\\n``，去掉 BOM；
2. Unicode NFC（不做 NFKC，以免把全角标点改成半角）；
3. 去掉每行首尾空白，包括全角空格 U+3000、不换行空格 U+00A0 和段首缩进；
4. 连续空行压缩为一个，文首文末的空行去掉；
5. 去掉零宽字符 U+200B–U+200D 和 U+FEFF；
6. 不改动标点、引号和文字内容。

规则有任何变化都必须提升 ``NORMALIZER_VERSION``，因为它会改变全文哈希和所有偏移。
"""

import hashlib
import re
import unicodedata

from n2s.core.models_internal import LineOffset, NormalizedText

NORMALIZER_VERSION = "1"

_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_ZERO_WIDTH = re.compile("[\u200b-\u200d\ufeff]")


def _raw_lines(text: str) -> list[tuple[int, str]]:
    """按任意换行符切分原始文本，返回 ``(行首偏移, 行内容)``，行内容不含换行符。"""
    lines: list[tuple[int, str]] = []
    start = 0
    for match in _LINE_BREAK.finditer(text):
        lines.append((start, text[start : match.start()]))
        start = match.end()
    lines.append((start, text[start:]))
    return lines


def _is_dropped(char: str) -> bool:
    """行首尾会被去掉的字符：空白或零宽字符。"""
    return char.isspace() or _ZERO_WIDTH.match(char) is not None


def _kept_span(line: str) -> tuple[int, int]:
    """原始行中去掉首尾空白和零宽字符后剩余部分的区间，用于生成偏移映射。"""
    start, end = 0, len(line)
    while start < end and _is_dropped(line[start]):
        start += 1
    while end > start and _is_dropped(line[end - 1]):
        end -= 1
    return start, end


def normalize(text: str) -> NormalizedText:
    """规范化已解码的原文，并记录每个非空行到原始文本的偏移映射。

    该函数是幂等的：``normalize(normalize(x).text).text == normalize(x).text``。
    """
    lines: list[str] = []
    offset_map: list[LineOffset] = []
    position = 0
    pending_blank = False
    for raw_start, raw_line in _raw_lines(text):
        line = unicodedata.normalize("NFC", _ZERO_WIDTH.sub("", raw_line)).strip()
        if not line:
            # 只在已有内容之后记住“出现过空行”，从而去掉文首空行；
            # 真正写入空行要等到下一个非空行出现，从而去掉文末空行并压缩连续空行。
            pending_blank = bool(lines)
            continue
        if pending_blank:
            lines.append("")
            position += 1
            pending_blank = False
        span_start, span_end = _kept_span(raw_line)
        offset_map.append(
            LineOffset(
                norm_start=position,
                norm_end=position + len(line),
                raw_start=raw_start + span_start,
                raw_end=raw_start + span_end,
            )
        )
        lines.append(line)
        position += len(line) + 1

    normalized = "\n".join(lines)
    return NormalizedText(
        text=normalized,
        normalizer_version=NORMALIZER_VERSION,
        sha256=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        offset_map=offset_map,
    )
