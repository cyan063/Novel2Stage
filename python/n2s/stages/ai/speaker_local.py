"""Resolve short deliveries and scene-only names from immutable source evidence."""

import re
from dataclasses import dataclass
from itertools import groupby

from n2s.core.models_internal import (
    EntityTable,
    ScenePlanDocument,
    Segment,
    SegmentAnnotation,
    SourceDocument,
)
from n2s.ingest.cues import ROLL_CALL
from n2s.stages.ai.cast_names import (
    _DESCRIPTIONS,
    _GENERIC_TERMS,
    _ROLE,
    _interacting_names,
    _intro_only_description,
    introduced_names,
    role_declarations,
)
from n2s.stages.ai.cast_refs import CharacterRefs, redirect_staging
from n2s.stages.ai.s4_context import _scenes_by_paragraph
from n2s.stages.ai.speaker_evidence import _self_identifies, vocative_ids
from n2s.stages.ai.speaker_memory import SpeakerChange, SpeakerMemory, _assign
from n2s.stages.ai.speaker_signatures import (
    BREAK,
    delivery_kind,
    usable_name,
)
from n2s.stages.ai.speaker_turns import TurnWindow
from n2s.stages.ai.speaker_verdicts import Challenge
from n2s.stages.identity import before_name_reveal

# A title is a potential surface form, never by itself proof of an identity.
_TITLE = re.compile(r"[\u4e00-\u9fff]{0,6}" + _ROLE.pattern)
_INTRO = re.compile(r'^[“「『"]我(?:叫|名叫|的名字是)([\u4e00-\u9fff]{2,8})[，。！,.!”」』]')
_DIRECT = re.compile(r"^(?:问(?:了)?|对|朝|向)([\u4e00-\u9fff]{2,8}?)(?:说|问|说道|问道)?[：:]$")
_CALL = re.compile(r'^[“「『"]([\u4e00-\u9fff]{2,5})[，,！!]')
_GAZE = re.compile(
    r"(?:转身|转过身|扭头|抬头|低头)?(?:看着|望着|转向|看向|望向)([\u4e00-\u9fff]{1,8})[。:：，,]"
)
_EXPRESSION = re.compile(
    r"(?:满脸|一脸|神色|面色|表情)(?:紧张|疑惑|焦急|惊讶|严肃|凝重|不安|茫然|无奈)"
    r"(?:[，,](?:好像|仿佛|似乎)[他她]是[^他她你我说问答喊叫，,。！？；]{1,16})?[，,]"
)
_UNKNOWN = "char_unknown"


@dataclass(frozen=True)
class _Delivery:
    tag: Segment
    form: str
    kind: str
    recipient: str | None = None


@dataclass(frozen=True)
class _Link:
    cid: str
    proof: str
    basis: str


def _delivery(tag: Segment, turn: Segment, refs: CharacterRefs) -> _Delivery | None:
    if (
        tag.kind != "narration"
        or tag.paragraph_id != turn.paragraph_id
        or turn.continues_from
        or any(c.is_inner_monologue or c.type != "pre" for c in turn.attribution_cues)
    ):
        return None
    # Include a final full stop for modern action beats. A different paragraph
    # or a quote in between always breaks attachment.
    text = tag.text.strip()
    if not text or text[-1] not in "。:：，,":
        return None
    clause = BREAK.split(text[:-1])[-1].strip() + text[-1]
    if len(clause) > 48:
        return None
    hit = refs.mention_pattern.match(clause) if refs.mention_pattern else None
    if hit:
        form = hit[0]
    elif clause.startswith("我") and "char_narrator_self" in refs.characters:
        form = "我"
    else:
        return None
    tail = clause[len(form) :]
    if kind := delivery_kind(tail, set(refs.mentions(tail))):
        return _Delivery(tag, form, kind)
    if target := _DIRECT.fullmatch(tail):
        return _Delivery(tag, form, "directed", target[1])
    if target := _GAZE.fullmatch(tail):
        if target[1] in ("他", "她", "我", "你") or refs.unique(target[1]):
            return _Delivery(tag, form, "delivery_beat", target[1])
    return None


def _roll_call(parts: list[Segment], i: int, refs: CharacterRefs) -> tuple[Segment, str] | None:
    reply = parts[i]
    if not re.fullmatch(r'[“「『"](?:到|在)[！!。]?[”」』"]', reply.text):
        return None
    # Only the preceding question in this scene can identify a roll-call reply.
    prior = next((s for s in reversed(parts[max(0, i - 3) : i]) if s.kind == "quote"), None)
    if not prior or not (call := ROLL_CALL.fullmatch(prior.text)):
        return None
    if refs.paragraph_order[reply.paragraph_id] - refs.paragraph_order[prior.paragraph_id] > 1:
        return None
    name = call[1]
    if name in _GENERIC_TERMS or _ROLE.fullmatch(name):
        return None
    if name in refs.names or any(
        "、" in text and name in re.split(r"[、，。；：]", text)
        for text in refs.paragraph_text.values()
    ):
        return prior, name
    return None


def _inline_turn(
    parts: list[Segment],
    i: int,
    lines: dict[str, SegmentAnnotation],
    refs: CharacterRefs,
    memory: SpeakerMemory,
    cast: dict[str, str],
) -> tuple[str, str, str] | None:
    """Require the named beat and an independently reviewed half of the same utterance."""
    turn = parts[i]
    backward = any(c.type == "post" for c in turn.attribution_cues)
    start = i if backward else i - 2
    if start < 0 or start + 2 >= len(parts):
        return None
    first, tag, second = parts[start : start + 3]
    other = second if backward else first
    witness = lines.get(other.id)
    if (
        other.kind != "quote"
        or tag.kind != "narration"
        or first.paragraph_id != tag.paragraph_id
        or second.paragraph_id != tag.paragraph_id
        or not tag.text.endswith(("，", ","))
        or re.search("[？?]", first.text)
        or other.continues_from
        or not witness
        or witness.block_type != "dialogue"
        or witness.evidence != "grounded_exchange"
        or not witness.speaker_reviewed
        or witness.needs_review
        or witness.speaker_anchor
        or other.id in memory.flags
        or other.id in memory.changes
    ):
        return None
    hit = refs.mention_pattern.match(tag.text) if refs.mention_pattern else None
    if not hit or not (cid := refs.unique(hit[0])) or cid != witness.speaker:
        return None
    name, tail = hit[0], tag.text[hit.end() :]
    if (
        not usable_name(name, cid)
        or name in _GENERIC_TERMS
        or _ROLE.fullmatch(name)
        or refs.characters[cid].is_episodic
        or refs.mentions(tail)
        or cid in vocative_ids(other.text, cast)
        or not refs.identifiable(cid, turn, [tag])
    ):
        return None
    # Only paired post/inner cues can reach back across a beat. A facial
    # expression without speech cues can only continue a known first half.
    if first.attribution_cues or second.attribution_cues:
        for half, kind in ((first, "post"), (second, "inner")):
            if len(half.attribution_cues) != 1:
                return None
            cue = half.attribution_cues[0]
            if (
                cue.type != kind
                or cue.narration_segment_id != tag.id
                or cue.mention_text != name
                or cue.is_inner_monologue
                or cue.addressee_hint
            ):
                return None
        if delivery_kind(tail.replace("了口气", "了一口气")) != "delivery_beat":
            return None
    elif lines[turn.id].evidence != "unresolved_speaker" or not _EXPRESSION.fullmatch(tail):
        return None
    return cid, tag.id, other.id


def _scene_links(
    parts: list[Segment], deliveries: dict[str, _Delivery], refs: CharacterRefs
) -> dict[str, _Link]:
    """Collect positive evidence and vetoes before applying any line changes."""
    claims: dict[str, dict[str, _Link]] = {}
    separate: set[frozenset[str]] = set()
    narration = []

    def claim(label: str, name: str, proof: Segment, basis: str) -> None:
        cid = refs.unique(name)
        if (
            not usable_name(name, cid)
            or name in _GENERIC_TERMS
            or _ROLE.fullmatch(name)
            or refs.characters[cid].is_episodic
            or name == label
            or (label not in _GENERIC_TERMS and not _TITLE.fullmatch(label))
            or len(refs.names.get(label, ())) > 1
            or before_name_reveal(
                refs.characters[cid], proof, refs.segment_order, refs.paragraph_order
            )
        ):
            return
        claims.setdefault(label, {}).setdefault(cid, _Link(cid, proof.id, basis))

    for i, seg in enumerate(parts):
        if seg.kind == "narration":
            narration.append(seg.text)
            for match in role_declarations(seg.text):
                basis = "named_role"
                if match["pointing"] and seg.text.startswith(match[0]) and "名叫" in match[0]:
                    basis = "named_speaker"
                claim(match["label"], match["name"], seg, basis)
                if _ROLE.fullmatch(match["name"]):
                    claim(match["name"], match["label"], seg, "named_role")
            continue
        d = deliveries.get(seg.id)
        if not d:
            continue
        if d.kind == "signature" and (intro := _INTRO.match(seg.text)):
            claim(d.form, intro[1], seg, "local_introduction")
        call = _CALL.match(seg.text)
        if call:
            separate.add(frozenset((d.form, call[1])))
        if d.recipient:
            separate.add(frozenset((d.form, d.recipient)))
        if d.kind == "directed":
            # The same named recipient must actually reply, with a literal tag.
            reply = deliveries.get(parts[i + 2].id) if i + 2 < len(parts) else None
            if (
                call
                and reply
                and reply.form == d.recipient
                and reply.kind == "signature"
                and reply.tag.id == parts[i + 1].id
                and _TITLE.fullmatch(call[1])
            ):
                claim(call[1], reply.form, seg, "addressed_role")
        if (
            i >= 2
            and (question := deliveries.get(parts[i - 2].id))
            and re.search(r"[？?]", parts[i - 2].text)
        ):
            separate.add(frozenset((question.form, d.form)))

    links = {}
    for label, options in claims.items():
        if len(options) != 1:
            continue
        link = next(iter(options.values()))
        person = refs.characters[link.cid]
        if any(
            frozenset((label, name)) in separate
            or _interacting_names(label, name, narration)
            or any(f"{label}、{name}" in t or f"{name}、{label}" in t for t in narration)
            for name in (person.display_name, *person.aliases)
            if name != label
        ):
            continue
        links[label] = link
    return links


def resolve_local_speakers(
    lines: dict[str, SegmentAnnotation],
    document: SourceDocument,
    entities: EntityTable,
    plans: ScenePlanDocument | None,
    memory: SpeakerMemory,
    cases: list[Challenge],
) -> None:
    """Use only one scene's independent signatures. No aliases or anchors are exported."""
    refs = CharacterRefs(entities.characters, document.paragraphs, document.segments)
    cast = {
        c.id: " / ".join([c.display_name, *c.aliases, *c.address_terms])
        for c in entities.characters
    }
    scenes = _scenes_by_paragraph(document, plans)
    paragraphs = {p.id: p for p in document.paragraphs}
    introductions = introduced_names(document)
    domains = {
        p.id: (p.chapter_id, scenes[p.id].scene_key if p.id in scenes else None)
        for p in document.paragraphs
        if not p.is_heading
    }
    replies = {
        c.segment_id: c.candidates[0]
        for c in cases
        if c.reason == "addressed_reply" and len(c.candidates) == 1
    }
    for domain, group in groupby(document.segments, key=lambda s: domains.get(s.paragraph_id)):
        if not domain:
            continue
        parts = list(group)
        deliveries = {
            s.id: d
            for i, s in enumerate(parts)
            if i
            and s.kind == "quote"
            and s.id in lines
            and lines[s.id].block_type == "dialogue"
            and (d := _delivery(parts[i - 1], s, refs))
        }
        for i, turn in enumerate(parts):
            d = deliveries.get(turn.id)
            if not d or i < 2 or not d.tag.text.endswith(("，", ",")):
                continue
            first = parts[i - 2]
            pause = (
                d.kind == "delivery_beat"
                and d.tag.text[len(d.form) : -1] in ("吸了吸鼻子", "清了清嗓子")
                and first.text.endswith(("……”", "……」", "……』", '……"'))
                and turn.id not in memory.flags
                and turn.id not in memory.audits
                and turn.id not in memory.reviews
                and lines[turn.id].evidence == "unresolved_speaker"
            )
            if (
                (d.kind == "voice_beat" or pause)
                and first.kind == "quote"
                and first.paragraph_id == turn.paragraph_id
                and not first.attribution_cues
                and first.id not in deliveries
                and first.id in lines
                and lines[first.id].speaker == lines[turn.id].speaker == _UNKNOWN
                and refs.unique(d.form) not in vocative_ids(turn.text, cast)
            ):
                deliveries[first.id] = d
        links = _scene_links(parts, deliveries, refs) if not plans or domain[1] else {}
        departed: set[str] = set()
        for i, seg in enumerate(parts):
            sid = seg.id
            a = lines.get(sid)
            if a and seg.kind == "narration":
                if (
                    not a.staging_events
                    and a.actor
                    and a.presence == "exit"
                    and a.action in ("leave", "flee")
                    and re.search(r"离开|离去|逃走|拂袖而去|奔逃", seg.text)
                    and not re.search(r"不|未|没|想|准备|打算|劝|让", seg.text)
                ):
                    departed.add(entities.id_redirects.get(a.actor, a.actor))
                for event in a.staging_events:
                    subjects = {entities.id_redirects.get(cid, cid) for cid in event.subjects}
                    if event.kind in ("enter", "place"):
                        departed.difference_update(subjects)
                    elif (
                        event.kind == "exit"
                        and event.evidence_text
                        and event.evidence_text in seg.text
                    ):
                        departed.update(subjects)
            if a and departed and a.block_type == "dialogue":
                cid = entities.id_redirects.get(a.speaker, a.speaker)
                if a.presence != "offscreen" and cid in departed:
                    if (
                        a.evidence == "override"
                        or a.speaker_can_anchor
                        or cid in refs.tagged(seg, strong_only=True)
                    ):
                        departed.discard(cid)
                    elif not seg.attribution_cues and a.speaker_basis not in (
                        "override",
                        "self_identification",
                    ):
                        memory.flags.setdefault(sid, "speaker_after_exit")
            if (
                not a
                or a.block_type != "dialogue"
                or seg.kind != "quote"
                or a.evidence == "override"
                or a.speaker_members
                or seg.continues_from
                or a.speaker_basis in ("override", "self_identification", "continue_same")
                or sid in memory.changes
                or memory.flags.get(sid) not in (None, "unverified_identity")
                or sid in memory.reviews
            ):
                continue
            current = entities.id_redirects.get(a.speaker, a.speaker)
            unknown = current in (_UNKNOWN, None)
            support = label = None
            if (
                not a.speaker_can_anchor
                and not seg.attribution_cues
                and sid not in deliveries
                and sid not in memory.audits
                and (roll := _roll_call(parts, i, refs))
                and roll[0].id in lines
                and lines[roll[0].id].block_type == "dialogue"
            ):
                question, name = roll
                if unknown:
                    a.referred_as = name
                    beat = parts[i - 1]
                    cid = refs.unique(name)
                    if (
                        cid
                        and usable_name(name, cid)
                        and not refs.characters[cid].is_episodic
                        and beat.kind == "narration"
                        and beat.paragraph_id == seg.paragraph_id
                        and re.search(r"站了?起来|起身|举起?了?手", beat.text)
                        and not re.search(
                            r"替|代答|帮|冒充|都|一起|同时|和|与|、|几人|两人|有人|没|未|不肯",
                            beat.text,
                        )
                        and not set(refs.mentions(beat.text)) - {name}
                        and lines[question.id].speaker != cid
                        and sid not in memory.flags
                    ):
                        memory.changes[sid] = SpeakerChange(
                            previous=a.speaker,
                            speaker=cid,
                            basis="roll_call_reply",
                            source=question.id,
                            support=beat.id,
                        )
                        _assign(a, cid, "roll_call_reply")
                        a.confidence = 0.8
                elif current != "char_crowd" and name not in cast.get(current, "").split(" / "):
                    memory.flags[sid] = "roll_call_conflict"
                    memory.changes[sid] = SpeakerChange(
                        previous=a.speaker,
                        speaker=_UNKNOWN,
                        basis=memory.flags[sid],
                        source=question.id,
                    )
                    _assign(a, _UNKNOWN, memory.flags[sid])
                    a.referred_as = name
                continue
            if d := deliveries.get(sid):
                source = d.tag.id
                surface = refs.unique(d.form)
                link = links.get(d.form)
                if link and (
                    refs.segment_order[link.proof] <= refs.segment_order[sid]
                    or (
                        link.basis == "named_speaker"
                        and d.kind == "signature"
                        and i + 1 < len(parts)
                        and parts[i + 1].id == link.proof
                    )
                ):
                    if current not in (surface, link.cid, None, _UNKNOWN):
                        continue
                    if current == link.cid and sid not in memory.flags:
                        continue
                    if sid in memory.audits and current != link.cid:
                        continue
                    cid, support, basis = link.cid, link.proof, link.basis
                    if basis != "local_introduction" or sid != support:
                        label = d.form
                else:
                    # A gesture alone must never displace a different candidate,
                    # or turn a shared title into a permanent cast member.
                    if not unknown and not (
                        current == surface and a.needs_review and a.evidence == "implicit"
                    ):
                        continue
                    if (
                        sid in memory.flags
                        or sid in memory.audits
                        or d.kind == "directed"
                        or _ROLE.fullmatch(d.form)
                        or (d.form != "我" and d.form in _GENERIC_TERMS)
                        or (d.form != "我" and not usable_name(d.form, surface))
                        or surface not in refs.characters
                        or refs.characters[surface].is_episodic
                        or not refs.identifiable(surface, seg, [d.tag])
                    ):
                        continue
                    cid, basis = surface, d.kind
                    if basis in ("paired_beat", "voice_beat"):
                        for other in memory.characters[cid].signed_turns:
                            witness = document.segments[refs.segment_order[other]]
                            if (
                                other not in memory.flags
                                and other not in memory.changes
                                and witness.paragraph_id != seg.paragraph_id
                                and domains.get(witness.paragraph_id) == domain
                            ):
                                support = other
                                break
                        if not support:
                            continue
                if (d.recipient and refs.unique(d.recipient) == cid) or any(
                    c.addressee_hint and refs.unique(c.addressee_hint) == cid
                    for c in seg.attribution_cues
                ):
                    continue
                if refs.tagged(seg, strong_only=True) - {cid, surface}:
                    continue
            elif (
                (unknown or (a.evidence == "provisional_exchange" and a.needs_review))
                and current != "char_crowd"
                and not a.speaker_anchor
                and not a.speaker_can_anchor
                and sid not in memory.flags
                and sid not in memory.audits
                and (inline := _inline_turn(parts, i, lines, refs, memory, cast))
            ):
                cid, source, support = inline
                basis = "inline_beat"
            elif unknown and (reply := replies.get(sid)):
                # A frozen, explicitly addressed question can support one direct
                # answer. Never continue by mechanically alternating speakers.
                question = lines[reply.source_id]
                if (
                    not i
                    or sid in memory.flags
                    or sid in memory.audits
                    or parts[i - 1].id != reply.source_id
                    or reply.source_id in memory.changes
                    or reply.source_id in memory.flags
                    or not question.speaker_can_anchor
                    or question.needs_review
                    or not (call := _CALL.match(parts[i - 1].text))
                    or call[1] != reply.name
                    or re.search(r"[?？]", seg.text)
                    or refs.unique(reply.name) != reply.cid
                    or reply.name in _GENERIC_TERMS
                    or reply.name in links
                ):
                    continue
                cid, source, basis = reply.cid, reply.source_id, "addressed_reply"
            else:
                continue
            if cid in vocative_ids(seg.text, cast) or (
                label and vocative_ids(seg.text, {cid: label})
            ):
                continue
            if any(
                refs.unique(name) != cid and _self_identifies(seg.text, [name])
                for name in refs.mentions(seg.text)
            ):
                continue
            memory.flags.pop(sid, None)
            memory.changes[sid] = SpeakerChange(
                previous=a.speaker, speaker=cid, basis=basis, source=source, support=support
            )
            if basis == "inline_beat" and not unknown and current != cid:
                a.target = None
            _assign(a, cid, basis)
            if label:
                a.display_name_override = a.referred_as = label
            if basis in (
                "delivery_beat",
                "paired_beat",
                "voice_beat",
                "inline_beat",
                "addressed_reply",
            ):
                a.confidence = 0.8
        if not plans or domain[1]:
            directed = {
                sid: cid
                for sid, d in deliveries.items()
                if d.kind == "directed"
                and d.recipient
                and (cid := refs.unique(d.recipient))
                and d.recipient not in _GENERIC_TERMS
                and d.recipient not in links
            }
            TurnWindow(parts, lines, refs, cast, memory, directed, document.text).resolve()
        # A later chapter can reuse the description. Keep the entrance with this
        # introduction without redirecting the entire book or changing raw lines.
        for label, link in links.items():
            if link.basis != "local_introduction" or label not in _DESCRIPTIONS:
                continue
            role = refs.unique(label)
            intro = lines[link.proof]
            if (
                role not in refs.characters
                or role == link.cid
                or refs.characters[role].display_name != label
                or intro.evidence == "override"
                or intro.speaker != link.cid
                or introductions.get(link.proof) != refs.characters[link.cid].display_name
            ):
                continue
            pid = deliveries[link.proof].tag.paragraph_id
            scope = [paragraphs[p] for p in dict.fromkeys(s.paragraph_id for s in parts)]
            if _intro_only_description(label, pid, scope):
                for s in parts:
                    if (row := lines.get(s.id)) and row.evidence != "override":
                        redirect_staging(row, {role: link.cid})
