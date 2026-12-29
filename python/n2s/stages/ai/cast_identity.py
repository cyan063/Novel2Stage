"""Cross-check contextual identity links against the selected manuscript."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence

from pydantic import BaseModel, Field

from n2s.core.models_internal import EntityCharacter, Issue, MergeDecision, SourceDocument
from n2s.llm import (
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
    Sampling,
)
from n2s.llm.prompts import load_prompt
from n2s.stages.ai.cast_names import (
    _GENERIC_TERMS,
    _interacting_names,
    _multiple_holders,
    _question_answer_pairs,
)
from n2s.stages.ai.speaker_models import ParagraphRef

_DESCRIPTION = re.compile(
    r"(?:男人|女人|男子|女子|男孩|女孩|姑娘|小伙子|老者|老人|少年|少女|青年|"
    r"陌生人|神秘人|衣人|面人|蒙面客|黑影|人影|有人|来人|陌生声音)$"
)
_REASON = "跨段身份复核"
_FAILURES = (LLMOutputInvalid, LLMTransportError, ContextOverflow, PrivacyBlocked)


class _Attribution(BaseModel):
    alias: str
    name: str
    alias_ref: ParagraphRef
    name_ref: ParagraphRef
    support: str
    confidence: float = Field(ge=0, le=1)


class _Link(_Attribution):
    support_ref: ParagraphRef

    def grounded(self, source: dict[str, str]) -> bool:
        return (
            len({self.alias_ref, self.name_ref, self.support_ref}) == 3
            and self.alias in source.get(self.alias_ref, "")
            and self.name in source.get(self.name_ref, "")
            and 4 <= len(self.support.strip()) <= 80
            and self.support in source.get(self.support_ref, "")
        )


class _Proof(_Attribution):
    corroboration: str

    def grounded(self, source: dict[str, str]) -> bool:
        return (
            self.alias_ref != self.name_ref
            and self.alias in self.support
            and self.name in self.corroboration
            and 4 <= len(self.support.strip()) <= 80
            and self.support in source.get(self.alias_ref, "")
            and 4 <= len(self.corroboration.strip()) <= 80
            and self.corroboration in source.get(self.name_ref, "")
            and self.corroboration != self.support
        )

    def connected(self, facts: list[list[str]]) -> bool:
        """Require both excerpts to identify the same third party by verified different names."""
        return any(
            a != b
            and a in self.support
            and b in self.corroboration
            and a not in self.alias
            and b not in self.name
            for names in facts
            if not {self.alias, self.name}.intersection(names)
            for a in names
            for b in names
        )


class _Links(BaseModel):
    links: list[_Link]


class _Proofs(BaseModel):
    links: list[_Proof]


def _bridge_index(
    source: dict[str, str], facts: list[list[str]], labels: list[str], names: list[str]
) -> dict[str, list[str]]:
    """Only spend a third request where two passages could connect via a known person."""
    result = {}
    for group in facts:
        for term in group:
            pids = [
                pid
                for pid, text in source.items()
                if term in text and any(n in text for n in [*labels, *names] if n not in group)
            ]
            if pids:
                result[term] = pids
    return result if any(len(set(g) & result.keys()) >= 2 for g in facts) else {}


def _windows(document: SourceDocument) -> Iterator[dict[str, str]]:
    """Keep neighbouring chapters together but never bridge a gap in a selection."""
    window: dict[str, str] = {}
    size = 0
    last = None
    for p in document.paragraphs:
        number = int(p.id[2:]) if re.fullmatch(r"p_\d+", p.id) else None
        if window and (size + len(p.text) > 5600 or (last and number and number > last + 1)):
            yield window
            window = {}
            size = 0
        last = number
        if p.is_heading:
            continue
        window[p.id] = p.text[:1200]
        size += len(window[p.id])
    if window:
        yield window


def _read_links(
    llm: LLMClient,
    source: dict[str, str],
    labels: list[str],
    names: list[str],
    facts: list[list[str]],
    issues: list[Issue],
    *,
    verify: bool,
    bridge: dict[str, list[str]] | None = None,
) -> dict[str, _Link | _Proof]:
    # The second reading never sees the first answer or a proposed mapping.
    stage = "s2_identity_check" if bridge else "s2_identity"
    prompt = load_prompt(
        stage,
        source=source,
        labels=labels,
        names=names,
        facts=[" = ".join(f) for f in facts],
        verify=verify,
        bridge=bridge,
    )
    try:
        rows = llm.complete_structured(
            stage=stage,
            prompt=prompt,
            output_model=_Proofs if bridge else _Links,
            sampling=Sampling(
                temperature=0.0,
                purpose="review" if verify else "initial",
                max_tokens=512 + (320 if bridge else 220) * len(labels),
            ),
        ).value.links
    except _FAILURES as error:
        issues.append(
            Issue(
                level="warning",
                code="S2_IDENTITY_FALLBACK",
                message=f"跨段身份复核未完成，保留未确认的称呼。{type(error).__name__}",
                location=next(iter(source)),
            )
        )
        return {}
    counts = Counter(r.alias for r in rows)
    return {
        r.alias: r
        for r in rows
        if counts[r.alias] == 1 and r.alias in labels and r.name in names and r.grounded(source)
    }


def contextual_links(
    document: SourceDocument,
    by_name: dict[str, EntityCharacter],
    sentences: list[str],
    llm: LLMClient | None,
    issues: list[Issue],
    review_paragraphs: set[str] | None,
    prior_decisions: Sequence[MergeDecision],
    threshold: float,
    confirmed: Sequence[MergeDecision],
) -> list[MergeDecision]:
    """Require two source-backed readings and no contradictory owners or dialogue."""
    if llm is None:
        return []
    observed_labels = {c.default_anonymous_label for c in by_name.values()}
    labels = {n for n in by_name if _DESCRIPTION.search(n) or n in observed_labels}
    names = {
        n
        for n in by_name.keys() - labels - _GENERIC_TERMS
        if len(n) >= 2
        and "的" not in n
        and not re.match(r"^[数几两二三四五六七八九十]+[名个位]", n)
    }
    if not labels or not names:
        return []
    segments = {s.id: s for s in document.segments}
    opposed = _question_answer_pairs(document, segments, set(by_name))
    readings: dict[str, list[MergeDecision]] = defaultdict(list)
    occurrences: Counter[str] = Counter()
    for source in _windows(document):
        local = "\n".join(source.values())
        aliases = sorted(n for n in labels if n in local)
        # A global registry redirect would also affect other scenes, including
        # those with no named candidates or no verifiable reply from the API.
        occurrences.update(aliases)
        named = sorted(n for n in names if n in local)
        if not aliases or not named or len(aliases) > 12 or len(named) > 40:
            continue
        if review_paragraphs is not None:
            pending = [source[pid] for pid in source.keys() & review_paragraphs]
            for old in prior_decisions:
                if (
                    old.reason == _REASON
                    and not old.needs_review
                    and old.confidence >= max(0.9, threshold)
                    and len(old.merged_names) == 2
                    and old.canonical_name in named
                    and old.merged_names[1] in aliases
                    and old.candidate_id == by_name[old.merged_names[1]].id
                    and old.canonical_id == by_name[old.canonical_name].id
                    and old.evidence_excerpt
                    and any(
                        old.evidence_excerpt in source.get(pid, "")
                        for pid in old.evidence_paragraphs
                    )
                    and set(old.evidence_paragraphs).issubset(source)
                    and not any(old.merged_names[1] in text for text in pending)
                ):
                    readings[old.merged_names[1]].append(old.model_copy(deep=True))
                    aliases.remove(old.merged_names[1])
            if not pending or not aliases:
                continue
        facts = [
            d.merged_names
            for d in confirmed
            if d.confidence == 1
            and not d.needs_review
            and d.evidence_paragraphs
            and set(d.evidence_paragraphs).issubset(source)
        ]
        first = _read_links(llm, source, aliases, named, facts, issues, verify=False)
        if not first:
            continue
        check = _read_links(llm, source, aliases, named, facts, issues, verify=True)
        uncertain = [
            a
            for a, r in first.items()
            if a in check
            and r.name == check[a].name
            and max(0.7, threshold) <= min(r.confidence, check[a].confidence) < 0.9
        ]
        bridge = _bridge_index(source, facts, uncertain, named) if uncertain else {}
        stronger = (
            _read_links(llm, source, uncertain, named, facts, issues, verify=True, bridge=bridge)
            if bridge
            else {}
        )
        for label, row in first.items():
            other = check.get(label)
            assert isinstance(row, _Link)
            confidence = 0.0
            evidence = [row.alias_ref, row.name_ref, row.support_ref]
            if isinstance(other, _Link) and row.name == other.name:
                confidence = min(row.confidence, other.confidence)
                evidence.extend([other.alias_ref, other.name_ref, other.support_ref])
            proof = stronger.get(label)
            if (
                isinstance(proof, _Proof)
                and proof.name == row.name
                and proof.confidence >= 0.95
                and proof.connected(facts)
            ):
                confidence = proof.confidence
                evidence.extend([proof.alias_ref, proof.name_ref])
                row = proof
            readings[label].append(
                MergeDecision(
                    canonical_id=by_name[row.name].id,
                    canonical_name=row.name,
                    candidate_id=by_name[label].id,
                    merged_names=[row.name, label],
                    evidence_paragraphs=list(dict.fromkeys(evidence)),
                    evidence_excerpt=row.support,
                    confidence=confidence,
                    needs_review=confidence < max(0.9, threshold),
                    reason=_REASON,
                )
            )
    decisions = []
    for label, proposals in readings.items():
        decision = proposals[0]
        name = decision.canonical_name
        siblings = [a for a, rows in readings.items() if rows[0].canonical_name == name]
        if (
            len(proposals) != occurrences[label]
            or any(p.needs_review or p.canonical_name != name for p in proposals)
            or any(label in c.aliases for n, c in by_name.items() if n not in {label, name})
            or any(
                frozenset((label, other)) in opposed or _interacting_names(label, other, sentences)
                for other in [name, *siblings]
                if other != label
            )
            or _multiple_holders(label, sentences)
        ):
            decision.needs_review = True
        decisions.append(decision)
    return decisions
