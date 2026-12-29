"""S4 对白归属。先锁定身份、引语类型和名牌，再提供给演出标注。"""

import re
from collections import ChainMap
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from itertools import chain, groupby
from threading import Lock
from typing import Literal

from pydantic import BaseModel

from n2s.core.ids import character_id
from n2s.core.models_internal import (
    EntityCharacter,
    EntityTable,
    Issue,
    Paragraph,
    SceneAnnotationsDocument,
    Segment,
    SegmentAnnotation,
    SourceDocument,
)
from n2s.ingest.cues import PRIVATE_VERBS, PRONOUN_STOPWORDS, individual_speech_subject
from n2s.llm import (
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
    Sampling,
)
from n2s.llm.prompts import load_prompt
from n2s.stages.ai.cast_locations import LOCAL_ROLES, _nearby_locations, _separate_local_roles
from n2s.stages.ai.cast_names import (
    continuing_speaker,
    disputed_signatures,
    introduced_names,
    unsupported_labels,
)
from n2s.stages.ai.cast_profiles import _find_first_mention
from n2s.stages.ai.cast_refs import redirect_staging
from n2s.stages.ai.dialogue import SpeakerReading, conversation_batches, read_speakers, vocative_ids
from n2s.stages.ai.quote_roles import (
    REPORTED,
    QuoteContext,
    quote_contexts,
    reflective_turn,
    thinker,
    uncertain_quotes,
)
from n2s.stages.ai.s4_context import AnnotationScope, CharacterRefs, S4Config, Window
from n2s.stages.ai.speaker_evidence import (
    _self_identifies,
    _unlisted_subject,
    _verified_introduction,
)
from n2s.stages.ai.speaker_signatures import EXCHANGE_BREAK, INTERRUPT
from n2s.stages.identity import before_name_reveal, label_visible

CONF_EXPLICIT_TAG = 0.95
ANONYMOUS_LABEL = "？？？"
_INLINE_QUOTE_PUNCT = frozenset("。！？!?，,、；;：:…—~～.")


def _quoted_alias(segment: Segment, refs: CharacterRefs) -> str | None:
    if segment.kind != "quote" or segment.continues_from:
        return None
    term = segment.text.strip('“”‘’「」『』"')
    owner = refs.unique(term)
    if (
        owner in refs.characters
        and owner != "char_crowd"
        and term in refs.characters[owner].aliases
    ):
        return owner
    return None


def _is_inline_cited_term(segment: Segment, para_segments: list[Segment]) -> bool:
    """判断引号片段是否为嵌在叙述句中的短引语词条（无句内标点且非独立成段对白）。"""
    if segment.kind != "quote" or len(para_segments) <= 1:
        return False
    inner = segment.text.strip("“”‘’\"'「」『』").strip()
    if not inner:
        return False
    i = para_segments.index(segment)
    before = para_segments[i - 1].text.rstrip() if i else ""
    after = para_segments[i + 1].text.lstrip() if i + 1 < len(para_segments) else ""
    if _quoted_sentence_constituent(before, segment.text, after):
        return True
    if any(ch in _INLINE_QUOTE_PUNCT for ch in inner):
        return False
    if before.endswith(("：", ":", "。", "！", "？")):
        return False
    if before and not segment.attribution_cues:
        return True
    # A quote can serve as the subject, object or modifier of the surrounding clause.
    return bool(re.match(r"(?:是(?:一|个)|之后|以前|之意|的(?:意思|说法)|[字词])", after))


class _QuotationRole(BaseModel):
    index: int
    text: str
    role: Literal["mention", "spoken", "inner"]


class _QuotationRoles(BaseModel):
    items: list[_QuotationRole]


def _quoted_sentence_constituent(before: str, quoted: str, after: str) -> bool:
    """Recognize an attributed noun or an indirect predicate that a page cannot isolate."""
    if not before or quoted.rstrip('”’」』"').endswith(tuple("。！？!?")):
        return False
    before = before.rstrip()
    return (
        before.endswith(("的", "之所谓"))
        or re.search(r"(?:说|嫌|夸|骂|认为|觉得)(?:我|你|他|她|它|您)(?:们)?$", before) is not None
        or re.search(r"(?:说|提|写|讲|谈|读)过$", before) is not None
        or after.startswith(("一词", "二字", "这个词", "这一称呼", "的说法", "的意思"))
    )


def _review_embedded_quotes(
    document: SourceDocument,
    grouped: dict[str, list[Segment]],
    llm: LLMClient,
    target_ids: set[str],
    issues: list[Issue],
    uncertain: dict[str, str],
    concurrency: int,
) -> dict[str, str]:
    candidates = []
    reviewed = {}
    for p in document.paragraphs:
        parts = grouped.get(p.id, [])
        for seg in parts:
            if seg.kind != "quote" or seg.continues_from:
                continue
            if seg.id not in target_ids:
                continue
            if seg.id in uncertain:
                candidates.append((seg, uncertain[seg.id]))
                continue
            if len(parts) < 2:
                continue
            inner = seg.text.rstrip('”’」』"').rstrip()
            if inner.endswith(tuple("。！？!?…—，,")):
                continue
            lo, hi = seg.char_start - p.char_start, seg.char_end - p.char_start
            if _quoted_sentence_constituent(p.text[:lo], seg.text, p.text[hi:]):
                reviewed[seg.id] = "mention"
            sample = p.text[max(0, lo - 100) : lo] + "⟦" + seg.text + "⟧" + p.text[hi : hi + 100]
            candidates.append((seg, sample))
    template = load_prompt("s4_quote_role")

    def classify(batch: list[tuple[Segment, str]], roles, notes, repair: bool = False) -> None:
        prompt = template.render(
            source="\n".join(f"{i}: {sample}" for i, (_, sample) in enumerate(batch))
        )
        try:
            res = llm.complete_structured(
                stage="s4_quote_role",
                prompt=prompt,
                output_model=_QuotationRoles,
                sampling=Sampling(temperature=0.0, max_tokens=512 + 160 * len(batch)),
            )
        except (LLMTransportError, LLMOutputInvalid, ContextOverflow, PrivacyBlocked) as error:
            if isinstance(error, ContextOverflow) and len(batch) > 1:
                middle = len(batch) // 2
                classify(batch[:middle], roles, notes, repair)
                classify(batch[middle:], roles, notes, repair)
                return
            notes.append(
                Issue(
                    level="warning",
                    code="S4_QUOTE_ROLE",
                    location=batch[0][0].id,
                    message=str(error),
                )
            )
            return
        matched = set()
        for item in res.value.items:
            if 0 <= item.index < len(batch):
                seg = batch[item.index][0]
                if seg.text == item.text:
                    matched.add(item.index)
                    roles.setdefault(seg.id, item.role)
        if not repair and len(matched) < len(batch):
            missing = [pair for i, pair in enumerate(batch) if i not in matched]
            classify(missing, roles, notes, True)

    def review(batch):
        roles, notes = {}, []
        classify(batch, roles, notes)
        return roles, notes

    batches = [candidates[i : i + 18] for i in range(0, len(candidates), 18)]
    endpoint = getattr(llm, "endpoint", None)
    workers = min(len(batches), concurrency, getattr(endpoint, "concurrency", 1))
    if workers > 1 and getattr(llm, "mode", None) != "replay":
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(review, batches))
    else:
        results = map(review, batches)
    for roles, notes in results:
        issues.extend(notes)
        for sid, role in roles.items():
            reviewed.setdefault(sid, role)
    return reviewed


def _inner_role(
    s: Segment,
    replies: list[Segment],
    explicit: str | None,
    tags: set[str],
    names: dict[str, str],
    refs: CharacterRefs,
) -> str:
    if any(c.verb in PRIVATE_VERBS for c in s.attribution_cues):
        return "inner"
    for q in replies:
        if q.kind != "quote" or q.continues_from:
            continue
        reply_tags = refs.tagged(q)
        if (
            (reply_tags and reply_tags != tags)
            or (explicit and explicit in vocative_ids(q.text, names))
            or re.search(r"[你您]", q.text[:18])
        ):
            return "spoken"
    return "inner"


class _Conversation:
    """同一段可作阅读证据，只有连续时空内的角色和已确认发言能参与推断。"""

    def __init__(
        self,
        scope: AnnotationScope,
        refs: CharacterRefs,
        roles: dict[str, str],
        blocked: set[str] | None = None,
    ):
        self.scope = scope
        self.refs = refs
        self.roles = roles
        self.blocked = blocked or set()
        self.paragraphs = scope.document.paragraphs
        # A surface match elsewhere in an automatically populated scene can be
        # a job title or an ordinary verb discovered as a name much later.
        self.chapter_end = {p.chapter_id: i for i, p in enumerate(self.paragraphs)}
        self.first_evidence = {
            ch.id: min(
                (
                    refs.paragraph_order[p]
                    for p in ch.mention_paragraphs
                    if p in refs.paragraph_order
                ),
                default=-1,
            )
            for ch in refs.characters.values()
            if ch.mention_paragraphs
            and not ch.aliases
            and not ch.address_terms
            and ch.id not in ("char_crowd", "char_narrator_self", "char_unknown")
        }
        self.cast_names = {
            ch.id: " / ".join([ch.display_name, *sorted(set(ch.aliases) - {ch.display_name})])
            for ch in sorted(refs.characters.values(), key=lambda c: c.id)
            if ch.id != "char_unknown"
        }
        self.honorifics = {
            ch.id: sorted(set(ch.address_terms))
            for ch in refs.characters.values()
            if ch.address_terms
        }
        self.domain_ids: dict[str, int] = {}
        domain = 0
        for i, p in enumerate(self.paragraphs):
            if i and not self.continuous(self.paragraphs[i - 1], p):
                domain += 1
            self.domain_ids[p.id] = domain

    def continuous(self, left: Paragraph, right: Paragraph) -> bool:
        if self.scope.original_order[right.id] != self.scope.original_order[left.id] + 1:
            return False
        a, b = self.scope.scenes.get(left.id), self.scope.scenes.get(right.id)
        if left.chapter_id == right.chapter_id and a == b:
            return True
        return bool(
            a
            and b
            and b.continuity not in ("time_jump", "timeline_shift")
            and a.timeline == b.timeline
            and (b.continuity == "continuous" or (a.location_id and a.location_id == b.location_id))
        )

    def readable_neighbors(self, left: Paragraph, right: Paragraph) -> bool:
        return self.continuous(left, right) or (
            self.scope.chapter_context
            and left.chapter_id == right.chapter_id
            and self.scope.original_order[right.id] == self.scope.original_order[left.id] + 1
        )

    def local_names(self, context: list[Paragraph]) -> dict[str, str]:
        if not self.honorifics:
            return self.cast_names
        present = {
            cid
            for p in context
            if (sc := self.scope.scenes.get(p.id))
            for cid in sc.characters_present
        }
        present.update(
            self.refs.at_paragraph(name, p.id)
            for p in context
            for name in self.refs.mentions(p.text)
        )
        return {
            cid: " / ".join([names, *self.honorifics[cid]])
            if cid in present and cid in self.honorifics
            else names
            for cid, names in self.cast_names.items()
        }

    def initial_readings(
        self,
        targets: set[str],
        confirmed: dict[str, str],
        contexts: dict[str, QuoteContext],
        *,
        strong_only: bool,
    ) -> tuple[dict[str, SpeakerReading], dict[str, str]]:
        """优先处理原文可直接确定的发言，连续引号共享前段身份。"""
        speakers = dict(confirmed)
        readings = {}
        refs, roles = self.refs, self.roles
        introductions = introduced_names(self.scope.document)
        paragraphs, grouped = self.paragraphs, self.scope.grouped
        for i, p in enumerate(paragraphs):
            names = self.local_names(
                paragraphs[i - 1 : i + 1] if i and self.continuous(paragraphs[i - 1], p) else [p]
            )
            parts = grouped.get(p.id, [])
            quoted_subject = None
            for pos, s in enumerate(parts):
                if s.kind != "quote":
                    continue
                if s.id not in targets and s.id in self.scope.previous:
                    # Old signatures are eligible only through their effective, reviewed status.
                    continue
                tags = refs.tagged(s)
                strong = refs.tagged(s, strong_only=True)
                explicit = (
                    next(iter(tags))
                    if len(tags) == 1 and (not strong_only or tags == strong)
                    else None
                )
                continuation = None
                # S0 split a single quotation. If its head also needs inference,
                # read it once and resolve the tail in source order after inference.
                if (
                    not tags
                    and s.continues_from
                    and (s.continues_from in speakers or s.continues_from in targets)
                ):
                    continuation = s.continues_from
                    explicit = speakers.get(continuation)
                    if roles.get(continuation) == "inner":
                        roles[s.id] = "inner"
                elif (
                    not tags
                    and pos >= 2
                    and parts[pos - 2].kind == "quote"
                    and re.fullmatch(
                        r"(?:因|便|接着|随后)?又(?:说道|道|说|补充道)[：:，,]", parts[pos - 1].text
                    )
                ):
                    previous = parts[pos - 2]
                    prior = speakers.get(previous.id)
                    if (
                        prior
                        and prior not in ("char_unknown", "char_crowd")
                        and (
                            previous.id in confirmed
                            # Apply the same evidence threshold as for the signed
                            # line. A continuation does not strengthen its anchor.
                            or refs.tagged(previous, strong_only=strong_only) == {prior}
                        )
                        and roles.get(previous.id, "spoken") == "spoken"
                    ):
                        explicit = prior
                        continuation = previous.id
                role = roles.get(s.id)
                if role is None and _is_inline_cited_term(s, grouped[p.id]):
                    role = "mention"
                if (
                    pos + 1 < len(parts)
                    and parts[pos + 1].kind == "narration"
                    and role in (None, "mention")
                    and (owner := _quoted_alias(s, refs))
                ):
                    if not pos and not s.attribution_cues:
                        quoted_subject = owner
                        role = "mention"
                    elif (
                        pos
                        and parts[pos - 1].text.endswith(tuple("和与跟比向对给把被"))
                        and all(
                            c.type == "pre" and c.char_end < s.char_start - 1
                            for c in s.attribution_cues
                        )
                    ):
                        role = "mention"
                if pos == 2 and quoted_subject and len(s.attribution_cues) == 1 and not tags:
                    cue = s.attribution_cues[0]
                    if cue.type == "pre" and parts[1].text.rstrip("：:，,") == cue.verb:
                        explicit = quoted_subject
                introduced = refs.unique(introductions.get(s.id, ""))
                if introduced and role in ("spoken", None) and not tags - {introduced}:
                    explicit = introduced
                if context := contexts.get(s.id):
                    role = roles[s.id] = context.role
                    if not continuation:
                        explicit = thinker(context, self.scope, refs) if role == "inner" else None
                elif role != "mention" and any(c.is_inner_monologue for c in s.attribution_cues):
                    following = paragraphs[i + 1] if i + 1 < len(paragraphs) else None
                    replies = (
                        grouped.get(following.id, [])
                        if following and self.continuous(p, following)
                        else []
                    )
                    role = _inner_role(s, replies, explicit, tags, names, refs)
                    roles[s.id] = role
                if (
                    role in ("spoken", None)
                    and explicit
                    and (
                        explicit in vocative_ids(s.text, names)
                        or any(
                            c.addressee_hint and refs.unique(c.addressee_hint) == explicit
                            for c in s.attribution_cues
                        )
                    )
                ):
                    explicit = None
                    continuation = None
                if s.id in confirmed:
                    explicit = confirmed[s.id]
                    continuation = None
                    if role == "mention":
                        role = "spoken"
                if role in ("spoken", None) and explicit:
                    speakers.setdefault(s.id, explicit)
                if s.id not in targets:
                    continue
                role = role or "spoken"
                basis = "explicit_cue" if explicit else None
                if continuation:
                    basis = "continue_same"
                elif explicit and explicit == introduced and role == "spoken":
                    basis = "self_identification"
                readings[s.id] = SpeakerReading(
                    segment_id=s.id,
                    role=role,
                    speaker_id=explicit if role != "mention" else None,
                    turn_basis=basis,
                    anchor_ref=continuation,
                    evidence_paragraph=p.id if explicit else None,
                    evidence=s.text if explicit else None,
                )
                if basis == "self_identification":
                    readings[s.id]._can_anchor = True
        return readings, speakers

    def _context_bounds(self, first: int, last: int) -> tuple[int, int]:
        paragraphs = self.paragraphs
        left = first
        budget = 2500
        for i in range(first - 1, max(-1, first - 9), -1):
            if not self.readable_neighbors(paragraphs[i], paragraphs[i + 1]):
                break
            budget -= len(paragraphs[i].text)
            if budget < 0:
                break
            left = i
            if paragraphs[i].chapter_id != paragraphs[first].chapter_id:
                if i and self.continuous(paragraphs[i - 1], paragraphs[i]):
                    left -= 1
                break
        # A later reply or a closing attribution often identifies both sides of an
        # exchange. Scene-plan boundaries alone are not speaker changes.
        right = last
        remaining = 1800
        for i in range(last + 1, min(len(paragraphs), last + 7)):
            if paragraphs[i].chapter_id != paragraphs[
                last
            ].chapter_id or not self.readable_neighbors(paragraphs[i - 1], paragraphs[i]):
                break
            remaining -= len(paragraphs[i].text)
            if remaining < 0:
                break
            right = i
        return left, right

    def _continuing_owner(self, name: str, pid: str, speakers: Mapping[str, str]) -> str | None:
        refs = self.refs
        owner = continuing_speaker(
            name, {pid}, refs.characters.values(), self.paragraphs, refs.paragraph_order
        )
        if not owner:
            return None
        # An intervening voice or an edited attribution invalidates the apparent continuation.
        end = refs.paragraph_order[pid]
        for p in reversed(self.paragraphs[max(0, end - 4) : end]):
            if self.domain_ids[p.id] != self.domain_ids[pid]:
                return None
            for prior in reversed(self.scope.grouped.get(p.id, [])):
                if prior.kind != "quote":
                    if INTERRUPT.search(prior.text) or EXCHANGE_BREAK.search(prior.text):
                        return None
                    continue
                if (
                    prior.id not in self.blocked
                    and self.roles.get(prior.id, "spoken") == "spoken"
                    and speakers.get(prior.id, owner.id) == owner.id
                    and refs.tagged(prior) == {owner.id}
                    and any(
                        c.mention_text
                        and c.mention_text.endswith("的" + name)
                        and not c.is_inner_monologue
                        for c in prior.attribution_cues
                    )
                ):
                    return owner.id
                return None
        return None

    def _reprises(
        self, turns: list[Segment], nearby: list[Segment], speakers: Mapping[str, str]
    ) -> dict[str, tuple[str, str]]:
        """Link a cited short signature to its owner only within the uninterrupted exchange."""
        refs = self.refs
        result = {}
        for i, turn in enumerate(turns):
            if turn.id in self.blocked or self.roles.get(turn.id, "spoken") != "spoken":
                continue
            if not turn.attribution_cues:
                if (
                    i
                    and (previous := turns[i - 1]).id in result
                    and refs.segment_order[turn.id] == refs.segment_order[previous.id] + 1
                ):
                    result[turn.id] = result[previous.id]
                continue
            if len(turn.attribution_cues) != 1:
                continue
            cue = turn.attribution_cues[0]
            if cue.type != "pre" or cue.is_inner_monologue or not cue.narration_segment_id:
                continue
            tag = next((s for s in nearby if s.id == cue.narration_segment_id), None)
            if not tag:
                continue
            name = individual_speech_subject(cue, tag)
            if (
                not name
                or name in refs.names
                or _unlisted_subject(name, turn, nearby) != tag.paragraph_id
            ):
                continue
            if owner := self._continuing_owner(name, tag.paragraph_id, speakers):
                result[turn.id] = (tag.id, owner)
        return result

    def recovery_targets(
        self,
        turns: list[Segment],
        readings: dict[str, SpeakerReading],
        recovered: Mapping[str, EntityCharacter],
    ) -> dict[str, str]:
        """Only reopen unresolved replies after a new signature in this exchange."""
        refs = self.refs
        first, last = (refs.segment_order[t.id] for t in (turns[0], turns[-1]))
        targets = {}
        owner = partner = None
        for seg in self.scope.document.segments[first : last + 1]:
            if seg.kind != "quote":
                if INTERRUPT.search(seg.text) or EXCHANGE_BREAK.search(seg.text):
                    owner = None
                continue
            row = readings.get(seg.id)
            if (
                not row
                or seg.id in self.blocked
                or row.role in ("inner", "mention")
                or row._isolated
            ):
                owner = None
                continue
            if row.unlisted_speaker:
                owner = None
                if (
                    row.unlisted_speaker in recovered
                    and not row.provisional
                    and row.role == "spoken"
                ):
                    owner = refs.at_paragraph(
                        row.unlisted_speaker, row.evidence_paragraph or seg.paragraph_id
                    )
                    partner = None
                continue
            if not owner:
                continue
            if row.speaker_id and row.speaker_id != owner:
                if (partner and partner != row.speaker_id) or row.speaker_id == "char_crowd":
                    owner = None
                partner = row.speaker_id
            elif row.role == "unknown" and not (
                row.speaker_id or row.anchor_ref or row.provisional
            ):
                if not refs.tagged(seg) - {owner} and owner not in _listeners(seg, refs):
                    targets[seg.id] = owner
        return targets

    def solve_batch(
        self,
        llm: LLMClient,
        local: list[Paragraph],
        turns: list[Segment],
        speakers: Mapping[str, str],
        depths: dict[str, int],
        max_chars: int,
    ) -> tuple[dict[str, SpeakerReading], list[Issue]]:
        paragraphs, refs = self.paragraphs, self.refs
        grouped, scenes = self.scope.grouped, self.scope.scenes
        first = refs.paragraph_order[local[0].id]
        last = refs.paragraph_order[local[-1].id]
        left, right = self._context_bounds(first, last)
        context = paragraphs[left : right + 1]
        names = self.local_names(context)
        # Read across scene cuts for evidence. A character who first appears after a
        # time jump does not join the earlier conversation simply by appearing in that text.
        cast_lo, cast_hi = first, last
        while cast_lo > left and self.continuous(paragraphs[cast_lo - 1], paragraphs[cast_lo]):
            cast_lo -= 1
        while cast_hi < right and self.continuous(paragraphs[cast_hi], paragraphs[cast_hi + 1]):
            cast_hi += 1
        window = Window(
            [p.id for p in paragraphs[cast_lo : cast_hi + 1]],
            scene=scenes.get(turns[0].paragraph_id),
        )
        candidates, _ = refs.candidates(grouped, window, max_chars)
        segments = [s for p in context for s in grouped.get(p.id, [])]
        shortlist = (
            {row["id"] for row in candidates}
            | {
                speakers[s.id]
                for pid in window.paragraph_ids
                for s in grouped.get(pid, [])
                if s.id in speakers
            }
            | {
                cid
                for pid in window.paragraph_ids
                if pid in scenes
                for cid in scenes[pid].characters_present
            }
            | {"char_crowd"}
        )
        if any(s.kind == "narration" and "我" in s.text for s in segments):
            shortlist.add("char_narrator_self")
        cast = {cid: aliases for cid, aliases in names.items() if cid in shortlist}
        # A cue can supply a previously unlisted speaker even in an empty cast.
        lo, hi = left, last
        while lo > max(0, first - 15) and self.readable_neighbors(
            paragraphs[lo - 1], paragraphs[lo]
        ):
            lo -= 1
        while hi + 1 < min(len(paragraphs), last + 11) and self.readable_neighbors(
            paragraphs[hi], paragraphs[hi + 1]
        ):
            hi += 1
        nearby = [s for p in paragraphs[lo : hi + 1] for s in grouped.get(p.id, [])]
        # The wider reread can contain a signed answer just beyond the first
        # batch. Include that speaker only inside the same continuous exchange.
        domain = self.domain_ids[turns[0].paragraph_id]
        additional = set()
        for part in nearby:
            if self.domain_ids[part.paragraph_id] == domain and part.kind == "quote":
                tagged = refs.tagged(part)
                if len(tagged) == 1:
                    additional.update(tagged)
        review_cast = {cid: n for cid, n in names.items() if cid in cast or cid in additional}
        anchors = {
            s.id: f"{speakers[s.id]} {s.text[:100]}"
            for s in nearby
            if s.id in speakers
            and speakers[s.id] in cast
            and self.domain_ids[s.paragraph_id] == self.domain_ids[turns[0].paragraph_id]
        }
        # Keep supplied scene casts, independently signed lines and local
        # subjects. Wider adjudication can still consider the complete cast.
        protected = {
            cid
            for p in context
            if (sc := scenes.get(p.id)) and not sc.cast_from_mentions
            for cid in sc.characters_present
        }
        protected.update(speakers[s.id] for s in nearby if s.id in speakers)
        protected.update(cid for s in segments for cid in refs.tagged(s))
        end = self.chapter_end[context[-1].chapter_id]
        deferred = {
            cid for cid in cast if self.first_evidence.get(cid, -1) > end and cid not in protected
        }
        batch, notes = read_speakers(
            llm,
            context,
            turns,
            cast,
            anchors=anchors,
            segment_paragraphs={s.id: s.paragraph_id for s in segments},
            nearby=nearby,
            address_cast=names,
            prior_depths=depths,
            review_cast=review_cast,
            deferred=deferred,
            reprises=self._reprises(turns, nearby, speakers),
        )
        result = {}
        for s in turns:
            row = batch.get(s.id)
            if row is None:
                continue
            locked_role = self.roles.get(s.id)
            if (
                row.role == "mention"
                and s.id not in self.blocked
                and _is_inline_cited_term(s, grouped[s.paragraph_id])
            ):
                result[s.id] = row
                continue
            if locked_role == "inner" and row.role != "inner":
                continue
            if locked_role in ("spoken", "inner"):
                row = row.model_copy(update={"role": locked_role})
            if row.role == "spoken" and row.speaker_id:
                if row.turn_basis == "self_identification":
                    rejected = not _verified_introduction(
                        s, row.speaker_id, names, row.evidence or ""
                    )
                else:
                    rejected = row.speaker_id in vocative_ids(s.text, names)
                if rejected:
                    row = row.model_copy(update={"speaker_id": None})
            result[s.id] = row
        return result, notes

    def infer(
        self,
        llm: LLMClient,
        config: S4Config,
        pending: set[str],
        fixed: dict[str, str],
    ):
        paragraphs = self.paragraphs
        grouped, scenes = self.scope.grouped, self.scope.scenes
        domains: dict[int, list[tuple[list[Paragraph], list[Segment]]]] = {}
        budget = min(
            6000,
            max(500, getattr(getattr(llm, "endpoint", None), "max_context_tokens", 32768) // 4),
        )
        # Keep disjoint selections separate, even if their chapter labels match.
        for _, part in groupby(paragraphs, key=lambda p: self.domain_ids[p.id]):
            for local, turns in conversation_batches(
                list(part), grouped, scenes, pending, char_budget=budget
            ):
                domains.setdefault(self.domain_ids[local[0].id], []).append((local, turns))

        total = sum(len(groups) for groups in domains.values())
        completed = 0
        progress_lock = Lock()
        if config.on_speakers and total:
            config.on_speakers(0, total)

        def solve_domain(groups: list[tuple[list[Paragraph], list[Segment]]]):
            nonlocal completed
            inferred: dict[str, str] = {}
            depths: dict[str, int] = {}
            output = []
            for local, turns in groups:
                batch, notes = self.solve_batch(
                    llm, local, turns, ChainMap(inferred, fixed), depths, config.max_segment_chars
                )
                output.append((turns, batch, notes))
                if config.on_speakers:
                    with progress_lock:
                        completed += 1
                        config.on_speakers(completed, total)
                for sid, row in batch.items():
                    if row.speaker_id and row._can_anchor and row.role == "spoken":
                        inferred[sid] = row.speaker_id
                        depths[sid] = row.depth
                while len(inferred) > 3:
                    oldest = next(iter(inferred))
                    del inferred[oldest]
                    depths.pop(oldest)
            return output

        # Workers never mutate the entity table. Wait for all snapshots to finish
        # before assigning IDs to newly attested speakers in source order.
        with ThreadPoolExecutor(max_workers=max(1, config.concurrency)) as pool:
            results = list(pool.map(solve_domain, domains.values()))
        return chain.from_iterable(results)


def _read_quotes(
    scope: AnnotationScope,
    entities: EntityTable,
    refs: CharacterRefs,
    config: S4Config,
    llm: LLMClient | None,
    confirmed_speakers: dict[str, str | None] | None,
    issues: list[Issue],
    contexts: dict[str, QuoteContext],
) -> tuple[dict[str, SpeakerReading], set[str], CharacterRefs]:
    document = scope.document
    targets = {s.id for s in document.segments if s.kind == "quote" and scope.requested(s.id)}
    confirmed = {
        a.segment_id: entities.id_redirects.get(a.speaker, a.speaker)
        for a in scope.previous.values()
        if a.segment_id not in targets
        and a.speaker not in (None, "char_unknown")
        and entities.id_redirects.get(a.speaker, a.speaker) in refs.characters
        and a.block_type == "dialogue"
        and not a.speaker_anchor
        and a.speaker_basis not in REPORTED
        and (a.evidence == "override" or (a.speaker_can_anchor and not a.needs_review))
    }
    for sid, speaker in (confirmed_speakers or {}).items():
        if speaker:
            confirmed[sid] = speaker
        else:
            confirmed.pop(sid, None)
    reviewable = targets - contexts.keys()
    uncertain = uncertain_quotes(scope, reviewable)
    roles = (
        _review_embedded_quotes(
            document, scope.grouped, llm, reviewable, issues, uncertain, config.concurrency
        )
        if llm
        else {}
    )
    unresolved = uncertain.keys() - roles.keys() - confirmed.keys()
    for sid in unresolved:
        turn = document.segments[refs.segment_order[sid]]
        if context := reflective_turn(scope, refs, turn):
            contexts[sid] = context
    blocked = (
        unresolved
        | contexts.keys()
        | {sid for sid, cid in (confirmed_speakers or {}).items() if not cid}
    )
    conversation = _Conversation(scope, refs, roles, blocked)
    readings, fixed = conversation.initial_readings(
        targets, confirmed, contexts, strong_only=llm is not None
    )
    pending = {
        sid
        for sid, row in readings.items()
        if row.role != "mention" and not row.speaker_id and not row.anchor_ref
    }
    if llm is None or not pending:
        return readings, unresolved, refs

    # Register newly attested characters in source order after parallel reading finishes.
    recovered = {}
    start = len(issues)
    batches = list(conversation.infer(llm, config, pending, fixed))
    proposed = {
        r.unlisted_speaker for _, batch, _ in batches for r in batch.values() if r.unlisted_speaker
    }
    rejected = unsupported_labels(
        set(refs.names) | proposed, {p.id: p.text for p in document.paragraphs}
    )
    missing = proposed - refs.names.keys()
    disputed = (
        disputed_signatures(
            missing, [s.text for s in document.segments if s.kind == "narration"], {}
        )
        if missing
        else set()
    )
    for turns, batch, notes in batches:
        issues.extend(notes)
        for s in turns:
            row = batch.get(s.id)
            if row is None:
                continue
            if row.unlisted_speaker:
                name = row.unlisted_speaker
                if name in disputed:
                    continue
                if row.provisional:
                    # It may become a review hint after another window supplies a signature.
                    row._suggestion = name
                    readings[s.id] = row
                    continue
                signed_pid = row.evidence_paragraph or s.paragraph_id
                if name not in refs.names and name not in recovered:
                    owner = conversation._continuing_owner(name, signed_pid, fixed)
                    if owner and row.role == "spoken" and s.id not in blocked:
                        readings[s.id] = row.model_copy(update={"speaker_id": owner})
                        continue
                    pid, sid = _find_first_mention(name, document)
                    if name in rejected or not sid:
                        issues.append(
                            Issue(
                                level="warning",
                                code="S4_SPEAKER_MISSING",
                                location=s.id,
                                message=f"原文未能证实表外称谓「{name}」，请核对发言人。",
                            )
                        )
                        continue
                    cid = entities.id_registry.get(name)
                    if (
                        not cid
                        or cid in entities.id_redirects
                        or any(ch.id == cid for ch in entities.characters)
                    ):
                        cid = character_id(
                            name, set(entities.id_registry.values()) | set(refs.characters)
                        )
                    recovered[name] = EntityCharacter(
                        id=cid,
                        display_name=name,
                        is_episodic=name in LOCAL_ROLES,
                        first_named_paragraph=pid,
                        first_named_segment_id=sid,
                    )
                    entities.characters.append(recovered[name])
                    entities.id_registry[name] = cid
                if (
                    name in recovered
                    and not row._isolated
                    and signed_pid not in recovered[name].mention_paragraphs
                ):
                    recovered[name].mention_paragraphs.append(signed_pid)
                    recovered[name].mention_count += 1
            readings[s.id] = row
    # These roles arrived after S2. Apply the same boundaries before locking their turns.
    local = [c for c in recovered.values() if c.is_episodic and len(c.mention_paragraphs) > 1]
    if local:
        places = {loc.display_name for loc in entities.locations if len(loc.display_name) >= 2}
        nearby = _nearby_locations(document, places) if len(places) >= 2 else {}
        taken = set(entities.id_registry.values()) | set(refs.characters)
        count = len(local)
        _separate_local_roles(local, nearby, document, entities.id_registry, taken)
        entities.characters.extend(local[count:])
    if recovered:
        refs = CharacterRefs(entities.characters, document.paragraphs, document.segments)
        updated = _Conversation(scope, refs, roles, blocked)
        resolved = set()
        for turns, batch, _ in batches:
            owners = updated.recovery_targets(turns, readings, recovered)
            retry = [s for s in turns if s.id in owners and s.id in batch]
            if not retry:
                continue
            # Reuse one normal read, never register another actor or start another round.
            first, last = (refs.paragraph_order[s.paragraph_id] for s in (retry[0], retry[-1]))
            anchors = {
                sid: row.speaker_id
                for sid, row in batch.items()
                if row.speaker_id
                and row._can_anchor
                and not row.anchor_ref
                and row.role == "spoken"
                and not row.provisional
                and sid not in blocked
            }
            revised, notes = updated.solve_batch(
                llm,
                document.paragraphs[first : last + 1],
                retry,
                anchors | fixed,
                {},
                config.max_segment_chars,
            )
            issues.extend(n for n in notes if n.code != "S4_SPEAKER_MISSING")
            for s in retry:
                row = revised.get(s.id)
                if (
                    row
                    and row.role == "spoken"
                    and row.speaker_id == owners[s.id]
                    and not (row.provisional or row.unlisted_speaker or row._isolated)
                ):
                    row._can_anchor = False
                    readings[s.id] = row
                    resolved.add(s.id)
        issues[start:] = [
            n
            for n in issues[start:]
            if n.code != "S4_SPEAKER_MISSING" or n.location not in resolved
        ]
    return readings, unresolved, refs


def _early_label(
    seg: Segment, speaker: str, refs: CharacterRefs, document: SourceDocument
) -> str | None:
    character = refs.characters[speaker]
    if not before_name_reveal(character, seg, refs.segment_order, refs.paragraph_order):
        return None
    for cue in seg.attribution_cues:
        name = cue.mention_text
        if (
            name
            and cue.mention_source != "pronoun"
            and name != character.display_name
            and not refs.names.get(name, set()) - {speaker}
        ):
            return name
    label = character.default_anonymous_label
    return label if label and label_visible(document, seg, label) else ANONYMOUS_LABEL


def _quote_annotation(
    seg: Segment,
    reading: SpeakerReading,
    prior: SegmentAnnotation | None,
    refs: CharacterRefs,
    document: SourceDocument,
    threshold: float,
) -> SegmentAnnotation:
    if reading.role == "mention":
        return SegmentAnnotation(
            segment_id=seg.id, block_type="narration", evidence="quoted_mention"
        )

    speaker = reading.speaker_id
    inner = reading.role == "inner"
    provisional = reading.provisional
    if not speaker and prior:
        speaker = prior.speaker
        inner = prior.block_type == "thought"
        provisional = prior.evidence == "provisional_exchange"
    label = referred_as = None
    if speaker not in refs.characters or speaker == "char_unknown":
        speaker = "char_unknown"
        referred_as = next(
            (
                c.mention_text
                for c in seg.attribution_cues
                if c.mention_text in refs.names and len(refs.names[c.mention_text]) != 1
            ),
            None,
        )
        label = referred_as
        ambiguous = referred_as is not None or len(refs.tagged(seg)) > 1
        if not ambiguous and (hint := reading._suggestion):
            cid = refs.unique(hint)
            if cid and cid not in _listeners(seg, refs) and not refs.tagged(seg) - {cid}:
                referred_as = hint
        confidence, evidence = 0.4, "ambiguous_identity" if ambiguous else "unresolved_speaker"
    else:
        if speaker != "char_crowd":
            label = _early_label(seg, speaker, refs, document)
        if provisional:
            confidence, evidence = 0.68, "provisional_exchange"
        elif refs.tagged(seg, strong_only=True) == {speaker}:
            confidence, evidence = CONF_EXPLICIT_TAG, "explicit_tag"
        elif seg.continues_from and reading.anchor_ref == seg.continues_from:
            confidence, evidence = 0.9, "continuation"
        else:
            confidence, evidence = 0.85, "grounded_exchange"
    return SegmentAnnotation(
        segment_id=seg.id,
        block_type="thought" if inner else "dialogue",
        speaker=speaker,
        referred_as=referred_as,
        display_name_override=label,
        confidence=confidence,
        evidence=evidence,
        speaker_basis=(reading.turn_basis or "isolated_signature")
        if reading._isolated
        else reading.turn_basis,
        speaker_anchor=reading.anchor_ref,
        speaker_reviewed=reading.reviewed,
        speaker_can_anchor=(
            not inner
            and not reading.anchor_ref
            and not reading._isolated
            and not provisional
            and not any(c.type == "inner" for c in seg.attribution_cues)
            and speaker not in ("char_unknown", "char_crowd")
            and (evidence == "explicit_tag" or reading._can_anchor)
        ),
        needs_review=speaker == "char_unknown" or confidence < threshold,
    )


def lock_quotes(
    scope: AnnotationScope,
    entities: EntityTable,
    config: S4Config,
    llm: LLMClient | None,
    confirmed_speakers: dict[str, str | None] | None,
    issues: list[Issue],
) -> tuple[dict[str, SegmentAnnotation], CharacterRefs]:
    """所有演出请求和最终标注共用这份判定，包括跨段续接和未能确认的身份。"""
    refs = CharacterRefs(entities.characters, scope.document.paragraphs, scope.document.segments)
    contexts = quote_contexts(scope.document, scope.scenes)
    readings, unresolved, refs = _read_quotes(
        scope, entities, refs, config, llm, confirmed_speakers, issues, contexts
    )
    locked: dict[str, SegmentAnnotation] = {}
    for seg in scope.document.segments:
        if seg.kind != "quote" or (scope.output_ids is not None and seg.id not in scope.output_ids):
            continue
        reading = readings.get(seg.id)
        if reading is None and seg.id in scope.previous:
            continue
        if reading is None:
            reading = SpeakerReading(
                segment_id=seg.id,
                role="unknown",
                speaker_id=None,
                evidence_paragraph=None,
                evidence=None,
            )
        if reading.unlisted_speaker and not reading.provisional and not reading.speaker_id:
            reading.speaker_id = refs.at_paragraph(
                reading.unlisted_speaker, reading.evidence_paragraph or seg.paragraph_id
            )
        prior = None
        if seg.continues_from and reading.anchor_ref == seg.continues_from:
            prior = locked.get(seg.continues_from)
        locked[seg.id] = _quote_annotation(
            seg, reading, prior, refs, scope.document, config.review_threshold
        )
        if seg.id in contexts:
            locked[seg.id].speaker_basis = contexts[seg.id].kind
        if seg.id in unresolved and locked[seg.id].block_type in ("dialogue", "thought"):
            ann = locked[seg.id]
            ann.speaker_basis = "uncertain_quote_role"
            ann.needs_review = True
            ann.speaker_can_anchor = False
            ann.confidence = min(ann.confidence, 0.65)
    return locked, refs


def _listeners(seg: Segment, refs: CharacterRefs) -> set[str]:
    cast = {
        c.id: " / ".join([c.display_name, *c.aliases, *c.address_terms])
        for c in refs.characters.values()
    }
    listeners = vocative_ids(seg.text, cast)
    for cue in seg.attribution_cues:
        if cue.addressee_hint and (cid := refs.unique(cue.addressee_hint)):
            listeners.add(cid)
    return listeners


def rebind_confirmed_speakers(
    annotations: SceneAnnotationsDocument, document: SourceDocument, entities: EntityTable
) -> None:
    """Redirect confirmed identities while retaining the name visible at this point in the story."""
    refs = CharacterRefs(entities.characters, document.paragraphs, document.segments)
    segments = {s.id: s for s in document.segments}
    redirects = entities.id_redirects
    for a in annotations.annotations:
        seg = segments.get(a.segment_id)
        if not seg:
            continue
        original = a.speaker
        if a.speaker_members:
            a.speaker_members = list(
                dict.fromkeys(redirects.get(cid, cid) for cid in a.speaker_members)
            )
            if len(a.speaker_members) < 2 or a.speaker != "char_crowd":
                a.speaker_members = []
        if original in redirects:
            a.speaker = redirects[original]
        if (
            a.speaker == "char_unknown"
            and a.block_type == "dialogue"
            and a.evidence in ("ambiguous_identity", "unresolved_speaker")
            and a.speaker_basis not in REPORTED
            and a.speaker_basis != "override"
        ):
            tagged = refs.tagged(seg)
            if len(tagged) == 1:
                cid = next(iter(tagged))
                direct = refs.tagged(seg, strong_only=True) == tagged
                confirmed = a.evidence == "ambiguous_identity" and cid in redirects.values()
                if (direct or confirmed) and cid not in _listeners(seg, refs):
                    a.speaker = cid
                    a.speaker_anchor = None
                    a.confidence = CONF_EXPLICIT_TAG
                    a.evidence = "confirmed_identity"
                    a.speaker_basis = "explicit_cue"
                    a.speaker_can_anchor = (
                        a.block_type == "dialogue"
                        and direct
                        and not any(c.type == "inner" for c in seg.attribution_cues)
                    )
                    a.needs_review = False
        redirect_staging(a, redirects)
        ch = refs.characters.get(a.speaker or "")
        if ch is None or ch.id == "char_unknown":
            continue
        # The player shows the nameplate before revealing the words of this turn.
        introducing = (
            a.evidence != "override"
            and a.block_type == "dialogue"
            and ch.first_named_segment_id == seg.id
            and (
                a.speaker_basis == "self_identification"
                or _self_identifies(seg.text, [ch.display_name])
            )
        )
        if introducing or before_name_reveal(ch, seg, refs.segment_order, refs.paragraph_order):
            labels = [a.referred_as, a.display_name_override, ch.default_anonymous_label]
            if introducing:
                labels.extend(
                    c.mention_text for c in seg.attribution_cues if c.mention_text in ch.aliases
                )
            if original in redirects:
                labels.extend(name for name, cid in entities.id_registry.items() if cid == original)
            a.display_name_override = next(
                (
                    label
                    for label in labels
                    if label
                    and label != ch.display_name
                    and label not in PRONOUN_STOPWORDS
                    and (
                        label == ANONYMOUS_LABEL
                        or label_visible(document, seg, label, prior_only=introducing)
                        or (
                            not introducing
                            and any(c.mention_text == label for c in seg.attribution_cues)
                        )
                    )
                ),
                ANONYMOUS_LABEL,
            )
