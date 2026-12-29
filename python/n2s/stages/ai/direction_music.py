"""Choose compatible earlier music in reading order, after author edits."""

from collections import defaultdict

from n2s.core.ids import audio_variant
from n2s.core.models_internal import SceneDirection, ScenePlan
from n2s.stages.ai.cast_refs import CharacterRefs
from n2s.stages.ai.quote_roles import REPORTED
from n2s.stages.identity import before_name_reveal


def music_family(tag: str | None) -> str | None:
    if not tag or tag == "silence":
        return None
    theme, _, tempo = tag.partition("_")
    if theme in {"warm", "calm"} and tempo != "fast":
        return "calm"
    return tag


def music_anchors(plan, segments, annotations, refs, locations):
    """Index only identities the audience can associate with this part of the score."""
    cast = {}
    for seg in segments:
        ann = annotations.get(seg.id)
        if (
            not ann
            or ann.speaker_basis in REPORTED
            or ann.needs_review
            or ann.condition
            or ann.edited_text is not None
            or ann.speaker_members
            or ann.presence != "on_stage"
            or ann.confidence < 0.85
        ):
            continue
        if ann.block_type == "dialogue":
            actor = ann.speaker
        elif (
            seg.kind == "narration"
            and ann.block_type == "narration"
            and ann.action_evidence
            and ann.action_evidence in seg.text
        ):
            actor = ann.actor
        else:
            continue
        character = refs.characters.get(actor)
        if (
            character
            and actor not in ("char_unknown", "char_crowd", "char_narrator")
            and not character.is_narrator
            and not character.is_episodic
            and not before_name_reveal(character, seg, refs.segment_order, refs.paragraph_order)
        ):
            cast.setdefault(actor, seg.id)
    place = plan.location_id if plan.location_id in locations and not plan.needs_review else None
    return {"characters": cast, "location": place}


def music_locations(entities):
    return {
        place.id
        for place in entities.locations
        if not place.needs_review and "default" not in place.tags
    }


def score_reprises(document, entities, plans, annotations, directions, ledger) -> dict[str, str]:
    """Only the chosen musical links affect replay, not every candidate speaker."""
    memory = _MusicMemory(document.chapters, directions.asset_overrides)
    by_key = {d.scene_key: d for d in directions.scenes}
    if ledger is None:
        refs = CharacterRefs(entities.characters, document.paragraphs, document.segments)
        locations = music_locations(entities)
        by_seg = {a.segment_id: a for a in annotations.annotations}
        by_pid = defaultdict(list)
        for seg in document.segments:
            by_pid[seg.paragraph_id].append(seg)
    sources = {}
    for plan in plans:
        key = plan.scene_key
        direction = by_key.get(key) or SceneDirection(scene_key=key)
        if ledger is None:
            start = refs.paragraph_order[plan.start_paragraph]
            end = refs.paragraph_order[plan.end_paragraph]
            segments = (s for p in document.paragraphs[start : end + 1] for s in by_pid[p.id])
            anchors = music_anchors(plan, segments, by_seg, refs, locations)
        else:
            anchors = ledger.music.get(key, {})
        callbacks = ledger.callbacks.get(key, []) if ledger else []
        origin = memory.source(plan, direction, anchors, callbacks)
        if origin:
            sources[key] = sources.get(origin, origin)
    return sources


class _MusicMemory:
    """Bind a subject to a scene, leaving the recording and its variant to assembly."""

    def __init__(self, chapters, overrides):
        self.order = {ch.id: i for i, ch in enumerate(chapters)}
        self.overrides = overrides
        self.last_chapter = -1
        self.previous = None
        self.origins = {}
        self.subjects = {}

    def source(
        self, plan: ScenePlan, direction: SceneDirection, anchors: dict, callbacks: list[dict]
    ) -> str | None:
        chapter = self.order[plan.chapter_id]
        if chapter > self.last_chapter + 1:
            self.origins.clear()
            self.subjects.clear()
            self.previous = None
        self.last_chapter = chapter
        previous, self.previous = self.previous, None
        tag = direction.music_tag
        family = music_family(tag)
        if plan.timeline != "present" or not family or f"bgm.{tag}" in self.overrides:
            return None

        place = anchors.get("location")
        subjects = {("character", cid) for cid in anchors.get("characters", {})}
        if place:
            subjects.add(("location", place))
        key = plan.scene_key
        source = None
        if not direction.music_asset:
            if previous and plan.continuity not in ("time_jump", "timeline_shift"):
                prior, old_place, old_family = previous
                if family == old_family and (
                    (place and place == old_place) or plan.continuity == "continuous"
                ):
                    source = prior
            for row in callbacks:
                ref = row["scene"]
                if source is None and subjects & self.subjects.get((ref, family), set()):
                    source = ref
            if source is None:
                matches = {
                    self.origins[subject, family]
                    for subject in subjects
                    if subject[0] == "character" and (subject, family) in self.origins
                }
                if len(matches) == 1:
                    source = matches.pop()
                elif place:
                    source = self.origins.get((("location", place), family))

        # A cue may stop the track or change it before the subject appears.
        if not direction.music_cues:
            if not direction.music_asset:
                self.previous = source or key, place, family
                for subject in subjects:
                    self.origins.setdefault((subject, family), source or key)
            if not direction.music_asset or audio_variant(direction.music_asset)[0] == f"bgm.{tag}":
                self.subjects[key, family] = subjects
        return source
