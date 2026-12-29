"""表情近义回退链（设计文档 6.8 / 6.16.3）。

15 种受控表情的确定性回退顺序（末端统一收敛至 ``neutral``）。放在 ``core`` 是因为它既被素材解析
（``resolvers``）使用，也被工坊的素材需求清单（``studio``）使用，而两者之间不允许互相依赖。
"""

from collections.abc import Iterable

# 15 种受控表情的确定性近义回退链（末端统一收敛至 neutral）
EXPRESSION_FALLBACK_CHAIN: dict[str, tuple[str, ...]] = {
    "neutral": ("neutral", "calm", "serious"),
    "happy": ("happy", "proud", "surprised", "neutral"),
    "affection": ("affection", "happy", "shy", "neutral"),
    "proud": ("proud", "happy", "serious", "neutral"),
    "sad": ("sad", "bitter", "gloomy", "hurt", "neutral"),
    "bitter": ("bitter", "sad", "gloomy", "awkward", "neutral"),
    "gloomy": ("gloomy", "sad", "bitter", "thinking", "neutral"),
    "hurt": ("hurt", "sad", "afraid", "bitter", "neutral"),
    "angry": ("angry", "serious", "gloomy", "neutral"),
    "serious": ("serious", "thinking", "doubt", "neutral"),
    "thinking": ("thinking", "doubt", "serious", "gloomy", "neutral"),
    "doubt": ("doubt", "thinking", "surprised", "serious", "neutral"),
    "surprised": ("surprised", "afraid", "awkward", "doubt", "neutral"),
    "afraid": ("afraid", "awkward", "hurt", "surprised", "sad", "neutral"),
    "awkward": ("awkward", "afraid", "bitter", "surprised", "sad", "neutral"),
    "shy": ("shy", "awkward", "happy", "neutral"),
}


def resolve_expression_fallback(
    requested_expression: str | None,
    available_expressions: Iterable[str],
) -> str | None:
    """在可用表情集合中按确定性近义回退链寻找最匹配的表情。"""
    avail_map = {e.strip().lower(): e for e in available_expressions if e and e.strip()}
    if not avail_map:
        return None
    req = (requested_expression or "neutral").strip().lower()
    if req in avail_map:
        return avail_map[req]
    chain = EXPRESSION_FALLBACK_CHAIN.get(req, (req, "neutral"))
    for cand in chain:
        if cand in avail_map:
            return avail_map[cand]
    if "neutral" in avail_map:
        return avail_map["neutral"]
    return next(iter(avail_map.values()))
