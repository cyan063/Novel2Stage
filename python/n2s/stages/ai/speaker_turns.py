"""Bounded follow-ups and same-speaker continuations in one uninterrupted scene."""

import re
from dataclasses import dataclass, field

from n2s.core.models_internal import Segment, SegmentAnnotation
from n2s.stages.ai.cast_names import _GENERIC_TERMS, _ROLE
from n2s.stages.ai.cast_refs import CharacterRefs
from n2s.stages.ai.speaker_evidence import _self_identifies, vocative_ids
from n2s.stages.ai.speaker_memory import SpeakerChange, SpeakerMemory, _assign
from n2s.stages.ai.speaker_signatures import FALLBACKS, INTERRUPT

_CONTINUE = re.compile(
    r"^(?:他|她|它)?(?:(?:停|顿)了(?:顿|一下|片刻)[，,])?"
    r"(?:(?:又|接着|继续|接下来|随后)(?:补充|解释|说|道)|补充)"
    r"(?:道|说)?[，,：:]$"
)
_VOICE = re.compile(
    r"(?P<name>[\u4e00-\u9fff]{2,8})的(?:声音|嗓音|语气)"
    r"(?:很|更|有些|依旧|突然|渐渐|越来越|听起来很?)?"
    r"(?:近|远|低|轻|小|轻柔|平静|严肃|沙哑|嘶哑|发颤|哽咽|急促|冰冷|坚定|清晰)了?[，,]"
)
_ANNOUNCED = re.compile(
    r"(?:(?:楼[上下]|[门窗屋][内外]|身后|远处|走廊里)?传来(?:了)?"
    r"(?:一声[一-龥]{1,4}[，,](?:接着|随后|紧接着)是)?)"
    r"([一-龥]{2,6})的(?:声音|嗓音)[。：:]"
)
_LIST = re.compile(
    r"两(?:点|件事|条(?:消息|通知|要求|建议|规定)?|个(?:问题|条件|办法))[。！!：:]?$"
)
_FIRST = re.compile(r"^(?:第一(?:条|点|件事|个)?[，、：,:]|一是)")
_SECOND = re.compile(r"^(?:第二(?:条|点|件事|个)?[，、：,:]|二是)")
_FOLLOW_UP = re.compile(
    r"(?:[吗呢么谁哪几]|怎么|为何|多[久少远长大快]|能否|是不是|有没有|要不要|可不可以|够不够)[^。！？!?]*[?？]$"
)
_MIXED = re.compile(r"[「」『』“”‘’]|大家|各位|诸位|你们|咱们几个|异口同声")
_INTRO = re.compile(r"^(?:我(?:名叫|叫|的名字是)|在下|本人是|吾乃)")
_NON_INDIVIDUAL = FALLBACKS - {"char_narrator_self"}
_BARE_QUESTION = re.compile(r"[?？]$")
_NO_REPLY = re.compile(
    r"^(?:自问自答|我来回答|别问|我替|让我来|换我|我插|等一下|等等|还有[，,]|我打断)"
)
_UNKNOWN = "char_unknown"


@dataclass(frozen=True)
class _Turn:
    quote: Segment
    body: str
    cid: str | None
    recipient: str | None
    free: bool


def _question(t: _Turn) -> bool:
    return bool(_BARE_QUESTION.search(t.body)) and not _MIXED.search(t.body)


def _answer(t: _Turn) -> bool:
    return bool(
        1 <= len(t.body) <= 52
        and re.search(r"[\u4e00-\u9fffA-Za-z0-9]", t.body)
        and not _NO_REPLY.search(t.body)
        and not re.search(r"[?？]", t.body)
        and not _MIXED.search(t.body)
    )


@dataclass
class TurnWindow:
    """Freeze original signatures before changing the effective annotations of one scene."""

    parts: list[Segment]
    lines: dict[str, SegmentAnnotation]
    refs: CharacterRefs
    cast: dict[str, str]
    memory: SpeakerMemory
    directed: dict[str, str]
    text: str
    turns: dict[int, _Turn] = field(default_factory=dict, init=False)

    def resolve(self) -> None:
        if not any(
            (a := self.lines.get(s.id)) and a.speaker == _UNKNOWN and a.block_type == "dialogue"
            for s in self.parts
        ):
            return
        self._collect()
        for i, last in self.turns.items():
            self._continuation(i, last)
            if last.cid:
                self._exchange(i, last)
            elif self.free(i) and last.body.endswith(("！", "!")):
                self._voice_call(i, last)

    def adjacent(self, left: Segment, right: Segment) -> bool:
        return not self.text[left.char_end : right.char_start].strip()

    def _collect(self) -> None:
        for i, seg in enumerate(self.parts):
            a = self.lines.get(seg.id)
            if (
                not a
                or seg.kind != "quote"
                or a.block_type != "dialogue"
                or seg.continues_from
                or a.speaker_members
                or a.speaker_anchor
                or a.evidence == "override"
                or a.speaker_basis == "override"
                or seg.id in self.memory.flags
                or seg.id in self.memory.audits
                or seg.id in self.memory.reviews
            ):
                continue
            body = seg.text.strip()
            if len(body) < 3 or body[0] not in '“「『"' or body[-1] not in '”」』"':
                continue
            body = body[1:-1].strip()
            if not body:
                continue
            if a.speaker == _UNKNOWN:
                if a.evidence == "unresolved_speaker" and seg.id not in self.memory.changes:
                    free = (
                        not seg.attribution_cues
                        and self.refs.paragraph_text[seg.paragraph_id].strip() == seg.text
                    )
                    self.turns[i] = _Turn(seg, body, None, None, free)
                continue
            cid = self.memory.redirects.get(a.speaker, a.speaker)
            if (
                not i
                or a.needs_review
                or cid not in self.refs.characters
                or cid in _NON_INDIVIDUAL
                or self.refs.characters[cid].is_episodic
                or seg.id in self.memory.changes
                or (not a.speaker_can_anchor and seg.id not in self.directed)
                or self.refs.tagged(seg) != {cid}
                or not seg.attribution_cues
            ):
                continue
            tag = self.parts[i - 1]
            if (
                tag.kind != "narration"
                or tag.paragraph_id != seg.paragraph_id
                or (cid == "char_narrator_self" and not tag.text.startswith("我"))
                or INTERRUPT.search(tag.text)
                or any(
                    c.type != "pre" or c.is_inner_monologue or c.narration_segment_id != tag.id
                    for c in seg.attribution_cues
                )
            ):
                continue
            addressed = vocative_ids(seg.text, self.cast)
            if seg.id in self.directed:
                addressed.add(self.directed[seg.id])
            for cue in seg.attribution_cues:
                if cue.addressee_hint and (other := self.refs.unique(cue.addressee_hint)):
                    addressed.add(other)
            if cid in addressed or len(addressed) > 1:
                continue
            recipient = next(iter(addressed), None)
            self.turns[i] = _Turn(seg, body, cid, recipient, False)

    def compatible(self, t: _Turn, who: str, other: str | None) -> bool:
        if (
            who not in self.refs.characters
            or who in _NON_INDIVIDUAL
            or _INTRO.search(t.body)
            or who == other
            or self.refs.characters[who].is_episodic
            or not self.refs.identifiable(who, t.quote, self.parts)
        ):
            return False
        addressed = vocative_ids(t.quote.text, self.cast)
        if who in addressed or (other and addressed - {other}):
            return False
        for name in self.refs.mentions(t.quote.text):
            owner = self.refs.unique(name)
            if owner != who and (
                _self_identifies(t.quote.text, [name]) or (other and owner != other)
            ):
                return False
        return True

    def record(
        self, t: _Turn, who: str, basis: str, source: Segment, support: Segment | None = None
    ) -> None:
        a = self.lines[t.quote.id]
        self.memory.changes[t.quote.id] = SpeakerChange(
            previous=a.speaker,
            speaker=who,
            basis=basis,
            source=source.id,
            support=support.id if support else None,
        )
        _assign(a, who, basis)
        # Follow-up pairs have structural evidence, but no literal speaker
        # on either line. Keep them visible for review and out of future prompts.
        a.needs_review = basis == "follow_up"
        a.confidence = 0.68 if a.needs_review else 0.8

    def free(self, i: int) -> _Turn | None:
        t = self.turns.get(i)
        if (
            t
            and t.free
            and t.quote.id not in self.memory.changes
            and i
            and self.adjacent(self.parts[i - 1], t.quote)
        ):
            return t
        return None

    def _voice_call(self, i: int, call: _Turn) -> None:
        voice = self.parts[i - 1]
        name = call.body[:-1]
        if (
            voice.kind != "narration"
            or not (heard := _ANNOUNCED.fullmatch(voice.text.strip()))
            or any(n in _GENERIC_TERMS or _ROLE.fullmatch(n) for n in (heard[1], name))
            or not (caller := self.refs.unique(heard[1]))
            or not (listener := self.refs.unique(name))
            or not self.compatible(call, caller, listener)
        ):
            return
        self.record(call, caller, "named_voice", voice)
        # Require an independent, literal answer by the person called. A guessed
        # acknowledgement cannot identify the speaker of the next question.
        reply, question = self.free(i + 1), self.free(i + 2)
        if not reply or not question or i + 4 >= len(self.parts):
            return
        tag, answer = self.parts[i + 3 : i + 5]
        signed = self.lines.get(answer.id)
        if (
            not re.fullmatch(r"(?:哎|诶|在|到|来了)[！!。]?", reply.body)
            or not _question(question)
            or not question.body.startswith(("你", "您"))
            or not self.compatible(reply, listener, caller)
            or not self.compatible(question, caller, listener)
            or tag.kind != "narration"
            or not self.adjacent(question.quote, tag)
            or tag.paragraph_id != answer.paragraph_id
            or not tag.text.startswith(name)
            or self.refs.mentions(tag.text) != [name]
            or INTERRUPT.search(tag.text)
            or not signed
            or signed.block_type != "dialogue"
            or signed.speaker != listener
            or signed.needs_review
            or signed.evidence != "grounded_exchange"
            or signed.speaker_basis == "override"
            or signed.speaker_members
            or signed.speaker_anchor
            or answer.id in self.memory.changes
            or answer.id in self.memory.flags
            or self.refs.tagged(answer) != {listener}
            or any(c.type != "pre" or c.is_inner_monologue for c in answer.attribution_cues)
        ):
            return
        self.record(reply, listener, "roll_call_reply", call.quote, answer)
        if any(word in answer.text for word in re.findall(r"(?=([一-龥]{2}))", question.body[1:])):
            self.record(question, caller, "follow_up", voice, answer)

    def follow_ups(
        self, pos: int, end: int, asker: str, responder: str, asked: Segment, answered: Segment
    ) -> None:
        # Each pair cites the original signatures, never a preceding guess.
        while pos + 1 <= end:
            question, answer = self.free(pos), self.free(pos + 1)
            if (
                not question
                or not answer
                or len(question.body) > 28
                or not _FOLLOW_UP.search(question.body)
                or _MIXED.search(question.body)
                or not _answer(answer)
                or not self.compatible(question, asker, responder)
                or not self.compatible(answer, responder, asker)
            ):
                break
            self.record(question, asker, "follow_up", asked, answered)
            self.record(answer, responder, "follow_up", answered, asked)
            pos += 2

    def _continuation(self, i: int, last: _Turn) -> None:
        continued = self.turns.get(i + 2)
        if not last.cid:
            # A single voice description inside a split utterance can sign
            # both halves. A colon, separate paragraph or second actor cannot.
            if (
                not last.free
                and continued
                and not continued.cid
                and not continued.free
                and last.quote.id not in self.memory.changes
                and continued.quote.id not in self.memory.changes
                and last.quote.paragraph_id == continued.quote.paragraph_id
            ):
                bridge = self.parts[i + 1]
                if (
                    bridge.kind == "narration"
                    and (voice := _VOICE.fullmatch(bridge.text.strip()))
                    and voice["name"] not in _GENERIC_TERMS
                    and (owner := self.refs.unique(voice["name"]))
                    and self.refs.paragraph_text[bridge.paragraph_id].strip()
                    == last.quote.text + bridge.text + continued.quote.text
                    and self.compatible(last, owner, None)
                    and self.compatible(continued, owner, None)
                ):
                    for half in (last, continued):
                        self.record(half, owner, "inline_voice", bridge)
            return
        # A pronoun alone is insufficient. Require a literal continuation
        # predicate and no other narration, quote or actor between both lines.
        if (
            continued
            and not continued.cid
            and not continued.free
            and continued.quote.id not in self.memory.changes
            and not _BARE_QUESTION.search(last.body)
        ):
            bridge = self.parts[i + 1]
            if (
                bridge.kind == "narration"
                and bridge.paragraph_id == continued.quote.paragraph_id
                and self.adjacent(last.quote, bridge)
                and self.adjacent(bridge, continued.quote)
                and _CONTINUE.fullmatch(bridge.text.strip())
                and (
                    last.cid != "char_narrator_self"
                    or not bridge.text.startswith(("他", "她", "它"))
                )
                and self.compatible(continued, last.cid, None)
            ):
                self.record(continued, last.cid, "explicit_continuation", bridge, last.quote)

    def _exchange(self, i: int, last: _Turn) -> None:
        # A literal vocative identifies the two roles in the original question.
        # The prior short answer can veto this reading but cannot supply an ID.
        if last.recipient and _question(last) and i + 1 < len(self.parts):
            prior_answer = self.memory.changes.get(self.parts[i + 1].id)
            if (
                prior_answer
                and prior_answer.basis == "addressed_reply"
                and prior_answer.source == last.quote.id
                and prior_answer.speaker == last.recipient
                and self.adjacent(last.quote, self.parts[i + 1])
                and len(self.parts[i + 1].text) <= 54
                and not _MIXED.search(self.parts[i + 1].text[1:-1])
            ):
                self.follow_ups(
                    i + 2, i + 3, last.cid, last.recipient, last.quote, self.parts[i - 1]
                )
                return
        nxt = self.free(i + 1)
        if not nxt:
            return
        if _LIST.search(last.body) and _FIRST.match(nxt.body):
            second = self.free(i + 2)
            if (
                second
                and _SECOND.match(second.body)
                and self.compatible(nxt, last.cid, None)
                and self.compatible(second, last.cid, None)
            ):
                for item in (nxt, second):
                    self.record(item, last.cid, "enumeration", last.quote, self.parts[i - 1])
            return

        # A named object in "A asked B" also works without a vocative.
        if (
            _question(last)
            and last.recipient
            and last.quote.id in self.directed
            and _answer(nxt)
            and self.compatible(nxt, last.recipient, last.cid)
        ):
            self.record(nxt, last.recipient, "named_answer", last.quote, self.parts[i - 1])
            self.follow_ups(i + 2, i + 3, last.cid, last.recipient, last.quote, self.parts[i - 1])
            return

        # The two opening turns must have distinct, independently signed
        # speakers. A new entrant or intervening narrative ends the exchange.
        first = self.turns.get(i - 2)
        if (
            not first
            or not first.cid
            or first.cid == last.cid
            or not self.adjacent(first.quote, self.parts[i - 1])
            or re.search(r"[，,。！？!?；;]", self.parts[i - 1].text)
            or first.recipient not in (None, last.cid)
            or last.recipient not in (None, first.cid)
            or _MIXED.search(first.body)
            or _MIXED.search(last.body)
        ):
            return
        prior = self.turns.get(i - 4)
        if prior and prior.cid and prior.cid not in (first.cid, last.cid) and not last.recipient:
            return
        if _question(last) and _answer(nxt) and self.compatible(nxt, first.cid, last.cid):
            self.record(nxt, first.cid, "follow_up", first.quote, last.quote)
            self.follow_ups(i + 2, i + 3, last.cid, first.cid, last.quote, first.quote)
        elif _question(first) and _answer(last):
            self.follow_ups(i + 1, i + 4, first.cid, last.cid, first.quote, last.quote)
