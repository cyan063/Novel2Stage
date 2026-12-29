"""Read dialogue in batches, retry uncertain evidence and review disputed speakers."""

from collections.abc import Iterator

from n2s.core.models_internal import Issue, Paragraph, ScenePlan, Segment
from n2s.ingest.cues import individual_speech_subject
from n2s.llm import (
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
    Sampling,
)
from n2s.llm.prompts import load_prompt
from n2s.stages.ai.speaker_evidence import _cites_turn as _cites_turn
from n2s.stages.ai.speaker_evidence import (
    _directed_reply,
    _EvidenceWindow,
    _excerpt,
    _Passage,
    _prior_question,
    vocative_ids,
)
from n2s.stages.ai.speaker_evidence import _local_reporting_clause as _local_reporting_clause
from n2s.stages.ai.speaker_evidence import _previous_turn as _previous_turn
from n2s.stages.ai.speaker_evidence import _spent_tag as _spent_tag
from n2s.stages.ai.speaker_models import SpeakerReading, _Readings
from n2s.stages.ai.speaker_models import _SpeakerDecision as _SpeakerDecision
from n2s.stages.ai.speaker_prompts import speaker_prompt
from n2s.stages.ai.speaker_review import (
    _adjudicate,
    _apply_review_decisions,
    _ground_group,
    _reread_turn,
    _unmarked_repeats,
)


def conversation_batches(
    paragraphs: list[Paragraph],
    grouped: dict[str, list[Segment]],
    scenes: dict[str, ScenePlan],
    targets: set[str],
    *,
    char_budget: int = 6000,
) -> Iterator[tuple[list[Paragraph], list[Segment]]]:
    """Bound output and input together. Camera cuts alone do not end a conversation."""
    start = 0
    last_quote = -1
    batch: list[Segment] = []
    size = 0
    for i, p in enumerate(paragraphs):
        scene = scenes.get(p.id)
        prev = scenes.get(paragraphs[i - 1].id) if i else None
        cut = bool(
            i
            and (
                paragraphs[i - 1].chapter_id != p.chapter_id
                or (
                    scene
                    and prev
                    and scene != prev
                    and (
                        prev.timeline != scene.timeline
                        or scene.continuity in ("time_jump", "timeline_shift")
                        or (
                            scene.continuity == "location_change"
                            and scene.location_id != prev.location_id
                        )
                    )
                )
            )
        )
        parts = grouped.get(p.id, [])
        has_quote = any(s.kind == "quote" for s in parts)
        if batch and (cut or i - last_quote > 4 or size + len(p.text) > char_budget):
            yield paragraphs[start : last_quote + 1], batch
            batch = []
        if has_quote:
            last_quote = i
        if batch:
            size += len(p.text)
        for s in parts:
            if s.id not in targets:
                continue
            if not batch:
                start = i
                size = len(p.text)
            batch.append(s)
            cast_size = len(scene.characters_present) if scene else 0
            if len(batch) >= max(6, 20 - max(0, cast_size - 3) * 2) or size >= char_budget:
                yield paragraphs[start : i + 1], batch
                batch = []
    if batch:
        yield paragraphs[start : last_quote + 1], batch


def read_speakers(
    llm: LLMClient,
    paragraphs: list[Paragraph],
    targets: list[Segment],
    cast: dict[str, str],
    anchors: dict[str, str] | None = None,
    first_pass: dict[str, str] | None = None,
    segment_paragraphs: dict[str, str] | None = None,
    lead_in: Paragraph | None = None,
    nearby: list[Segment] | None = None,
    address_cast: dict[str, str] | None = None,
    prior_depths: dict[str, int] | None = None,
    review_cast: dict[str, str] | None = None,
    deferred: set[str] | None = None,
    reprises: dict[str, tuple[str, str]] | None = None,
) -> tuple[dict[str, SpeakerReading], list[Issue]]:
    known_anchors = anchors or {}

    def window_context(window, turns):
        source = {p.id: _excerpt(p, turns) for p in window}
        local = {
            sid: label
            for sid, label in known_anchors.items()
            if (segment_paragraphs or {}).get(sid, sid.partition(".")[0]) in source
        }
        return source, local

    excerpts, anchors = window_context(paragraphs, targets)
    passage = _Passage(excerpts)
    proposed = {s.id: set() for s in targets}
    for sid, cid in (first_pass or {}).items():
        if cid in cast:
            proposed[sid].add(cid)
    template = load_prompt("s4_speakers", "v2")
    accepted: dict[str, SpeakerReading] = {}
    issues: list[Issue] = []
    pending = {s.id: s for s in targets}
    surrounding = nearby or []
    tags = {s.id: s for s in surrounding if s.kind == "narration"}
    prior_questions = {
        s.id: tag
        for i, s in enumerate(surrounding)
        if s.id in pending
        and (tag := _prior_question(s, surrounding[max(0, i - 8) : i])) is not None
    }
    forbidden = {s.id: vocative_ids(s.text, address_cast or cast) for s in targets}
    for s in targets:
        for cue in s.attribution_cues:
            if cue.addressee_hint:
                owners = {
                    cid
                    for cid, label in (address_cast or cast).items()
                    if cue.addressee_hint in label.split(" / ")
                }
                if len(owners) == 1:
                    forbidden[s.id].update(owners)
        if any(
            (tag := tags.get(c.narration_segment_id)) and individual_speech_subject(c, tag)
            for c in s.attribution_cues
        ):
            forbidden[s.id].add("char_crowd")
    feedback: dict[str, str] = {}
    window = _EvidenceWindow(cast, surrounding, anchors, forbidden, prior_questions, passage)
    rejected_evidence: set[str] = set()
    unavailable = False

    def render(excerpts, anchors, pending, feedback):
        sampling = Sampling(
            purpose="supplement" if feedback else "initial",
            temperature=0.0,
            max_tokens=512 + 320 * len(pending),
        )
        prompt = speaker_prompt(
            llm,
            template,
            sampling,
            excerpts.values(),
            cast=cast,
            deferred=deferred,
            source=excerpts,
            targets={sid: s.text[:360] for sid, s in pending.items()},
            feedback=feedback,
            hints={
                sid: " ".join(
                    f"{c.strength} {c.mention_text or ''}{c.verb} "
                    f"听者候选{c.addressee_hint or '未明'}"
                    for c in seg.attribution_cues
                )
                for sid, seg in pending.items()
                if seg.attribution_cues
            },
            anchors=anchors,
        )
        return prompt, sampling

    def halves(window, group):
        if len(group) < 2:
            return
        for subset in (group[: len(group) // 2], group[len(group) // 2 :]):
            pids = {s.paragraph_id for s in subset}
            indices = [i for i, p in enumerate(window) if p.id in pids]
            yield window[max(0, min(indices) - 2) : max(indices) + 3], subset

    def recorded(window, turns):
        source, local = window_context(window, turns)
        prompt, sampling = render(source, local, {s.id: s for s in turns}, {})
        return llm.has_cached_response(prompt, sampling) or any(
            recorded(part, subset) for part, subset in halves(window, turns)
        )

    for _ in range(2):
        prompt, sampling = render(excerpts, anchors, pending, feedback)
        try:
            response = llm.complete_structured(
                stage="s4_speakers",
                prompt=prompt,
                output_model=_Readings,
                sampling=sampling,
            )
        except (LLMTransportError, LLMOutputInvalid, ContextOverflow, PrivacyBlocked) as error:
            # A truncated parent leaves only the validated subwindows in the request cache.
            split = isinstance(error, ContextOverflow)
            group = list(pending.values())
            if isinstance(error, LLMTransportError) and getattr(llm, "mode", None) == "replay":
                split = not llm.has_cached_response(prompt, sampling) and any(
                    recorded(local, subset) for local, subset in halves(paragraphs, group)
                )
            if split and len(group) > 1:
                for local, subset in halves(paragraphs, group):
                    rows, notes = read_speakers(
                        llm,
                        local,
                        subset,
                        cast,
                        known_anchors,
                        first_pass,
                        segment_paragraphs,
                        lead_in,
                        nearby,
                        address_cast,
                        prior_depths,
                        review_cast,
                        deferred,
                        reprises,
                    )
                    accepted.update(rows)
                    issues.extend(notes)
                return accepted, issues
            issues.append(
                Issue(
                    level="warning",
                    code="S4_SPEAKER_REQUEST",
                    location=next(iter(pending)),
                    message=str(error),
                )
            )
            unavailable = True
            break
        feedback = window.check_rows(
            response.value.items, pending, accepted, proposed, rejected_evidence
        )
        pending = {k: v for k, v in pending.items() if k not in accepted}
        feedback = {sid: feedback[sid] for sid in pending}
        if not pending:
            break
    disputed = {
        s.id: s
        for s in targets
        if s.id in pending
        or s.id in rejected_evidence
        or accepted[s.id].role == "unknown"
        or len(proposed[s.id]) > 1
    }
    unmarked_repeats = _unmarked_repeats(nearby, targets, accepted, anchors, excerpts, disputed)
    verified = (
        _ground_group(targets, surrounding, accepted, anchors, cast, disputed, prior_depths or {})
        if nearby
        else set()
    )
    if disputed:
        # Independent review sees only established, uncontested turns.
        anchors = {
            **anchors,
            **{
                t.id: f"{accepted[t.id].speaker_id} {t.text[:100]}"
                for t in targets
                if t.id in verified and t.id not in disputed and accepted[t.id]._can_anchor
            },
        }
        decisions = {}
        independent: dict[str, list[SpeakerReading]] = {}
        if not unavailable:
            context = {lead_in.id: _excerpt(lead_in, [])} if lead_in else {}
            context.update(excerpts)
            refs = segment_paragraphs or {s.id: s.paragraph_id for s in targets}
            depths = {**(prior_depths or {}), **{sid: accepted[sid].depth for sid in verified}}
            decisions = _adjudicate(
                llm,
                context,
                disputed,
                cast,
                anchors,
                refs,
                issues,
                nearby or [],
                forbidden,
                prior_questions,
                depths,
                independent=independent,
                reprises=reprises,
            )
            missing = {
                sid: t
                for sid, t in disputed.items()
                if sid not in decisions and sid not in verified
            }
            if decisions and missing:
                decisions.update(
                    _adjudicate(
                        llm,
                        context,
                        missing,
                        cast,
                        anchors,
                        refs,
                        issues,
                        nearby or [],
                        forbidden,
                        prior_questions,
                        depths,
                        "supplement_review",
                        independent,
                        reprises,
                    )
                )
            for sid, checked in decisions.items():
                if checked.speaker_id:
                    proposed[sid].add(checked.speaker_id)
            if nearby:
                unresolved = {}
                for sid, turn in disputed.items():
                    decision = decisions.get(sid)
                    grounded = accepted.get(sid)
                    if sid in verified and (not decision or decision.role == "unknown"):
                        continue
                    if decision and decision.role != "unknown":
                        if (
                            not grounded
                            or not grounded.speaker_id
                            or decision.speaker_id == grounded.speaker_id
                        ):
                            continue
                        if (
                            decision.role == "spoken"
                            and decision.speaker_id
                            and decision.turn_basis != "self_identification"
                            and (
                                parent := _directed_reply(
                                    turn, grounded, nearby, address_cast or cast
                                )
                            )
                        ):
                            # Both passes proposed a speaker. Keep the supported
                            # reply, but the disagreement still prevents propagation.
                            decisions[sid] = grounded.model_copy(update={"anchor_ref": parent})
                            continue
                        # A supported correction wins. Re-reading the same dispute
                        # cannot turn an unsupported first proposal into an anchor.
                        if sid not in verified or not decision.speaker_id:
                            continue
                    unresolved[sid] = turn
                if len(unresolved) > 1:
                    # Never turn a failed group judgement into N serial calls.
                    # Expand once, carrying only verified speakers and local source.
                    wide = {}
                    for part in nearby:
                        wide[part.paragraph_id] = wide.get(part.paragraph_id, "") + part.text
                    wide = {pid: value[:1600] for pid, value in wide.items()}
                    wide.update(context)
                    if wide != context:
                        extra = _adjudicate(
                            llm,
                            wide,
                            unresolved,
                            cast,
                            {**known_anchors, **anchors},
                            {s.id: s.paragraph_id for s in nearby},
                            issues,
                            nearby,
                            forbidden,
                            prior_questions,
                            depths,
                            "expanded_review",
                            independent,
                            reprises,
                        )
                        decisions.update(
                            {sid: row for sid, row in extra.items() if row.role != "unknown"}
                        )
                    unresolved.clear()
                for sid, turn in unresolved.items():
                    if sid in independent and sid not in verified:
                        # A literal, isolated attribution needs no more guesses.
                        continue
                    try:
                        recovered = _reread_turn(
                            llm,
                            turn,
                            nearby,
                            review_cast or cast,
                            {**known_anchors, **anchors},
                            forbidden[sid],
                            prior_questions.get(sid),
                        )
                    except (
                        LLMTransportError,
                        LLMOutputInvalid,
                        ContextOverflow,
                        PrivacyBlocked,
                    ) as error:
                        issues.append(
                            Issue(
                                level="warning",
                                code="S4_SPEAKER_REQUEST",
                                location=sid,
                                message=str(error),
                            )
                        )
                        continue
                    if (
                        recovered
                        and recovered.speaker_id
                        and recovered.speaker_id not in cast
                        and review_cast
                        and not any(
                            name in (recovered.evidence or "")
                            for name in review_cast[recovered.speaker_id].split(" / ")
                            if name
                        )
                    ):
                        continue
                    if recovered and recovered.role != "unknown":
                        decisions[sid] = recovered
        _apply_review_decisions(
            disputed, decisions, proposed, cast, unmarked_repeats, accepted, pending, verified
        )
        for sid, readings in independent.items():
            if sid in pending and len({(r.speaker_id, r.unlisted_speaker) for r in readings}) == 1:
                accepted[sid] = readings[0].model_copy(update={"reviewed": True})
                pending.pop(sid)
    for sid in pending:
        hints = window.suggestions.get(sid, ())
        if sid in accepted and not proposed[sid] and len(hints) == 1:
            accepted[sid]._suggestion = next(iter(hints))
        issues.append(
            Issue(
                level="warning",
                code="S4_SPEAKER_MISSING",
                location=sid,
                message="No unique, source-grounded speaker reading was returned.",
            )
        )
    return accepted, issues
