"""Reconcile effective speakers with independently attested, visible chapter evidence."""

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from n2s.core.models_internal import (
    EntityTable,
    Issue,
    Paragraph,
    SceneAnnotationsDocument,
    Segment,
    SegmentAnnotation,
    SourceDocument,
)
from n2s.llm import LLMClient
from n2s.stages.ai.cast_names import _GENERIC_TERMS, introduced_names
from n2s.stages.ai.cast_refs import CharacterRefs
from n2s.stages.ai.cast_review import _continuous_selection
from n2s.stages.ai.quote_roles import WRITTEN
from n2s.stages.ai.s2_merge import identity_paragraphs, independent_sources
from n2s.stages.ai.speaker_crosscheck import CheckedAction, check_action
from n2s.stages.ai.speaker_evidence import vocative_ids
from n2s.stages.ai.speaker_signatures import (
    BREAK as _BREAK,
)
from n2s.stages.ai.speaker_signatures import (
    FALLBACKS as _NEVER,
)
from n2s.stages.ai.speaker_signatures import (
    REPORT as _VERB,
)
from n2s.stages.ai.speaker_signatures import (
    chorus,
    named_recipients,
    usable_name,
)
from n2s.stages.ai.speaker_verdicts import AuditReceipt
from n2s.stages.det.story_ledger import is_source_evidence

SPEAKER_MEMORY_REVISION = "v18"
_UNKNOWN = "char_unknown"
_CROWD = "char_crowd"
_PREFIX = re.compile(r"^(?:那位|这位|那个|这个|那|这|有那|又有|有)?")
_TITLE = re.compile(
    r"[\u4e00-\u9fff]{0,4}(?:长|总|官|师|士|员|监|相|将军|先生|女士|大夫|医生|主任|教授|经理|老师)"
)
_DELIVERY = re.compile(
    r"(?:又|便|也|才|忙|应声|大声|小声|轻声|低声|高声|冷冷|急忙|急|接着|笑着|赶紧|"
    r"点头|摇头|抬头|回头|开口|闻言|听说|见状|闻声|听了|听罢|见了|大怒|大惊|大喜|"
    r"悚惧|慌忙|立住|起身|起来|上前来|上前|出列|出班|站起身|站起来|起立|跪下|跪倒|叩头|礼拜|连忙|失色|"
    r"满心欢喜|欢喜|发怒|生气|皱眉|微笑|冷笑|笑|怒|惊|喜|回|再|启|来|拜|报|[，,])*+"
)
# A model can verify a longer action, but a patient, a possessive or an
# independently speaking second subject must never be offered as its agent.
_NOT_SUBJECT = re.compile(r"^(?:的(?!确)|被|让|叫人|与|和|及|同|、|把|给|替|由|跟|们)")
_TURN = re.compile(r"([\u4e00-\u9fff]{2,8})[，,]\1")
_TO = re.compile(r"(?:问|对着?|朝着?|向着?|冲着?|嘱咐|吩咐|提醒|告诫|递与|转向|望着|看着|回见|命)$")
_SUMMON = re.compile(r"^(?:即|便|忙|又)?(?:唤来?|召集|召来|叫来|喊来)")
_SPEECH_END = re.compile(
    r"(?:[,，]?(?:笑着|轻声|高声|低声|开口|起手|点头|摇头|大声|小声|急忙|连忙|又|便|忙))*+"
)
_ACTION = re.compile(
    r"望|看|转|点|摇|听|见|起|立|呼|伸|走|站|接|谢|举|拿|抬|回|问|报|拜|跪|叫|退|递|笑|吩咐|喝|指|喊|道|言|命|叹|答|说|奏"
)


class CharacterHistory(BaseModel):
    name: str
    aliases: list[str]
    first_seen: str | None = None
    revealed_at: str | None = None
    identity_evidence: list[str] = Field(default_factory=list)
    signed_turns: list[str] = Field(default_factory=list)
    addressees: dict[str, list[str]] = Field(default_factory=dict)


class SpeakerChange(BaseModel):
    previous: str | None
    speaker: str | None
    basis: str
    source: str
    support: str | None = None


class SpeakerMemory(BaseModel):
    revision: str
    characters: dict[str, CharacterHistory] = Field(default_factory=dict)
    changes: dict[str, SpeakerChange] = Field(default_factory=dict)
    redirects: dict[str, str] = Field(default_factory=dict)
    reviews: dict[str, CheckedAction] = Field(default_factory=dict)
    audits: dict[str, AuditReceipt] = Field(default_factory=dict)
    flags: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def read(cls, path: Path, *, reuse_receipts: bool = False) -> "SpeakerMemory | None":
        try:
            previous = cls.model_validate_json(path.read_bytes())
        except (FileNotFoundError, ValidationError):
            return None
        if previous.revision == SPEAKER_MEMORY_REVISION:
            return previous
        # An effective-only upgrade may revalidate old, keyed model receipts.
        # Never carry a previous assignment or local alias into a new scene.
        if reuse_receipts and previous.revision in {
            "v2",
            "v3",
            "v4",
            "v5",
            "v6",
            "v7",
            "v8",
            "v9",
            "v10",
            "v11",
            "v12",
            "v13",
            "v14",
            "v15",
            "v16",
            "v17",
        }:
            return cls(
                revision=SPEAKER_MEMORY_REVISION, reviews=previous.reviews, audits=previous.audits
            )
        return None


@dataclass(frozen=True)
class _Subject:
    name: str
    cid: str
    tail: str


def _subject(text: str, refs: CharacterRefs, pid: str) -> _Subject | None:
    """Match the grammatical head only, never the nearest character to a colon."""
    start = _PREFIX.match(text).end()
    for offset in dict.fromkeys((0, start)):
        hit = refs.mention_pattern.match(text, offset) if refs.mention_pattern else None
        if not hit:
            continue
        name = hit[0]
        cid = refs.at_paragraph(name, pid)
        if not usable_name(name, cid):
            return None
        tail = text[hit.end() :]
        if _NOT_SUBJECT.match(tail):
            return None
        return _Subject(name, cid, tail)
    return None


def _directed(tail: str, refs: CharacterRefs, pid: str) -> str | None:
    """Recognize a recipient only when no second clause follows the object."""
    if not refs.mention_pattern:
        return None
    hits = list(refs.mention_pattern.finditer(tail))
    if len(hits) != 1:
        return None
    hit = hits[0]
    if not _TO.search(tail[: hit.start()]) or not _SPEECH_END.fullmatch(tail[hit.end() :]):
        return None
    return refs.at_paragraph(hit[0], pid)


def _signed_title(suffix: str, refs: CharacterRefs) -> str | None:
    # A registered title in a compound signature does not merge everyone
    # using that title elsewhere in the book.
    title = refs.mention_pattern.match(suffix) if refs.mention_pattern else None
    if (
        title
        and _TITLE.fullmatch(title[0])
        and refs.unique(title[0])
        and _DELIVERY.fullmatch(suffix[title.end() :])
    ):
        return title[0]
    return None


def _signed_delivery(suffix: str, refs: CharacterRefs) -> bool:
    return bool(_DELIVERY.fullmatch(suffix) or _signed_title(suffix, refs))


def _report(head: str, refs: CharacterRefs, seg: Segment) -> tuple[int, _Subject] | None:
    """Use a later clause only when it introduces an explicit reporting subject."""
    first = _subject(head, refs, seg.paragraph_id)
    for boundary in reversed(list(re.finditer(r"[，,]", head))):
        start = boundary.end()
        last = _subject(head[start:], refs, seg.paragraph_id)
        if last and (last.cid in refs.tagged(seg) or not first or _TITLE.fullmatch(last.tail)):
            return start, last
    return (0, first) if first else None


def _assign(a: SegmentAnnotation, cid: str | None, basis: str) -> None:
    a.block_type = "narration" if cid is None else "dialogue"
    if a.speaker != cid:
        a.bond_change = None
    a.speaker = cid
    a.speaker_members = []
    a.speaker_basis = basis
    a.speaker_anchor = None
    a.speaker_can_anchor = False
    a.evidence = basis
    a.speaker_reviewed = basis == "verified_action"
    a.confidence = 0.85 if a.speaker_reviewed else 0.95
    a.needs_review = False
    a.display_name_override = None
    a.referred_as = None
    if a.target == cid or cid is None:
        a.target = None
    if a.with_character == cid or cid is None:
        a.with_character = None


def _source_index(
    doc: SourceDocument,
    refs: CharacterRefs,
    table: EntityTable,
    paragraphs: dict[str, Paragraph],
    excluded: set[str],
) -> tuple[SpeakerMemory, dict[tuple[str, str], set[str]]]:
    visible = {s.id for s in doc.segments if s.paragraph_id not in excluded}
    records = {
        c.id: CharacterHistory(
            name=c.display_name,
            aliases=sorted(set(c.aliases) - {c.display_name}),
            revealed_at=c.first_named_segment_id if c.first_named_segment_id in visible else None,
        )
        for c in table.characters
        if c.id != _UNKNOWN
    }
    for p in doc.paragraphs:
        if p.is_heading or p.id in excluded:
            continue
        for name in refs.mentions(p.text):
            cid = refs.at_paragraph(name, p.id)
            if cid in records and not records[cid].first_seen:
                records[cid].first_seen = p.id
    linked: dict[tuple[str, str], set[str]] = {}
    for decision in table.merge_decisions:
        if decision.needs_review or decision.canonical_id not in records:
            continue
        record = records[decision.canonical_id]
        ids = decision.evidence_paragraphs
        if (
            decision.canonical_name != record.name
            or not excluded.isdisjoint(ids)
            or not independent_sources(ids, paragraphs, decision.merged_names)
        ):
            continue
        names = {n for pid in ids for n in refs.mentions(paragraphs[pid].text)}
        aliases = names.intersection(record.aliases, decision.merged_names)
        if record.name not in names or not aliases:
            continue
        for name in aliases:
            linked.setdefault((decision.canonical_id, name), set()).add(ids[0])
        evidence = record.identity_evidence
        evidence.extend(pid for pid in ids if pid not in evidence)
    memory = SpeakerMemory(
        revision=SPEAKER_MEMORY_REVISION, characters=records, redirects=table.id_redirects
    )
    return memory, linked


def _post_signature(
    seg: Segment, refs: CharacterRefs, by_id: dict[str, Segment]
) -> _Subject | None:
    if len(seg.attribution_cues) != 1 or seg.continues_from:
        return None
    cue = seg.attribution_cues[0]
    tag = by_id.get(cue.narration_segment_id)
    if (
        cue.type not in ("post", "inner")
        or cue.is_inner_monologue
        or not tag
        or tag.paragraph_id != seg.paragraph_id
        or refs.segment_order[tag.id] - refs.segment_order[seg.id]
        != (1 if cue.type == "post" else -1)
        or tag.text[cue.char_end - tag.char_start :].strip("，,。！!？? \n")
    ):
        return None
    head = tag.text[: cue.char_end - tag.char_start - len(cue.verb)]
    subject = _subject(head, refs, seg.paragraph_id)
    if not subject or refs.unique(subject.name) != subject.cid:
        return None
    if cue.verb == "叹" and re.fullmatch(r"(?:啧啧|连声)?赞", subject.tail):
        return subject
    if not re.fullmatch(r"(?:说|问|答|喊|叫|喝|笑|解释|回答|补充|回应)道?|道", cue.verb):
        return None
    if cue.verb in {"笑", "叫"} or refs.mentions(subject.tail):
        return None
    if _DELIVERY.fullmatch(subject.tail) or re.fullmatch(
        r"[^的地被让把与和向对给问说他她，,。]{2,4}地", subject.tail
    ):
        return subject
    return None


def _independent(
    a: SegmentAnnotation, cid: str, seg: Segment, refs: CharacterRefs, by_id: dict[str, Segment]
) -> bool:
    if a.evidence == "override" and a.speaker_basis == "override":
        return True
    if any(c.type == "inner" for c in seg.attribution_cues):
        return False
    if a.speaker_anchor or a.speaker_basis in (
        "reply_to_prev",
        "continue_same",
        "isolated_signature",
    ):
        return False
    if a.speaker_can_anchor:
        return True
    if post := _post_signature(seg, refs, by_id):
        return post.cid == cid and a.evidence == "grounded_exchange"
    # A model turn alone is never an anchor. A separately reviewed turn can
    # attest a literal signature only if the original syntax agrees as well.
    if (
        not a.speaker_reviewed
        or a.evidence != "grounded_exchange"
        or seg.continues_from
        or len(seg.attribution_cues) != 1
        or refs.tagged(seg) != {cid}
    ):
        return False
    cue = seg.attribution_cues[0]
    tag = by_id.get(cue.narration_segment_id)
    if (
        not tag
        or cue.type != "pre"
        or cue.is_inner_monologue
        or tag.paragraph_id != seg.paragraph_id
        or refs.segment_order[tag.id] + 1 != refs.segment_order[seg.id]
    ):
        return False
    sentence = _BREAK.split(tag.text.strip())[-1]
    verb = _VERB.search(sentence)
    if not verb:
        return False
    subject = _subject(sentence[: verb.start()], refs, seg.paragraph_id)
    return bool(subject and subject.cid == cid and _DELIVERY.fullmatch(subject.tail))


def reconcile_speakers(
    annotations: SceneAnnotationsDocument,
    document: SourceDocument,
    entities: EntityTable,
    *,
    llm: LLMClient | None = None,
    targets: set[str] | None = None,
    issues: list[Issue] | None = None,
    previous: SpeakerMemory | None = None,
    model_key: str = "offline",
    disputed: set[str] | None = None,
) -> SpeakerMemory:
    """Read the selected source. Never let a repair supply evidence for another repair."""
    refs = CharacterRefs(entities.characters, document.paragraphs, document.segments)
    paragraphs = identity_paragraphs(document)
    issues = issues if issues is not None else []
    by_id = {s.id: s for s in document.segments}
    lines = {a.segment_id: a for a in annotations.annotations if a.segment_id in by_id}
    excluded = {by_id[sid].paragraph_id for sid, a in lines.items() if not is_source_evidence(a)}
    memory, linked = _source_index(document, refs, entities, paragraphs, excluded)
    chapter = {p.id: p.chapter_id for p in document.paragraphs}
    local_turns: dict[tuple[str, str | None], list[str]] = {}
    attested = {
        (ch.id, chapter[pid])
        for ch in entities.characters
        for pid in ch.mention_paragraphs
        if pid in chapter and pid not in excluded
    }
    names = {
        c.id: " / ".join([c.display_name, *c.aliases, *c.address_terms])
        for c in entities.characters
    }
    listeners = {}
    groups = {}
    directed = {}
    introductions = introduced_names(document)

    def effective(a: SegmentAnnotation) -> str | None:
        return entities.id_redirects.get(a.speaker, a.speaker)

    # An introduction or a genuinely signed turn can be in a later chapter.
    # Requiring a distinct paragraph also excludes split quotes and repeated S1 windows.
    for sid, a in lines.items():
        seg = by_id[sid]
        if seg.kind != "quote" or a.block_type != "dialogue" or not is_source_evidence(a):
            a.speaker_can_anchor = False
            continue
        if a.speaker_anchor or seg.continues_from:
            a.speaker_can_anchor = False
        addressed = vocative_ids(seg.text, names)
        for cue in seg.attribution_cues:
            if cue.addressee_hint and (
                cid := refs.at_paragraph(cue.addressee_hint, seg.paragraph_id)
            ):
                addressed.add(cid)
        listeners[sid] = addressed
        # A pre-tag may sign only the final name of a list. Detect complete
        # coordinated subjects before letting any such turn attest a person.
        pos = refs.segment_order[seg.id]
        if (
            pos
            and not seg.continues_from
            and a.evidence != "override"
            and a.speaker_basis not in ("override", "self_identification")
            and all(c.type == "pre" and not c.is_inner_monologue for c in seg.attribution_cues)
        ):
            tag = document.segments[pos - 1]
            if tag.kind == "narration" and tag.paragraph_id == seg.paragraph_id:
                sentence = _BREAK.split(tag.text.strip())[-1]
                verb = _VERB.search(sentence)
                head = sentence[: verb.start()] if verb else ""
                if (
                    head
                    and _CROWD in refs.characters
                    and (group := chorus(head, refs, seg.paragraph_id))
                ):
                    if group.members or not a.speaker_can_anchor:
                        groups[sid] = group
                        continue
                if (
                    head
                    and (actor := _subject(head, refs, seg.paragraph_id))
                    and len(recipients := named_recipients(actor.tail, refs, seg.paragraph_id)) >= 2
                    and actor.cid not in addressed
                    and actor.cid not in recipients
                    and not refs.characters[actor.cid].is_episodic
                    and effective(a) in (*recipients, _UNKNOWN, None)
                ):
                    directed[sid] = actor.cid
                    continue
        cid = effective(a)
        if (
            cid in memory.characters
            and cid not in _NEVER
            and not seg.continues_from
            and not a.needs_review
            and not (disputed and sid in disputed)
            and cid not in addressed
            and _independent(a, cid, seg, refs, by_id)
        ):
            history = memory.characters[cid]
            history.signed_turns.append(sid)
            local_turns.setdefault((cid, chapter[seg.paragraph_id]), []).append(sid)
            for recipient in sorted(addressed - _NEVER):
                if recipient in memory.characters:
                    history.addressees.setdefault(recipient, []).append(sid)

    def change(
        a: SegmentAnnotation, cid: str | None, basis: str, tag: Segment, support: str | None = None
    ) -> None:
        if cid is not None and cid == effective(a):
            return
        memory.changes[a.segment_id] = SpeakerChange(
            previous=a.speaker, speaker=cid, basis=basis, source=tag.id, support=support
        )
        _assign(a, cid, basis)

    for pos, seg in enumerate(document.segments):
        if seg.id not in listeners or seg.continues_from:
            continue
        a = lines[seg.id]
        if seg.id in directed:
            change(a, directed[seg.id], "listener_conflict", document.segments[pos - 1])
            continue
        if group := groups.get(seg.id):
            change(a, _CROWD, "collective_signature", document.segments[pos - 1])
            if group.label and (group.members or not a.display_name_override):
                a.display_name_override = group.label
            a.speaker_members = list(group.members)
            continue
        if (
            a.evidence == "override"
            or a.speaker_can_anchor
            or a.speaker_basis in ("override", "self_identification")
        ):
            continue
        if (
            (name := introductions.get(seg.id))
            and (cid := refs.unique(name))
            and not (disputed and seg.id in disputed)
            and not refs.tagged(seg) - {cid}
            and cid not in listeners[seg.id]
            and not a.speaker_members
            and (
                effective(a) in (_UNKNOWN, None)
                or effective(a) not in refs.characters
                or (
                    a.evidence == "grounded_exchange"
                    and not a.speaker_basis
                    and not a.speaker_anchor
                )
            )
        ):
            change(a, cid, "self_identification", seg)
            continue
        post = _post_signature(seg, refs, by_id)
        if post:
            if effective(a) not in (None, _UNKNOWN) or (disputed and seg.id in disputed):
                continue
            subject = post
            tag = by_id[seg.attribution_cues[0].narration_segment_id]
        else:
            if not pos:
                continue
            tag = document.segments[pos - 1]
            if tag.kind != "narration" or tag.paragraph_id != seg.paragraph_id:
                continue
            if any(c.is_inner_monologue or c.type != "pre" for c in seg.attribution_cues):
                continue
            if WRITTEN.search(tag.text):
                change(a, None, "written_citation", tag)
                continue
            sentence = _BREAK.split(tag.text.strip())[-1]
            verb = _VERB.search(sentence)
            if not verb:
                continue
            head = sentence[: verb.start()]
            report = _report(head, refs, seg)
            if not report:
                continue
            start, subject = report
            sentence = sentence[start:]
        if (
            subject.cid in listeners[seg.id]
            or subject.cid == effective(a)
            or refs.characters[subject.cid].is_episodic
        ):
            continue
        record = memory.characters[subject.cid]
        prior = effective(a)
        previous_person = memory.characters.get(prior)
        suffix = subject.tail
        if (
            not post
            and previous_person
            and not a.speaker_reviewed
            and a.evidence == "grounded_exchange"
            and refs.tagged(seg) == {prior}
            and _SUMMON.match(suffix)
        ):
            # The last member of a summoned list is not a signature for the following clause.
            called, _, following = suffix.replace(",", "，").rpartition("，")
            if (
                "、" in called
                and called.endswith(previous_person.name)
                and following
                and previous_person.name not in following
            ):
                change(a, _UNKNOWN, "listener_conflict", tag)
                memory.flags[seg.id] = "listener_conflict"
                continue
        title = _signed_title(suffix, refs) if not post else None
        named_signature = (
            title is not None
            and len(subject.name) >= 2
            and subject.name == record.name
            and subject.name not in _GENERIC_TERMS
            and refs.unique(subject.name) == subject.cid
        )
        scope = (subject.cid, chapter[seg.paragraph_id])
        support = next(
            (k for k in local_turns.get(scope, ()) if by_id[k].paragraph_id != seg.paragraph_id),
            None,
        )
        # A name signed with its title is local evidence even if S1 only extracted the title.
        if (
            not support
            and record.signed_turns
            and (
                (
                    subject.name == record.name
                    and scope in attested
                    and subject.name not in _GENERIC_TERMS
                )
                or any(
                    _continuous_selection([seg.paragraph_id, pid], paragraphs)
                    for pid in linked.get((subject.cid, subject.name), ())
                )
                or named_signature
            )
        ):
            support = next(
                (
                    k
                    for k in record.signed_turns
                    if chapter[by_id[k].paragraph_id] != scope[1]
                    and independent_sources([seg.paragraph_id, by_id[k].paragraph_id], paragraphs)
                ),
                None,
            )
        if not support:
            continue
        if post:
            change(a, subject.cid, "corroborated_signature", tag, support)
            continue
        recipient = _directed(suffix, refs, seg.paragraph_id)
        if recipient == subject.cid:
            continue
        # A signed surface form corroborates a speaker, but does not establish
        # that a previously attested name and this title belong to two people.
        if (
            prior not in _NEVER
            and previous_person
            and previous_person.first_seen
            and prior not in listeners[seg.id]
            and prior != recipient
            and previous_person.name != title
            and not (
                named_signature
                and not a.speaker_reviewed
                and a.evidence == "grounded_exchange"
                and previous_person.name in head[:start]
                and previous_person.name not in sentence
            )
        ):
            if _signed_delivery(suffix, refs) or refs.tagged(seg) == {subject.cid}:
                memory.flags[seg.id] = "unverified_identity"
            continue
        direct = _signed_delivery(suffix, refs) or (
            recipient is not None
            and recipient in listeners[seg.id]
            and refs.tagged(seg) == {subject.cid}
            and suffix[:1] in ("问", "对", "朝", "向", "冲")
            and refs.unique(suffix[1:]) == recipient
        )
        if direct:
            change(a, subject.cid, "corroborated_signature", tag, support)
            continue
        disagrees = a.evidence == "grounded_exchange" and refs.tagged(seg) == {subject.cid}
        if not (a.needs_review or a.speaker in (_UNKNOWN, None) or disagrees) or not (
            _ACTION.search(suffix) or recipient
        ):
            continue
        if (
            len(sentence) > 120
            or len(seg.text) > 800
            or _TURN.search(suffix)
            or (refs.mentions(suffix) and not recipient)
        ):
            continue
        eligible = targets is None or seg.id in targets
        receipt = check_action(
            llm=llm if eligible else None,
            model_key=model_key,
            sid=seg.id,
            sentence=sentence,
            quote=seg.text,
            subject=subject.name,
            cached=previous.reviews.get(seg.id) if previous else None,
            issues=issues,
        )
        if receipt:
            memory.reviews[seg.id] = receipt
            if receipt.proof.subject:
                change(a, subject.cid, "verified_action", tag, support)
    # A lone weak tag may have acquired its only cast entry from a later chapter.
    turns = Counter((effective(lines[sid]), chapter[by_id[sid].paragraph_id]) for sid in listeners)
    for sid in listeners:
        a, seg = lines[sid], by_id[sid]
        cid = effective(a)
        scope = (cid, chapter[seg.paragraph_id])
        if (
            cid in memory.characters
            and cid not in _NEVER
            and a.speaker_basis == "explicit_cue"
            and a.evidence == "grounded_exchange"
            and not (a.speaker_can_anchor or a.speaker_reviewed or a.needs_review)
            and turns[scope] == 1
            and scope not in attested
            and not memory.characters[cid].signed_turns
            and (
                mentions := [
                    refs.paragraph_order[p]
                    for p in refs.characters[cid].mention_paragraphs
                    if p in chapter
                ]
            )
            and min(mentions) > refs.paragraph_order[seg.paragraph_id]
        ):
            memory.flags.setdefault(sid, "unverified_identity")
    return memory
