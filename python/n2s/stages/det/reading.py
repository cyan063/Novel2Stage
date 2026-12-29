"""Attach page continuations and reaction shots to the finished scene block order."""

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from itertools import groupby

from n2s.core.models import (
    AssetEntry,
    ChoiceBlock,
    CommandBlock,
    DialogueBlock,
    EffectBlock,
    NarrationBlock,
    SceneBlock,
    ThoughtBlock,
)
from n2s.core.models_internal import (
    DirectedBeat,
    DirectedPerformance,
    SceneDirection,
    Segment,
    SegmentAnnotation,
    performance_sentences,
)
from n2s.core.performance import PerformanceStep, phrase_end, phrase_ends
from n2s.core.scene_lighting import TIME_CUE
from n2s.core.stage_state import StageSnapshot
from n2s.stages.ai.direction_cues import grounded_brief
from n2s.stages.det.assembly_source import AssemblySource
from n2s.stages.sentence_joins import continues_sentence, inside_parentheses, quote_seams


def available_backgrounds(assets: Sequence[AssetEntry]) -> set[str]:
    return {a.id for a in assets if a.kind == "background" and a.resolver != "placeholder"}


def bind_briefs(
    blocks: Sequence[SceneBlock],
    direction: SceneDirection,
    story: AssemblySource,
    backgrounds: set[str],
) -> None:
    """Only collapse uninterrupted narration after the actual staging and assets are known."""
    if not direction.briefs:
        return
    protected = story.reveal_segments | {
        c.at_segment
        for c in (
            *direction.choices,
            *direction.beats,
            *direction.item_popups,
            *direction.event_cgs,
        )
    }
    briefs = {b.at_segment: b for b in direction.briefs if b.at_segment not in protected}
    stage = StageSnapshot()
    atmosphere: set[str] = set()

    def anchor(block: SceneBlock) -> str | None:
        if isinstance(block, NarrationBlock) and len(block.source_refs) == 1:
            return block.source_refs[0].segment
        return None

    for sid, group in groupby(blocks, anchor):
        if sid is None:
            for block in group:
                if isinstance(block, ChoiceBlock):
                    stage = StageSnapshot()
                    atmosphere.clear()
                elif isinstance(block, CommandBlock) and not block.condition:
                    stage.apply_command(block, set())
                elif isinstance(block, EffectBlock):
                    if block.action == "start" and not block.condition:
                        atmosphere.add(block.effect)
                    elif block.action == "stop":
                        atmosphere.discard(block.effect)
            continue
        brief = briefs.get(sid)
        if not brief or sid not in story.seg_index:
            continue
        seg = story.document.segments[story.seg_index[sid]]
        lines = list(group)
        if (
            not grounded_brief(brief, seg, story.ann_by_seg.get(sid))
            or any(
                line.condition
                or line.layout != "default"
                or line.source_refs[0].match != "exact"
                or "n2s.condensed_text" in line.extensions
                or line.extensions.get("n2s.direction", {}).get("sentence_join")
                for line in lines
            )
            or "".join(line.text for line in lines) != seg.text
        ):
            continue
        head = lines[0]
        cues = head.extensions.get("n2s.direction", {}).get("performances", [])
        if brief.kind == "gesture":
            actors = {cue["actor"] for cue in cues}
            if head.action or head.expression not in (None, "neutral"):
                actors.add(head.actor)
            if (
                len(lines) != 1
                or not actors
                or not all(
                    actor in stage.on_stage and stage.on_stage[actor].visible for actor in actors
                )
            ):
                continue
        elif any(
            line.action
            or line.expression not in (None, "neutral")
            or line.extensions.get("n2s.direction", {}).get("performances")
            for line in lines
        ):
            continue
        if brief.kind == "setting" and not (
            stage.background in backgrounds or atmosphere or TIME_CUE in head.extensions
        ):
            continue
        if brief.kind == "summary" and any(TIME_CUE in line.extensions for line in lines[1:]):
            continue
        for line in lines:
            info = {"kind": brief.kind, "group": head.id, "text": ""}
            if line is head:
                if brief.kind == "summary":
                    info["text"] = "".join(brief.excerpts)
                else:
                    duration = max(
                        (sum(s.get("hold_ms", 0) for s in cue["steps"]) for cue in cues),
                        default=0,
                    )
                    info["hold_ms"] = (
                        max(650, min(2500, duration)) if brief.kind == "gesture" else 850
                    )
            line.extensions["n2s.brief"] = info
            line.extensions["n2s.verbatim_text"] = line.text


def anchor_verbatim(blocks: Sequence[SceneBlock], source: str, cursor: int) -> int:
    """Keep S0 whitespace outside the visible line and its performance offsets."""
    for block in blocks:
        if isinstance(block, ChoiceBlock):
            for option in block.options:
                if option.lineage == "canon" and option.blocks:
                    cursor = anchor_verbatim(option.blocks, source, cursor)
            continue
        if not isinstance(block, (NarrationBlock, DialogueBlock, ThoughtBlock)):
            continue
        if not block.source_refs:
            continue
        ref = block.source_refs[0]
        start, end = ref.char_start, ref.char_end
        for absorbed in block.extensions.get("n2s.absorbed_refs", []):
            start = min(start, absorbed["char_start"])
            end = max(end, absorbed["char_end"])
        gap = source[cursor:start]
        if gap.isspace():
            block.extensions["n2s.verbatim_gap"] = gap
        if ref.match == "derived":
            block.extensions["n2s.verbatim_text"] = source[ref.char_start : ref.char_end]
        cursor = end
    return cursor


def repair_quote_seams(
    blocks: list[SceneBlock],
    segments: Sequence[Segment],
    annotations: dict[str, SegmentAnnotation],
    beats: dict[int, tuple[int, DirectedBeat]],
    page_chars: int,
) -> list[SceneBlock]:
    """Reunite a narrated quotation with its sentence after staging has fixed the cue order."""
    seams = quote_seams(segments, annotations)
    beat_edges = {edge for lo, (hi, _) in beats.items() for edge in (lo, hi)}
    unaccented_seams = seams - beat_edges
    inside = inside_parentheses(segments)
    paragraph_starts = {
        seg.char_start
        for i, seg in enumerate(segments)
        if not i or segments[i - 1].paragraph_id != seg.paragraph_id
    }
    result: list[SceneBlock] = []
    previous: NarrationBlock | DialogueBlock | ThoughtBlock | None = None
    for current in blocks:
        if isinstance(current, ChoiceBlock):
            previous = None
            for option in current.options:
                if option.blocks:
                    option.blocks = repair_quote_seams(
                        option.blocks, segments, annotations, beats, page_chars
                    )
        if not isinstance(current, (NarrationBlock, DialogueBlock, ThoughtBlock)):
            result.append(current)
            continue
        if (
            current.condition
            or len(current.source_refs) != 1
            or current.source_refs[0].match != "exact"
        ):
            result.append(current)
            previous = None
            continue
        ref = current.source_refs[0]
        if (
            previous
            and isinstance(current, NarrationBlock)
            and previous.source_refs[0].char_end == ref.char_start
        ):
            same_page = (
                result[-1] is previous
                and isinstance(previous, NarrationBlock)
                and previous.layout == current.layout == "default"
                and ref.char_start not in paragraph_starts
                and (
                    ref.char_start in unaccented_seams
                    or (ref.char_start in seams and current.text.startswith(("，", "；", "、")))
                )
                and _ordinary_narration(current)
                and len(previous.text) + len(current.text) <= page_chars
                and (ref.char_start in inside or continues_sentence(previous.text, current.text))
            )
            leading = len(current.text) - len(current.text.lstrip("，,；;、。！？：:"))
            count = (
                len(current.text)
                if same_page
                else (leading if result[-1] is previous and _ordinary_narration(current) else 0)
            )
            if same_page:
                old_length = len(previous.text)
                joined = previous.text + current.text
                right_cues = _performance_cues(current)
                if right_cues:
                    cues = previous.extensions.setdefault("n2s.direction", {}).setdefault(
                        "performances", []
                    )
                    cues.extend(
                        dict(cue, after_chars=old_length + cue["after_chars"]) for cue in right_cues
                    )
                _reanchor(joined, _performance_cues(previous))
            if count and (same_page or not current.extensions):
                previous.text += current.text[:count]
                previous.source_refs[0].char_end += count
                current.text = current.text[count:]
                ref.char_start += count
                if not current.text:
                    continue
                index = bisect_right(segments, ref.char_start, key=lambda s: s.char_start) - 1
                if index >= 0 and ref.char_start < segments[index].char_end:
                    ref.segment = segments[index].id
        result.append(current)
        previous = current
    _link_sentences(result, seams, inside, paragraph_starts, page_chars)
    return result


def _performance_cues(block: NarrationBlock) -> list[dict]:
    return block.extensions.get("n2s.direction", {}).get("performances", [])


def _reanchor(text: str, cues: list[dict]) -> None:
    for cue in cues:
        ends = list(phrase_ends(text, cue["after_text"]))
        if len(ends) > 1:
            cue["occurrence"] = ends.index(cue["after_chars"]) + 1


def _link_sentences(
    blocks: Sequence[SceneBlock],
    seams: set[int],
    inside: set[int],
    paragraph_starts: set[int],
    page_chars: int,
) -> None:
    """Keep the original command queue and bind the continuation to its exact seam."""
    previous = None
    commands = []
    length = 0
    for block in blocks:
        if (
            isinstance(block, CommandBlock)
            and not block.condition
            and block.command in ("show", "move", "hide", "act", "expression", "sfx")
        ) or (isinstance(block, EffectBlock) and not block.condition and block.action == "trigger"):
            commands.append(block.id)
            continue
        if not (
            isinstance(block, NarrationBlock)
            and block.layout == "default"
            and not block.condition
            and len(block.source_refs) == 1
            and block.source_refs[0].match == "exact"
            and block.extensions.keys() <= {"n2s.direction"}
            and isinstance(direction := block.extensions.get("n2s.direction", {}), dict)
            and direction.keys() <= {"performances"}
        ):
            previous = None
            commands = []
            continue
        edge = block.source_refs[0].char_start
        if (
            previous
            and previous.source_refs[0].char_end == edge
            and edge not in paragraph_starts
            and length + len(block.text) <= page_chars
            and (
                edge in inside or (edge in seams and continues_sentence(previous.text, block.text))
            )
        ):
            block.extensions.setdefault("n2s.direction", {})["sentence_join"] = {
                "previous": previous.id,
                "after_chars": len(previous.text),
                "commands": commands,
            }
            length += len(block.text)
        else:
            length = len(block.text)
        previous = block
        commands = []


def bind_performance(
    cue: DirectedPerformance, absolute_end: int, blocks: Sequence[SceneBlock]
) -> None:
    """Resolve against the actual output slice, including a reworded or merged passage."""
    for block in blocks:
        if not isinstance(block, (DialogueBlock, NarrationBlock, ThoughtBlock)):
            continue
        ref = next(
            (r for r in block.source_refs if r.char_start < absolute_end <= r.char_end), None
        )
        if ref is None:
            continue
        phrase = cue.after_text
        if ref.match == "exact":
            after = absolute_end - ref.char_start
            # A source phrase can straddle two already existing reading blocks.
            phrase = phrase[-min(after, len(phrase)) :]
        else:
            after = phrase_end(block.text, phrase, cue.occurrence)
        matches = list(phrase_ends(block.text, phrase))
        if after is None or after not in matches:
            continue
        entry = {
            "actor": cue.actor,
            "after_chars": after,
            "after_text": phrase,
            "steps": [s.model_dump(exclude_none=True, exclude_defaults=True) for s in cue.steps],
        }
        if cue.stage_only and ref.match == "exact" and block.text == cue.after_text:
            entry["stage_only"] = True
        if len(matches) > 1:
            entry["occurrence"] = matches.index(after) + 1
        entries = block.extensions.setdefault("n2s.direction", {}).setdefault("performances", [])
        for existing in entries:
            if existing["actor"] == cue.actor and existing["after_chars"] == after:
                existing["steps"].extend(entry["steps"])
                return
        entries.append(entry)
        return
    raise ValueError("显示文本中无法定位，请重绑")


def stage_dialogue_reactions(blocks: list[SceneBlock], budget: int) -> None:
    """Play a fully grounded dialogue lead as a visible gesture and preserve its source."""
    visible: set[str] = set()
    for i, block in enumerate(blocks[:-1]):
        if budget <= 0:
            break
        if isinstance(block, ChoiceBlock):
            visible.clear()
        if isinstance(block, CommandBlock) and block.character:
            if block.command in ("hide", "show", "move") and (
                block.command == "hide"
                or block.backstage
                or block.condition
                or (block.to_position or block.position)
                in ("SL", "SR", "offscreen_left", "offscreen_right")
            ):
                visible.discard(block.character)
            elif block.command == "show":
                visible.add(block.character)
        if not isinstance(block, NarrationBlock) or block.condition or block.layout == "center":
            continue
        spoken = blocks[i + 1]
        if (
            not isinstance(spoken, DialogueBlock)
            or spoken.condition
            or spoken.speaker not in visible
        ):
            continue
        cues = block.extensions.get("n2s.direction", {}).get("performances", [])
        if len(cues) != 1 or not cues[0].get("stage_only"):
            continue
        cue = cues[0]
        if (
            cue["actor"] != spoken.speaker
            or cue["after_text"] != block.text
            or len(cue["steps"]) != 1
            or len(block.text) > 40
            or set(block.extensions) != {"n2s.direction"}
            or block.actor not in (None, spoken.speaker)
            or block.action
            or spoken.action == cue["steps"][0].get("action")
            or "n2s.verbatim_lead" in spoken.extensions
        ):
            continue
        step = cue["steps"][0]
        if not step.get("action") or step.get("expression"):
            continue
        blocks[i] = CommandBlock(
            id=block.id,
            command="act",
            character=cue["actor"],
            action=step["action"],
            extensions={
                "n2s.stage_pause": max(0.4, min(1.0, step.get("hold_ms", 600) / 1000)),
                **({"n2s.intensity": step["intensity"]} if step.get("intensity") else {}),
            },
        )
        spoken.extensions["n2s.verbatim_lead"] = block.text
        spoken.extensions.setdefault("n2s.absorbed_refs", [])[:0] = [
            r.model_dump(exclude={"match"}) for r in block.source_refs
        ]
        budget -= 1


def defer_entry_gestures(
    actor: str,
    steps: Sequence[PerformanceStep],
    inherit_face: bool,
    lines: Sequence[SceneBlock],
    commands: Sequence[CommandBlock],
    opening: CommandBlock | None,
    baseline: str,
    new_shows: set[str],
) -> set[str]:
    """Keep S5 placement and unrelated entry acting. A timed channel owns its gesture."""
    faces = {s.expression for s in steps if s.expression}
    actions = {s.action for s in steps if s.action}
    for line in lines:
        if not isinstance(line, (DialogueBlock, ThoughtBlock, NarrationBlock)):
            continue
        who = line.actor if isinstance(line, NarrationBlock) else line.speaker
        if who == actor:
            if line.expression in faces or inherit_face:
                line.expression = None
            if line.action in actions:
                line.action = None
    if opening is not None and opening.expression in faces:
        opening.expression = baseline
    suppressed = set()
    for cmd in commands:
        if cmd.character != actor:
            continue
        if (
            cmd.command == "show"
            and cmd.expression in faces
            and "n2s.entrance" not in cmd.extensions
        ):
            cmd.expression = baseline if cmd.id in new_shows else None
        elif (cmd.command == "expression" and (cmd.expression in faces or inherit_face)) or (
            cmd.command == "act" and cmd.action in actions
        ):
            suppressed.add(cmd.id)
    return suppressed


def _ordinary_narration(block: NarrationBlock) -> bool:
    direction = block.extensions.get("n2s.direction", {})
    return (
        block.layout == "default"
        and not (
            block.actor or block.action or block.target or block.expression or block.event_summary
        )
        and not block.condition
        and block.extensions.keys() <= {"n2s.direction"}
        and isinstance(direction, dict)
        and direction.keys() <= {"performances", "join_previous"}
        and len(block.source_refs) == 1
        and block.source_refs[0].match == "exact"
    )


def source_beat_spans(
    segments: list[Segment],
    beats: list[DirectedBeat],
    annotations: dict[str, SegmentAnnotation],
) -> dict[int, tuple[int, DirectedBeat]]:
    source = {s.id: s for s in segments}
    spans = {}
    for beat in beats:
        seg = source.get(beat.at_segment)
        if seg is None:
            continue
        sentences = performance_sentences(seg, annotations.get(seg.id))
        if beat.at_sentence < len(sentences):
            unit = sentences[beat.at_sentence]
            spans[unit.char_start] = (unit.char_end, beat)
        elif beat.at_sentence == 0:
            spans[seg.char_start] = (seg.char_end, beat)
    return spans


def mark_reading_direction(
    blocks: Sequence[SceneBlock],
    spans: dict[int, tuple[int, DirectedBeat]],
    page_chars: int,
    *,
    initial_positions: dict[str, str] | None = None,
    initial_anonymous: set[str] | None = None,
) -> None:
    """Keep a source beat isolated even when S8 has split or combined source segments."""
    offsets = sorted(spans)
    sentence_heads = {
        join["previous"]
        for b in blocks
        if isinstance(b, NarrationBlock)
        and (join := b.extensions.get("n2s.direction", {}).get("sentence_join"))
    }
    positions = dict(initial_positions or {})
    anonymous = set(initial_anonymous or ())
    previous: NarrationBlock | None = None
    page_length = page_count = 0
    for block in blocks:
        if isinstance(block, ChoiceBlock):
            # An original passage captured by a choice inherits the cast at that point.
            # Its reading page and any changes to the cast stay inside the option.
            for option in block.options:
                if option.lineage == "canon" and option.blocks:
                    mark_reading_direction(
                        option.blocks,
                        spans,
                        page_chars,
                        initial_positions=positions,
                        initial_anonymous=anonymous,
                    )
        if isinstance(block, CommandBlock) and (cid := block.character):
            if block.command in ("show", "move", "hide"):
                if block.condition or block.command == "hide" or block.backstage:
                    positions.pop(cid, None)
                elif block.command == "show":
                    positions[cid] = block.position or positions.get(cid, "M")
                    if block.extensions.get("n2s.anonymous"):
                        anonymous.add(cid)
                    else:
                        anonymous.discard(cid)
                elif cid in positions and block.to_position:
                    positions[cid] = block.to_position
        if isinstance(block, (DialogueBlock, ThoughtBlock)):
            name = block.display_name_override or ""
            if block.extensions.get("n2s.anonymous") or "?" in name or "？" in name:
                anonymous.add(block.speaker)
            elif not block.condition:
                anonymous.discard(block.speaker)

        beat = None
        if isinstance(block, (NarrationBlock, DialogueBlock)) and block.source_refs:
            ref = block.source_refs[0]
            index = bisect_left(offsets, ref.char_end) - 1
            if index >= 0 and spans[offsets[index]][0] > ref.char_start:
                beat = spans[offsets[index]][1]
        if (
            beat
            and beat.kind == "listener"
            and isinstance(block, DialogueBlock)
            and block.target
            and block.target != block.speaker
            and not block.condition
            and block.speaker not in anonymous
            and block.target not in anonymous
            and block.target in positions
            and positions[block.target] not in ("SL", "SR", "offscreen_left", "offscreen_right")
        ):
            block.extensions.setdefault("n2s.direction", {})["focus"] = block.target

        if (
            beat
            or not isinstance(block, NarrationBlock)
            or block.id in sentence_heads
            or not _ordinary_narration(block)
        ):
            previous = None
            continue
        ref = block.source_refs[0]
        if (
            previous
            and page_count < 3
            and page_length + len(block.text) <= page_chars
            and previous.source_refs[0].segment == ref.segment
            and previous.source_refs[0].char_end == ref.char_start
        ):
            # Pin to the original neighbor: a mod may insert a different line between them.
            block.extensions.setdefault("n2s.direction", {})["join_previous"] = previous.id
            page_length += len(block.text)
            page_count += 1
        else:
            page_length = len(block.text)
            page_count = 1
        previous = block
