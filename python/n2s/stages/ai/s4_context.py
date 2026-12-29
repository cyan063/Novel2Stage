"""S4 可读原文、重跑范围和窗口内角色索引。"""

from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import groupby

from n2s.core.models_internal import (
    Paragraph,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    Segment,
    SegmentAnnotation,
    SourceDocument,
)
from n2s.stages.ai.cast_refs import _CROWD_ALIASES as _CROWD_ALIASES
from n2s.stages.ai.cast_refs import _MAX_WINDOW_CANDIDATES as _MAX_WINDOW_CANDIDATES
from n2s.stages.ai.cast_refs import CharacterRefs as CharacterRefs


@dataclass
class S4Config:
    window_paragraphs: int = 6
    context_paragraphs: int = 2
    max_segment_chars: int = 400
    concurrency: int = 4
    review_threshold: float = 0.7
    prompt_version: str = "v5"
    known_names: list[str] = field(default_factory=list)
    speakers_only: bool = False
    on_speakers: Callable[[int, int], None] | None = None
    on_performance: Callable[[int, int], None] | None = None

    def __post_init__(self) -> None:
        if self.window_paragraphs < 1:
            raise ValueError("window_paragraphs must be positive")


@dataclass
class Window:
    """待标注段落、只读上下文与场景候选。"""

    paragraph_ids: list[str]
    context_ids: list[str] = field(default_factory=list)
    following_ids: list[str] = field(default_factory=list)
    scene: ScenePlan | None = None
    target_ids: frozenset[str] | None = None
    resume_context: str = ""


def build_windows(document: SourceDocument, cfg: S4Config) -> list[Window]:
    """Use the same chapter boundaries and output budget as workspace builds."""
    return workspace_windows(document, cfg, {}, None)


def _window_ranges(paragraphs, counts, quotes, start, limit, size):
    """Six is the normal prose window. Pack short exchanges up to a bounded output."""
    while start < limit:
        end = min(start + size, limit)
        if size == 6 and end < limit:
            chars = sum(len(p.text) for p in paragraphs[start:end])
            segments = sum(counts.get(p.id, 0) for p in paragraphs[start:end])
            dialogue = sum(p.id in quotes for p in paragraphs[start:end])
            while end < min(start + 18, limit) and dialogue * 2 >= end - start:
                p = paragraphs[end]
                chars += len(p.text)
                segments += counts.get(p.id, 0)
                if chars > 760 or segments > 30 or len(p.text) > 160:
                    break
                dialogue += p.id in quotes
                end += 1
        yield start, end
        start = end


def _scenes_by_paragraph(
    document: SourceDocument, scene_plans: ScenePlanDocument | None
) -> dict[str, ScenePlan]:
    if scene_plans is None:
        return {}
    order = {paragraph.id: idx for idx, paragraph in enumerate(document.paragraphs)}
    scenes: dict[str, ScenePlan] = {}
    for scene in scene_plans.scenes:
        start = order.get(scene.start_paragraph)
        end = order.get(scene.end_paragraph)
        if start is not None and end is not None:
            for paragraph in document.paragraphs[start : end + 1]:
                scenes[paragraph.id] = scene
    return scenes


def workspace_windows(
    document: SourceDocument,
    cfg: S4Config,
    scenes: dict[str, ScenePlan],
    only_segment_ids: set[str] | None,
) -> list[Window]:
    targets: dict[str, set[str]] = {}
    if only_segment_ids is not None:
        for segment in document.segments:
            if segment.id in only_segment_ids:
                targets.setdefault(segment.paragraph_id, set()).add(segment.id)

    def scene_scope(paragraph: Paragraph) -> tuple[str | None, str | None]:
        scene = scenes.get(paragraph.id)
        return paragraph.chapter_id, scene.scene_key if scene else None

    windows: list[Window] = []
    context = max(0, cfg.context_paragraphs)
    counts: dict[str, int] = {}
    quotes = set()
    for segment in document.segments:
        pid = segment.paragraph_id
        counts[pid] = counts.get(pid, 0) + 1
        if segment.kind == "quote":
            quotes.add(pid)
    last_present = None
    for _, group in groupby(document.paragraphs, key=scene_scope):
        paragraphs_in_scene = list(group)
        ids = [paragraph.id for paragraph in paragraphs_in_scene]
        scene = scenes.get(ids[0])
        resume = ""
        if scene and scene.timeline == "present":
            if (
                context
                and last_present
                and scene.continuity == "timeline_shift"
                and scene.chapter_id == last_present.chapter_id
                and scene.location_id
                and scene.location_id == scenes[last_present.id].location_id
            ):
                resume = (
                    f"切走前的原文：{last_present.text[: cfg.max_segment_chars]}\n"
                    f"回到同一地点，当前镜头提示：{scene.title}。"
                    "分场记录的现场人物（仅供参考）："
                    f"{'、'.join(scene.characters_present) or '未注明'}。"
                    "核对对话媒介是否延续，区分现场与远端发言人。"
                )
            last_present = paragraphs_in_scene[0]
        selected = (
            range(len(ids))
            if only_segment_ids is None
            else (pos for pos, pid in enumerate(ids) if pid in targets)
        )
        # Consecutive positions have the same position minus selection index.
        for _, run in groupby(enumerate(selected), key=lambda pair: pair[1] - pair[0]):
            positions = [pos for _, pos in run]
            for start, end in _window_ranges(
                paragraphs_in_scene,
                counts,
                quotes,
                positions[0],
                positions[-1] + 1,
                cfg.window_paragraphs,
            ):
                paragraphs = ids[start:end]
                windows.append(
                    Window(
                        paragraph_ids=paragraphs,
                        context_ids=ids[max(0, start - context) : start],
                        following_ids=ids[end : end + context],
                        scene=scene,
                        resume_context=resume,
                        target_ids=(
                            frozenset(sid for pid in paragraphs for sid in targets[pid])
                            if only_segment_ids is not None
                            else None
                        ),
                    )
                )
    return windows


def group_segments(segments: list[Segment]) -> dict[str, list[Segment]]:
    grouped: dict[str, list[Segment]] = {}
    for segment in segments:
        grouped.setdefault(segment.paragraph_id, []).append(segment)
    return grouped


def performance_batches(document, cfg, grouped, scenes, refs, targets):
    """同场碎镜头共用一次请求，各自校验原窗口中的候选和证据。"""
    windows = workspace_windows(document, cfg, scenes or {}, targets)
    if refs is None:
        return [(window, None) for window in windows], {}
    paragraphs = {p.id: p for p in document.paragraphs}
    batches = []
    evidence = {}
    for window in windows:
        rows, ambiguous = refs.candidates(grouped, window, cfg.max_segment_chars)
        ids = frozenset(row["id"] for row in rows)
        source = tuple(
            segment.text[: cfg.max_segment_chars]
            for pid in (*window.context_ids, *window.paragraph_ids, *window.following_ids)
            for segment in grouped.get(pid, [])
        ) + tuple(row["prior_text"] for row in rows if row["prior_text"])
        for pid in window.paragraph_ids:
            for segment in grouped.get(pid, []):
                evidence[segment.id] = ids, source

        if batches and window.scene and window.scene.continuity == "continuous":
            previous, (cast, names) = batches[-1]
            left = paragraphs[previous.paragraph_ids[-1]]
            right = paragraphs[window.paragraph_ids[0]]
            a, b = previous.scene, window.scene
            combined = previous.paragraph_ids + window.paragraph_ids
            known = {row["id"] for row in cast}
            if (
                a
                and a.scene_key != b.scene_key
                and left.chapter_id == right.chapter_id
                and a.location_id == b.location_id
                and a.timeline == b.timeline
                and not document.text[left.char_end : right.char_start].strip()
                and len(combined) <= cfg.window_paragraphs
                and sum(len(grouped.get(pid, [])) for pid in combined) <= 30
                and sum(len(paragraphs[pid].text) for pid in combined) <= 760
                and len(known | ids) <= _MAX_WINDOW_CANDIDATES
            ):
                previous.paragraph_ids = combined
                previous.following_ids = window.following_ids
                previous.scene = b
                if previous.target_ids is not None:
                    previous.target_ids |= window.target_ids
                cast.extend(row for row in rows if row["id"] not in known)
                names.extend(name for name in ambiguous if name not in names)
                continue
        batches.append((window, (rows, ambiguous)))
    return batches, evidence


@dataclass(frozen=True)
class AnnotationScope:
    """上下文可以只读。只请求需重跑且要输出的片段，未重跑的旧标注按原值保留。"""

    document: SourceDocument
    grouped: dict[str, list[Segment]]
    scenes: dict[str, ScenePlan]
    original_order: dict[str, int]
    targets: set[str] | None
    output_ids: set[str] | None
    previous: dict[str, SegmentAnnotation]
    scoped: bool
    chapter_context: bool

    def requested(self, sid: str) -> bool:
        return self.targets is None or sid in self.targets


def annotation_scope(
    document: SourceDocument,
    scene_plans: ScenePlanDocument | None,
    readable_paragraph_ids: set[str] | None,
    only_segment_ids: set[str] | None,
    output_segment_ids: set[str] | None,
    previous: SceneAnnotationsDocument | None,
) -> AnnotationScope:
    # Preserve gaps in the original order. Filtering must not join disjoint selections.
    original_order = {p.id: i for i, p in enumerate(document.paragraphs)}
    if readable_paragraph_ids is not None:
        visible = [s for s in document.segments if s.paragraph_id in readable_paragraph_ids]
        visible_ids = {s.id for s in visible}
        for i, s in enumerate(visible):
            cues = [
                cue
                for cue in s.attribution_cues
                if cue.narration_segment_id is None or cue.narration_segment_id in visible_ids
            ]
            parent = s.continues_from if s.continues_from in visible_ids else None
            if len(cues) != len(s.attribution_cues) or parent != s.continues_from:
                visible[i] = s.model_copy(
                    update={"attribution_cues": cues, "continues_from": parent}
                )
        document = document.model_copy(
            update={
                "paragraphs": [p for p in document.paragraphs if p.id in readable_paragraph_ids],
                "segments": visible,
            }
        )

    targets = only_segment_ids
    if output_segment_ids is not None:
        targets = output_segment_ids if targets is None else targets & output_segment_ids
    return AnnotationScope(
        document=document,
        grouped=group_segments(document.segments),
        scenes=_scenes_by_paragraph(document, scene_plans),
        original_order=original_order,
        targets=targets,
        output_ids=output_segment_ids,
        previous={a.segment_id: a for a in previous.annotations} if previous else {},
        scoped=scene_plans is not None or targets is not None,
        chapter_context=readable_paragraph_ids is not None or only_segment_ids is None,
    )
