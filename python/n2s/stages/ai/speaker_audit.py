"""Find counterevidence in nearby source before publishing effective dialogue."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from n2s.core.models_internal import (
    EntityTable,
    Issue,
    SceneAnnotationsDocument,
    ScenePlanDocument,
    Segment,
    SegmentAnnotation,
    SourceDocument,
)
from n2s.ingest.reporting import reporting_modifier
from n2s.llm import LLMClient
from n2s.stages.ai.cast_names import _GENERIC_TERMS
from n2s.stages.ai.cast_refs import CharacterRefs
from n2s.stages.ai.quote_roles import REPORTED
from n2s.stages.ai.s4_context import _scenes_by_paragraph
from n2s.stages.ai.speaker_evidence import vocative_ids
from n2s.stages.ai.speaker_local import resolve_local_speakers
from n2s.stages.ai.speaker_memory import SpeakerChange, SpeakerMemory, _assign, _signed_delivery
from n2s.stages.ai.speaker_signatures import (
    BREAK,
    FALLBACKS,
    REPORT,
    chorus,
    named_list,
    named_recipients,
    usable_name,
)
from n2s.stages.ai.speaker_verdicts import Challenge, LocalEvidence, read_challenges

_PRIVATE = re.compile(
    r"心想|心里(?:想|道|说)|暗(?:想|忖)|心道|默念|腹诽|心中(?:暗|想|道)|暗自思忖|心底"
)
_SPEAK = re.compile(
    r"(?:叫喊|呼喊|喊|朗读|朗诵|念|唱|叫)(?:着|了)?(?:一声|一遍|一串|一句|几声)?[：:]?$"
)
_REPORT_MODIFIER = re.compile(
    r"(?:[走拦挡停按接握拉抓指捉伸抬回转低点摇开闭拍挥递看望迎站躲迈跳摆退跪行][住开下着起手头身来去上下脚门眼向过到出]|忽然|转身|连忙|回头|上前|点头|大声|低声|小声|开口|摇头|闻言|听说|问起|插话|打断|答复|高声|轻声|出声|失声|笑着|厲声)"
)
_REFLECT = re.compile(
    r"(?:心[惊疑动]|[觉悟]悟|暗忖|想了想|自语|沉思|寻思|思忖|心中|心里|发觉|不禁想|转念|猜想)"
)
_REPLY = re.compile(
    r"回[复应答]|答(?:道|曰|说)?[：:]|反问|应声|接话|闻言|听(?:了|见|完|到|罢|后)|闻声|应道|摇头|点头"
)
_PRONOUN = re.compile(r"^(?:他|她|它|那人|此人)(?![们的俩])")
_OPEN = re.compile(
    r"^(?:却见|只见|只听得|忽听|忽见|只听|又有|有那|那位|这位|那名|这名|那|这|有|却说|这时|此时|此刻)?"
)
_NOT_AGENT = re.compile(
    r"^(?:的(?!确)|被|让|与|和|及|同|、|们|叫人|请人|命人|嘱咐他|看见他|听到他)"
)
_SWITCH = re.compile(r"[，,](?:另|他|她|它|一人|那人|有人|大家|众人|对方|旁人|旁边的人|身边的人)")
_COORD = re.compile(r"(?:[，,、]|和|与|及)")
_DIRECTED = re.compile(
    r"(?:对着?|向着?|朝着?|冲着?|问|提醒|听|嘱咐|喊|叫|递给|告诉|命|吩咐|望着|看着|见|给|递与)$"
)
_TITLE = re.compile(
    r"(?:[\u4e00-\u9fff]{0,3}(?:长|官|总|师|相|监|将军|主任|先生|女士|医生|大夫|经理|教授|老师))"
)
_GROUP_ACTION = re.compile(r"齐声|同声|异口同声|一齐|同时|一起|都|纷纷|俱|皆")
_SHARED_BEAT = re.compile(
    r"(?:沉默了?(?:片刻|一会儿?|半晌)[，,])?(?:同时|一起|一同|都)?"
    r"(?:(?:对视|相视|互望)了?(?:一眼)?|面面相觑|(?P<nod>[点摇])(?:了?(?P=nod)|了)?头)[，,：:]$"
)
_COUNTED = re.compile(r"^(?:这|那)?(?:一群|一班|几名|[两二三四五六七八九十数]+[位个名]|众|诸位)")
_ANONYMOUS = re.compile(
    r"(?:有人|一人|谁在|一个声音|一声|不知是谁)[^。！？]{0,28}(?:喊|叫|呼|吼|嚷|唱)(?:道|着|了|出)?[：:]?$"
)
_JOINT = re.compile(
    r"(?:^|[，,])(?:有|只见|忽见|只听|那|这|时有)?[\u4e00-\u9fff]{2,6}、[\u4e00-\u9fff]{2,6}"
)
_OBJECT = re.compile(
    r"(?:对|向|朝|给|请|让|命令|看到|带领|率领|告诉|看见|经过|指着|问|吩咐|叫|喊|和|与)"
)


@dataclass(frozen=True)
class _Window:
    turn: Segment
    previous: tuple[Segment, ...]
    following: tuple[Segment, ...]
    chapter: str | None

    @property
    def tag(self) -> Segment | None:
        if (
            self.previous
            and self.previous[-1].kind == "narration"
            and self.previous[-1].paragraph_id == self.turn.paragraph_id
        ):
            return self.previous[-1]
        return None

    def challenge(
        self,
        reason: str,
        candidates: Sequence[LocalEvidence],
        *,
        response: bool = False,
        deferred: bool = False,
    ) -> Challenge:
        return Challenge(
            self.turn.id,
            self.chapter,
            "".join(s.text for s in self.previous)[-320:],
            self.turn.text[:480],
            "".join(s.text for s in self.following)[:200],
            reason,
            tuple(candidates),
            self.following[0].id if response and self.following else None,
            self.following[0].text if response and self.following else "",
            deferred,
        )


def _windows(doc: SourceDocument, plans: ScenePlanDocument | None):
    """Never splice text across chapter, scene, selection or heading boundaries."""
    scenes = _scenes_by_paragraph(doc, plans)
    scope = {
        p.id: (p.chapter_id, scenes[p.id].scene_key if p.id in scenes else None)
        for p in doc.paragraphs
        if not p.is_heading
    }
    parts = doc.segments
    for i, seg in enumerate(parts):
        if seg.kind != "quote" or seg.paragraph_id not in scope or seg.continues_from:
            continue
        domain = scope[seg.paragraph_id]
        lo = hi = i
        while lo > 0 and i - lo < 4 and scope.get(parts[lo - 1].paragraph_id) == domain:
            lo -= 1
        while (
            hi + 1 < len(parts) and hi - i < 2 and scope.get(parts[hi + 1].paragraph_id) == domain
        ):
            hi += 1
        yield _Window(seg, tuple(parts[lo:i]), tuple(parts[i + 1 : hi + 1]), domain[0])


def _agents(
    text: str, seg: Segment, refs: CharacterRefs, forbidden: set[str]
) -> list[LocalEvidence]:
    """Only independent grammatical subjects count. A bare nearby name is insufficient."""
    if not refs.mention_pattern:
        return []
    actors = []
    for m in refs.mention_pattern.finditer(text):
        name = m[0]
        cid = refs.at_paragraph(name, seg.paragraph_id)
        if not usable_name(name, cid) or cid in forbidden:
            continue
        left = text[: m.start()]
        right = text[m.end() :]
        if _NOT_AGENT.match(right) or (
            _DIRECTED.search(left) and not left.endswith(("只见", "忽见"))
        ):
            continue
        clause = re.split("[，,]", left)[-1]
        introduced = bool(re.search(r"(?:一名|一个|一位|有个|那位)[^，,]{0,10}的?$", clause))
        if not _OPEN.fullmatch(clause) and not introduced:
            continue
        if _SWITCH.search(right) or re.search(r"([\u4e00-\u9fff]{2,8})[，,]\1", right):
            continue
        if _REPORT_MODIFIER.fullmatch(name):
            continue
        actors.append(LocalEvidence(name, cid, seg.id, text))
    return actors


def _signed_question(
    window: _Window,
    known: dict[str, SegmentAnnotation],
    refs: CharacterRefs,
    addresses: dict[str, set[str]],
    forbidden: set[str],
) -> Challenge | None:
    if not window.previous or window.previous[-1].kind != "quote" or window.turn.attribution_cues:
        return None
    question = window.previous[-1]
    first = known.get(question.id)
    if (
        not first
        or first.block_type != "dialogue"
        or first.speaker_anchor
        or first.speaker_basis in REPORTED
        or not first.speaker_can_anchor
        or first.needs_review
        or not re.search("[?？]", question.text)
    ):
        return None
    recipients = addresses.get(question.id, set()) - FALLBACKS
    if len(recipients) != 1:
        return None
    cid = next(iter(recipients))
    if cid in forbidden or first.speaker == cid or cid not in refs.characters:
        return None
    person = refs.characters[cid]
    forms = [person.display_name, *person.aliases, *person.address_terms]
    name = next((n for n in sorted(forms, key=len, reverse=True) if n and n in question.text), None)
    if not name:
        return None
    return window.challenge(
        "addressed_reply", [LocalEvidence(name, cid, question.id, question.text)]
    )


def _pending_signature(
    window: _Window, head: str, verb: str, cid: str, refs: CharacterRefs
) -> Challenge | None:
    """Read a suspect signature now even if its subject is not in the cast yet.

    No ID is assigned. A later chapter may supply a candidate, at which time
    the same visible excerpt and normal evidence checks are required.
    """
    current = refs.characters.get(cid)
    if not current or len(head) > 120:
        return None
    name = current.display_name
    clause = re.split("[，,]", head)[-1]
    if not name or not clause:
        return None
    if (_REPORT_MODIFIER.fullmatch(name) or reporting_modifier(name)) and name in head:
        return window.challenge("action_as_person", [], deferred=True)
    if _TITLE.fullmatch(name) and name in clause:
        prefix, _, suffix = clause.partition(name)
        if (
            2 <= len(prefix) <= 8
            and not _DIRECTED.search(prefix)
            and not _OPEN.fullmatch(prefix)
            and _signed_delivery(suffix, refs)
        ):
            return window.challenge("title_in_signature", [], deferred=True)
    if (
        len(clause) >= 2
        and name.startswith(clause)
        and name != clause
        and verb.startswith(name[len(clause) :])
    ):
        return window.challenge("verb_boundary", [], deferred=True)
    if (
        cid == "char_crowd"
        and not _COUNTED.match(head)
        and not _GROUP_ACTION.search(head)
        and not re.search(r"[们、]|大家|大伙|人人|个个|诸|众|群|[两二三四五六七八九十几数]人", head)
        and not chorus(head, refs, window.turn.paragraph_id)
        and _REPORT_MODIFIER.search(head)
    ):
        return window.challenge("individual_or_group", [], deferred=True)
    return None


def _challenge(
    window: _Window,
    a: SegmentAnnotation,
    current: str | None,
    refs: CharacterRefs,
    addresses: dict[str, set[str]],
    lines: dict[str, SegmentAnnotation],
) -> Challenge | None:
    seg = window.turn
    unknown = current in (None, "char_unknown")
    excluded = addresses.get(seg.id, set())
    tag = window.tag
    if not tag:
        if unknown and a.block_type == "dialogue":
            return _signed_question(window, lines, refs, addresses, excluded)
        return None
    if any(c.type != "pre" or c.is_inner_monologue for c in seg.attribution_cues):
        return None
    sentences = [s.strip() for s in BREAK.split(tag.text[-320:]) if s.strip()]
    if not sentences:
        return None
    last = sentences[-1]
    if _PRIVATE.search(last):
        return None
    if _ANONYMOUS.search(last) and not re.search(r"取名|名叫|名字|叫作|称作", last):
        return window.challenge("unidentified_voice", [])
    speech = REPORT.search(last)
    short = _SPEAK.search(last)
    if not speech and not short:
        # A shared gesture leaves the speaker open, even if the guess is one participant.
        if (
            a.block_type == "dialogue"
            and not a.speaker_can_anchor
            and not seg.attribution_cues
            and (beat := _SHARED_BEAT.search(last))
            and len(members := named_list(last[: beat.start()], refs, seg.paragraph_id)) >= 2
            and (unknown or current in members)
        ):
            return window.challenge("possible_group", [])
        return None
    head = last[: (speech or short).start()]
    actors = _agents(head, tag, refs, excluded)
    subjects = {c.cid: c for c in actors}
    if not unknown and current not in FALLBACKS and a.block_type == "dialogue":
        named = refs.characters.get(current)
        # A plural or list in subject position is evidence against a single
        # guess, but cannot by itself enumerate all participants.
        if named and not any(n and n in head for n in [named.display_name, *named.aliases]):
            joint = _JOINT.search(head)
            plural = any(_COUNTED.match(part) for part in re.split("[，,]", head))
            if (joint and not _OBJECT.search(joint[0])) or (plural and _GROUP_ACTION.search(head)):
                return window.challenge("possible_group", [])
            if _COUNTED.match(head) and not re.search(r"[，,的中里]|之[一首]|代表|上前", head):
                return window.challenge("possible_group", [])
    # A fresh explicit signature after a clause break can replace the subject
    # of an earlier action. Do not split a coordinated list or a bare object.
    clause = re.split("[，,]", head)[-1]
    if clause and clause != head and not _GROUP_ACTION.search(clause):
        final = _agents(clause, tag, refs, excluded)
        if len(final) == 1 and _signed_delivery(clause.split(final[0].name, 1)[1], refs):
            actors = final
            head = clause
    # Include the reporting verb in evidence for a literal signature.
    actors = [LocalEvidence(c.name, c.cid, tag.id, last) for c in actors]
    if len({c.cid for c in actors}) > 1:
        if current in excluded:
            return window.challenge("listener_conflict", [])
        return None
    actors = actors[-1:]
    actor = actors[0] if actors else None
    if (
        actor
        and _COORD.search(head[head.find(actor.name) + len(actor.name) :])
        and _GROUP_ACTION.search(head)
    ):
        return None
    tagged = refs.tagged(seg)
    known = refs.characters.get(current)
    if a.block_type == "narration":
        if (
            actor
            and short
            and a.evidence == "quoted_mention"
            and not re.search(r"名叫|取名|称作|名字|叫作|称为|所谓|叫做", last)
        ):
            return window.challenge("voiced_quote", actors)
        return None
    if a.block_type == "thought" or _REFLECT.search(head):
        reaction = window.following[0].text[:200] if window.following else ""
        replied = bool(
            window.following
            and window.following[0].kind == "narration"
            and len(window.following) == 2
            and window.following[1].kind == "quote"
            and (
                _REPLY.search(reaction)
                or (re.search("[?？]", seg.text) and REPORT.search(reaction))
            )
        )
        if (
            actor
            and replied
            and actor.cid == current
            and (
                any(c.cid != current for c in _agents(reaction, window.following[0], refs, set()))
                or (
                    (verb := REPORT.search(reaction))
                    and chorus(reaction[: verb.start()], refs, window.following[0].paragraph_id)
                )
                or (reaction.startswith(("对方", "旁人", "有人")) and _REPLY.search(reaction))
            )
        ):
            return window.challenge("audible_reply", actors, response=True)
        if speech and a.block_type == "thought":
            return window.challenge("uncertain_voice", [])
        return None
    if actor:
        tail = head[head.index(actor.name) + len(actor.name) :]
        if current in named_recipients(tail, refs, seg.paragraph_id):
            return window.challenge("listener_conflict", actors)
    if current in excluded:
        return window.challenge("listener_conflict", actors)
    if not actor and speech and not unknown:
        return _pending_signature(window, head, last[speech.start() :], current, refs)
    if actor and actor.cid != current and known and not unknown:
        suffix = head[head.find(actor.name) + len(actor.name) :]
        tail = known.display_name
        if (
            tail
            and _TITLE.fullmatch(tail)
            and suffix.startswith(tail)
            and _signed_delivery(suffix[len(tail) :], refs)
        ):
            compound = LocalEvidence(actor.name + tail, actor.cid, tag.id, last)
            return window.challenge("title_in_signature", [actor, compound])
        # A final syllable may be part of a name or of a reporting verb.
        if (
            tail.startswith(actor.name)
            and tail != actor.name
            and speech
            and last[speech.start() :].startswith(tail[len(actor.name) :])
            and not suffix
        ):
            return window.challenge("verb_boundary", actors)
        if _REPORT_MODIFIER.fullmatch(tail) or reporting_modifier(tail):
            return window.challenge("action_as_person", actors)
        if current == "char_crowd" and not _GROUP_ACTION.search(head) and not _COUNTED.match(head):
            return window.challenge("individual_or_group", actors)
        if (
            speech
            and current not in FALLBACKS
            and not _COUNTED.match(head)
            and _signed_delivery(suffix, refs)
            and not refs.characters[actor.cid].is_episodic
            and (not tagged or actor.cid in tagged)
            and not any(n in head for n in [tail, *known.aliases] if n)
        ):
            if current in subjects and actor.cid in subjects and actor.name not in _GENERIC_TERMS:
                original = LocalEvidence(subjects[current].name, current, tag.id, last)
                return window.challenge("signed_conflict", [actor, original])
            return window.challenge("unverified_identity", [])
    if not (unknown or a.needs_review) or current in ("char_crowd", "char_narrator_self"):
        return None
    if actor and actor.cid != current and speech:
        if tagged and actor.cid not in tagged and not _COUNTED.match(head):
            return None
        if _GROUP_ACTION.search(head) or _COUNTED.match(head):
            return None
        if not unknown and current not in subjects:
            return window.challenge("unverified_identity", [])
        return window.challenge("local_subject", actors)
    if unknown and _PRONOUN.match(head) and not actors and len(sentences) > 1:
        antecedent = sentences[-2]
        prior = _agents(antecedent, tag, refs, excluded)
        if (
            len(prior) == 1
            and not _COORD.search(antecedent.split(prior[0].name, 1)[0])
            and not re.search(r"[他她它]|有人|对方|另一|旁人|[一两]人", antecedent)
            and all(n == prior[0].name for n in refs.mentions(antecedent))
        ):
            return window.challenge(
                "pronoun", [LocalEvidence(prior[0].name, prior[0].cid, tag.id, tag.text[-320:])]
            )
    return None


_CONFLICTS = frozenset(
    (
        "listener_conflict",
        "signed_conflict",
        "unverified_identity",
        "possible_group",
        "unidentified_voice",
        "title_in_signature",
        "verb_boundary",
        "action_as_person",
        "individual_or_group",
        "audible_reply",
        "uncertain_voice",
        "voiced_quote",
    )
)
_REVIEW_REASONS = {
    "listener_conflict": "这句的说话人也被当成了听话人，请核对称呼。",
    "speaker_after_exit": "此人刚离场，未见重新入场，请核对是否为画外音。",
    "possible_group": "多人一起行动，请核对谁开口，是否齐声说话。",
    "unverified_identity": "称呼与人物的对应关系缺少独立证据，请核对是否同一人。",
    "disputed_anchor": "这句沿用了已修改或有疑问的发言人，请一并核对。",
    "roll_call_conflict": "点名和应答的人物不一致，请核对应答者。",
}


def prepare_audit(
    annotations: SceneAnnotationsDocument,
    document: SourceDocument,
    entities: EntityTable,
    plans: ScenePlanDocument | None,
) -> list[Challenge]:
    """Freeze the disputed set before any repair can supply corroboration."""
    refs = CharacterRefs(entities.characters, document.paragraphs, document.segments)
    lines = {a.segment_id: a for a in annotations.annotations}
    names = {
        c.id: " / ".join([c.display_name, *c.aliases, *c.address_terms])
        for c in entities.characters
    }
    addresses = {}
    for s in document.segments:
        if s.kind != "quote" or s.id not in lines:
            continue
        addressed = vocative_ids(s.text, names)
        for cue in s.attribution_cues:
            if cue.addressee_hint and (
                cid := refs.at_paragraph(cue.addressee_hint, s.paragraph_id)
            ):
                addressed.add(cid)
        addresses[s.id] = addressed
    cases = []
    disputed = set()
    for window in _windows(document, plans):
        sid = window.turn.id
        a = lines.get(sid)
        if (
            not a
            or a.block_type == "title"
            or a.evidence == "override"
            or a.speaker_basis in REPORTED
            or a.speaker_basis
            in (
                "override",
                "self_identification",
                "continue_same",
                "private_thought",
                "quoted_term",
            )
        ):
            continue
        current = entities.id_redirects.get(a.speaker, a.speaker)
        case = _challenge(window, a, current, refs, addresses, lines)
        if (
            not case
            and a.block_type == "dialogue"
            and current
            and current not in FALLBACKS
            # Merging aliases can collapse a historical target into the speaker.
            and (current in addresses[sid] or a.speaker == a.target)
        ):
            case = window.challenge("listener_conflict", [])
        if case and not any(c.source_id in disputed for c in case.candidates):
            cases.append(case)
            disputed.add(sid)
    return cases


def audit_speakers(
    annotations: SceneAnnotationsDocument,
    document: SourceDocument,
    entities: EntityTable,
    memory: SpeakerMemory,
    *,
    llm: LLMClient | None = None,
    previous: SpeakerMemory | None = None,
    targets: set[str] | None = None,
    model_key: str = "offline",
    issues: list[Issue] | None = None,
    plans: ScenePlanDocument | None = None,
    prepared: list[Challenge] | None = None,
) -> None:
    """Accept a reading only against the still valid, independent local evidence."""
    lines = {a.segment_id: a for a in annotations.annotations}
    issues = issues if issues is not None else []
    if prepared is None:
        prepared = prepare_audit(annotations, document, entities, plans)
    cases = [
        case
        for case in prepared
        if case.segment_id not in memory.changes
        and case.segment_id not in memory.reviews
        and not any(c.source_id in memory.changes for c in case.candidates)
    ]
    memory.audits = read_challenges(
        cases, llm, model_key, previous.audits if previous else {}, targets, issues
    )
    for case in cases:
        sid = case.segment_id
        a = lines[sid]
        receipt = memory.audits.get(sid)
        accepted = case.validate(receipt.reading) if receipt else None
        if accepted:
            memory.flags.pop(sid, None)
            if a.block_type != "dialogue" or accepted.cid != entities.id_redirects.get(
                a.speaker, a.speaker
            ):
                memory.changes[sid] = SpeakerChange(
                    previous=a.speaker,
                    speaker=accepted.cid,
                    basis=case.reason,
                    source=accepted.source_id,
                    support=case.reaction_id,
                )
                _assign(a, accepted.cid, case.reason)
                a.confidence = 0.86
            a.speaker_reviewed = True
        elif case.reason in _CONFLICTS:
            memory.flags[sid] = case.reason
    live = {sid: a for sid, a in lines.items() if a.speaker_basis not in REPORTED}
    resolve_local_speakers(live, document, entities, plans, memory, cases)
    # A plausible reply can stand on its own turn, but cannot certify the next one.
    blocked = {
        sid for sid, change in memory.changes.items() if change.previous != change.speaker
    } | set(memory.flags)
    blocked.update(
        sid
        for sid, a in lines.items()
        if a.speaker_basis in REPORTED
        or a.block_type != "dialogue"
        or (a.speaker_anchor and a.evidence != "continuation")
    )
    for seg in document.segments:
        a = lines.get(seg.id)
        if a and a.speaker_anchor in blocked and a.evidence != "override":
            memory.flags.setdefault(seg.id, "disputed_anchor")
            blocked.add(seg.id)
    for sid in memory.flags:
        a = lines[sid]
        if a.speaker == "char_unknown" and a.evidence in (
            "ambiguous_identity",
            "unresolved_speaker",
        ):
            a.evidence = "disputed_speaker"
        a.needs_review = True
        a.speaker_can_anchor = False
        a.confidence = min(0.65, a.confidence)
        issues.append(
            Issue(
                level="warning",
                code="S4_SPEAKER_CONFLICT",
                location=sid,
                message=_REVIEW_REASONS.get(
                    memory.flags[sid], "引语类型或发言身份与相邻原文有冲突，请核对。"
                ),
            )
        )
