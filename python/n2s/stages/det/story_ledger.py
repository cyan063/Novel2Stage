"""Replay selected scenes in reading order. Generated visits are never source evidence."""

from collections import defaultdict
from dataclasses import dataclass, field

from n2s.core.models_internal import (
    EntityTable,
    RawCharacterCandidate,
    SceneAnnotationsDocument,
    ScenePlanDocument,
    SegmentAnnotation,
    SourceDocument,
    StoryNote,
)
from n2s.stages.ai.cast_refs import CharacterRefs, redirect_staging
from n2s.stages.ai.direction_music import music_anchors, music_locations
from n2s.stages.ai.quote_roles import REPORTED
from n2s.stages.det.source_echoes import SourceEchoes
from n2s.stages.identity import is_attribution_lead


@dataclass
class StoryLedger:
    chapters: dict[str, dict] = field(default_factory=dict)
    before: dict[str, list[str]] = field(default_factory=dict)
    after: dict[str, list[str]] = field(default_factory=dict)
    visits: dict[str, dict] = field(default_factory=dict)
    callbacks: dict[str, list[dict]] = field(default_factory=dict)
    profiles: dict[str, list[dict]] = field(default_factory=dict)
    traits: dict[str, dict[str, dict]] = field(default_factory=dict)
    relations: dict[str, dict[tuple[str, str], str]] = field(default_factory=dict)
    music: dict[str, dict] = field(default_factory=dict)
    music_sources: dict[str, str] | None = None
    suppressed: set[str] = field(default_factory=set)

    def snapshot(self, visual_style: str) -> dict:
        return {
            "visual_style": visual_style,
            "chapters": self.chapters,
            "profiles": self.profiles,
            "suppressed": sorted(self.suppressed),
        }


def is_source_evidence(a: SegmentAnnotation) -> bool:
    """Only original, unconditional statements belong to the current exchange."""
    return (
        a.block_type in ("dialogue", "narration")
        and a.speaker_basis not in REPORTED
        and not a.condition
        and a.edited_text is None
    )


def _holders(title, offices):
    return [cid for (org, role), cid in offices.items() if title in (role, org + role)]


def _holder(title, offices):
    matches = set(_holders(title, offices))
    return next(iter(matches)) if len(matches) == 1 else None


def _stage_refs(ann):
    yield from (ann.actor, ann.target, ann.with_character)
    for event in ann.staging_events:
        yield from event.subjects
        yield from event.anchors


def _bind_office(seg, ann, refs, offices, bound, origin):
    """A title can identify this turn without becoming a permanent alias in S2."""
    if ann.block_type != "dialogue" or ann.speaker_members:
        return
    old = ann.speaker
    if old in refs.characters:
        label = refs.characters[old].display_name
        matches = _holders(label, offices)
        if len(matches) > 1 and old not in matches and not _holder(label, offices):
            ann.speaker = "char_unknown"
            ann.display_name_override = ann.referred_as = label
            ann.speaker_basis = ann.evidence = "ambiguous_identity"
            ann.speaker_can_anchor = ann.speaker_reviewed = False
            ann.speaker_anchor = None
            ann.needs_review = True
            ann.confidence = min(ann.confidence, 0.4)
            return
    cue = seg.attribution_cues[0] if len(seg.attribution_cues) == 1 else None
    if origin and origin.speaker_basis == "story_office" and ann.speaker_basis == "continue_same":
        title = origin.display_name_override
    elif cue and cue.type in ("pre", "post") and not cue.is_inner_monologue:
        title = cue.mention_text
    else:
        return
    cid = _holder(title, offices)
    if not cid or (cue and cue.addressee_hint and refs.unique(cue.addressee_hint) == cid):
        return
    if old not in (None, "char_unknown", cid) and (
        old not in refs.characters or refs.characters[old].display_name != title
    ):
        return
    if not refs.identifiable(cid, seg, ()):
        return
    ann.speaker = cid
    ann.speaker_basis = "story_office"
    ann.speaker_can_anchor = False
    ann.speaker_anchor = None
    ann.display_name_override = title
    role = refs.unique(title)
    if role and role != cid:
        bound[role].append(cid)
    redirect_staging(ann, {role: cid} if role else {})


def _recall(active, scene_text, present, refs, states):
    relevant = []
    general = []
    for (kind, subject), evidence in reversed(active.items()):
        if kind == "world":
            general.extend(evidence)
        elif (
            subject[1] in scene_text
            if kind == "office"
            else subject in scene_text or refs.unique(subject) in present
        ):
            relevant.extend(evidence)
        if len(relevant) >= 6 and len(general) >= 2:
            break
    bonds = [quote for pair, (_, quote) in states.items() if quote and present.issuperset(pair)]
    return list(dict.fromkeys(general[:2] + bonds[-2:] + relevant))[:6]


def _confirmed_pair(seg, ann, refs, previous, present):
    """A convenient S4 gaze target alone cannot establish the listener."""
    ids = {ann.speaker, ann.target}
    if (
        ann.block_type != "dialogue"
        or ann.speaker_members
        or ann.speaker_basis in REPORTED
        or ann.confidence < 0.85
        or len(ids) != 2
        or not ids <= refs.characters.keys()
        or ids & {"char_unknown", "char_crowd"}
    ):
        return None
    pair = tuple(sorted(ids))
    for cue in seg.attribution_cues:
        if (
            cue.is_inner_monologue
            or not cue.mention_text
            or refs.unique(cue.mention_text) != ann.speaker
        ):
            continue
        if cue.addressee_hint:
            if refs.unique(cue.addressee_hint) == ann.target:
                return pair
        elif ann.confidence >= 0.9 and previous == ann.target and present == ids:
            return pair
    return None


def _narration_facts(seg, selected, refs, offices, active):
    for sentence in seg.sentences:
        if not (note := selected.get((seg.paragraph_id, sentence.text.strip()))):
            continue
        kind, subject, text = note.kind, note.subject, note.evidence
        fact = {"segment": seg.id, "evidence": text}
        if note.title and note.holder:
            key = (subject, note.title)
            holder = refs.unique(note.holder)
            if holder and not refs.identifiable(holder, seg, ()):
                holder = None
            offices[key] = holder
            kind, subject = "office", "".join(key)
            fact.update(holder=holder, organization=note.subject, title=note.title)
        elif kind == "vacancy":
            holder = refs.unique(subject)
            matches = [key for key, cid in offices.items() if holder and cid == holder]
            if len(matches) == 1:
                key = matches[0]
                del offices[key]
                active.pop(("office", key), None)
            kind = "event"
        index = (kind, key if kind == "office" else subject)
        prior = active.pop(index, [])
        # An event adds to a history. A new goal, role or state replaces the previous one.
        active[index] = [text, *prior[:1]] if kind == "event" else [text]
        yield dict(fact, kind=kind, subject=subject)


def _publish_profiles(candidates, through, refs, available, pinned, profiles, history):
    changed = {}
    for _, cid, c, required in sorted(candidates, key=lambda row: row[0]):
        if not available.issuperset(required):
            continue
        traits = {
            k: v
            for k in ("persona", "habits", "catchphrases", "description", "group")
            if (v := getattr(c, k))
        }
        if traits or c.default_expression != "neutral":
            traits["default_expression"] = c.default_expression
        current = {**profiles.get(cid, {}), **traits}
        observed = {
            name for pid in c.mention_paragraphs for name in refs.mentions(refs.paragraph_text[pid])
        }
        aliases = [
            name
            for name in (c.name, *c.aliases)
            if name in observed
            and name in refs.characters[cid].aliases
            and refs.unique(name) == cid
        ]
        if aliases:
            current["aliases"] = list(dict.fromkeys(current.get("aliases", []) + aliases))
        current.update(pinned.get(cid, {}))
        if current and current != profiles.get(cid):
            profiles[cid] = current
            changed[cid] = current
    for cid, current in changed.items():
        history.setdefault(cid, []).append({"through": through, **current})


def project_story(
    document: SourceDocument,
    plans: ScenePlanDocument,
    entities: EntityTable,
    annotations: SceneAnnotationsDocument,
    notes: list[StoryNote],
    suppressed: set[str],
    protected: set[str],
    candidates: list[RawCharacterCandidate] | None = None,
    pinned: dict[str, dict] | None = None,
) -> StoryLedger:
    refs = CharacterRefs(entities.characters, document.paragraphs, document.segments)
    by_id = {a.segment_id: a for a in annotations.annotations}
    evidence: dict[str, SegmentAnnotation] = {}
    by_pid = defaultdict(list)
    for seg in document.segments:
        by_pid[seg.paragraph_id].append(seg)
    selected = {(n.paragraph_id, n.evidence): n for n in notes if n.grounded()}
    result = StoryLedger(suppressed=suppressed)
    pending = defaultdict(list)
    by_paragraph = {p.id: p.chapter_id for p in document.paragraphs}
    by_segment = {s.id: s.paragraph_id for s in document.segments}
    for c in candidates or ():
        chapters = {by_paragraph.get(pid) for pid in c.mention_paragraphs}
        if len(chapters) != 1 or None in chapters or not (cid := refs.unique(c.name)):
            continue
        person = refs.characters[cid]
        required = set(c.mention_paragraphs)
        position = max(refs.paragraph_order[pid] for pid in required)
        reveal = person.first_named_paragraph
        if person.first_named_segment_id:
            reveal = by_segment.get(person.first_named_segment_id)
            if not reveal:
                continue
        if reveal:
            if reveal not in by_paragraph:
                continue
            required.add(reveal)
        elif person.default_anonymous_label not in (None, "", person.display_name):
            continue
        last_pid = max(required, key=refs.paragraph_order.__getitem__)
        pending[by_paragraph[last_pid]].append((position, cid, c, required))
    # S1 reads whole chunks within a chapter. A mention alone cannot date a trait.
    ends = {by_paragraph[s.paragraph_id]: s.id for s in document.segments}
    pinned = pinned or {}
    profiles = pinned.copy()
    available = set()
    for cid, fields in pinned.items():
        result.profiles[cid] = [{"through": "", **fields}]
    order = {ch.id: i for i, ch in enumerate(document.chapters)}
    last = -1
    offices = {}
    states = {}
    locations = music_locations(entities)
    exchanges = {}
    active = {}
    echoes = SourceEchoes()
    for plan in plans.scenes:
        chapter = order[plan.chapter_id]
        if chapter > last + 1:
            states.clear()
            exchanges.clear()
            offices.clear()
            active.clear()
            available.clear()
            evidence.clear()
            profiles = pinned.copy()
            echoes = SourceEchoes()
        last = chapter
        entry = result.chapters.setdefault(
            plan.chapter_id, {"emotions": {}, "relations": [], "facts": []}
        )
        if plan.timeline != "present" or plan.continuity in ("time_jump", "timeline_shift"):
            evidence.clear()
        if plan.timeline != "present":
            continue
        start = refs.paragraph_order[plan.start_paragraph]
        end = refs.paragraph_order[plan.end_paragraph]
        paragraphs = document.paragraphs[start : end + 1]
        segments = [s for p in paragraphs if not p.is_heading for s in by_pid[p.id]]
        start_facts = len(entry["facts"])
        prior_active = active.copy()
        bound = defaultdict(list)
        live = []
        for seg in segments:
            ann = by_id.get(seg.id)
            if not ann or seg.id in suppressed or ann.needs_review or not is_source_evidence(ann):
                continue
            can_bind = seg.id not in protected and ann.evidence != "override"
            sources = (seg.continues_from, ann.speaker_anchor)
            if offices and can_bind and seg.kind == "quote":
                origin = evidence.get(seg.continues_from or ann.speaker_anchor)
                _bind_office(seg, ann, refs, offices, bound, origin)
            # A rejected title and its continuations cannot certify subsequent turns.
            if ann.needs_review or any(
                ref and (ref not in evidence or evidence[ref].block_type != "dialogue")
                for ref in sources
            ):
                continue
            if selected and seg.kind == "narration" and ann.block_type == "narration":
                entry["facts"].extend(_narration_facts(seg, selected, refs, offices, active))
            if offices and can_bind:
                redirects = {}
                for ref in _stage_refs(ann):
                    if ref in refs.characters and ref != ann.speaker:
                        title = refs.characters[ref].display_name
                        cid = _holder(title, offices)
                        if cid and cid != ref and refs.identifiable(cid, seg, ()):
                            redirects[ref] = cid
                if redirects:
                    redirect_staging(ann, redirects)
                    for ref, cid in redirects.items():
                        bound[ref].append(cid)
            evidence[seg.id] = ann
            live.append(seg)
        if not live:
            continue
        available.update(
            p.id
            for p in paragraphs
            if not p.is_heading and all(s.id in evidence for s in by_pid[p.id])
        )
        present = set(plan.characters_present) | {
            evidence[s.id].speaker for s in live if evidence[s.id].speaker
        }
        scene_text = "\n".join(s.text for s in live)
        result.relations[plan.scene_key] = {
            pair: state for pair, (state, _) in states.items() if present.issuperset(pair)
        }
        result.traits[plan.scene_key] = {}
        for cid in present:
            if cid in profiles:
                traits = {
                    k: profiles[cid][k]
                    for k in ("persona", "habits", "default_expression")
                    if k in profiles[cid]
                }
                if traits:
                    result.traits[plan.scene_key][cid] = traits
        if context := _recall(prior_active, scene_text, present, refs, states):
            result.before[plan.scene_key] = context
        previous = None
        last_exchange = None
        for index, seg in enumerate(segments):
            ann = evidence.get(seg.id)
            if not ann:
                previous = None
                continue
            actor = ann.speaker or ann.actor
            if (
                actor in refs.characters
                and actor not in ("char_unknown", "char_crowd")
                and ann.expression
                and ann.expression != "neutral"
                and ann.confidence >= 0.9
            ):
                entry["emotions"][actor] = {"expression": ann.expression, "segment": seg.id}
            if seg.kind == "quote":
                if pair := _confirmed_pair(seg, ann, refs, previous, present):
                    speaker = refs.characters[ann.speaker]
                    listener = refs.characters[ann.target]
                    quote = ""
                    if all(refs.identifiable(cid, seg, ()) for cid in pair):
                        quote = f"{speaker.display_name}对{listener.display_name}说{seg.text}"
                    if state := ann.bond_change:
                        states[pair] = state, quote
                        exchanges.pop(pair, None)
                        entry["relations"].append(
                            dict(pair=list(pair), state=state, segment=seg.id, evidence=seg.text)
                        )
                    elif quote:
                        earlier = exchanges.get(pair)
                        if earlier and earlier[0] != chapter and not last_exchange:
                            last_exchange = earlier
                        if 6 <= len(seg.text.strip(" “”‘’「」『』。！!")) <= 96:
                            exchanges[pair] = chapter, seg.id, seg.paragraph_id, quote
                previous = ann.speaker if ann.evidence == "explicit_tag" else None
                continue
            if index + 1 == len(segments) or not is_attribution_lead(seg, segments[index + 1], ann):
                previous = None
        # Exclude a resolved title card from inferred casts, preserving unresolved turns.
        if bound and plan.cast_from_mentions:
            for seg in segments:
                if ann := by_id.get(seg.id):
                    for ref in (ann.speaker, *ann.speaker_members, *_stage_refs(ann)):
                        if ref in bound:
                            bound[ref].append(ref)
            plan.characters_present = list(
                dict.fromkeys(
                    person for cid in plan.characters_present for person in bound.get(cid, [cid])
                )
            )
        if segments[-1].id in evidence:
            context = _recall(active, scene_text, present, refs, states)
            if context:
                result.after[segments[-1].id] = context
            goals = defaultdict(list)
            world = []
            for (kind, subject), excerpts in active.items():
                quote = excerpts[0]
                if quote not in context:
                    continue
                if kind == "world":
                    world.append(quote)
                elif kind == "goal" and (cid := refs.unique(subject)) and cid in present:
                    goals[cid].append(quote)
            result.visits[segments[-1].id] = {
                "world": world,
                "goals": goals,
                "profiles": result.traits[plan.scene_key],
            }
        anchors = music_anchors(plan, live, evidence, refs, locations)
        if anchors["characters"] or anchors["location"]:
            result.music[plan.scene_key] = anchors
        # Never resurrect a superseded state as loose context.
        excluded = {fact["segment"] for fact in entry["facts"][start_facts:]}
        callbacks = echoes.match(
            plan, paragraphs, by_pid, evidence, excluded, refs.names, ends.get(plan.chapter_id)
        )
        if callbacks:
            result.callbacks[plan.scene_key] = callbacks
            entry.setdefault("callbacks", {})[plan.scene_key] = callbacks
            lines = result.before.setdefault(plan.scene_key, [])
            del lines[6 - len(callbacks) :]
            lines.extend(
                "早先原文，可能呼应（对白只代表当时说法）：" + row["excerpt"] for row in callbacks
            )
        if last_exchange:
            _, sid, pid, quote = last_exchange
            lines = result.before.setdefault(plan.scene_key, [])
            if len(lines) < 6 and not any(pid == c["paragraph"] for c in callbacks):
                lines.append("两人此前的发言，仅供参考口吻与来往：" + quote)
                entry.setdefault("prior_dialogue", {})[plan.scene_key] = sid
        if segments[-1].id == ends.get(plan.chapter_id):
            _publish_profiles(
                pending[plan.chapter_id],
                segments[-1].id,
                refs,
                available,
                pinned,
                profiles,
                result.profiles,
            )
    return result
