"""Stage positions, facing, speaker visibility and portrait defaults."""

from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Literal

from n2s.core.models_internal import (
    EntityCharacter,
    SegmentAnnotation,
    StageRelation,
)

_UNPLACED_ROLES = frozenset(("char_unknown", "char_crowd", "char_narrator"))


def resolve_baseline_expression(c_obj: EntityCharacter | None, variant: str | None = None) -> str:
    """造型只选择素材，表情基线使用当前场景已知的角色设定。"""
    return c_obj.default_expression if c_obj and c_obj.default_expression else "neutral"


STAGE_SLOTS: tuple[str, ...] = ("L3", "L2", "L1", "M", "R1", "R2", "R3")
SLOT_X = dict(zip(STAGE_SLOTS, (0.12, 0.23, 0.34, 0.5, 0.66, 0.77, 0.88), strict=True))


LEFT_WING_SLOTS: tuple[str, ...] = ("L1", "L2", "L3")


RIGHT_WING_SLOTS: tuple[str, ...] = ("R1", "R2", "R3")


DEFAULT_ALLOCATION_ORDER: tuple[str, ...] = ("L1", "R1", "L2", "R2", "M", "L3", "R3")


_SLOT_ORDER: dict[str, int] = {
    "SL": -1,
    "offscreen_left": -1,
    "L3": 0,
    "far_left": 0,
    "L2": 1,
    "L1": 2,
    "left": 2,
    "M": 3,
    "center": 3,
    "R1": 4,
    "right": 4,
    "R2": 5,
    "R3": 6,
    "far_right": 6,
    "SR": 7,
    "offscreen_right": 7,
}


def _relation_cost(
    relation: StageRelation | None, subjects: tuple[int, ...], anchors: tuple[int, ...]
) -> int | None:
    """Rank valid layouts by spacing. None means the slots cannot express the cue."""
    positions = subjects + anchors
    span = max(positions) - min(positions)
    if relation == "beside":
        return 0 if span == len(positions) - 1 and len(positions) > 1 else None
    if relation == "across":
        if anchors:
            opposite = (max(subjects) < 3 < min(anchors)) or (max(anchors) < 3 < min(subjects))
        else:
            opposite = min(subjects) < 3 < max(subjects)
        return span if opposite else None
    if relation == "apart":
        if len(positions) < 2:
            return None
        gap = (
            min(abs(subject - anchor) for subject in subjects for anchor in anchors)
            if anchors
            else min(b - a for a, b in pairwise(sorted(subjects)))
        )
        return -gap if gap > 1 else None
    if relation == "between":
        return (
            span
            if len(anchors) >= 2 and min(anchors) < min(subjects) <= max(subjects) < max(anchors)
            else None
        )
    if relation == "around":
        return (
            span
            if anchors and min(subjects) < min(anchors) <= max(anchors) < max(subjects)
            else None
        )
    if relation == "left_of":
        return min(anchors) - max(subjects) if anchors and max(subjects) < min(anchors) else None
    if relation == "right_of":
        return min(subjects) - max(anchors) if anchors and max(anchors) < min(subjects) else None
    return 0


@dataclass
class S5Config:
    max_on_stage: int = 7
    idle_blocks: int | None = None


@dataclass
class _OnStageSlot:
    character_id: str
    position: str
    facing: Literal["left", "right"]
    expression: str
    variant: str | None
    backstage: bool = False
    last_active_step: int = 0
    x: float | None = None
    depth: float = 0

    @property
    def screen_x(self) -> float:
        return self.x if self.x is not None else SLOT_X.get(self.position, 0.5)

    def placement(self, *, explicit: bool = False) -> dict:
        if not explicit and self.x is None and not self.depth:
            return {}
        return {"n2s.position": {"x": self.screen_x, "depth": self.depth}}

    def clone(self) -> "_OnStageSlot":
        return replace(self)


def _default_facing(position: str) -> Literal["left", "right"]:
    if position in ("R1", "R2", "R3", "right", "far_right", "SR", "offscreen_right"):
        return "left"
    return "right"


TURN_ORIGIN = "n2s.staging_turn_origin"


def _turn_origin(ann: SegmentAnnotation) -> dict[str, str]:
    # S8 can defer this component of a placement if S6 times the gesture to a word.
    return {TURN_ORIGIN: ann.segment_id} if ann.action == "turn_away" else {}


def _facing_toward(my_pos: str, target_pos: str | None, action: str) -> Literal["left", "right"]:
    base = _default_facing(my_pos)
    if (
        target_pos
        and my_pos in _SLOT_ORDER
        and target_pos in _SLOT_ORDER
        and _SLOT_ORDER[my_pos] != _SLOT_ORDER[target_pos]
    ):
        base = "right" if _SLOT_ORDER[target_pos] > _SLOT_ORDER[my_pos] else "left"
    if action == "turn_away":
        return "left" if base == "right" else "right"
    return base


def _offscreen_anchor(position: str) -> Literal["SL", "SR"]:
    if position in ("R1", "R2", "R3", "right", "far_right", "SR", "offscreen_right"):
        return "SR"
    return "SL"
