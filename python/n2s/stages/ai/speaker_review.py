"""Review disputed turns and propagate only grounded dialogue relationships."""

import re
from typing import Literal

from n2s.core.models_internal import Issue, Segment
from n2s.llm import (
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
    Sampling,
)
from n2s.llm.prompts import load_prompt
from n2s.stages.ai.speaker_evidence import (
    _QUIET_ACTION,
    _cites_turn,
    _conflicting_attribution,
    _has_identity_context,
    _is_post_tag,
    _previous_turn,
    _self_identifies,
    _spent_tag,
    _unlisted_subject,
    _verified_introduction,
    _words,
    vocative_ids,
)
from n2s.stages.ai.speaker_models import SpeakerReading, _Decisions, _SpeakerDecision, _TurnReading
from n2s.stages.ai.speaker_prompts import speaker_prompt
from n2s.stages.ai.speaker_signatures import EXCHANGE_BREAK, FALLBACKS, signed_head


def _reread_turn(
    llm: LLMClient,
    turn: Segment,
    nearby: list[Segment],
    cast: dict[str, str],
    anchors: dict[str, str] | None = None,
    forbidden: set[str] | None = None,
    reported: Segment | None = None,
) -> SpeakerReading | None:
    """Recover the conversation's participants from an indexed excerpt of the original chapter."""
    position = next(i for i, s in enumerate(nearby) if s.id == turn.id)
    source = nearby[max(0, position - 32) : position + 17]
    target = next(i for i, s in enumerate(source, 1) if s.id == turn.id)
    lines = {
        i: (s.text if len(s.text) <= 320 else s.text[:200] + " […] " + s.text[-100:])
        for i, s in enumerate(source, 1)
    }
    sampling = Sampling(temperature=0.0, max_tokens=768)
    prompt = speaker_prompt(
        llm,
        load_prompt("s4_turn_identity"),
        sampling,
        lines.values(),
        cast=cast,
        lines=lines,
        target=target,
        quote=lines[target],
        prior_question=reported.text[-140:] if reported else "",
        anchors={
            i: anchors[s.id].split(" ", 1)[0]
            for i, s in enumerate(source, 1)
            if i != target and anchors and s.id in anchors
        },
    )
    row = llm.complete_structured(
        stage="s4_turn_identity",
        prompt=prompt,
        output_model=_TurnReading,
        sampling=sampling,
    ).value
    if row.role == "unknown" and row.speaker_id is None:
        return SpeakerReading(
            segment_id=turn.id,
            role="unknown",
            speaker_id=None,
            evidence=None,
            evidence_paragraph=None,
        )
    if row.role == "mention":
        if row.speaker_id is not None:
            return None
    elif row.role not in ("spoken", "inner") or row.speaker_id not in cast:
        return None
    # The target is sometimes repeated among otherwise valid citations. It
    # gives no independent evidence and must never consume a supporting slot.
    cited = list(dict.fromkeys(i for i in row.supporting_lines if i != target))
    if not 1 <= len(cited) <= 3 or not all(i in lines for i in cited):
        return None
    if row.role == "spoken" and row.speaker_id in (
        forbidden if forbidden is not None else vocative_ids(turn.text, cast)
    ):
        return None
    if row.role == "spoken" and not _has_identity_context(
        [source[i - 1] for i in cited if source[i - 1] != reported], anchors or {}, cast
    ):
        return None
    if all(
        _spent_tag(
            turn, row.speaker_id, lines[i], source[i - 1].paragraph_id, nearby, cast, anchors or {}
        )
        for i in cited
    ):
        return None
    return SpeakerReading(
        segment_id=turn.id,
        role=row.role,
        speaker_id=row.speaker_id,
        evidence_paragraph=source[cited[0] - 1].paragraph_id,
        evidence="\n".join(lines[i] for i in cited),
    )


def _cited_exchange(
    turn: Segment, row, ids: list[str], nearby: list[Segment], cast: dict[str, str]
) -> bool:
    """Confirm a pair from a signed question when its vocative was copied to a reply."""
    if (
        row.basis != "exchange"
        or not row.addressee_id
        or not row.speaker_id
        or not row.addressed_as
    ):
        return False
    pos = next((i for i, s in enumerate(nearby) if s.id == turn.id), 0)
    for distance, question in enumerate(reversed(nearby[max(0, pos - 2) : pos]), 1):
        if question.kind != "quote":
            return False
        if (
            question.paragraph_id not in ids
            or row.addressed_as not in question.text
            or not re.search(r"[？?]", question.text)
        ):
            continue
        addressed = vocative_ids(question.text, cast)
        signed = {
            cid
            for cue in question.attribution_cues
            if cue.mention_source == "known_name" and cue.mention_text
            for cid, aliases in cast.items()
            if cue.mention_text in aliases.split(" / ")
        }
        return (
            len(addressed) == len(signed) == 1
            and signed.isdisjoint(addressed)
            and (distance != 1 or row.speaker_id in addressed)
            and signed | addressed == {row.speaker_id, row.addressee_id}
            and any(row.addressed_as in cast[cid].split(" / ") for cid in addressed)
        )
    return False


def _speaker_supported(
    turn: Segment,
    row: _SpeakerDecision,
    ids: list[str],
    nearby: list[Segment],
    cast: dict[str, str],
    forbidden: set[str],
    excerpt: str,
) -> Literal["complete", "speaker_only"] | None:
    """Only a literal speaker may survive a discarded listener field."""
    cid = row.speaker_id
    if row.role == "spoken" and cid and cid == row.addressee_id:
        return None
    listeners = vocative_ids(turn.text, cast)
    if cid and row.basis == "self_identification":
        if (
            turn.paragraph_id not in ids
            or turn.text not in excerpt
            or not _verified_introduction(turn, cid, cast, excerpt)
        ):
            return None
        listeners.discard(cid)
    elif row.role == "spoken" and cid in forbidden:
        return None
    bad_listener = bool(
        row.addressee_id
        and (
            row.addressee_id not in cast
            or (row.role == "spoken" and len(listeners) == 1 and row.addressee_id not in listeners)
        )
    )
    if row.addressed_as and row.addressed_as not in turn.text:
        bad_listener |= not _cited_exchange(turn, row, ids, nearby, cast)
    elif row.addressed_as and row.role == "spoken":
        addressed = {
            owner
            for owner, aliases in cast.items()
            if any(
                row.addressed_as.endswith(name) for name in aliases.split(" / ") if len(name) > 1
            )
        }
        if addressed == {cid}:
            return None
    if not bad_listener:
        return "complete"
    if (
        row.role != "spoken"
        or cid in FALLBACKS
        or turn.paragraph_id not in ids
        or row.basis not in ("attribution", "self_identification")
    ):
        return None
    # An unlisted individual must already have passed the literal subject check.
    if row.unlisted_speaker:
        return "speaker_only" if row.unlisted_speaker in excerpt else None
    if row.basis == "self_identification":
        return "speaker_only"
    forms = {k: set(v.split(" / ")) for k, v in cast.items()}
    subject = signed_head(turn, nearby, set().union(*forms.values()), excerpt)
    if subject and {k for k, names in forms.items() if subject in names} == {cid}:
        return "speaker_only"
    return None


def _adjudicate(
    llm: LLMClient,
    excerpts: dict[str, str],
    targets: dict[str, Segment],
    cast: dict[str, str],
    anchors: dict[str, str],
    segment_paragraphs: dict[str, str],
    issues: list[Issue],
    nearby: list[Segment],
    forbidden: dict[str, set[str]],
    prior_questions: dict[str, Segment],
    prior_depths: dict[str, int] | None = None,
    purpose: str = "review",
    independent: dict[str, list[SpeakerReading]] | None = None,
    reprises: dict[str, tuple[str, str]] | None = None,
) -> dict[str, SpeakerReading]:
    template = load_prompt("s4_speaker_check", "v2")
    decisions = {}
    questions = " / ".join(
        f"{sid} {tag.text[-140:]}" for sid, tag in prior_questions.items() if sid in targets
    )
    sampling = Sampling(purpose=purpose, temperature=0.0, max_tokens=512 + 256 * len(targets))
    prompt = speaker_prompt(
        llm,
        template,
        sampling,
        excerpts.values(),
        cast=cast,
        source=excerpts,
        targets={sid: seg.text[:800] for sid, seg in targets.items()},
        anchors=anchors,
        prior_question=questions,
    )
    try:
        response = llm.complete_structured(
            stage="s4_speaker_check",
            prompt=prompt,
            output_model=_Decisions,
            sampling=sampling,
        )
    except ContextOverflow as error:
        if len(targets) > 1:
            keys = list(targets)
            for part in (keys[: len(keys) // 2], keys[len(keys) // 2 :]):
                decisions.update(
                    _adjudicate(
                        llm,
                        excerpts,
                        {k: targets[k] for k in part},
                        cast,
                        anchors,
                        segment_paragraphs,
                        issues,
                        nearby,
                        forbidden,
                        prior_questions,
                        prior_depths,
                        "split_review",
                        independent,
                        reprises,
                    )
                )
            return decisions
        issues.append(
            Issue(
                level="warning",
                code="S4_SPEAKER_REQUEST",
                location=next(iter(targets)),
                message=str(error),
            )
        )
        return decisions
    except (LLMTransportError, LLMOutputInvalid, PrivacyBlocked) as error:
        issues.append(
            Issue(
                level="warning",
                code="S4_SPEAKER_REQUEST",
                location=next(iter(targets)),
                message=str(error),
            )
        )
        return decisions
    # Cite only a previously checked turn. Two neighbouring guesses cannot
    # validate each other, even if the model repeats the same pair on review.
    positions = {s.id: i for i, s in enumerate(nearby)}
    partners = {}
    local_only = set()
    for sid in sorted(targets, key=lambda key: positions.get(key, 0)):
        seg = targets[sid]
        prior = prior_questions.get(sid)
        rows = [row for row in response.value.items if row.segment_id == sid]
        if len(rows) != 1:
            continue
        row = rows[0]
        separate = False
        signed_pid = None
        ids = list(dict.fromkeys(segment_paragraphs.get(ref, ref) for ref in row.paragraphs))
        if name := row.unlisted_speaker:
            if row.role not in ("spoken", "inner") or row.speaker_id:
                continue
            signed_pid = _unlisted_subject(name, seg, nearby)
            if not signed_pid and row.role == "spoken":
                signed_pid = _unlisted_subject(
                    name,
                    seg,
                    nearby,
                    introduction=row.basis == "self_identification",
                    compound=True,
                )
                separate = True
            if not signed_pid or signed_pid not in ids or name not in excerpts.get(signed_pid, ""):
                continue
        if row.role == "unknown" and row.basis == "uncertain" and row.speaker_id is None:
            ids = []
        elif not 1 <= len(ids) <= 3 or any(pid not in excerpts for pid in ids):
            continue
        elif row.role == "mention":
            if row.speaker_id is not None or row.basis != "quotation":
                continue
        elif row.role not in ("spoken", "inner") or (
            row.speaker_id not in cast and not row.unlisted_speaker
        ):
            continue
        else:
            support = _speaker_supported(
                seg, row, ids, nearby, cast, forbidden[sid], excerpts.get(seg.paragraph_id, "")
            )
            if support is None:
                continue
            separate |= support == "speaker_only"
        if (
            row.basis in ("attribution", "exchange")
            and ids
            and all(
                _spent_tag(seg, row.speaker_id, excerpts[pid], pid, nearby, cast, anchors)
                for pid in ids
            )
        ):
            continue
        if row.role in ("spoken", "inner") and row.basis == "self_identification":
            if row.unlisted_speaker and not _self_identifies(seg.text, [row.unlisted_speaker]):
                continue
        elif row.role in ("spoken", "inner") and (
            row.basis not in ("attribution", "exchange")
            or not any(
                pid != seg.paragraph_id or _words(excerpts[pid]) != _words(seg.text) for pid in ids
            )
        ):
            continue
        depth = 0
        parent_id = None
        provisional = False
        basis = "self_identification" if row.basis == "self_identification" else None
        if nearby and row.basis in ("exchange", "attribution") and not row.unlisted_speaker:
            support = [s for s in nearby if s.id != sid and s.paragraph_id in ids]
            support = [s for s in support if s != prior]
            # A short signature is evidence only for this cited exchange, never a cast alias.
            local = False
            if row.role == "spoken" and reprises and sid in reprises:
                tag_id, owner = reprises[sid]
                if seg.paragraph_id in ids and any(
                    s.id == tag_id and s.text in excerpts[s.paragraph_id] for s in support
                ):
                    if seg.attribution_cues:
                        local = row.speaker_id == owner
                        if local and not separate:
                            partners[tag_id] = row.addressee_id
                    elif row.basis == "exchange" and tag_id in partners:
                        between = nearby[positions[tag_id] + 1 : positions[sid]]
                        pair = {row.speaker_id, row.addressee_id}
                        local = (
                            owner in pair
                            and (not partners[tag_id] or partners[tag_id] in pair)
                            and 1 <= len(between) <= 2
                            and all(s.paragraph_id in ids for s in between)
                        )
            if local:
                local_only.add(sid)
            elif not _has_identity_context(support, {}, cast):
                index = positions.get(sid, 0)
                parent = _previous_turn(nearby, index, cast)
                if (
                    row.basis != "exchange"
                    or parent is None
                    or parent.kind != "quote"
                    or parent.id in local_only
                    or parent not in support
                ):
                    continue
                checked = decisions.get(parent.id)
                if checked and checked.role == "spoken" and checked.speaker_id:
                    if checked.anchor_ref:
                        # A second reading of both sides can suggest this line, never certify it.
                        if (
                            checked.provisional
                            or row.role != "spoken"
                            or row.addressee_id != checked.speaker_id
                            or seg.paragraph_id not in ids
                        ):
                            continue
                        provisional = True
                    parent_cid = checked.speaker_id
                    depth = checked.depth + 1
                elif parent.id in anchors:
                    parent_cid = anchors[parent.id].split(" ", 1)[0]
                    depth = (prior_depths or {}).get(parent.id, 0) + 1
                else:
                    continue
                if (
                    (depth > 1 and not provisional)
                    or parent_cid not in cast
                    or parent_cid in ("char_unknown", "char_crowd")
                ):
                    continue
                parent_id = parent.id
                basis = "continue_same" if parent_cid == row.speaker_id else "reply_to_prev"
        if prior and row.basis == "attribution" and ids == [prior.paragraph_id]:
            continue
        decision = SpeakerReading(
            segment_id=seg.id,
            role=row.role,
            speaker_id=row.speaker_id,
            unlisted_speaker=row.unlisted_speaker,
            evidence_paragraph=seg.paragraph_id
            if basis == "self_identification"
            else signed_pid or (ids[0] if ids else None),
            evidence="\n".join(excerpts[pid] for pid in ids) or None,
            anchor_ref=parent_id,
            turn_basis=basis,
            depth=depth,
            provisional=provisional,
        )
        if separate and independent is not None:
            # Do not let a partial reading sign a question, displace a full reading
            # or alter the evidence presented for the rest of the exchange.
            decision._isolated = True
            independent.setdefault(sid, []).append(decision)
        else:
            decisions[sid] = decision
    return decisions


def _ground_group(
    turns: list[Segment],
    surrounding: list[Segment],
    accepted: dict[str, SpeakerReading],
    anchors: dict[str, str],
    cast: dict[str, str],
    disputed: dict[str, Segment],
    prior_depths: dict[str, int],
) -> set[str]:
    """Resolve evidence in source order. A later or disputed turn cannot certify its parent."""
    verified: set[str] = set()
    positions = {s.id: i for i, s in enumerate(surrounding)}
    by_pid: dict[str, list[Segment]] = {}
    for s in surrounding:
        by_pid.setdefault(s.paragraph_id, []).append(s)
    individuals = set(cast) - {"char_unknown", "char_crowd"}
    rooted = {sid: value.split(" ", 1)[0] for sid, value in anchors.items() if sid not in disputed}

    def local_pair(previous: Segment, parent: str, candidate: str, turn: Segment) -> bool:
        if parent not in individuals or candidate not in individuals:
            return False
        pair = {parent, candidate}
        addresses = vocative_ids(previous.text, cast) | vocative_ids(turn.text, cast)
        if addresses - pair:
            return False
        if len(individuals) == 2:
            return True
        # Only independent speakers in this exchange count. A third real voice
        # invalidates the pair, even if the window contains many silent roles.
        recent = {parent} | addresses
        pos = positions[previous.id]
        linked = previous
        for part in reversed(surrounding[max(0, pos - 8) : pos]):
            if part.kind == "quote":
                cid = rooted.get(part.id)
                if not cid:
                    break
                recent.add(cid)
                linked = part
                if len(recent) > 2:
                    return False
            elif part.kind != "narration" or not (
                _QUIET_ACTION.fullmatch(part.text.strip())
                or any(c.narration_segment_id == part.id for c in linked.attribution_cues)
                or (
                    positions[part.id] > 0
                    and _is_post_tag(surrounding[positions[part.id] - 1], part)
                )
            ):
                break
        if len(recent) == 2:
            return recent == pair
        if len(pair) != 2 or previous.id not in anchors:
            return False
        # A brief narrative beat can reset a conversation. Only restore an
        # earlier speaker when independently named on both sides of an
        # uninterrupted exchange. Never consult the model's future answers.
        preceding = surrounding[max(0, pos - 10) : pos]
        other = next(
            (
                rooted[s.id]
                for s in reversed(preceding)
                if s.id in anchors and s.id in rooted and rooted[s.id] != parent
            ),
            None,
        )
        if other != candidate:
            return False
        start = next(i for i in range(pos - 1, -1, -1) if rooted.get(surrounding[i].id) == other)
        for part in surrounding[start + 1 : pos]:
            if part.kind == "narration" and (
                EXCHANGE_BREAK.search(part.text)
                or any(
                    cid not in pair and name in part.text
                    for cid, label in cast.items()
                    for name in label.split(" / ")
                    if name
                )
            ):
                return False
        for index in range(positions[turn.id], min(len(surrounding) - 1, positions[turn.id] + 7)):
            part = surrounding[index]
            if part.kind == "quote":
                if vocative_ids(part.text, cast) - pair or (
                    part.id in rooted and rooted[part.id] not in pair
                ):
                    return False
                continue
            after = surrounding[index + 1]
            if (
                part.kind != "narration"
                or after.kind != "quote"
                or after.paragraph_id != part.paragraph_id
                or len(part.text) > 28
                or re.search(r"进来|走进|回来|赶到|离开|插嘴|打断|加入|转向|问起", part.text)
            ):
                return False
            named = {
                cid
                for cid, label in cast.items()
                for name in label.split(" / ")
                if len(name) > 1 and name in part.text
            }
            return named == {candidate} and any(
                part.text.startswith(name)
                and not part.text[len(name) :].startswith(("的", "和", "与", "被"))
                for name in cast[candidate].split(" / ")
                if len(name) > 1
            )
        return False

    for turn in turns:
        row = accepted.get(turn.id)
        if not row or not row.speaker_id or row.role not in ("spoken", "inner"):
            continue
        cited = by_pid.get(row.evidence_paragraph or "", [])
        names = cast[row.speaker_id].split(" / ")
        text = row.evidence or ""
        # The verbatim citation can include the utterance on either side of its tag.
        tag = text.removeprefix(turn.text).removesuffix(turn.text).strip()
        tags = {c.mention_text for c in turn.attribution_cues if c.mention_text}
        signed = {cid for cid, forms in cast.items() if tags.intersection(forms.split(" / "))} == {
            row.speaker_id
        }
        owners = {
            cid
            for cid, forms in cast.items()
            if any(name and name in tag for name in forms.split(" / "))
        }
        sources = [s for s in cited if s.kind == "narration" and tag in s.text]
        direct = bool(sources) and row.speaker_id in owners and (signed or len(owners) == 1)
        local_cue = (
            row.turn_basis == "explicit_cue"
            and tag not in names
            and any(abs(positions[s.id] - positions[turn.id]) == 1 for s in sources)
        )
        if row.turn_basis == "self_identification":
            direct = row.evidence_paragraph == turn.paragraph_id
        if row.anchor_ref or row.turn_basis in ("reply_to_prev", "continue_same"):
            direct = False
        if direct:
            # A named listener or a different explicit subject is not evidence
            # for this candidate, even if the citation contains their name.
            if _conflicting_attribution(turn, names):
                disputed[turn.id] = turn
                continue
            verified.add(turn.id)
            if row.turn_basis is None:
                row.turn_basis = "prior_action_lead"
        else:
            # A reply requires a verified previous turn. A third participant or
            # intervening action requires a fresh observation before propagation.
            stop = positions.get(turn.id, 0)
            previous = _previous_turn(surrounding, stop, cast)
            if previous and _cites_turn(text, previous, row.anchor_ref, cited):
                parent = rooted.get(previous.id, "")
                depth = prior_depths.get(previous.id, 0)
                same = parent == row.speaker_id
                if (
                    local_pair(previous, parent, row.speaker_id, turn)
                    and not depth
                    and row.turn_basis in (None, "continue_same" if same else "reply_to_prev")
                ):
                    verified.add(turn.id)
                    row.anchor_ref = previous.id
                    row.turn_basis = "continue_same" if same else "reply_to_prev"
                    row.depth = depth + 1
        if (
            turn.id not in verified
            or row.turn_basis == "uncertain"
            or row.provisional
            or (direct and row.turn_basis != "self_identification" and not local_cue and not signed)
        ):
            disputed[turn.id] = turn
        elif (
            turn.id not in disputed
            and row.role == "spoken"
            and not row.anchor_ref
            and (signed or row.turn_basis == "self_identification")
        ):
            row._can_anchor = True
            rooted[turn.id] = row.speaker_id
    return verified


def _unmarked_repeats(nearby, targets, accepted, anchors, excerpts, disputed):
    # Check consecutive independent paragraphs even when the previous turn belongs
    # to an earlier batch. A split quote explicitly linked by S0 is a continuation.
    unmarked_repeats = {}
    prior: Segment | None = None
    for s in nearby or targets:
        if s.kind != "quote":
            continue
        row = accepted.get(s.id)
        if (
            prior
            and row
            and row.role == "spoken"
            and not s.continues_from
            and not any(
                cue.mention_text and cue.mention_source == "known_name"
                for cue in s.attribution_cues
            )
        ):
            prior_row = accepted.get(prior.id)
            prior_id = (
                prior_row.speaker_id if prior_row else anchors.get(prior.id, "").split(" ", 1)[0]
            )
            order = list(excerpts)
            if (
                row.speaker_id
                and row.speaker_id == prior_id
                and prior.paragraph_id in order
                and s.paragraph_id in order
                and order.index(s.paragraph_id) == order.index(prior.paragraph_id) + 1
            ):
                disputed[s.id] = s
                unmarked_repeats[s.id] = prior_id
        prior = s
    return unmarked_repeats


def _apply_review_decisions(
    disputed, decisions, proposed, cast, unmarked_repeats, accepted, pending, verified
) -> None:
    for sid in disputed:
        decision = decisions.get(sid)
        if (
            decision
            and decision.provisional
            and (
                sid not in accepted
                or accepted[sid].speaker_id != decision.speaker_id
                or proposed[sid] != {decision.speaker_id}
            )
        ):
            decision = None
        if decision and decision.role != "unknown":
            cid = decision.speaker_id
            if cid:
                proposed[sid].add(cid)
                strong = {
                    owner
                    for cue in disputed[sid].attribution_cues
                    if cue.strength == "strong" and cue.mention_source == "known_name"
                    for owner, aliases in cast.items()
                    if cue.mention_text in aliases.split(" / ")
                }
                # A changed guess is not an independent attribution. Only
                # source-level identification can resolve it automatically.
                if (
                    decision.turn_basis != "self_identification"
                    and strong != {cid}
                    and (cid == unmarked_repeats.get(sid) or len(proposed[sid]) > 1)
                ):
                    decision.provisional = True
                parent = accepted.get(decision.anchor_ref or "")
                if parent and parent.provisional:
                    decision.provisional = True
                decision._can_anchor = (
                    not decision.provisional
                    and not decision.anchor_ref
                    and decision.role == "spoken"
                    and (
                        decision.turn_basis == "self_identification"
                        or strong == {cid}
                        or (
                            sid in verified
                            and accepted[sid].speaker_id == cid
                            and accepted[sid].role == "spoken"
                            and accepted[sid].turn_basis == "explicit_cue"
                        )
                    )
                )
            accepted[sid] = decision.model_copy(update={"reviewed": True})
            pending.pop(sid, None)
        elif sid in verified or (sid in accepted and accepted[sid].unlisted_speaker):
            accepted[sid].reviewed = True
            accepted[sid].provisional = True
            accepted[sid]._can_anchor = False
            pending.pop(sid, None)
        else:
            accepted[sid] = SpeakerReading(
                segment_id=sid,
                role="unknown",
                speaker_id=None,
                evidence=None,
                evidence_paragraph=None,
            )
            pending[sid] = disputed[sid]
