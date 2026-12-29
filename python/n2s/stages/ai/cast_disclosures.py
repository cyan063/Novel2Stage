"""Find explicit naming events even when the extractor listed two primary names."""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

from pydantic import BaseModel, ConfigDict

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
    _INTERACTION,
    _interacting_names,
    _question_answer_pairs,
)

_REASON = "实名与别称互证"
_MARKER = re.compile(
    r"(?P<relation>本名|真名|原名|实名|全名|学名|化名|笔名|艺名|法名|法号|道号|代号|网名|"
    r"乳名|小名|别名|绰号|外号|别号|又名|亦名|人称|又称|也叫|又叫)(?:叫做|叫作|叫|是|为|曰)?[ \t]*"
)
_UNCERTAIN = re.compile(
    r"冒充|假扮|假装|谎|如果|假如|假设|据说|听说|传闻|误以为|并非|不是|莫非|或许|可能|否认|转述|复述|照读|[？?]"
)
_SELF = re.compile(r"^(?:我(?:是|乃|叫|姓|名|本是)|在下|本人|吾乃|贫道|小人|老夫)")
_STOP = re.compile(r"[。！；!;\n]")
_DELIM = '，,。！!；;：:、”」』" \t'
_TRUE_NAME = {"本名", "真名", "实名", "全名"}


class NameProof(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    same_person: bool
    name: str | None
    alias: str | None
    evidence: str | None


@dataclass(frozen=True)
class _Claim:
    name: str
    alias: str
    paragraph: str
    excerpt: str


def disclosure_subjects(document: SourceDocument, labels: set[str]) -> dict[str, str]:
    """A disclosure can introduce a separate quote. Only its sole subject is eligible."""
    result = {}
    for tag, turn in pairwise(document.segments):
        if (
            turn.kind != "quote"
            or turn.attribution_cues
            or turn.continues_from
            or tag.kind != "narration"
            or tag.paragraph_id != turn.paragraph_id
            or tag.char_end != turn.char_start
            or len(tag.sentences) != 1
        ):
            continue
        text = tag.text.rstrip(_DELIM)
        marker = _MARKER.search(text)
        if (
            not marker
            or marker["relation"] not in _TRUE_NAME
            or marker.end() != len(text)
            or _UNCERTAIN.search(tag.text)
        ):
            continue
        leads = [name for name in labels if name in text]
        if len(leads) == 1 and text.startswith(label := leads[0]):
            if text.count(label) == 1 and not _INTERACTION.fullmatch(text[len(label) :]):
                result[turn.id] = label
    return result


def _claims(document: SourceDocument, labels: set[str]) -> list[_Claim]:
    if len(labels) < 2:
        return []
    names = re.compile(
        "|".join(map(re.escape, sorted(labels, key=lambda name: (-len(name), name))))
    )
    found = []
    for i, s in enumerate(document.segments):
        if s.continues_from or not _MARKER.search(s.text):
            continue
        for sentence in _STOP.split(s.text):
            if not sentence or len(sentence) > 240 or _UNCERTAIN.search(sentence):
                continue
            sentence = sentence.strip(' “「『"”」』')
            for relation in _MARKER.finditer(sentence):
                after = names.match(sentence, relation.end())
                if not after:
                    continue
                tail = sentence[after.end() :]
                if (
                    tail
                    and tail[0] not in _DELIM
                    and not re.fullmatch(r"(?:是也|便是|就是|而已)", tail)
                ):
                    continue
                right = after[0]
                left = sentence[: relation.start()].rstrip("的，, ")
                # The introductory clause names the speaker. Subsequent clauses
                # may name an employer, teacher or organization before the alias.
                introduction = (
                    re.split(r"[,，]", left, maxsplit=1)[0] if s.kind == "quote" else left
                )
                parts = list(names.finditer(introduction))
                if not parts:
                    continue
                match = parts[-1]
                if s.kind == "quote":
                    if not i or not _SELF.match(sentence):
                        continue
                    tag = document.segments[i - 1]
                    if (
                        tag.kind != "narration"
                        or tag.paragraph_id != s.paragraph_id
                        or _UNCERTAIN.search(tag.text[-48:])
                    ):
                        continue
                    if not re.search(
                        re.escape(match[0]) + r"(?:说|道|曰|答|笑|表示|介绍)(?:道)?[：:]\s*$",
                        tag.text,
                    ):
                        continue
                    # A self report must not silently change subject midway.
                    if re.search(
                        r"他|她|你|其|门下|弟子叫|朋友|同事|师父|另有|[“「『]", left[match.end() :]
                    ):
                        continue
                elif left[: match.start()].strip("，, ") or match.end() != len(left):
                    continue
                if match[0] == right:
                    continue
                name, alias = (
                    (right, match[0]) if relation["relation"] in _TRUE_NAME else (match[0], right)
                )
                if name in alias or alias in name:
                    continue
                found.append(_Claim(name, alias, s.paragraph_id, sentence))
    return found


def disclosure_links(
    document: SourceDocument,
    by_name: dict[str, EntityCharacter],
    sentences: list[str],
    llm: LLMClient | None,
    issues: list[Issue],
    review_paragraphs: set[str] | None,
    prior_decisions: Sequence[MergeDecision],
    existing: Sequence[MergeDecision],
) -> list[MergeDecision]:
    """Only a source-backed, independent second reading permits an ID redirect."""
    if llm is None:
        return []
    labels = {n for n in by_name if n not in _GENERIC_TERMS and 2 <= len(n) <= 20}
    claims = _claims(document, labels)
    if not claims:
        return []
    pairs = {}
    for claim in claims:
        pairs.setdefault((claim.name, claim.alias), claim)
    uses = Counter(n for pair in pairs for n in pair)
    opposed = _question_answer_pairs(document, {s.id: s for s in document.segments}, labels)
    reserved = {
        n
        for item in existing
        if not item.needs_review and item.candidate_id
        for n in item.merged_names
    }
    reviewed = {frozenset(d.merged_names) for d in existing if d.candidate_id}
    decisions = []
    for (name, alias), claim in pairs.items():
        if frozenset((name, alias)) in reviewed:
            continue
        if (
            uses[alias] != 1
            or uses[name] != 1
            or {alias, name} & reserved
            or frozenset((alias, name)) in opposed
            or _interacting_names(name, alias, sentences)
            or any(
                n not in (name, alias) and ({alias, name} & set(c.aliases))
                for n, c in by_name.items()
            )
        ):
            continue
        if review_paragraphs is not None and claim.paragraph not in review_paragraphs:
            old = next(
                (
                    d
                    for d in prior_decisions
                    if d.reason == _REASON
                    and d.merged_names == [name, alias]
                    and d.evidence_excerpt == claim.excerpt
                    and d.canonical_id == by_name[name].id
                    and d.candidate_id == by_name[alias].id
                ),
                None,
            )
            if old:
                decisions.append(old.model_copy(update={"evidence_paragraphs": [claim.paragraph]}))
            continue
        verified = False
        try:
            proof = llm.complete_structured(
                stage="s2_name_proof",
                prompt=load_prompt(
                    "s2_name_proof", excerpt=claim.excerpt, names=sorted((name, alias))
                ),
                output_model=NameProof,
                sampling=Sampling(temperature=0.0, purpose="name_proof", max_tokens=512),
            ).value
            verified = (
                proof.same_person
                and any(
                    not p.is_heading
                    and p.id != claim.paragraph
                    and alias in p.text
                    and claim.excerpt not in p.text
                    and not _UNCERTAIN.search(p.text)
                    for p in document.paragraphs
                )
                and proof.name == name
                and proof.alias == alias
                and proof.evidence == claim.excerpt
            )
        except (LLMTransportError, LLMOutputInvalid, ContextOverflow, PrivacyBlocked) as error:
            issues.append(
                Issue(
                    level="warning",
                    code="S2_IDENTITY_FALLBACK",
                    location=claim.paragraph,
                    message=f"实名与别称复核未完成，保留独立身份。{type(error).__name__}",
                )
            )
        decisions.append(
            MergeDecision(
                canonical_id=by_name[name].id,
                canonical_name=name,
                candidate_id=by_name[alias].id,
                evidence_paragraphs=[claim.paragraph],
                evidence_excerpt=claim.excerpt,
                merged_names=[name, alias],
                confidence=1.0 if verified else 0.0,
                needs_review=not verified,
                reason=_REASON,
            )
        )
    return decisions
