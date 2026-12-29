"""Limit repeated item popups and select climax images across a chapter."""

import math
from collections import defaultdict
from collections.abc import Iterator

from n2s.core.models_internal import (
    DirectedCgIntent,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    Segment,
    SegmentAnnotation,
)
from n2s.stages.ai.direction_rules import _score_climax_segment
from n2s.stages.ai.quote_roles import REPORTED


def _pace_chapters(
    scene_plans,
    para_index,
    document,
    by_paragraph,
    directed_list,
    only_scenes,
    ann_by_seg,
    *,
    previous: SceneDirectionDocument | None = None,
    reviewed_images: set[str] | None = None,
) -> None:
    def retained(direction):
        return only_scenes is not None and direction.scene_key not in only_scenes

    old_scenes = previous.scenes if previous else []
    old_cgs = {cg.at_segment: cg.cg_id for d in old_scenes for cg in d.event_cgs}
    reserved_ids = set(old_cgs.values())
    old_items = {(ip.at_segment, ip.label): ip.item_id for d in old_scenes for ip in d.item_popups}
    used_ids = {cg.cg_id for d in directed_list if retained(d) for cg in d.event_cgs}
    plans_by_key = {p.scene_key: p for p in scene_plans.scenes}
    segs_by_scene: dict[str, list[Segment]] = {}
    dirs_by_chapter: dict[str, list[SceneDirection]] = defaultdict(list)
    for d in sorted(
        directed_list, key=lambda d: para_index[plans_by_key[d.scene_key].start_paragraph]
    ):
        plan = plans_by_key[d.scene_key]
        start, end = para_index[plan.start_paragraph], para_index[plan.end_paragraph]
        segs_by_scene[d.scene_key] = [
            s
            for p in document.paragraphs[start : end + 1]
            if not p.is_heading
            for s in by_paragraph[p.id]
        ]
        dirs_by_chapter[plan.chapter_id].append(d)

    # Each cumulative prefix must still fit after inserting a chapter before retained ones.
    lengths = {}
    allowance = {}
    total_chars = reserved = 0
    for chapter, directions in dirs_by_chapter.items():
        lengths[chapter] = sum(len(s.text) for d in directions for s in segs_by_scene[d.scene_key])
        total_chars += lengths[chapter]
        reserved += sum(len(d.item_popups) for d in directions if retained(d))
        allowance[chapter] = math.ceil(total_chars * 3 / 10000) - reserved
    remaining = math.inf
    for chapter in reversed(allowance):
        remaining = allowance[chapter] = min(remaining, allowance[chapter])

    new_items = 0
    for chap_id, chap_dirs in dirs_by_chapter.items():
        fresh = [d for d in chap_dirs if not retained(d)]
        if not fresh:
            continue
        kept = [ip for d in chap_dirs if retained(d) for ip in d.item_popups]
        item_budget = min(2 - len(kept), allowance[chap_id] - new_items)
        seen_ids = {ip.item_id for ip in kept}
        seen_labels = {ip.label for ip in kept}
        for d in fresh:
            items, d.item_popups = d.item_popups, []
            anchors = {s.id for s in segs_by_scene[d.scene_key]}
            for ip in items:
                if item_budget <= 0:
                    break
                item_id = old_items.get((ip.at_segment, ip.label), ip.item_id)
                if ip.at_segment not in anchors or item_id in seen_ids or ip.label in seen_labels:
                    continue
                seen_ids.add(item_id)
                seen_labels.add(ip.label)
                d.item_popups.append(ip.model_copy(update={"item_id": item_id}))
                item_budget -= 1
                new_items += 1

        budget = min(6, math.ceil(lengths[chap_id] / 10000))
        budget -= sum(len(d.event_cgs) for d in chap_dirs if retained(d))
        opening = next((s.id for d in chap_dirs for s in segs_by_scene[d.scene_key]), None)
        candidates = []
        for d in fresh:
            plan = plans_by_key[d.scene_key]
            for score, index, cg in _cg_candidates(
                d, plan, segs_by_scene[d.scene_key], ann_by_seg, opening, reviewed_images
            ):
                candidates.append((score, d, index, cg))
            d.event_cgs = []
        chosen = defaultdict(list)
        for _, d, index, cg in sorted(candidates, key=lambda row: -row[0]):
            if budget <= 0:
                break
            if any(abs(index - other) < 8 for other in chosen[d.scene_key]):
                continue
            # An existing unlock owns its ID even when a new nomination ranks ahead of it.
            cg_id = old_cgs.get(cg.at_segment)
            if not cg_id or cg_id in used_ids:
                cg_id = f"{chap_id}_climax_{cg.at_segment.replace('.', '_')}"
                while cg_id in reserved_ids or cg_id in used_ids:
                    cg_id += "_"
            used_ids.add(cg_id)
            chosen[d.scene_key].append(index)
            d.event_cgs.append(cg.model_copy(update={"cg_id": cg_id}))
            budget -= 1
        for d in fresh:
            positions = {s.id: i for i, s in enumerate(segs_by_scene[d.scene_key])}
            d.event_cgs.sort(key=lambda cg: positions[cg.at_segment])


def _cg_candidates(
    direction: SceneDirection,
    plan: ScenePlan,
    segments: list[Segment],
    annotations: dict[str, SegmentAnnotation],
    opening: str | None,
    reviewed: set[str] | None,
) -> Iterator[tuple[float, int, DirectedCgIntent]]:
    effects = {e.at_segment for e in direction.effects if e.action == "trigger"}
    emphasis = {b.at_segment for b in direction.beats if b.kind in ("accent", "center")}
    proposed = {cg.at_segment: cg for cg in direction.event_cgs}
    for index, seg in enumerate(segments):
        cg = proposed.get(seg.id)
        if cg is None and reviewed and seg.id in reviewed:
            continue
        ann = annotations.get(seg.id)
        if ann and (
            ann.block_type in ("title", "thought")
            or (seg.kind == "quote" and ann.block_type != "dialogue")
            or (ann.speaker_basis in REPORTED and ann.evidence != "override")
        ):
            continue
        score = _score_climax_segment(
            plan,
            seg,
            ann,
            seg.id in effects,
            opening=seg.id == opening,
            accented=seg.id in emphasis,
            nominated=cg is not None,
        )
        if score is None:
            continue
        if cg:
            score += min(2, len(set(cg.characters).intersection(plan.characters_present)))
        else:
            focus = [ann.speaker, ann.actor, ann.target] if ann else []
            cg = DirectedCgIntent(
                at_segment=seg.id,
                cg_id="",
                title=f"{plan.title} · 高潮定格"[:32],
                prompt_hint=f"{plan.time_of_day}/{plan.weather}，{seg.text.strip()[:80]}",
                characters=list(dict.fromkeys(c for c in [*focus, *plan.characters_present] if c)),
            )
        yield score, index, cg
