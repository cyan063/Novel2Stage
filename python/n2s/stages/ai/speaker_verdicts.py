"""Read short, isolated dialogue excerpts without access to earlier predictions."""

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

from n2s.core.ids import sha256_text
from n2s.core.io import dump_canonical_json
from n2s.core.models_internal import Issue
from n2s.llm import (
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
    Sampling,
)
from n2s.llm.prompts import load_prompt


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    segment_id: str
    role: Literal["spoken", "inner", "mention", "unknown"]
    subject: str | None
    evidence: str | None
    reaction: str | None


class _Review(BaseModel):
    items: list[Reading]


class AuditReceipt(BaseModel):
    key: str
    reading: Reading


@dataclass(frozen=True)
class LocalEvidence:
    name: str
    cid: str
    source_id: str
    text: str


@dataclass(frozen=True)
class Challenge:
    segment_id: str
    chapter: str | None
    before: str
    text: str
    after: str
    reason: str
    candidates: tuple[LocalEvidence, ...]
    reaction_id: str | None = None
    reaction_text: str = ""
    deferred: bool = False

    def excerpt(self) -> dict[str, str]:
        return {
            "id": self.segment_id,
            "before": self.before,
            "quote": self.text,
            "after": self.after,
        }

    def validate(self, row: Reading) -> LocalEvidence | None:
        if (
            row.segment_id != self.segment_id
            or row.role != "spoken"
            or not row.subject
            or not row.evidence
        ):
            return None
        # A name alone, a line copied from another case or a self-citation
        # cannot establish authorship. The program determines possible agents.
        if row.subject not in row.evidence or len(row.evidence.strip()) <= len(row.subject):
            return None
        matches = [
            h
            for h in self.candidates
            if h.name == row.subject
            and (row.evidence in h.text or h.text in row.evidence)
            and row.evidence in self.before
        ]
        if len(matches) != 1:
            return None
        if self.reaction_id is not None and (
            not row.reaction
            or len(row.reaction.strip()) < 3
            or row.reaction not in self.after
            or (self.reaction_text not in row.reaction and row.reaction not in self.reaction_text)
        ):
            return None
        return matches[0]


def read_challenges(
    challenges: Sequence[Challenge],
    llm: LLMClient | None,
    model_key: str,
    prior: dict[str, AuditReceipt],
    targets: set[str] | None,
    issues: list[Issue],
) -> dict[str, AuditReceipt]:
    """Reuse a reading only for unchanged visible text; recheck local facts later."""
    if not challenges:
        return {}
    template = load_prompt("s4_context_audit")
    stamp = sha256_text(dump_canonical_json([model_key, template.model_dump()]))
    pending = defaultdict(list)
    keys = {}
    readings = {}
    for item in challenges:
        sid = item.segment_id
        keys[sid] = sha256_text(dump_canonical_json([stamp, item.before, item.text, item.after]))
        old = prior.get(sid)
        if old and old.key == keys[sid] and old.reading.segment_id == sid:
            readings[sid] = old
        elif (
            llm is not None
            and (item.candidates or item.deferred)
            and (targets is None or sid in targets)
        ):
            pending[item.chapter].append(item)

    def request(batch):
        prompt = template.render(cases=[i.excerpt() for i in batch])
        try:
            rows = llm.complete_structured(
                stage="s4_context_audit",
                prompt=prompt,
                output_model=_Review,
                sampling=Sampling(
                    purpose="context_audit", temperature=0.0, max_tokens=384 + 224 * len(batch)
                ),
            ).value.items
        except (ContextOverflow, LLMTransportError, LLMOutputInvalid, PrivacyBlocked) as error:
            if isinstance(error, ContextOverflow) and len(batch) > 1:
                middle = len(batch) // 2
                request(batch[:middle])
                request(batch[middle:])
                return
            issues.append(
                Issue(
                    level="warning",
                    code="S4_SPEAKER_REQUEST",
                    location=batch[0].segment_id,
                    message=f"独立对白复核未完成，保留原判断。{type(error).__name__}",
                )
            )
            return
        counts = Counter(r.segment_id for r in rows)
        asked = {i.segment_id: i for i in batch}
        for r in rows:
            sid = r.segment_id
            if sid not in asked or counts[sid] != 1:
                continue
            item = asked[sid]
            # Never retain fabricated or cross-case text in a project.
            if r.role == "unknown":
                r = Reading(
                    segment_id=sid, role="unknown", subject=None, evidence=None, reaction=None
                )
            elif (
                not r.evidence
                or r.evidence not in item.before
                or (r.subject and r.subject not in r.evidence)
                or (r.reaction and r.reaction not in item.after)
            ):
                continue
            readings[sid] = AuditReceipt(key=keys[sid], reading=r)

    for group in pending.values():
        for start in range(0, len(group), 6):
            request(group[start : start + 6])
    return readings
