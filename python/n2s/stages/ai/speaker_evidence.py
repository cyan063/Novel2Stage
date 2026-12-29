"""Locate cited text and check whether it can ground a speaker attribution."""

import re
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field

from n2s.core.models_internal import Paragraph, Segment
from n2s.ingest.cues import (
    CROWD_SUBJECTS,
    PRONOUN_STOPWORDS,
    individual_speech_subject,
    speech_subject_clause,
)
from n2s.ingest.reporting import collective_report, reporting_modifier
from n2s.stages.ai.speaker_models import SpeakerReading
from n2s.stages.ai.speaker_signatures import FALLBACKS, signed_head

_REPORTED_QUESTION = re.compile(
    r"问(?:了|过)?[^。！？!?:：“”‘’]{1,8}?(?P<topic>(?:可[会愿肯曾]|是否|能否|"
    r"愿不愿|会不会|能不能)[^。！？!?:：“”‘’]{1,40})[。.!！]\s*$"
)


def _prior_question(turn: Segment, preceding: list[Segment]) -> Segment | None:
    """A completed indirect question establishes participants, not a new topic's speaker."""
    for seg in reversed(preceding):
        if seg.kind == "quote":
            continue
        match = _REPORTED_QUESTION.search(seg.text)
        if match:
            topic = _words(match["topic"])
            if not any(topic[i : i + 2] in turn.text for i in range(len(topic) - 1)):
                return seg
        break
    return None


def _outer_speech(text: str) -> str:
    # Nested quotations can contain somebody else's direct address.
    body = text.strip()
    delimiters = {"“": "”", "‘": "’", "「": "」", "『": "』", '"': '"', "'": "'"}
    if len(body) >= 2 and delimiters.get(body[0]) == body[-1]:
        body = body[1:-1]
    return re.sub(r"“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』", "", body)


def vocative_ids(text: str, cast: dict[str, str]) -> set[str]:
    """Resolve whole direct-address phrases. A name within a longer assertion is not a vocative."""
    owners: dict[str, set[str]] = {}
    for cid, names in cast.items():
        for name in names.split(" / "):
            if name and name not in PRONOUN_STOPWORDS:
                owners.setdefault(name, set()).add(cid)
    body = _outer_speech(text)
    addressed = set()
    # Dashes in introductions and enumeration commas do not imply direct address.
    body = re.sub(r"(?:叫我|称我|我叫|我是|我的名字是|都喊我)[—：:，, ]*[^。！？!?]*", "", body)
    for part in re.split(r"[，,。.!！?？：:；;…]", body):
        if "、" in part:
            continue
        phrase = re.sub(r"^(?:哎呀|阿呀|哎哟|哎|喂|唉|啊|呀|我的)+", "", part.strip())
        phrase = re.sub(r"[啊呀哟哪哇呐]+$", "", phrase)
        if phrase not in owners and ("你" in phrase or "您" in phrase):
            for name in sorted(owners, key=len, reverse=True):
                if not phrase.startswith(name):
                    continue
                tail = phrase[len(name) :]
                if re.match(
                    r"^(?:你|您)(?:们)?(?:快|先|可|别|听|看|来|去|过来|说|等|能|还|让|怎么|要|好|请)",
                    tail,
                ):
                    phrase = name
                break
        ids = owners.get(phrase, set())
        if len(ids) == 1:
            addressed.update(ids)
    return addressed


def _conflicting_attribution(turn: Segment, names: list[str]) -> bool:
    return any(
        cue.addressee_hint in names
        or (
            (cue.strength == "strong" or cue.mention_source == "known_name")
            and cue.mention_text not in names
        )
        for cue in turn.attribution_cues
    )


def _verified_introduction(turn: Segment, cid: str, cast: dict[str, str], evidence: str) -> bool:
    """Check a model's self-identification against this utterance and its attribution."""
    if cid in FALLBACKS or cid not in cast:
        return False
    names = cast[cid].split(" / ")
    if _conflicting_attribution(turn, names):
        return False
    body = _outer_speech(turn.text)
    return any(
        len(name) > 1
        and name not in PRONOUN_STOPWORDS
        and name in body
        and name in evidence
        and not any(
            name in alias and alias in body
            for other, aliases in cast.items()
            if other != cid
            for alias in aliases.split(" / ")
        )
        for name in names
    )


def _self_identifies(text: str, names: list[str]) -> bool:
    """Require a first-person assertion, not a reference to someone else's name."""
    body = text.strip()
    if body.startswith(("“", "‘", "「", "『", '"')):
        body = body[1:]
    body = re.sub(r"“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』", "", body)
    return any(
        re.search(
            r"(?:^|[\s，。！,!.：:])(?:我(?:就是|是|叫|名叫|的名字是)|(?:我|吾)乃)[—：:\s]*"
            + re.escape(name)
            + r"(?=$|[”」』’\s，。！、,.!])",
            body,
        )
        for name in names
        if len(name) > 1
    )


def _directed_reply(
    turn: Segment, proposed: SpeakerReading, nearby: list[Segment], cast: dict[str, str]
) -> str | None:
    """Check a model's cited reply against the actual question and its sole addressee."""
    if (
        proposed.role != "spoken"
        or proposed.turn_basis != "reply_to_prev"
        or not proposed.speaker_id
        or turn.continues_from
        or len(turn.attribution_cues) > 1
    ):
        return None
    pos = next((i for i, part in enumerate(nearby) if part.id == turn.id), 0)
    if turn.attribution_cues and pos:
        cue = turn.attribution_cues[0]
        tag = nearby[pos - 1]
        if (
            cue.type != "pre"
            or cue.strength == "strong"
            or "答" not in cue.verb
            or tag.id != cue.narration_segment_id
            or not (cue.mention_text or speech_subject_clause(cue, tag)).endswith("有人")
        ):
            return None
        pos -= 1
    if pos == 0:
        return None
    question = nearby[pos - 1]
    if (
        question.kind != "quote"
        or question.paragraph_id != proposed.evidence_paragraph
        or question.text not in (proposed.evidence or "")
        or not re.search(r"[？?]", question.text)
    ):
        return None
    addressed = vocative_ids(question.text, cast)
    if pos >= 2:
        tag = nearby[pos - 2]
        if tag.kind == "narration" and tag.paragraph_id == question.paragraph_id:
            for cid, names in cast.items():
                if any(
                    n and re.search(r"问(?:了)?" + re.escape(n) + r"[：:]$", tag.text)
                    for n in names.split(" / ")
                ):
                    addressed.add(cid)
    return question.id if addressed == {proposed.speaker_id} else None


def _has_identity_context(
    support: list[Segment], anchors: dict[str, str], cast: dict[str, str]
) -> bool:
    """Keep a bare question and its unlabelled answer from confirming each other."""
    for s in support:
        if s.id in anchors or (s.kind == "quote" and vocative_ids(s.text, cast)):
            return True
        if s.kind == "narration" and any(
            name in s.text for names in cast.values() for name in names.split(" / ") if name
        ):
            return True
        if any(_self_identifies(s.text, aliases.split(" / ")) for aliases in cast.values()):
            return True
    return False


def _unlisted_subject(
    name: str,
    turn: Segment,
    nearby: list[Segment],
    *,
    introduction: bool = False,
    compound: bool = False,
) -> str | None:
    """Return the paragraph that signs this exact turn, for both initial and review citations."""
    if (
        not re.fullmatch(r"[一-龥]{2,10}|[一-龥]{1,6}·[一-龥]{1,6}", name)
        or name in PRONOUN_STOPWORDS | CROWD_SUBJECTS
        or name.endswith("们")
        or reporting_modifier(name)
        or collective_report(name)
        or any(name.startswith(w) for w in CROWD_SUBJECTS)
        or vocative_ids(turn.text, {"new": name})
    ):
        return None
    if (compound or introduction) and re.match(
        r"^(?:众|诸位|[两二三四五六七八九十几数]+(?:[名位个]|人|臣|者))", name
    ):
        return None
    if introduction:
        if (
            not any(c.is_inner_monologue for c in turn.attribution_cues)
            and not re.search(
                r"假装|假扮|冒充|撒谎|谎称|谎报|如果|假如|吾等|我们是|我们叫", turn.text
            )
            and not re.search(r"^(?:你|他|她|您|大家|一个)|[的把被让请]|[叫问说]道?$", name)
            and _self_identifies(turn.text, [name])
        ):
            return turn.paragraph_id
        return None
    if compound and not re.search(r"[把被对向跟让请问说和与及、的]", name):
        return turn.paragraph_id if signed_head(turn, nearby, {name}) else None
    tags = {s.id: s for s in nearby if s.kind == "narration"}
    for cue in turn.attribution_cues:
        tag = tags.get(cue.narration_segment_id)
        if tag is None or name not in tag.text:
            continue
        if tag.paragraph_id != turn.paragraph_id and not (
            cue.type == "pre" and tag.text.rstrip().endswith(("：", ":"))
        ):
            continue
        clause = speech_subject_clause(cue, tag)
        if cue.addressee_hint and name == clause and cue.addressee_hint in name:
            continue
        if collective_report(clause) or reporting_modifier(clause):
            continue
        label = re.sub(r"^[那这](?:个|名|位)?", "", name)
        if (
            label
            and clause.startswith(label)
            and (
                individual_speech_subject(cue, tag) == label
                or (
                    re.fullmatch(
                        r"(?:(?:又|便|才|也|忙|忽然|低声|大声|轻声|冷冷|连忙|简捷|高兴|不耐烦)[的地着]?)*",
                        clause[len(label) :],
                    )
                    and not re.search(r"[把被对向跟让请问说的了]", label)
                )
            )
        ):
            return tag.paragraph_id
    return None


def _spent_tag(
    turn: Segment,
    cid: str | None,
    evidence: str,
    pid: str | None,
    nearby: list[Segment],
    cast: dict[str, str],
    anchors: dict[str, str],
) -> bool:
    if not cid or turn.continues_from or not nearby:
        return False
    pids = list(dict.fromkeys(s.paragraph_id for s in nearby))
    position = pids.index(turn.paragraph_id)
    if not position or pid != pids[position - 1]:
        return False
    parts = [s for s in nearby if s.paragraph_id == pid]
    tail = parts[-1]
    if tail.kind != "narration" or not tail.text.rstrip().endswith(
        ("。", ".", "！", "!", "？", "?")
    ):
        return False
    names = cast.get(cid, "").split(" / ")
    for quote in parts:
        for cue in quote.attribution_cues:
            if cue.type != "post" or cue.narration_segment_id != tail.id:
                continue
            if cue.mention_text in names or anchors.get(quote.id, "").split(" ", 1)[0] == cid:
                # An adjudicator cites entire paragraphs; an exchange citing other turns
                # in addition to this paragraph can still establish continued speech.
                return _words(evidence) in _words(tail.text) or evidence == "".join(
                    s.text for s in parts
                )
    return False


class _Passage:
    """Locate verbatim citations across adjacent paragraphs, ignoring only whitespace."""

    def __init__(self, excerpts: dict[str, str]):
        self.ids = list(excerpts)
        self.starts = []
        parts = []
        offset = 0
        for paragraph in excerpts.values():
            self.starts.append(offset)
            part = "".join(paragraph.split())
            parts.append(part)
            offset += len(part)
        self.text = "".join(parts)

    def locate(self, evidence: str, claimed: str | None) -> str | None:
        needle = "".join(evidence.split())
        if not needle or "[…]" in needle:
            return None
        found = []
        start = self.text.find(needle)
        while start >= 0:
            first = bisect_right(self.starts, start) - 1
            last = bisect_right(self.starts, start + len(needle) - 1) - 1
            found.append((first, last))
            start = self.text.find(needle, start + 1)
        if claimed in self.ids:
            index = self.ids.index(claimed)
            local = [span for span in found if span[0] <= index <= span[1]]
            if len(local) == 1:
                return self.ids[local[0][0]]
        return self.ids[found[0][0]] if len(found) == 1 else None


def _words(text: str) -> str:
    return "".join(c for c in text if c.isalnum())


def _local_reporting_clause(
    turn: Segment, evidence: str, segments: list[Segment], aliases: str
) -> str | None:
    """Recover a real attribution when the model put the redundant quoted text on the other side."""
    quote = turn.text.strip()
    if evidence.endswith(quote):
        remainder = evidence[: -len(quote)].strip()
    elif evidence.startswith(quote):
        remainder = evidence[len(quote) :].strip()
    else:
        return None
    local = [s for s in segments if s.paragraph_id == turn.paragraph_id]
    position = local.index(turn)
    for i in (position - 1, position + 1):
        if not 0 <= i < len(local) or local[i].kind != "narration":
            continue
        tag = local[i]
        if (
            not remainder
            or remainder not in tag.text
            or not tag.text.rstrip().endswith(("，", ","))
        ):
            continue
        for s in local[max(0, i - 1) : i + 2]:
            for cue in s.attribution_cues:
                if (
                    cue.mention_source == "known_name"
                    and cue.mention_text in aliases.split(" / ")
                    and cue.verb in ("说", "说道", "道", "低声道", "笑道")
                    and tag.char_start <= cue.char_start < cue.char_end <= tag.char_end
                    and cue.mention_text in remainder
                    and cue.verb in remainder
                ):
                    return remainder
    return None


def _excerpt(p: Paragraph, targets: list[Segment]) -> str:
    if len(p.text) <= 1600:
        return p.text
    ranges = [(0, 500), (len(p.text) - 500, len(p.text))]
    for s in targets:
        if s.paragraph_id == p.id:
            left, right = s.char_start - p.char_start, s.char_end - p.char_start
            ranges.extend(
                [
                    (max(0, left - 240), min(left + 360, right)),
                    (max(left, right - 360), min(len(p.text), right + 240)),
                ]
            )
    merged: list[tuple[int, int]] = []
    for left, right in sorted(ranges):
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    return " […] ".join(p.text[left:right] for left, right in merged)


_QUIET_ACTION = re.compile(
    r"(?:[他她我伊])?(?:轻轻|微微|又|不禁|默默|慢慢)?"
    r"(?:皱(?:了皱|了|起)?眉(?:头)?|[点摇](?:了[点摇]?|了下)?头|"
    r"眨(?:了眨|了)?眼(?:睛)?|抿(?:了抿|了)?嘴|沉默(?:了)?(?:片刻|一会儿)?|"
    r"叹(?:了)?(?:一口|口)气|笑(?:了笑|了)|[停愣顿怔](?:了)?(?:一下|一会儿|片刻)|"
    r"顿了顿|愣了愣|[推扶](?:了[推扶]?|了下)?眼镜|低(?:下)?头(?:不语|沉思))"
    r"[，。！？、,.!?…\s]*"
)


def _is_post_tag(quote: Segment, tag: Segment) -> bool:
    """An isolated reporting clause belongs to the utterance immediately before it."""
    return (
        quote.kind == "quote"
        and tag.kind == "narration"
        and quote.paragraph_id == tag.paragraph_id
        and any(
            cue.type == "post"
            and cue.strength == "strong"
            and cue.narration_segment_id == tag.id
            and not tag.text[: cue.char_start - tag.char_start].strip()
            and re.fullmatch(r"[。！？.!?\s]*", tag.text[cue.char_end - tag.char_start :])
            for cue in quote.attribution_cues
        )
    )


def _previous_turn(parts: list[Segment], stop: int, cast: dict[str, str]) -> Segment | None:
    """Only bridge short gestures. Unknown actions, speech and entrances break the link."""
    for i in range(stop - 1, max(-1, stop - 4), -1):
        part = parts[i]
        if part.kind == "quote":
            return part
        if i and _is_post_tag(parts[i - 1], part):
            return parts[i - 1]
        if part.kind != "narration" or not _QUIET_ACTION.fullmatch(part.text.strip()):
            return None
        if any(
            name in part.text
            for label in cast.values()
            for name in label.split(" / ")
            if len(name) > 1
        ):
            return None
    return None


def _cites_turn(text: str, prev: Segment, ref: str | None, cited: list[Segment]) -> bool:
    if prev not in cited or ref not in (None, prev.id) or not _words(text):
        return False
    if _words(text) in _words(prev.text):
        return (
            ref == prev.id
            or sum(s.kind == "quote" and _words(text) in _words(s.text) for s in cited) == 1
        )
    # The quotation can have a reporting clause on either side. An explicit
    # reference, the complete quote and a unique verbatim passage are required.
    # _spent_tag still forbids assigning the previous attribution to this turn.
    return (
        ref == prev.id
        and prev.text in text
        and sum(s.kind == "quote" for s in cited) == 1
        and text in "".join(s.text for s in cited)
    )


@dataclass
class _EvidenceWindow:
    cast: dict[str, str]
    nearby: list[Segment]
    anchors: dict[str, str]
    forbidden: dict[str, set[str]]
    prior_questions: dict[str, Segment]
    passage: _Passage
    suggestions: dict[str, set[str]] = field(default_factory=dict)

    def check_rows(
        self,
        rows: list[SpeakerReading],
        pending: dict[str, Segment],
        accepted: dict[str, SpeakerReading],
        proposed: dict[str, set[str]],
        rejected_evidence: set[str],
    ) -> dict[str, str]:
        counts = Counter(row.segment_id for row in rows)
        feedback = {sid: "漏项或编号重复，请按此编号返回一项。" for sid in pending}
        for row in rows:
            if row.segment_id not in pending or counts[row.segment_id] != 1:
                continue
            seg = pending[row.segment_id]
            signed_pid = None
            if row.unlisted_speaker:
                name = row.unlisted_speaker
                if (
                    row.role == "spoken"
                    and row.speaker_id is None
                    and 2 <= len(name) <= 12
                    and name in (row.evidence or "")
                    and self.passage.locate(row.evidence, row.evidence_paragraph)
                    == seg.paragraph_id
                    and any(
                        s.paragraph_id == seg.paragraph_id
                        and s.kind == "narration"
                        and s.text.startswith(name)
                        for s in self.nearby
                    )
                ):
                    self.suggestions.setdefault(seg.id, set()).add(name)
                signed_pid = _unlisted_subject(name, seg, self.nearby)
                if (
                    row.role not in ("spoken", "inner")
                    or row.speaker_id is not None
                    or not signed_pid
                ):
                    feedback[seg.id] = "表外称谓必须逐字出现在本句说话提示的施事位置。"
                    continue
            elif (row.role in ("unknown", "mention") and row.speaker_id is not None) or (
                row.role in ("spoken", "inner") and row.speaker_id not in self.cast
            ):
                feedback[seg.id] = "核对候选 ID，明确的表外单人称谓填 unlisted_speaker。"
                continue
            introduction = row.turn_basis == "self_identification" and row.speaker_id is not None
            if (
                row.role == "spoken"
                and row.speaker_id in self.forbidden[seg.id]
                and not introduction
            ):
                feedback[seg.id] = "请核对呼语所指的听者与提示小句的单人施事。"
                rejected_evidence.add(seg.id)
                continue
            if row.role != "unknown":
                evidence = (row.evidence or "").strip()
                if row.speaker_id:
                    proposed[row.segment_id].add(row.speaker_id)
                pid = self.passage.locate(evidence, row.evidence_paragraph)
                if introduction and (
                    row.anchor_ref
                    or pid != seg.paragraph_id
                    or not _verified_introduction(seg, row.speaker_id, self.cast, evidence)
                ):
                    feedback[seg.id] = "自报身份须引用本句中的本人称谓，核对说话提示和受话人。"
                    rejected_evidence.add(seg.id)
                    continue
                if pid is None and self.nearby and row.speaker_id:
                    tag = _local_reporting_clause(
                        seg, evidence, self.nearby, self.cast[row.speaker_id]
                    )
                    if tag:
                        evidence, pid = tag, seg.paragraph_id
                if pid is None:
                    feedback[row.segment_id] = "摘录无法定位。请从连续原文复制能指认人物的短语。"
                    rejected_evidence.add(row.segment_id)
                    continue
                if _spent_tag(
                    seg, row.speaker_id, evidence, pid, self.nearby, self.cast, self.anchors
                ):
                    feedback[seg.id] = (
                        "上一段闭合的提示已归属于上一句，请核查本句呼语、问答或续说的独立证据。"
                    )
                    rejected_evidence.add(seg.id)
                    continue
                prior = self.prior_questions.get(seg.id)
                if prior and pid == prior.paragraph_id and evidence in prior.text:
                    feedback[seg.id] = (
                        "这段已转述完另一个问题，只交代双方在交谈。请寻找能区分当前提问者和知情答话人的其他原文。"
                    )
                    rejected_evidence.add(seg.id)
                    continue
                if row.unlisted_speaker and (
                    pid != signed_pid or row.unlisted_speaker not in evidence
                ):
                    feedback[seg.id] = "请逐字摘录本句含该称谓的说话提示。"
                    continue
                if (
                    row.speaker_id
                    and pid == seg.paragraph_id
                    and _words(evidence) in _words(seg.text)
                    and not introduction
                ):
                    feedback[seg.id] = (
                        "这段证据仅复述待判台词。请引用说话提示，或能区分双方的其他问答。"
                    )
                    rejected_evidence.add(seg.id)
                    continue
                row = row.model_copy(update={"evidence": evidence, "evidence_paragraph": pid})
            accepted[row.segment_id] = row
        return feedback
