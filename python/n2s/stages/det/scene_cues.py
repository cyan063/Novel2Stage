"""Index direction cues by anchor, including choices available in the selected chapters."""

from n2s.core.models_internal import (
    DirectedCgIntent,
    DirectedChoiceIntent,
    DirectedEffectIntent,
    DirectedItemPopupIntent,
    DirectedMusicCue,
    DirectedPerformance,
    DirectedSfxIntent,
    Issue,
    SceneDirection,
    ScenePlan,
    Segment,
)
from n2s.stages.det.assembly_source import AssemblySource, SceneOptions, _remap_char
from n2s.stages.det.reading import source_beat_spans


class SceneCues:
    def __init__(
        self,
        story: AssemblySource,
        options: SceneOptions,
        plan: ScenePlan,
        sc_dir: SceneDirection,
        scene_segments: list[Segment],
    ) -> None:
        self.entry_timings = {
            (e.at_segment, e.at_sentence, _remap_char(e.actor, story.redirects)): e
            for e in sc_dir.entrances
        }
        self.entry_sources = {s.id: s for s in scene_segments} if self.entry_timings else {}
        # A cited word belongs to its surrounding sentence, even if an automatic
        # emphasis cue addresses its separate quotation-analysis segment.
        reading_beats = [
            beat
            for beat in sc_dir.beats
            if (entry := story.ann_by_seg.get(beat.at_segment)) is None
            or entry.evidence != "quoted_mention"
        ]
        self.beat_spans = source_beat_spans(scene_segments, reading_beats, story.ann_by_seg)
        self.performances: dict[str, list[DirectedPerformance]] = {}
        for perf in sc_dir.performances:
            actor = _remap_char(perf.actor, story.redirects) or perf.actor
            self.performances.setdefault(perf.at_segment, []).append(
                perf.model_copy(update={"actor": actor})
            )
        self.accents_by_seg: dict[str, list[tuple[int, int]]] = {}
        self.center_spans: list[tuple[int, int]] = []
        self.pause_beats: dict[tuple[str, int], float] = {}
        for start, (end, beat) in self.beat_spans.items():
            if beat.kind in ("accent", "center"):
                self.accents_by_seg.setdefault(beat.at_segment, []).append((start, end))
            if beat.kind == "center":
                self.center_spans.append((start, end))
            if beat.pause_sec is not None and beat.pause_sec > 0:
                self.pause_beats[(beat.at_segment, beat.at_sentence)] = round(beat.pause_sec, 2)
        self.music_by_seg: dict[str, dict[int, DirectedMusicCue]] = {}
        for cue in sc_dir.music_cues:
            if cue.action == "stop" or cue.tag in options.vocab.music_tags:
                self.music_by_seg.setdefault(cue.at_segment, {})[cue.at_sentence] = cue
        self.sfx_by_seg: dict[str, list[DirectedSfxIntent]] = {}
        for sfx_item in sc_dir.sfx:
            self.sfx_by_seg.setdefault(sfx_item.at_segment, []).append(sfx_item)

        self.effects_by_seg: dict[str, list[DirectedEffectIntent]] = {}
        for eff_item in sc_dir.effects:
            if eff_item.at_segment is not None:
                self.effects_by_seg.setdefault(eff_item.at_segment, []).append(eff_item)

        self.items_by_seg: dict[str, list[DirectedItemPopupIntent]] = {}
        for item_p in sc_dir.item_popups:
            self.items_by_seg.setdefault(item_p.at_segment, []).append(item_p)

        self.cgs_by_seg: dict[str, list[DirectedCgIntent]] = {}
        for cg_p in sc_dir.event_cgs:
            self.cgs_by_seg.setdefault(cg_p.at_segment, []).append(cg_p)
        self.choices_by_seg: dict[str, list[DirectedChoiceIntent]] = {}
        for choice_item in sc_dir.choices:
            if options.chapter_ids is not None:
                retained = [
                    option
                    for option in choice_item.options
                    if option.to is None or option.to in options.selected_scene_ids
                ]
                if len(retained) != len(choice_item.options):
                    if options.issues is not None:
                        options.issues.append(
                            Issue(
                                level="warning",
                                code=(
                                    "CHOICE_OUTSIDE_SELECTION"
                                    if options.cumulative
                                    else "PREVIEW_CHOICE_OUTSIDE_SCOPE"
                                ),
                                message=f"本次组装省略了无法定位到当前范围内场景的选项（{choice_item.id}）",
                                location=choice_item.at_segment,
                            )
                        )
                    if not retained:
                        continue
                    choice_item = choice_item.model_copy(update={"options": retained})
            self.choices_by_seg.setdefault(choice_item.at_segment, []).append(choice_item)
