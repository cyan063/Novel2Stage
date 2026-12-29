"""Check commands, choices, rich text, and source references."""

import re
from collections.abc import Sequence
from itertools import groupby

from n2s.core.entrance import Departure, Entrance, StagePosition
from n2s.core.ids import audio_variant
from n2s.core.models import (
    ChoiceBlock,
    CommandBlock,
    DialogueBlock,
    NarrationBlock,
    SceneBlock,
    ThoughtBlock,
)
from n2s.core.performance import block_performances
from n2s.core.simulator import (
    validate_condition_syntax,
    validate_set_key_syntax,
)
from n2s.core.stage_adaptation import grounded_summary
from n2s.core.validation.context import SceneChecks

_BBCODE_TAG_RE = re.compile(r"\[(\/?[a-zA-Z_][a-zA-Z0-9_]*)(?:=([^\]]*))?\]")
_ALLOWED_SIMPLE_TAGS = {"b", "/b", "i", "/i", "wave", "/wave", "shake", "/shake", "/color"}
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_VAR_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _check_richtext(text: str) -> str | None:
    """检查文本中的方括号标签是否都在 NFR-S-3 白名单内。返回首个违规标签或 None。"""
    for match in _BBCODE_TAG_RE.finditer(text):
        tag_name = match.group(1)
        tag_arg = match.group(2)
        if tag_name == "color":
            if not tag_arg or not _HEX_COLOR_RE.match(tag_arg):
                return match.group(0)
            continue
        if tag_name in _ALLOWED_SIMPLE_TAGS and tag_arg is None:
            continue
        return match.group(0)
    return None


def _extract_tag_from_asset_id(asset_id: str, prefix: str) -> str | None:
    if asset_id.startswith(f"{prefix}."):
        return asset_id[len(prefix) + 1 :]
    return None


def check_choice(check: SceneChecks, block: ChoiceBlock, b_ptr: str, block_queue) -> None:
    if block.prompt:
        bad_prompt_tag = _check_richtext(block.prompt)
        if bad_prompt_tag is not None:
            check.context.report.add_issue(
                "error",
                "RICHTEXT_FORBIDDEN",
                check.file,
                f"{b_ptr}/prompt",
                f"Forbidden BBCode tag {bad_prompt_tag!r} in choice prompt {block.id}",
            )
    if not block.options:
        check.context.report.add_issue(
            "error",
            "CHOICE_EMPTY_OPTIONS",
            check.file,
            f"{b_ptr}/options",
            f"ChoiceBlock {block.id} must have at least 1 option",
        )
    if block.extensions.get("presentation") == "exploration_map":
        continuation = block.extensions.get("continue_option_id")
        matching = [opt for opt in block.options if opt.id == continuation]
        if len(block.options) < 2 or len(matching) != 1 or matching[0].condition:
            check.context.report.add_issue(
                "error",
                "INVALID_EXPLORATION_MAP",
                check.file,
                f"{b_ptr}/extensions/continue_option_id",
                "An exploration map needs an unconditional exit and a destination.",
            )
    for o_idx, opt in enumerate(block.options):
        o_ptr = f"{b_ptr}/options/{o_idx}"
        bad_opt_tag = _check_richtext(opt.text)
        if bad_opt_tag is not None:
            check.context.report.add_issue(
                "error",
                "RICHTEXT_FORBIDDEN",
                check.file,
                f"{o_ptr}/text",
                f"Forbidden BBCode tag {bad_opt_tag!r} in option {opt.id}",
            )
        has_downstream_ref = opt.id in check.context.condition_vars or any(
            getattr(sb, "condition", None) and opt.id in str(getattr(sb, "condition", ""))
            for sb in check.scene.blocks
        )
        if (
            not opt.blocks
            and opt.to is None
            and not opt.set
            and not opt.flags
            and not has_downstream_ref
        ):
            check.context.report.add_issue(
                "error",
                "CHOICE_NO_EFFECT",
                check.file,
                o_ptr,
                (f"ChoiceOption {opt.id!r} in {block.id} has no blocks, to, flags, or set effect"),
            )
        for f_idx, flag_name in enumerate(opt.flags):
            if not _VAR_NAME_RE.match(flag_name):
                check.context.report.add_issue(
                    "error",
                    "INVALID_SET_KEY",
                    check.file,
                    f"{o_ptr}/flags/{f_idx}",
                    f"Invalid flag name {flag_name!r} in option {opt.id!r}",
                )
        if opt.to is not None and opt.to not in check.context.refs.scenes:
            check.context.report.add_issue(
                "error",
                "REF_UNKNOWN_SCENE",
                check.file,
                f"{o_ptr}/to",
                f"ChoiceOption {opt.id!r} points to unknown scene {opt.to!r}",
            )
        if opt.condition is not None and not validate_condition_syntax(opt.condition):
            check.context.report.add_issue(
                "error",
                "INVALID_CONDITION_SYNTAX",
                check.file,
                f"{o_ptr}/condition",
                f"Invalid condition syntax in option {opt.id!r}: {opt.condition!r}",
            )
        if opt.set is not None:
            for set_key in opt.set:
                if not validate_set_key_syntax(set_key):
                    check.context.report.add_issue(
                        "error",
                        "INVALID_SET_KEY",
                        check.file,
                        f"{o_ptr}/set/{set_key}",
                        f"Invalid variable set key {set_key!r} in option {opt.id!r}",
                    )
        check_briefs(check, opt.blocks, f"{o_ptr}/blocks")
        for ib_idx, iblock in enumerate(opt.blocks):
            block_queue.append((iblock, f"{o_ptr}/blocks/{ib_idx}", None))


def _valid_brief(lines: Sequence[SceneBlock]) -> bool:
    first = lines[0]
    head = first.extensions["n2s.brief"]
    if not first.id or not isinstance(head, dict) or head.get("group") != first.id:
        return False
    kind, text = head.get("kind"), head.get("text")
    if kind not in ("summary", "gesture", "setting") or not isinstance(text, str):
        return False
    source = []
    previous = None
    for line in lines:
        cue = line.extensions["n2s.brief"]
        if (
            not isinstance(line, NarrationBlock)
            or line.condition
            or line.layout != "default"
            or not isinstance(cue, dict)
            or cue.get("kind") != kind
            or (previous and (cue.get("text") != "" or "hold_ms" in cue))
            or line.extensions.get("n2s.verbatim_text") != line.text
            or len(line.source_refs) != 1
        ):
            return False
        ref = line.source_refs[0]
        if (
            ref.match != "exact"
            or not ref.segment
            or ref.char_end - ref.char_start != len(line.text)
            or (previous and (ref.segment, ref.char_start) != (previous.segment, previous.char_end))
        ):
            return False
        source.append(line.text)
        previous = ref
    if kind == "summary":
        return "hold_ms" not in head and grounded_summary("".join(source), text)
    hold = head.get("hold_ms")
    return (
        (kind != "gesture" or len(lines) == 1)
        and not text
        and type(hold) is int
        and 0 < hold <= 2500
    )


def check_briefs(check: SceneChecks, blocks: Sequence[SceneBlock], prefix: str) -> None:
    def key(block: SceneBlock) -> str | None:
        if "n2s.brief" not in block.extensions:
            return None
        cue = block.extensions["n2s.brief"]
        return cue["group"] if isinstance(cue, dict) and isinstance(cue.get("group"), str) else ""

    for group, members in groupby(enumerate(blocks), lambda pair: key(pair[1])):
        if group is None:
            continue
        entries = list(members)
        cursor, head = entries[0]
        if not _valid_brief([line for _, line in entries]):
            check.context.report.add_issue(
                "error",
                "BRIEF_INVALID",
                check.file,
                f"{prefix}/{cursor}/extensions/n2s.brief",
                f"Invalid reading group, excerpt or source anchor for {head.id}",
            )


def check_text(
    check: SceneChecks, block: NarrationBlock | DialogueBlock | ThoughtBlock, b_ptr: str
) -> None:
    ext = block.extensions
    performance_issues: list[str] = []
    block_performances(
        block.text,
        block.extensions,
        check.context.refs.characters,
        check.context.vocab,
        performance_issues,
    )
    for message in performance_issues:
        check.context.report.add_issue(
            "warning",
            "PERFORMANCE_INVALID",
            check.file,
            f"{b_ptr}/extensions/n2s.direction/performances",
            message,
        )
    tracks = [block.text]
    for key in (
        "n2s.verbatim_lead",
        "n2s.verbatim_text",
        "n2s.verbatim_tail",
        "n2s.condensed_text",
    ):
        if isinstance(ext.get(key), str):
            tracks.append(ext[key])
    if isinstance(ext.get("n2s.brief"), dict) and isinstance(ext["n2s.brief"].get("text"), str):
        tracks.append(ext["n2s.brief"]["text"])
    bad_tag = next((tag for text in tracks if (tag := _check_richtext(text))), None)
    if bad_tag is not None:
        check.context.report.add_issue(
            "error",
            "RICHTEXT_FORBIDDEN",
            check.file,
            f"{b_ptr}/text",
            f"Forbidden BBCode tag {bad_tag!r} in block {block.id}",
        )

    if not block.source_refs:
        check.context.report.add_issue(
            "error",
            "SOURCE_MISSING",
            check.file,
            f"{b_ptr}/source_refs",
            f"Text block {block.id} has empty source_refs",
        )
    else:
        requires_exact = block.presentation in ("verbatim", "excerpt")
        limit = check.context.source_length
        if requires_exact and len(block.source_refs) != 1:
            check.context.report.add_issue(
                "error",
                "SOURCE_TEXT_MISMATCH",
                check.file,
                f"{b_ptr}/source_refs",
                f"{block.presentation} block {block.id} must have exactly 1 source_ref",
            )
        for r_idx, ref in enumerate(block.source_refs):
            if ref.match == "unaligned":
                check.context.report.add_issue(
                    "warning",
                    "SOURCE_UNALIGNED",
                    check.file,
                    f"{b_ptr}/source_refs/{r_idx}/match",
                    f"Block {block.id} has unaligned source_ref",
                )
            if requires_exact and ref.match != "exact":
                check.context.report.add_issue(
                    "error",
                    "SOURCE_TEXT_MISMATCH",
                    check.file,
                    f"{b_ptr}/source_refs/{r_idx}/match",
                    f"{block.presentation} block {block.id} requires match='exact'",
                )
            if ref.match != "unaligned" and (
                not 0 <= ref.char_start < ref.char_end
                or (limit is not None and ref.char_end > limit)
            ):
                check.context.report.add_issue(
                    "error",
                    "SOURCE_TEXT_MISMATCH",
                    check.file,
                    f"{b_ptr}/source_refs/{r_idx}",
                    f"Block {block.id} has invalid source span [{ref.char_start}:{ref.char_end}]",
                )
                continue
            if check.context.embedded_text is not None and requires_exact and ref.match == "exact":
                sliced = check.context.embedded_text[ref.char_start : ref.char_end]
                if sliced != block.text:
                    check.context.report.add_issue(
                        "error",
                        "SOURCE_TEXT_MISMATCH",
                        check.file,
                        f"{b_ptr}/text",
                        (
                            f"Block {block.id} text does not match embedded "
                            f"source [{ref.char_start}:{ref.char_end}]"
                        ),
                    )

    if isinstance(block, (DialogueBlock, ThoughtBlock)):
        if block.speaker not in check.context.refs.characters:
            check.context.report.add_issue(
                "error",
                "REF_UNKNOWN_CHARACTER",
                check.file,
                f"{b_ptr}/speaker",
                f"Block {block.id} references unknown speaker {block.speaker!r}",
            )
        if block.delivery is not None and block.delivery not in check.context.vocab.deliveries:
            check.context.report.add_issue(
                "error",
                "VOCAB_UNKNOWN",
                check.file,
                f"{b_ptr}/delivery",
                f"Unknown delivery {block.delivery!r}",
            )
    if isinstance(block, NarrationBlock) and block.actor is not None:
        if block.actor not in check.context.refs.characters:
            check.context.report.add_issue(
                "error",
                "REF_UNKNOWN_CHARACTER",
                check.file,
                f"{b_ptr}/actor",
                f"Block {block.id} references unknown actor {block.actor!r}",
            )
    if block.target is not None and block.target not in check.context.refs.characters:
        check.context.report.add_issue(
            "error",
            "REF_UNKNOWN_CHARACTER",
            check.file,
            f"{b_ptr}/target",
            f"Block {block.id} references unknown target {block.target!r}",
        )
    if block.expression is not None and block.expression not in check.context.vocab.expressions:
        check.context.report.add_issue(
            "error",
            "VOCAB_UNKNOWN",
            check.file,
            f"{b_ptr}/expression",
            f"Unknown expression {block.expression!r}",
        )
    if block.action is not None and block.action not in check.context.vocab.actions:
        check.context.report.add_issue(
            "error",
            "VOCAB_UNKNOWN",
            check.file,
            f"{b_ptr}/action",
            f"Unknown action {block.action!r}",
        )


def check_command(check: SceneChecks, block: CommandBlock, b_ptr: str) -> None:
    cmd = block.command
    if cmd in ("show", "hide", "expression", "act", "move"):
        if not block.character or block.character not in check.context.refs.characters:
            check.context.report.add_issue(
                "error",
                "REF_UNKNOWN_CHARACTER",
                check.file,
                f"{b_ptr}/character",
                f"Command {cmd!r} references unknown character {block.character!r}",
            )
    if cmd in ("background", "music", "ambient", "sfx", "item_popup"):
        if block.asset is not None and block.asset not in check.context.refs.assets:
            check.context.report.add_issue(
                "error",
                "REF_UNKNOWN_ASSET",
                check.file,
                f"{b_ptr}/asset",
                f"Command {cmd!r} references unknown asset {block.asset!r}",
            )
        if cmd == "music" and block.asset is not None:
            base, _ = audio_variant(block.asset)
            m_tag = _extract_tag_from_asset_id(base, "bgm")
            if m_tag is not None and m_tag not in check.context.vocab.music_tags:
                check.context.report.add_issue(
                    "error",
                    "VOCAB_UNKNOWN",
                    check.file,
                    f"{b_ptr}/asset",
                    f"Music asset {block.asset!r} uses unknown music tag {m_tag!r}",
                )
        if cmd == "sfx" and block.asset is not None:
            base, _ = audio_variant(block.asset)
            s_tag = _extract_tag_from_asset_id(base, "sfx")
            if s_tag is not None and s_tag not in check.context.vocab.sfx_tags:
                check.context.report.add_issue(
                    "error",
                    "VOCAB_UNKNOWN",
                    check.file,
                    f"{b_ptr}/asset",
                    f"SFX asset {block.asset!r} uses unknown sfx tag {s_tag!r}",
                )
    if block.expression is not None and block.expression not in check.context.vocab.expressions:
        check.context.report.add_issue(
            "error",
            "VOCAB_UNKNOWN",
            check.file,
            f"{b_ptr}/expression",
            f"Unknown expression {block.expression!r}",
        )
    if (
        cmd == "act"
        and block.action is not None
        and block.action not in check.context.vocab.actions
    ):
        check.context.report.add_issue(
            "error",
            "VOCAB_UNKNOWN",
            check.file,
            f"{b_ptr}/action",
            f"Unknown action {block.action!r} in act command",
        )
    if "n2s.position" in block.extensions:
        try:
            if cmd not in ("show", "move"):
                raise ValueError("舞台坐标只能用于 show 或 move")
            StagePosition.model_validate(block.extensions["n2s.position"])
        except ValueError as exc:
            check.context.report.add_issue("error", "POSITION_INVALID", check.file, b_ptr, str(exc))
    if "n2s.entrance" in block.extensions:
        try:
            if cmd != "show":
                raise ValueError("入场只能用于 show")
            Entrance.model_validate(block.extensions["n2s.entrance"])
        except ValueError as exc:
            check.context.report.add_issue("error", "ENTRANCE_INVALID", check.file, b_ptr, str(exc))
    if "n2s.exit" in block.extensions:
        try:
            if cmd != "hide":
                raise ValueError("退场只能用于 hide")
            Departure.model_validate(block.extensions["n2s.exit"])
        except ValueError as exc:
            check.context.report.add_issue("error", "EXIT_INVALID", check.file, b_ptr, str(exc))
    for pos_field, pos_val in [
        ("position", block.position),
        ("from_position", block.from_position),
        ("to_position", block.to_position),
    ]:
        if pos_val is not None and pos_val not in check.context.vocab.positions:
            check.context.report.add_issue(
                "error",
                "VOCAB_UNKNOWN",
                check.file,
                f"{b_ptr}/{pos_field}",
                f"Unknown position {pos_val!r}",
            )
    if cmd == "wait" and block.duration is not None and block.duration > 5.0:
        check.context.report.add_issue(
            "warning",
            "CMD_WAIT_DURATION_LONG",
            check.file,
            f"{b_ptr}/duration",
            f"Wait command duration {block.duration}s exceeds recommended 5.0s limit",
        )
    if (
        block.transition is not None
        and block.transition.type not in check.context.vocab.transitions
    ):
        check.context.report.add_issue(
            "error",
            "VOCAB_UNKNOWN",
            check.file,
            f"{b_ptr}/transition/type",
            f"Unknown transition {block.transition.type!r}",
        )
