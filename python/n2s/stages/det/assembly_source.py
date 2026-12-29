"""Index the manuscript, annotations and cast for scene compilation."""

from dataclasses import dataclass

from n2s.core.models_internal import (
    DirectedCgIntent,
    EntityCharacter,
    EntityTable,
    Issue,
    SceneAnnotationsDocument,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    Segment,
    SegmentAnnotation,
    SourceDocument,
    StagedScenePlan,
    StagedScenesDocument,
)
from n2s.core.stage_adaptation import AdaptationMode
from n2s.core.stage_state import StageSnapshot
from n2s.core.vocab import Vocab
from n2s.stages.identity import before_name_reveal, label_visible

_NON_CAST = {"char_unknown", "char_crowd", "char_narrator"}


@dataclass
class AssemblySource:
    document: SourceDocument
    entities: EntityTable
    para_index: dict[str, int]
    seg_index: dict[str, int]
    segments_by_para: dict[str, list[Segment]]
    ann_by_seg: dict[str, SegmentAnnotation]
    char_by_id: dict[str, EntityCharacter]
    known_char_names: list[str]
    redirects: dict[str, str]
    reveal_segments: set[str | None]
    title_names: dict[str, EntityCharacter | None]

    def before_reveal(self, char: EntityCharacter, seg_id: str) -> bool:
        if seg_id not in self.seg_index:
            return False
        return before_name_reveal(
            char, self.document.segments[self.seg_index[seg_id]], self.seg_index, self.para_index
        )

    def public_title(self, title: str, seg_id: str) -> str:
        # Resolve overlapping names once, including public names containing a hidden short form.
        names = [name for name in self.title_names if name in title]
        if not names or seg_id not in self.seg_index:
            return title
        seg = self.document.segments[self.seg_index[seg_id]]
        parts = []
        while title:
            name = next((n for n in names if title.startswith(n)), title[0])
            char = self.title_names.get(name)
            title = title[len(name) :]
            if char and (self.before_reveal(char, seg_id) or char.first_named_segment_id == seg_id):
                label = char.default_anonymous_label
                name = (
                    label
                    if label
                    and label != char.display_name
                    and label_visible(self.document, seg, label, prior_only=True)
                    else "？？？"
                )
            parts.append(name)
        return "".join(parts)

    def public_cgs(
        self,
        plan: ScenePlan,
        images: list[DirectedCgIntent],
        staged: StagedScenePlan,
        segments: list[Segment],
    ) -> list[DirectedCgIntent]:
        """Resolve the cast before the anchored text, including shows after an earlier reveal."""
        if not images:
            return []
        pending = {cg.at_segment: cg for cg in images}
        stage = StageSnapshot()
        result = []
        for cmd in staged.initial_commands:
            stage.apply_command(cmd, set())
        for seg in segments:
            for cmd in staged.commands_by_segment.get(seg.id, ()):
                stage.apply_command(cmd, set())
            if cg := pending.pop(seg.id, None):
                result.append(self._public_cg(plan, cg, stage))
                if not pending:
                    break
            for _, commands in sorted(staged.commands_by_sentence.get(seg.id, {}).items()):
                for cmd in commands:
                    stage.apply_command(cmd, set())
            for cmd in staged.commands_after_segment.get(seg.id, ()):
                stage.apply_command(cmd, set())
        return result

    def _public_cg(
        self, plan: ScenePlan, cg: DirectedCgIntent, stage: StageSnapshot
    ) -> DirectedCgIntent:
        sid = cg.at_segment
        ann = self.ann_by_seg.get(sid)
        visible = {
            self.redirects.get(cid, cid)
            for cid, state in stage.on_stage.items()
            if state.visible and not state.anonymous
        }
        if ann and ann.presence in ("offscreen", "silhouette"):
            visible.difference_update(self.redirects.get(c, c) for c in (ann.actor, ann.speaker))
        cast = []
        for cid in dict.fromkeys(self.redirects.get(c, c) for c in cg.characters):
            person = self.char_by_id.get(cid)
            if not person or cid not in visible or cid in _NON_CAST:
                continue
            if self.before_reveal(person, sid) or person.first_named_segment_id == sid:
                continue
            if person.default_anonymous_label not in (None, "", person.display_name) and (
                person.first_named_segment_id not in self.seg_index
                and person.first_named_paragraph not in self.para_index
            ):
                continue
            cast.append(cid)
            if len(cast) == 4:
                break

        # Composition is shared across outfit edits. Only the current cast supplies clothing.
        excluded = set()
        for c in self.entities.characters:
            if c.id not in cast and c.id not in _NON_CAST and not c.is_narrator:
                excluded.update((c.id, c.display_name))
                excluded.update(name for name in c.aliases if name != c.default_anonymous_label)
            excluded.update(
                v.removeprefix("outfit_") for v in c.variants if v.startswith("outfit_")
            )
            excluded.update(
                detail for detail in c.variant_prompts.values() if detail != c.display_name
            )
        excluded.discard("")
        title = self.public_title(cg.title, sid)
        if any(name in title for name in excluded):
            title = "高潮定格"
        hint = cg.prompt_hint
        if any(name in hint for name in excluded):
            hint = f"{title}（{plan.time_of_day}/{plan.weather}）"
        return cg.model_copy(update={"characters": cast, "title": title, "prompt_hint": hint})

    def anonymous_name(self, char: EntityCharacter, seg: Segment, override: str | None) -> str:
        if override and override != char.display_name:
            return override
        fallback = char.default_anonymous_label
        if fallback == char.display_name or (
            fallback and not label_visible(self.document, seg, fallback)
        ):
            fallback = None
        return (
            next(
                (
                    cue.mention_text
                    for cue in seg.attribution_cues
                    if cue.mention_text
                    and cue.mention_source != "pronoun"
                    and cue.mention_text != char.display_name
                    and not any(
                        other.id != char.id
                        and cue.mention_text in (other.display_name, *other.aliases)
                        for other in self.entities.characters
                    )
                ),
                None,
            )
            or fallback
            or "？？？"
        )

    def annotation(self, s: Segment) -> SegmentAnnotation:
        return self.ann_by_seg.get(s.id) or SegmentAnnotation(
            segment_id=s.id,
            block_type="dialogue" if s.kind == "quote" else "narration",
            speaker="char_unknown" if s.kind == "quote" else None,
        )


def index_source(
    document: SourceDocument, entities: EntityTable, annotations_doc: SceneAnnotationsDocument
) -> AssemblySource:
    para_index = {p.id: i for i, p in enumerate(document.paragraphs)}
    seg_index = {s.id: i for i, s in enumerate(document.segments)}
    segments_by_para: dict[str, list[Segment]] = {}
    for segment in document.segments:
        segments_by_para.setdefault(segment.paragraph_id, []).append(segment)
    ann_by_seg: dict[str, SegmentAnnotation] = {
        a.segment_id: a for a in annotations_doc.annotations
    }
    char_by_id = {c.id: c for c in entities.characters}
    known_char_names = list(
        {
            *(
                n
                for c in entities.characters
                for n in (c.display_name, *c.aliases)
                if n and not c.is_narrator
            ),
            *(
                cue.mention_text
                for seg in document.segments
                for cue in seg.attribution_cues
                if cue.mention_text and cue.mention_source != "pronoun"
            ),
        }
    )
    redirects = entities.id_redirects
    reveal_segments = {c.first_named_segment_id for c in entities.characters}
    # A first mention alone does not imply an anonymous entrance.
    concealed = {
        cid
        for row in annotations_doc.annotations
        for cid in (row.speaker, row.actor)
        if (c := char_by_id.get(cid))
        and c.first_named_segment_id in seg_index
        and seg_index.get(row.segment_id, len(seg_index)) <= seg_index[c.first_named_segment_id]
        and (row.segment_id != c.first_named_segment_id or row.speaker == cid)
    }
    names = {}
    for c in entities.characters:
        if c.is_narrator or not c.display_name:
            continue
        hidden = c.id in concealed or c.default_anonymous_label not in (None, "", c.display_name)
        for name in (c.display_name, *c.aliases):
            if name and name in c.display_name and (name == c.display_name or len(name) > 1):
                names[name] = c if hidden and name not in names else None
    return AssemblySource(
        document=document,
        entities=entities,
        para_index=para_index,
        seg_index=seg_index,
        segments_by_para=segments_by_para,
        ann_by_seg=ann_by_seg,
        char_by_id=char_by_id,
        known_char_names=known_char_names,
        redirects=redirects,
        reveal_segments=reveal_segments,
        title_names=dict(sorted(names.items(), key=lambda item: -len(item[0]))),
    )


def bind_event_cgs(
    document: SourceDocument,
    entities: EntityTable,
    plans: ScenePlanDocument,
    annotations: SceneAnnotationsDocument,
    direction: SceneDirectionDocument,
    staging: StagedScenesDocument,
) -> None:
    if not any(d.event_cgs for d in direction.scenes):
        return
    story = index_source(document, entities, annotations)
    stages = {s.scene_key: s for s in staging.scenes}
    by_key = {p.scene_key: p for p in plans.scenes}
    for d in direction.scenes:
        if not d.event_cgs:
            continue
        plan = by_key.get(d.scene_key)
        if plan is None:
            d.event_cgs = []
            continue
        start = story.para_index[plan.start_paragraph]
        end = story.para_index[plan.end_paragraph]
        segments = [
            s
            for p in document.paragraphs[start : end + 1]
            for s in story.segments_by_para.get(p.id, ())
        ]
        staged = stages.get(d.scene_key) or StagedScenePlan(scene_key=d.scene_key)
        d.event_cgs = story.public_cgs(plan, d.event_cgs, staged, segments)


@dataclass
class SceneOptions:
    effective_adaptation: AdaptationMode
    sentence_max_chars: int
    chapter_ids: set[str] | None
    selected_scene_ids: set[str]
    cumulative: bool
    issues: list[Issue] | None
    vocab: Vocab


def _unique_block_id(base_id: str, used: set[str]) -> str:
    candidate = base_id
    suffix = 2
    while candidate in used:
        candidate = f"{base_id}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _remap_char(cid: str | None, redirects: dict[str, str]) -> str | None:
    if not cid:
        return cid
    return redirects.get(cid, cid)
