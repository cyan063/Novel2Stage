"""Stage state, portrait focus and deterministic playback commands."""

from dataclasses import dataclass, field
from typing import Any

from n2s.core.entrance import StagePosition
from n2s.core.models import (
    CommandBlock,
    DialogueBlock,
    NarrationBlock,
    ThoughtBlock,
)
from n2s.core.performance import CompiledPerformance, block_performances
from n2s.core.vocab import Vocab

MOOD_BUBBLES: dict[str, str] = {
    "affection": "heart",
    "awkward": "sweat_drop",
    "afraid": "sweat_drop",
    "surprised": "exclamation",
    "angry": "anger_vein",
    "doubt": "question_mark",
    "thinking": "ellipsis",
    "gloomy": "dark_cloud",
    "sad": "sigh_wisp",
    "bitter": "sigh_wisp",
    "happy": "sparkle",
    "proud": "sparkle",
}


ACTION_TWEEN_SPECS: dict[str, dict[str, Any]] = {
    "nod": {"dy": 12, "duration": 0.12, "return_to_origin": True},
    "shake_head": {"dx": 10, "oscillations": 2, "duration": 0.25},
    "bow": {"rotate_deg": 12, "dy": 10, "duration": 0.20, "hold": 0.25},
    "step_forward": {"forward_px": 45, "duration": 0.20},
    "step_back": {"forward_px": -40, "duration": 0.20},
    "turn_away": {"flip_facing": True, "duration": 0.15},
    "tremble": {"shake_px": 4, "duration": 0.40},
    "jump": {"dy": -35, "duration": 0.15, "return_to_origin": True},
    "fall": {"rotate_deg": 90, "dy": 120, "duration": 0.30},
    "give": {"forward_px": 24, "dy": -6, "duration": 0.22, "return_to_origin": True},
    "take": {"forward_px": -18, "dy": 4, "duration": 0.22, "return_to_origin": True},
    "sit": {"dy": 42, "duration": 0.25},
    "stand": {"dy": -20, "duration": 0.22, "return_to_origin": True},
    "look": {"dx": 8, "duration": 0.18, "return_to_origin": True},
    "enter": {"forward_px": 60, "duration": 0.35},
    "rush_in": {"forward_px": 90, "duration": 0.20},
    "leave": {"forward_px": -60, "duration": 0.35},
    "flee": {"forward_px": -90, "duration": 0.20},
}


STRONG_EMOTION_PULSES: dict[str, str] = {
    "jump": "jump_y",
    "tremble": "shake_x",
}


@dataclass
class StageCharacterState:
    character_id: str
    position: str = "center"
    facing: str = "right"
    expression: str = "neutral"
    variant: str | None = None
    backstage: bool = False
    focused: bool = False
    z_index: int = 10
    brightness: float = 0.55
    mood_bubble: str | None = None
    last_action: str | None = None
    display_name: str | None = None
    anonymous: bool = False
    masked_by_show: bool = False
    step_offset_x: float = 0.0
    x: float | None = None
    depth: float = 0.0

    def unfocus(self) -> None:
        self.focused = False
        self.z_index = 10
        self.brightness = 0.55
        self.mood_bubble = None

    @property
    def visible(self) -> bool:
        return not (
            self.backstage or self.position in ("SL", "SR", "offscreen_left", "offscreen_right")
        )


@dataclass
class StageSnapshot:
    background: str | None = None
    bgm: str | None = None
    ambient: str | None = None
    timeline: str = "present"
    on_stage: dict[str, StageCharacterState] = field(default_factory=dict)
    persistent_effects: dict[str, dict[str, Any]] = field(default_factory=dict)
    item: dict[str, str] | None = None
    event_cg: bool = False

    def apply_command(
        self,
        blk: CommandBlock,
        placeholder_assets: set[str],
        *,
        display_name: str | None = None,
        default_variant: str | None = None,
    ) -> None:
        cmd = blk.command
        if cmd == "background":
            if not blk.extensions.get("n2s.event_cg") or blk.asset not in placeholder_assets:
                self.background = blk.asset
                self.event_cg = bool(blk.extensions.get("n2s.event_cg"))
        elif cmd == "item_popup" and blk.asset and blk.asset not in placeholder_assets:
            self.item = {
                "asset": blk.asset,
                "label": blk.extensions.get("n2s.item_label") or blk.asset,
                "desc": blk.extensions.get("n2s.item_description") or "",
            }
        elif cmd == "music":
            if blk.action == "stop" or blk.asset in (None, "", "silent", "bgm.silence"):
                self.bgm = None
            elif blk.asset not in placeholder_assets:
                self.bgm = blk.asset
        elif cmd == "ambient":
            self.ambient = (
                None
                if blk.action == "stop"
                or blk.asset in (None, "", "silent")
                or blk.asset in placeholder_assets
                else blk.asset
            )
        elif cmd == "show" and blk.character:
            prev_st = self.on_stage.get(blk.character)
            same_slot = prev_st and blk.position in (None, prev_st.position)
            expr = blk.expression or (prev_st.expression if prev_st else "neutral")
            anonymous = blk.extensions.get("n2s.anonymous") is True
            variant = blk.variant or (prev_st.variant if prev_st else None) or default_variant
            self.on_stage[blk.character] = StageCharacterState(
                character_id=blk.character,
                step_offset_x=prev_st.step_offset_x if same_slot else 0.0,
                x=prev_st.x if same_slot else None,
                depth=prev_st.depth if same_slot else 0.0,
                position=blk.position or (prev_st.position if prev_st else "center"),
                facing=blk.facing or (prev_st.facing if prev_st else "right"),
                expression=expr,
                variant=None if anonymous else variant,
                display_name=display_name,
                backstage=blk.backstage,
                anonymous=anonymous,
                masked_by_show=anonymous,
                focused=False,
                z_index=10,
                brightness=0.55,
                mood_bubble=MOOD_BUBBLES.get(expr),
            )
        elif cmd == "move" and blk.character in self.on_stage:
            st = self.on_stage[blk.character]
            if blk.to_position:
                if st.position != blk.to_position:
                    st.step_offset_x = 0.0
                    st.x, st.depth = None, 0.0
                st.position = blk.to_position
            if blk.facing:
                st.facing = blk.facing
            st.mood_bubble = None
        elif cmd == "expression" and blk.character in self.on_stage:
            st = self.on_stage[blk.character]
            if blk.expression:
                st.expression = blk.expression
                st.mood_bubble = MOOD_BUBBLES.get(blk.expression)
        elif cmd == "act" and blk.character in self.on_stage:
            self.apply_action(blk.character, blk.action)
        elif cmd == "hide" and blk.character:
            self.on_stage.pop(blk.character, None)
        if cmd in ("show", "move", "expression") and blk.character in self.on_stage:
            member = self.on_stage[blk.character]
            if not member.visible:
                member.unfocus()
        if (
            cmd in ("show", "move")
            and blk.character in self.on_stage
            and "n2s.position" in blk.extensions
        ):
            try:
                point = StagePosition.model_validate(blk.extensions["n2s.position"])
            except ValueError:
                return
            st = self.on_stage[blk.character]
            st.x, st.depth, st.step_offset_x = point.x, point.depth, 0.0

    def focus(self, focus_cid: str | None, new_expr: str | None = None) -> None:
        for cid, st in self.on_stage.items():
            if focus_cid and cid == focus_cid and st.visible:
                if new_expr:
                    st.expression = new_expr
                st.focused = True
                st.z_index = 20
                st.brightness = 1.0
                st.mood_bubble = MOOD_BUBBLES.get(st.expression)
            else:
                st.unfocus()

    def apply_action(self, cid: str | None, action: str | None) -> None:
        if not cid or cid not in self.on_stage or not action or action == "none":
            return
        st = self.on_stage[cid]
        st.last_action = action
        if action == "turn_away":
            st.facing = "left" if st.facing == "right" else "right"
        elif action in ("step_forward", "step_back"):
            direction = -1 if st.facing == "left" else 1
            st.step_offset_x = (0.04 if action == "step_forward" else -0.04) * direction

    def settle_performances(
        self,
        block: DialogueBlock | NarrationBlock | ThoughtBlock,
        vocab: Vocab,
    ) -> list[CompiledPerformance]:
        performed = []
        for cue in block_performances(block.text, block.extensions, self.on_stage, vocab):
            member = self.on_stage[cue.actor]
            if not member.visible:
                continue
            performed.append(cue)
            for step in cue.steps:
                if step.expression:
                    member.expression = step.expression
                    member.mood_bubble = (
                        MOOD_BUBBLES.get(step.expression) if member.focused else None
                    )
                self.apply_action(cue.actor, step.action)
        return performed

    def to_dict(self) -> dict[str, Any]:
        return {
            "background": self.background,
            "bgm": self.bgm,
            "ambient": self.ambient,
            "event_cg": self.event_cg,
            "item": dict(self.item) if self.item else None,
            "timeline": self.timeline,
            "on_stage": [
                {
                    "character_id": c.character_id,
                    "position": c.position,
                    "facing": c.facing,
                    "expression": c.expression,
                    "variant": c.variant,
                    "backstage": c.backstage,
                    "anonymous": c.anonymous,
                    "masked_by_show": c.masked_by_show,
                    "step_offset_x": c.step_offset_x,
                    **({"x": c.x, "depth": c.depth} if c.x is not None else {}),
                    "focused": c.focused,
                    "z_index": c.z_index,
                    "brightness": c.brightness,
                    "mood_bubble": c.mood_bubble,
                    "last_action": c.last_action,
                    "display_name": c.display_name,
                }
                for c in self.on_stage.values()
            ],
            "persistent_effects": [
                {"effect": k, "params": v} for k, v in self.persistent_effects.items()
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StageSnapshot":
        snap = cls(
            background=data.get("background"),
            bgm=data.get("bgm"),
            ambient=data.get("ambient"),
            timeline=str(data.get("timeline") or "present"),
        )
        snap.event_cg = data.get("event_cg") is True
        popup = data.get("item")
        if isinstance(popup, dict) and isinstance(popup.get("asset"), str) and popup["asset"]:
            snap.item = {
                k: popup[k] for k in ("asset", "label", "desc") if isinstance(popup.get(k), str)
            }
        for item in data.get("on_stage") or []:
            if isinstance(item, dict) and item.get("character_id"):
                cid = str(item["character_id"])
                snap.on_stage[cid] = StageCharacterState(
                    character_id=cid,
                    position=str(item.get("position") or "center"),
                    facing=str(item.get("facing") or "right"),
                    expression=str(item.get("expression") or "neutral"),
                    variant=item.get("variant"),
                    backstage=bool(item.get("backstage", False)),
                    anonymous=bool(item.get("anonymous", False)),
                    masked_by_show=bool(item.get("masked_by_show", False)),
                    step_offset_x=float(item.get("step_offset_x") or 0.0),
                    x=item.get("x"),
                    depth=float(item.get("depth") or 0.0),
                    focused=bool(item.get("focused", False)),
                    z_index=int(item.get("z_index", 10)),
                    brightness=float(item.get("brightness", 0.55)),
                    mood_bubble=item.get("mood_bubble"),
                    last_action=item.get("last_action"),
                    display_name=item.get("display_name"),
                )
        for member in snap.on_stage.values():
            if not member.visible:
                member.unfocus()
        for eff in data.get("persistent_effects") or []:
            if isinstance(eff, dict) and eff.get("effect"):
                snap.persistent_effects[str(eff["effect"])] = dict(eff.get("params") or {})
        return snap


def present_line_focus(
    block: DialogueBlock | NarrationBlock | ThoughtBlock,
    speaker: str | None,
    stage: StageSnapshot,
) -> str | None:
    """Update the speaker's public identity, then resolve this line's camera subject."""
    if isinstance(block, (DialogueBlock, ThoughtBlock)) and speaker in stage.on_stage:
        member = stage.on_stage[speaker]
        label = block.display_name_override or ""
        member.display_name = label or None
        member.anonymous = (
            member.backstage
            or member.masked_by_show
            or bool(block.extensions.get("n2s.anonymous"))
            or "?" in label
            or "？" in label
        )
    direction = block.extensions.get("n2s.direction")
    if isinstance(direction, dict) and isinstance(direction.get("focus"), str):
        target = stage.on_stage.get(direction["focus"])
        if target and target.visible and not target.anonymous:
            return target.character_id
    return speaker if speaker in stage.on_stage and stage.on_stage[speaker].visible else None
