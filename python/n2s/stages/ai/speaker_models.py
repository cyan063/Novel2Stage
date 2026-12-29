"""Structured responses for identifying speakers and reviewing disputed turns."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, PrivateAttr

from n2s.core.ids import paragraph_id


def _paragraph_ref(value: object) -> object:
    # Some endpoints abbreviate p_000010 to 10 or "10". These are absolute
    # document IDs. Evidence and excerpt membership are still checked below.
    if isinstance(value, str) and re.fullmatch(r"(?:p_)?[0-9]{1,9}", value):
        value = int(value.removeprefix("p_"))
    if type(value) is int and 0 < value < 1_000_000_000:
        return paragraph_id(value)
    return value


ParagraphRef = Annotated[str, BeforeValidator(_paragraph_ref)]


class SpeakerReading(BaseModel):
    segment_id: str
    role: Literal["spoken", "inner", "mention", "unknown"]
    speaker_id: str | None
    unlisted_speaker: str | None = None
    evidence_paragraph: ParagraphRef | None
    evidence: str | None
    turn_basis: (
        Literal[
            "explicit_cue",
            "prior_action_lead",
            "reply_to_prev",
            "continue_same",
            "self_identification",
            "uncertain",
        ]
        | None
    ) = None
    anchor_ref: str | None = None
    reviewed: bool = False
    provisional: bool = False
    depth: int = 0
    # Never take the model's word for whether it may certify another turn.
    _can_anchor: bool = PrivateAttr(default=False)
    _isolated: bool = PrivateAttr(default=False)
    _suggestion: str | None = PrivateAttr(default=None)


class _Readings(BaseModel):
    items: list[SpeakerReading]


class _SpeakerDecision(BaseModel):
    segment_id: str
    role: Literal["spoken", "inner", "mention", "unknown"]
    speaker_id: str | None
    unlisted_speaker: str | None = None
    addressee_id: str | None = None
    addressed_as: str | None = None
    basis: Literal["attribution", "exchange", "self_identification", "quotation", "uncertain"]
    paragraphs: list[ParagraphRef]


class _Decisions(BaseModel):
    items: list[_SpeakerDecision]


class _TurnReading(BaseModel):
    role: Literal["spoken", "inner", "mention", "unknown"]
    speaker_id: str | None
    supporting_lines: list[int]
