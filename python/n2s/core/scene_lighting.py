"""Recognize explicit narrative changes of period while preserving the source text."""

import re

TIME_CUE = "n2s.time_of_day"
ART_TIME = "n2s.art_time_of_day"

_PERIODS = {
    "黎明": "dawn",
    "拂晓": "dawn",
    "清晨": "morning",
    "早晨": "morning",
    "早上": "morning",
    "上午": "morning",
    "正午": "noon",
    "中午": "noon",
    "白天": "noon",
    "午后": "afternoon",
    "下午": "afternoon",
    "黄昏": "dusk",
    "傍晚": "dusk",
    "日暮": "dusk",
    "夜晚": "night",
    "晚上": "night",
    "入夜": "night",
    "深夜": "late_night",
    "半夜": "late_night",
    "午夜": "late_night",
    "凌晨": "late_night",
}
_PERIOD_PATTERN = "|".join(_PERIODS)
_CLOCK_SUFFIX = r"(?:[零〇一二两三四五六七八九十\d]{1,3}(?:点|时)(?:半|\d{1,2}分)?)?"
_TIME_CHANGE = re.compile(
    rf"^(?:(?:(?:时间|时辰)(?:不知不觉(?:间)?)?|转眼(?:间)?|"
    rf"不知不觉(?:间)?|此时)?[，, ]*(?:已经|已|又|便|就)?"
    rf"(?:来到了|来到|到了|到|是|进入了?|已是)|直到)(?P<period>{_PERIOD_PATTERN})"
    rf"{_CLOCK_SUFFIX}(?:时分|的时候|时)?(?=$|[，。；、！？,.!?:：\s])"
    rf"|^(?P<header>{_PERIOD_PATTERN}){_CLOCK_SUFFIX}(?:时分|的时候|时)?(?=[，。；：,;:]|$)"
)


def narrative_time_cue(text: str) -> str | None:
    """Recognize transitions and time headings, rather than mere mentions of a period."""
    match = _TIME_CHANGE.match(text.strip())
    return _PERIODS[match.group("period") or match.group("header")] if match else None
