"""Validate scene metadata, routes, and inline and top-level blocks."""

from n2s.core.models import (
    ChoiceBlock,
    CommandBlock,
    DialogueBlock,
    EffectBlock,
    NarrationBlock,
    SetBlock,
    ThoughtBlock,
)
from n2s.core.simulator import validate_condition_syntax
from n2s.core.validation.blocks import check_briefs, check_choice, check_command, check_text
from n2s.core.validation.context import SceneChecks
from n2s.core.validation.effects import check_effect


def check_scene(check: SceneChecks) -> None:
    if check.scene.chapter_id not in check.context.refs.chapters:
        check.context.report.add_issue(
            "error",
            "REF_UNKNOWN_CHAPTER",
            check.file,
            "/chapter_id",
            f"Scene {check.scene_id} references unknown chapter {check.scene.chapter_id!r}",
        )
    if (
        check.scene.location_id is not None
        and check.scene.location_id not in check.context.refs.locations
    ):
        check.context.report.add_issue(
            "error",
            "REF_UNKNOWN_LOCATION",
            check.file,
            "/location_id",
            f"Scene {check.scene_id} references unknown location {check.scene.location_id!r}",
        )
    if check.scene.timeline not in check.context.vocab.timelines:
        check.context.report.add_issue(
            "error",
            "VOCAB_UNKNOWN",
            check.file,
            "/timeline",
            f"Unknown timeline {check.scene.timeline!r}",
        )
    if check.scene.time_of_day not in check.context.vocab.time_of_day:
        check.context.report.add_issue(
            "error",
            "VOCAB_UNKNOWN",
            check.file,
            "/time_of_day",
            f"Unknown time_of_day {check.scene.time_of_day!r}",
        )
    if check.scene.weather not in check.context.vocab.weather:
        check.context.report.add_issue(
            "error",
            "VOCAB_UNKNOWN",
            check.file,
            "/weather",
            f"Unknown weather {check.scene.weather!r}",
        )
    for m_idx, mood in enumerate(check.scene.mood):
        if mood not in check.context.vocab.moods:
            check.context.report.add_issue(
                "error",
                "VOCAB_UNKNOWN",
                check.file,
                f"/mood/{m_idx}",
                f"Unknown mood {mood!r}",
            )
    for char_ref, variant in check.scene.character_variants.items():
        if char_ref not in check.context.refs.characters:
            check.context.report.add_issue(
                "error",
                "REF_UNKNOWN_CHARACTER",
                check.file,
                f"/character_variants/{char_ref}",
                f"Unknown character {char_ref!r} in character_variants",
            )
        elif variant not in check.context.refs.characters[char_ref].variants:
            check.context.report.add_issue(
                "error",
                "VOCAB_UNKNOWN",
                check.file,
                f"/character_variants/{char_ref}",
                f"Character {char_ref!r} does not declare variant {variant!r}",
            )

    if check.scene.type == "linear" and len(check.scene.next) > 1:
        check.context.report.add_issue(
            "error",
            "GRAPH_MULTIPLE_OUT_EDGES",
            check.file,
            "/next",
            (
                f"Scene {check.scene_id} has {len(check.scene.next)} outgoing edges "
                "(linear scene allows at most 1; set type='branching')"
            ),
        )
    for e_idx, edge in enumerate(check.scene.next):
        if edge.to not in check.context.refs.scenes:
            check.context.report.add_issue(
                "error",
                "REF_UNKNOWN_SCENE",
                check.file,
                f"/next/{e_idx}/to",
                f"Scene edge points to unknown scene {edge.to!r}",
            )
        if edge.condition is not None:
            if check.scene.type == "linear":
                check.context.report.add_issue(
                    "error",
                    "GRAPH_NON_NULL_CONDITION",
                    check.file,
                    f"/next/{e_idx}/condition",
                    "Scene edge condition must be null in linear scene; set type='branching'",
                )
            if not validate_condition_syntax(edge.condition):
                check.context.report.add_issue(
                    "error",
                    "INVALID_CONDITION_SYNTAX",
                    check.file,
                    f"/next/{e_idx}/condition",
                    f"Invalid condition syntax: {edge.condition!r}",
                )
    check_briefs(check, check.scene.blocks, "/blocks")
    block_queue: list[
        tuple[
            NarrationBlock
            | DialogueBlock
            | ThoughtBlock
            | CommandBlock
            | EffectBlock
            | ChoiceBlock
            | SetBlock,
            str,
            int | None,
        ]
    ] = [(blk, f"/blocks/{idx}", idx) for idx, blk in enumerate(check.scene.blocks)]
    q_cursor = 0
    while q_cursor < len(block_queue):
        block, b_ptr, b_idx = block_queue[q_cursor]
        q_cursor += 1
        if block.id in check.context.refs.blocks:
            check.context.report.add_issue(
                "error",
                "DUPLICATE_ID",
                check.file,
                f"{b_ptr}/id",
                f"Duplicate block id: {block.id}",
            )
        check.context.refs.blocks.add(block.id)

        blk_cond = getattr(block, "condition", None)
        if blk_cond is not None and not validate_condition_syntax(blk_cond):
            check.context.report.add_issue(
                "error",
                "INVALID_CONDITION_SYNTAX",
                check.file,
                f"{b_ptr}/condition",
                f"Invalid condition syntax in block {block.id}: {blk_cond!r}",
            )

        if isinstance(block, (ChoiceBlock, SetBlock)) and check.scene.type == "linear":
            check.context.report.add_issue(
                "error",
                "SCENE_TYPE_MISMATCH",
                check.file,
                f"{b_ptr}/type",
                (
                    f"Scene {check.scene_id} has type='linear' but contains {block.type!r} block "
                    f"{block.id}; set scene.type='branching'"
                ),
            )

        if isinstance(block, SetBlock):
            continue

        if isinstance(block, ChoiceBlock):
            check_choice(check, block, b_ptr, block_queue)
        elif isinstance(block, (NarrationBlock, DialogueBlock, ThoughtBlock)):
            check_text(check, block, b_ptr)
        elif isinstance(block, CommandBlock):
            check_command(check, block, b_ptr)
        elif isinstance(block, EffectBlock):
            check_effect(check, block, b_ptr, b_idx)
    for unclosed in sorted(check.active_persistent):
        check.context.report.add_issue(
            "info",
            "EFFECT_AUTO_STOP",
            check.file,
            "/blocks",
            (
                f"Persistent effect {unclosed!r} was not explicitly stopped "
                "and will stop at scene end"
            ),
        )
