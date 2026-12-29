"""Shared project context for adaptation and asset prompts."""

import re

STORY_BRIEF_MAX_CHARS = 600
UNCERTAIN_NARRATION = re.compile(r"据说|传闻|传言|听说|似乎|也许|或许|假如|如果|[？?]")


def story_brief_context(brief: str) -> str:
    if not brief:
        return ""
    return (
        "作品简介（全书背景，仅使用与当前任务相关的部分。"
        "如有冲突，以当前原文和人物、地点的明确描述为准）：\n" + brief
    )
