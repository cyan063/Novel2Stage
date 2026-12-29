"""Anchor automatic Foley to audible narration and pace it in reading order."""

from collections import defaultdict, deque
from collections.abc import Sequence

from n2s.core.models_internal import (
    DirectedSfxIntent,
    SceneDirection,
    ScenePlan,
    Segment,
    SegmentAnnotation,
    performance_sentences,
)
from n2s.core.performance import EFFECT_SOUNDS
from n2s.stages.ai.quote_roles import REPORTED
from n2s.stages.ai.s4_context import group_segments
from n2s.stages.sentence_joins import continues_sentence, inside_parentheses, quote_seams


def inferred_sound_lines(candidates: list[DirectedSfxIntent]) -> dict[tuple[str, str], int]:
    lines = defaultdict(set)
    for cue in candidates:
        lines[cue.at_segment, cue.tag].add(cue.at_sentence)
    return {key: next(iter(hits)) for key, hits in lines.items() if len(hits) == 1}


def sound_line(cue, seg: Segment, ann: SegmentAnnotation | None, inferred, evidence=None):
    lines = performance_sentences(seg, ann) or [seg]
    index = cue.at_sentence if "at_sentence" in cue.model_fields_set else None
    if evidence is not None:
        if not any(c.isalnum() for c in evidence):
            return None
        hits = [i for i, line in enumerate(lines) if evidence in line.text]
        if index is not None:
            return index if index in hits else None
        return hits[0] if len(hits) == 1 else None
    # Older replies omitted the sentence. Never default a multi-line segment to its start.
    if index is None:
        index = inferred.get((seg.id, cue.tag), 0 if len(lines) == 1 else None)
    return index if index is not None and index < len(lines) else None


class SoundBudget:
    def __init__(self):
        self.line = 0
        self.recent: deque[tuple[int, str]] = deque(maxlen=2)

    def select(
        self,
        scene: SceneDirection,
        plan: ScenePlan,
        segments: Sequence[Segment],
        annotations: dict[str, SegmentAnnotation],
        tags: set[str],
    ) -> list[DirectedSfxIntent]:
        if plan.timeline != "present":
            self.recent.clear()
            return []
        if not scene.sfx and not self.recent:
            return []
        paired = defaultdict(set)
        for fx in scene.effects:
            paired[fx.at_segment].update(EFFECT_SOUNDS.get(fx.effect, (fx.effect,)))
        candidates = defaultdict(list)
        for cue in scene.sfx:
            if cue.tag in tags:
                candidates[cue.at_segment].append(cue)
        kept = []
        seams = quote_seams(segments, annotations)
        inside = inside_parentheses(segments)
        previous = None
        for seg in segments:
            ann = annotations.get(seg.id)
            narrated = ann.block_type == "narration" if ann else seg.kind == "narration"
            positions = []
            for line in performance_sentences(seg, ann) or [seg]:
                edge = line.char_start
                if not (
                    narrated
                    and previous
                    and previous.char_end == edge
                    and (
                        edge in inside
                        or (edge in seams and continues_sentence(previous.text, line.text))
                    )
                ):
                    self.line += 1
                previous = line if narrated else None
                positions.append(self.line)
            if seg.id not in candidates or seg.kind != "narration":
                continue
            if ann and (
                ann.block_type != "narration"
                or ann.speaker_basis in REPORTED
                or ann.evidence == "quoted_mention"
                or ann.needs_review
                or ann.edited_text is not None
                or ann.presentation == "condensed"
            ):
                continue
            for cue in sorted(
                candidates[seg.id], key=lambda c: (c.at_sentence, c.tag not in paired[seg.id])
            ):
                if cue.at_sentence >= len(positions):
                    continue
                pos = positions[cue.at_sentence]
                # A reading page can join three lines. Leave extra air for repeats and runs.
                if any(pos - at < (6 if tag == cue.tag else 3) for at, tag in self.recent):
                    continue
                if len(self.recent) == 2 and pos - self.recent[0][0] < 10:
                    continue
                kept.append(cue)
                self.recent.append((pos, cue.tag))
        return kept


def pace_foley(document, plans, annotations, directions, vocab) -> None:
    """Recheck retained directions against effective S4 edits and adjacent scenes."""
    by_key = {d.scene_key: d for d in directions.scenes}
    by_seg = {a.segment_id: a for a in annotations.annotations}
    grouped = group_segments(document.segments)
    order = {p.id: i for i, p in enumerate(document.paragraphs)}
    chapter = None
    budget = SoundBudget()
    for plan in plans:
        if chapter != plan.chapter_id or plan.continuity in ("time_jump", "timeline_shift"):
            budget.recent.clear()
        chapter = plan.chapter_id
        scene = by_key.get(plan.scene_key)
        if scene is None:
            continue
        span = document.paragraphs[order[plan.start_paragraph] : order[plan.end_paragraph] + 1]
        segments = [s for p in span for s in grouped.get(p.id, ())]
        scene.sfx = budget.select(scene, plan, segments, by_seg, vocab.sfx_tags)
