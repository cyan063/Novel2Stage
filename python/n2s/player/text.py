"""Apply and record a playable line of dialogue, thought or narration."""

from typing import Any

from n2s.core.models import (
    DialogueBlock,
    NarrationBlock,
    ThoughtBlock,
)
from n2s.core.replay import (
    STRONG_EMOTION_PULSES,
    StageSnapshot,
    present_line_focus,
)
from n2s.core.stage_adaptation import AdaptationMode, reading_text
from n2s.core.vocab import Vocab


def present_text(
    scene_id: str,
    blk: DialogueBlock | ThoughtBlock | NarrationBlock,
    stage: StageSnapshot,
    vocab: Vocab,
    mode: AdaptationMode = "stage_condensed",
) -> tuple[dict[str, Any], dict[str, Any]]:
    spk = blk.speaker if isinstance(blk, (DialogueBlock, ThoughtBlock)) else blk.actor
    expr = blk.expression
    act = getattr(blk, "action", None)
    focus = present_line_focus(blk, spk, stage)
    if focus != spk and spk in stage.on_stage and expr:
        stage.on_stage[spk].expression = expr
    stage.focus(focus, expr if focus == spk else None)
    emotion_pulse = None
    if spk and spk in stage.on_stage and act:
        stage.apply_action(spk, act)
        if stage.on_stage[spk].visible:
            emotion_pulse = STRONG_EMOTION_PULSES.get(act)
    performances = stage.settle_performances(blk, vocab)
    bubble = stage.on_stage[focus].mood_bubble if focus in stage.on_stage else None

    shown = reading_text(blk, mode)
    backlog_entry = {
        "scene_id": scene_id,
        "block_id": blk.id,
        "type": blk.type,
        "speaker": spk,
        "display_name_override": getattr(blk, "display_name_override", None),
        "text": shown,
    }
    if shown != (original := reading_text(blk, "faithful")):
        backlog_entry["verbatim_text"] = original

    return backlog_entry, (
        {
            "event": "text" if shown else "stage_beat",
            **(
                {"hold_ms": blk.extensions.get("n2s.brief", {}).get("hold_ms", 0)}
                if not shown
                else {}
            ),
            "scene_id": scene_id,
            "block_id": blk.id,
            "type": blk.type,
            "speaker": spk,
            "target": blk.target,
            "expression": expr,
            "action": act,
            **(
                {"performances": [p.model_dump(exclude_defaults=True) for p in performances]}
                if performances
                else {}
            ),
            "emotion_pulse": emotion_pulse,
            "focus": focus,
            "mood_bubble": bubble,
            "delivery": getattr(blk, "delivery", "normal"),
            "display_name_override": getattr(blk, "display_name_override", None),
            "think_mask": isinstance(blk, ThoughtBlock),
            "os_mask": isinstance(blk, ThoughtBlock),
            "center_overlay": getattr(blk, "layout", "default") == "center",
            "scenic_breath": (
                isinstance(blk, NarrationBlock)
                and spk is None
                and getattr(blk, "layout", "default") != "center"
            ),
        }
    )
