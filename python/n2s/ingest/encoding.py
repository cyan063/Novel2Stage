"""原始字节的编码识别（FR-ING-1）。

识别顺序：

1. UTF-8 BOM；
2. 严格 UTF-8 解码；
3. 严格 GB18030 解码，且解码结果中汉字和全角标点占比足够高。charset-normalizer
   对几十字节的短中文文本容易误判（例如判成 cp874），所以中文编码优先单独检查；
4. charset-normalizer 统计识别，用于其他编码。

GBK、GB2312 一律提升为其超集 GB18030，避免生僻字解码失败。
"""

import codecs
from dataclasses import dataclass

from charset_normalizer import from_bytes

_GB_FAMILY = {"gb2312", "gbk", "cp936", "gb18030", "hz"}

# 判定为中文文本所需的最低 CJK 字符占比（不计空白和 ASCII）。
_MIN_CJK_RATIO = 0.6


@dataclass(frozen=True)
class EncodingGuess:
    """编码识别结果。``confidence`` 取值 0–1，低于阈值时调用方应要求用户显式指定。"""

    encoding: str
    confidence: float


def _is_cjk(char: str) -> bool:
    """汉字、CJK 标点、全角符号。"""
    code = ord(char)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x20000 <= code <= 0x3134F
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
        or 0x2010 <= code <= 0x2027
    )


def _cjk_ratio(text: str) -> float:
    """非 ASCII、非空白字符中 CJK 字符的占比；没有这类字符时为 0。"""
    relevant = [char for char in text if ord(char) > 0x7F and not char.isspace()]
    if not relevant:
        return 0.0
    return sum(1 for char in relevant if _is_cjk(char)) / len(relevant)


def detect_encoding(raw: bytes) -> EncodingGuess | None:
    """识别 ``raw`` 的文本编码；完全无法识别时返回 ``None``。"""
    if raw.startswith(codecs.BOM_UTF8):
        return EncodingGuess("utf-8-sig", 1.0)
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    else:
        return EncodingGuess("utf-8", 1.0)

    try:
        gb_text = raw.decode("gb18030")
    except UnicodeDecodeError:
        pass
    else:
        ratio = _cjk_ratio(gb_text)
        if ratio >= _MIN_CJK_RATIO:
            return EncodingGuess("gb18030", ratio)

    best = from_bytes(raw).best()
    if best is None:
        return None
    encoding = best.encoding.lower()
    if encoding in _GB_FAMILY:
        encoding = "gb18030"
    return EncodingGuess(encoding, max(0.0, 1.0 - best.chaos))
