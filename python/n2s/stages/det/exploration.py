"""Compile confirmed exploration windows using ordinary StoryPackage scenes and choices."""

from n2s.core.exploration_map import ExplorationPlan, exploration_id, visit_link_errors
from n2s.core.ids import block_id, sha256_text
from n2s.core.models import (
    ChoiceBlock,
    ChoiceOption,
    CommandBlock,
    DialogueBlock,
    Scene,
    SceneEdge,
    SourceRef,
    SourceSpan,
    TransitionSpec,
)
from n2s.core.models_internal import EntityTable, Issue, Segment
from n2s.core.scene_lighting import TIME_CUE


def attach_exploration(
    plan: ExplorationPlan,
    scenes: dict[str, Scene],
    segments: dict[str, Segment],
    entities: EntityTable,
    issues: list[Issue] | None,
) -> None:
    if not plan.windows:
        return
    starts = {scene.source_span.from_: scene for scene in scenes.values()}
    ends = {scene.source_span.to: scene for scene in scenes.values()}
    locations = {location.id for location in entities.locations}
    characters = {
        char.id
        for char in entities.characters
        if not char.is_narrator and char.id not in {"char_unknown", "char_crowd"}
    }
    order = {segment_id: index for index, segment_id in enumerate(segments)}
    last_segments = {segment.paragraph_id: segment.id for segment in segments.values()}
    reveals = {char.id: char.first_named_segment_id for char in entities.characters}
    backgrounds = {}
    for scene in scenes.values():
        for block in scene.blocks:
            if isinstance(block, CommandBlock) and block.command == "background" and block.asset:
                backgrounds.setdefault((scene.location_id, scene.time_of_day), block.asset)
                backgrounds.setdefault((scene.location_id, None), block.asset)
                break

    windows = []
    for window in plan.windows:
        anchor = segments.get(window.after_segment_id)
        following = starts.get(window.next_paragraph_id)
        previous = ends.get(anchor.paragraph_id) if anchor else None
        # Chapter previews may omit either side of the window.
        if anchor is None or previous is None or following is None:
            continue
        if (
            sha256_text(anchor.text) != window.anchor_sha256
            or last_segments[anchor.paragraph_id] != anchor.id
            or previous.timeline != "present"
            or following.timeline != "present"
            or not any(edge.to == following.id and not edge.condition for edge in previous.next)
        ):
            if issues is not None:
                issues.append(
                    Issue(
                        level="warning",
                        code="EXPLORATION_ANCHOR_CHANGED",
                        message="探索入口的原文或接回场景已变化，请在分镜中重新确认。",
                        location=window.after_segment_id,
                    )
                )
            continue

        available = []
        for visit in window.visits:
            character = entities.id_redirects.get(visit.character_id, visit.character_id)
            reveal = reveals.get(character)
            if (
                visit.location_id in locations
                and character in characters
                and (not reveal or (reveal in order and order[reveal] <= order[anchor.id]))
            ):
                available.append(visit)
            elif issues is not None:
                issues.append(
                    Issue(
                        level="warning",
                        code="EXPLORATION_VISIT_UNAVAILABLE",
                        message=f"探索事件的地点或人物在此处不可用（{visit.character_id}）。",
                        location=anchor.id,
                    )
                )
        if available:
            windows.append(
                (window.model_copy(update={"visits": available}), anchor, previous, following)
            )

    errors = visit_link_errors([row[0] for row in windows], order, entities.id_redirects)
    for window, anchor, previous, following in windows:
        key = exploration_id(anchor.id)
        map_id = f"sc_{key}"
        exit_id = f"{key}_continue"
        ref = SourceRef(
            segment=anchor.id,
            char_start=anchor.char_start,
            char_end=anchor.char_end,
            match="derived",
        )
        span = SourceSpan(**{"from": anchor.paragraph_id, "to": anchor.paragraph_id})
        period = previous.time_of_day
        for block in previous.blocks:
            cue = getattr(block, "extensions", {}).get(TIME_CUE)
            if cue and any(
                order.get(ref.segment, len(order)) <= order[anchor.id]
                for ref in getattr(block, "source_refs", [])
            ):
                period = cue
        options = []
        flags = {}
        prerequisites: set[str] = set()
        has_open_visit = False
        local_ids = {visit.option_id(anchor.id, entities.id_redirects) for visit in window.visits}
        for visit in window.visits:
            character = entities.id_redirects.get(visit.character_id, visit.character_id)
            flag = visit.option_id(anchor.id, entities.id_redirects)
            if flag in errors:
                if issues is not None:
                    issues.append(
                        Issue(
                            level="warning",
                            code="EXPLORATION_VISIT_LINK",
                            message=f"{visit.label or flag}：{errors[flag]}",
                            location=anchor.id,
                        )
                    )
                continue
            visit_id = "sc_explore_" + flag.removeprefix("explore_")
            flags[flag] = False
            condition = f"!{flag}"
            if visit.after_visit:
                parent = visit.after_visit
                if parent not in local_ids:
                    parent = f"seen_{parent}"
                    prerequisites.add(parent)
                condition += f" && {parent}"
            else:
                has_open_visit = True
            variant = previous.character_variants.get(character)
            background = backgrounds.get((visit.location_id, period)) or backgrounds.get(
                (visit.location_id, None)
            )
            blocks: list[CommandBlock | DialogueBlock] = []
            if background:
                blocks.append(
                    CommandBlock(
                        id=block_id(visit_id, "bg"), command="background", asset=background
                    )
                )
            blocks.append(
                CommandBlock(
                    id=block_id(visit_id, "show"),
                    command="show",
                    character=character,
                    variant=variant,
                    position="M",
                    transition=TransitionSpec(type="instant", duration=0),
                )
            )
            blocks.extend(
                DialogueBlock(
                    id=block_id(visit_id, "line", index),
                    speaker=character,
                    text=line,
                    presentation="condensed",
                    source_refs=[ref],
                )
                for index, line in enumerate(visit.dialogue)
            )
            scenes[visit_id] = Scene(
                id=visit_id,
                chapter_id=previous.chapter_id,
                title=visit.label or "拜访",
                location_id=visit.location_id,
                time_of_day=period,
                weather=previous.weather,
                character_variants={character: variant} if variant else {},
                source_span=span,
                blocks=blocks,
                next=[SceneEdge(to=map_id)],
            )
            options.append(
                ChoiceOption(
                    id=flag,
                    text=visit.label or "交谈",
                    condition=condition,
                    flags=[f"seen_{flag}"],
                    set={flag: True},
                    to=visit_id,
                    extensions={
                        "location_id": visit.location_id,
                        "character_id": character,
                        "completed_variable": flag,
                    },
                )
            )
        if not options:
            continue
        options.insert(
            0,
            ChoiceOption(
                id=exit_id,
                text="结束探索",
                lineage="canon",
                to=following.id,
                set=flags,
            ),
        )
        scenes[map_id] = Scene(
            id=map_id,
            chapter_id=previous.chapter_id,
            title="区域探索",
            type="branching",
            location_id=previous.location_id,
            time_of_day=period,
            weather=previous.weather,
            source_span=span,
            blocks=[
                ChoiceBlock(
                    id=block_id(map_id, "choice"),
                    source_refs=[ref],
                    options=options,
                    extensions={
                        "presentation": "exploration_map",
                        "continue_option_id": exit_id,
                        "free_roam": True,
                    },
                )
            ],
        )
        # An entirely optional follow-up should never interrupt a reader who skipped its lead.
        guard = None if has_open_visit else " || ".join(sorted(prerequisites))
        edges = []
        for edge in previous.next:
            if edge.to == following.id and not edge.condition:
                edges.append(SceneEdge(to=map_id, condition=guard))
                if not guard:
                    continue
                previous.type = "branching"
            edges.append(edge)
        previous.next = edges
