"""Find original-text scene boundaries worth reviewing for an exploration window."""

import re
from itertools import pairwise
from typing import Any

from n2s.core.ids import sha256_text
from n2s.core.models_internal import ScenePlan, ScenePlanDocument, Segment, SourceDocument
from n2s.stages.ai.s3_scenes import forward_time_gap

_FREE_TIME = re.compile(
    r"(?:歇一晚|休息一晚|住一晚|各自休息|各自散去|各自安顿|自由活动|"
    r"暂且歇息|休整一[日天夜]|留宿|明[日天]再(?:走|出发|商议))"
)
_CONTINUOUS_ACTION = re.compile(r"^(?:话音未落|话还没说完|话未说完|紧接着|就在这时|旋即|随即)")


def exploration_candidates(
    plans: ScenePlanDocument, source: SourceDocument
) -> list[dict[str, Any]]:
    """Find story pauses, with the unchanged text on either side of the insertion."""
    indexes = {paragraph.id: index for index, paragraph in enumerate(source.paragraphs)}
    scene_by_paragraph: dict[str, ScenePlan] = {}
    for scene in plans.scenes:
        start = indexes.get(scene.start_paragraph)
        end = indexes.get(scene.end_paragraph)
        if start is not None and end is not None:
            for paragraph in source.paragraphs[start : end + 1]:
                scene_by_paragraph[paragraph.id] = scene
    first_segments: dict[str, Segment] = {}
    last_segments: dict[str, Segment] = {}
    for segment in source.segments:
        first_segments.setdefault(segment.paragraph_id, segment)
        last_segments[segment.paragraph_id] = segment

    candidates: list[dict[str, Any]] = []
    for left, right in pairwise(source.paragraphs):
        previous = scene_by_paragraph.get(left.id)
        following = scene_by_paragraph.get(right.id)
        anchor = last_segments.get(left.id)
        if (
            previous is None
            or following is None
            or previous.timeline != "present"
            or following.timeline != "present"
            or anchor is None
            or anchor.continues_from is not None
            or left.is_heading
        ):
            continue
        boundary = previous is not following and right.id == following.start_paragraph
        scene_jump = boundary and following.continuity == "time_jump"
        marker = None if right.is_heading else forward_time_gap(right.text)
        rest = _FREE_TIME.search(left.text[-160:]) if boundary else None
        if not scene_jump and marker is None and rest is None:
            continue
        next_line = right.text
        if right.is_heading:
            next_line = next(
                (
                    paragraph.text
                    for paragraph in source.paragraphs[
                        indexes[right.id] : indexes[following.end_paragraph] + 1
                    ]
                    if not paragraph.is_heading
                ),
                "",
            )
        next_segment = first_segments.get(right.id)
        if (
            not next_line
            or (next_segment is not None and next_segment.continues_from is not None)
            or _CONTINUOUS_ACTION.match(next_line.lstrip())
        ):
            continue
        reason = "分场标记了时间跳跃，可检查两段原文之间是否适合自由行动"
        if marker:
            reason = f"原文写到「{marker.group()}」，可检查这段时间是否适合自由行动"
        elif rest:
            reason = f"原文写到「{rest.group()}」，前一幕可能留出了自由行动时间"
        candidates.append(
            {
                "chapter_id": previous.chapter_id,
                "before_scene_key": previous.scene_key,
                "after_scene_key": following.scene_key,
                "after_segment_id": anchor.id,
                "before_location_id": previous.location_id,
                "after_location_id": following.location_id,
                "before_time_of_day": previous.time_of_day,
                "after_time_of_day": following.time_of_day,
                "reason": reason,
                "can_insert": boundary,
                "anchor_sha256": sha256_text(anchor.text),
                "next_paragraph_id": following.start_paragraph if boundary else right.id,
                "suggested_characters": previous.characters_present if previous.location_id else [],
                "before_text": left.text[-160:],
                "after_text": next_line[:160],
            }
        )
    return candidates
