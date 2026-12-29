"""Select consecutive or cumulative chapters and address individual scenes."""

from n2s.core.ids import anchored_scene_id, scene_id
from n2s.core.models_internal import (
    ScenePlanDocument,
    SourceDocument,
)


def _chapter_source_view(
    document: SourceDocument, chapter_ids: list[str], *, consecutive: bool = True
) -> SourceDocument:
    selected = set(chapter_ids)
    indices = [i for i, chapter in enumerate(document.chapters) if chapter.id in selected]
    if not indices or len(indices) != len(selected):
        raise ValueError("The preview selection contains an unknown chapter")
    if consecutive and indices[-1] - indices[0] + 1 != len(indices):
        raise ValueError("A preview must contain consecutive chapters")
    chapters = [document.chapters[i] for i in indices]
    paragraph_ids = {pid for chapter in chapters for pid in chapter.paragraph_ids}
    return document.model_copy(
        update={
            "chapters": chapters,
            "paragraphs": [p for p in document.paragraphs if p.id in paragraph_ids],
            "segments": [s for s in document.segments if s.paragraph_id in paragraph_ids],
        }
    )


def _chapter_runs(document: SourceDocument, selected: set[str]) -> list[list[str]]:
    runs: list[list[str]] = []
    previous_selected = False
    for chapter in document.chapters:
        if chapter.id in selected:
            if not previous_selected:
                runs.append([])
            runs[-1].append(chapter.id)
        previous_selected = chapter.id in selected
    return runs


def _resolve_target_scenes(
    scenes_arg: list[str] | set[str] | None,
    scene_plans: ScenePlanDocument,
    document: SourceDocument,
    *,
    anchored: bool = False,
) -> tuple[set[str] | None, set[str] | None]:
    """将 ``--scene`` 参数解析为 ``(scene_keys, segment_ids)``。"""
    if not scenes_arg:
        return None, None
    requested = {item.strip() for raw in scenes_arg for item in raw.split(",") if item.strip()}
    if not requested:
        return None, None

    matched_keys: set[str] = set()
    addresses = []
    for idx, plan in enumerate(scene_plans.scenes, start=1):
        sc_id = anchored_scene_id(plan.start_paragraph) if anchored else scene_id(idx)
        addresses.append(f"{sc_id}({plan.scene_key})")
        if plan.scene_key in requested or sc_id in requested or plan.start_paragraph in requested:
            matched_keys.add(plan.scene_key)

    if not matched_keys:
        raise ValueError(
            f"Scene(s) {sorted(requested)} not found; available: {', '.join(addresses)}"
        )

    para_index = {p.id: i for i, p in enumerate(document.paragraphs)}
    target_pids: set[str] = set()
    for plan in scene_plans.scenes:
        if plan.scene_key in matched_keys:
            start_i = para_index.get(plan.start_paragraph, 0)
            end_i = para_index.get(plan.end_paragraph, len(document.paragraphs) - 1)
            for i in range(start_i, min(end_i + 1, len(document.paragraphs))):
                target_pids.add(document.paragraphs[i].id)

    target_seg_ids = {s.id for s in document.segments if s.paragraph_id in target_pids}
    return matched_keys, target_seg_ids
