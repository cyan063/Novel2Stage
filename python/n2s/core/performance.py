"""Phrase anchors use Unicode code points and one-based occurrences, including overlaps."""

from collections.abc import Container, Iterator
from typing import Any, Literal

from pydantic import BaseModel, Field

from n2s.core.vocab import Vocab

# These gestures have an on-stage implementation in both reference players.
PERFORMANCE_ACTIONS = frozenset(
    {"nod", "shake_head", "bow", "tremble", "jump", "step_forward", "step_back", "turn_away"}
)

EFFECT_SOUNDS = {
    "impact_slash": ("sword_swing", "whoosh"),
    "clash": ("sword_clash",),
    "character_hit": ("punch", "kick", "slap", "impact", "sword_clash"),
    "arrow": ("arrow_shot",),
    "shatter": ("glass_break", "bowl_break"),
    "muzzle": ("gunshot",),
    "lightning": ("thunder",),
}


class PerformanceStep(BaseModel):
    expression: str | None = None
    action: str | None = None
    hold_ms: int = Field(default=0, ge=0)
    intensity: Literal["restrained", "normal", "strong"] = "normal"


class PhrasePerformance(BaseModel):
    after_text: str = Field(min_length=1)
    occurrence: int | None = Field(default=None, ge=1)
    actor: str
    steps: list[PerformanceStep] = Field(min_length=1)


class CompiledPerformance(PhrasePerformance):
    after_chars: int = Field(ge=1)


def phrase_ends(text: str, phrase: str) -> Iterator[int]:
    if not phrase:
        return
    start = text.find(phrase)
    while start >= 0:
        yield start + len(phrase)
        start = text.find(phrase, start + 1)


def phrase_end(text: str, phrase: str, occurrence: int | None) -> int | None:
    ends = phrase_ends(text, phrase)
    if occurrence is None:
        first = next(ends, None)
        return first if next(ends, None) is None else None
    return next((end for index, end in enumerate(ends, 1) if index == occurrence), None)


def resolve_performance(
    cue: PhrasePerformance, text: str, cast: Container[str], vocab: Vocab
) -> int:
    if cue.actor not in cast:
        raise ValueError("角色不在角色表中")
    end = phrase_end(text, cue.after_text, cue.occurrence)
    if end is None:
        raise ValueError("原文找不到指定词或出现多次，请重选原词或指定 occurrence")
    for step in cue.steps:
        if step.expression is not None and step.expression not in vocab.expressions:
            raise ValueError(f"未知表情 {step.expression}")
        if step.action is not None and step.action not in PERFORMANCE_ACTIONS & vocab.actions:
            raise ValueError(f"不支持的句内动作 {step.action}")
        if not (step.expression or step.action or step.hold_ms):
            raise ValueError("空拍缺少保持时长")
    return end


def block_performances(
    text: str,
    extensions: dict[str, Any],
    cast: Container[str],
    vocab: Vocab,
    errors: list[str] | None = None,
) -> list[CompiledPerformance]:
    direction = extensions.get("n2s.direction")
    if not isinstance(direction, dict) or "performances" not in direction:
        return []
    items = direction["performances"]
    if not isinstance(items, list):
        if errors is not None:
            errors.append("performances 必须是数组")
        return []
    result = []
    for i, item in enumerate(items):
        try:
            cue = CompiledPerformance.model_validate(item)
            # An overlay can edit the text after the package was compiled.
            cue.after_chars = resolve_performance(cue, text, cast, vocab)
        except ValueError as exc:
            if errors is not None:
                errors.append(f"performances[{i}] {exc}")
            continue
        result.append(cue)
    return sorted(result, key=lambda cue: cue.after_chars)
