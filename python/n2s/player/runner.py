"""Reference player for autoplay, seeking and replay traces."""

import json
from pathlib import Path
from typing import Any

from n2s.core.choices import apply_option, choose_option
from n2s.core.loader import load_package
from n2s.core.models import (
    ChoiceBlock,
    CommandBlock,
    DialogueBlock,
    EffectBlock,
    NarrationBlock,
    Scene,
    SetBlock,
    StoryPackage,
    ThoughtBlock,
)
from n2s.core.replay import (
    ACTION_TWEEN_SPECS,
    MOOD_BUBBLES,
    STRONG_EMOTION_PULSES,
    StageCharacterState,
    StageSnapshot,
    StoryEventReplayer,
)
from n2s.core.stage_adaptation import AdaptationMode, normalize_adaptation_mode
from n2s.core.validate import (
    RUNTIME_SUPPORTED_EFFECTS,
    apply_set_block,
    evaluate_condition,
)
from n2s.core.vocab import Vocab, load_vocab
from n2s.player.archive import pack_storypack
from n2s.player.saves import SaveSystem
from n2s.player.text import present_text


class PlayerRunner:
    """Python 端参考播放器解释器（用于无头自动播放验证、降级测试、Backlog 与存档恢复）。"""

    def __init__(
        self,
        pkg_or_path: StoryPackage | Path,
        *,
        target_runtime: str = "reference_player",
        supported_effects: set[str] | None = None,
        reduce_effects: bool = False,
        skip_mode: bool = False,
        reading_track: AdaptationMode | None = None,
    ) -> None:
        self.pkg = load_package(pkg_or_path) if isinstance(pkg_or_path, Path) else pkg_or_path
        self.reading_track = normalize_adaptation_mode(
            reading_track or self.pkg.manifest.extensions.get("n2s.adaptation_mode")
        )
        self.placeholder_assets = {
            row.id for row in self.pkg.assets if row.resolver == "placeholder"
        }
        self.vocab: Vocab = load_vocab()
        self.target_runtime = target_runtime
        self.supported_effects = (
            supported_effects
            if supported_effects is not None
            else set(
                RUNTIME_SUPPORTED_EFFECTS.get(
                    target_runtime, RUNTIME_SUPPORTED_EFFECTS["reference_player"]
                )
            )
        )
        self.reduce_effects = reduce_effects
        self.skip_mode = skip_mode
        self.stage = StageSnapshot()
        self.variables: dict[str, Any] = {}
        self.choice_decisions: dict[str, str | int] = {}
        self._jumped_scene_id: str | None = None
        self.trace: list[dict[str, Any]] = []
        self.backlog: list[dict[str, Any]] = []
        self.current_scene_id: str = self.pkg.manifest.entry_scene
        self.current_block_index: int = 0

    def resolve_effect_fallback(self, effect_name: str) -> str | None:
        curr: str | None = effect_name
        while curr is not None and curr not in self.supported_effects:
            spec = self.vocab.effects.get(curr)
            curr = spec.fallback if spec else None
        return curr

    def clamp_effect_params(self, effect_name: str, params: dict[str, Any]) -> dict[str, Any]:
        spec = self.vocab.effects.get(effect_name)
        if spec is None:
            return {}
        out: dict[str, Any] = {}
        for p_name, p_spec in spec.params.items():
            val = params.get(p_name, p_spec.default)
            if val is None:
                continue
            if p_spec.type in ("number", "integer") and isinstance(val, (int, float)):
                if p_spec.min is not None:
                    val = max(p_spec.min, val)
                if p_spec.max is not None:
                    val = min(p_spec.max, val)
                if p_spec.type == "integer":
                    val = int(val)
            elif p_spec.type == "enum" and p_spec.values and val not in p_spec.values:
                val = p_spec.default
            out[p_name] = val

        # 光敏保护模式（reduce_effects）：抑制高频强闪光与大幅屏幕震动
        if self.reduce_effects:
            if effect_name in ("flash", "lightning"):
                out["intensity"] = min(float(out.get("intensity", 0.25)), 0.25)
            if effect_name == "screen_shake":
                out["intensity"] = min(float(out.get("intensity", 0.2)), 0.2)
        return out

    def autoplay(
        self,
        *,
        start_scene: str | None = None,
        trace_path: Path | None = None,
        choice_decisions: dict[str, str | int] | None = None,
    ) -> list[dict[str, Any]]:
        """从起始场景无头自动播放至终局，返回完整事件轨迹 ``trace``。"""
        self.trace.clear()
        self.backlog.clear()
        self.stage = StageSnapshot()
        self.variables = {}
        self.choice_decisions = dict(choice_decisions or {})
        curr_id: str | None = start_scene or self.pkg.manifest.entry_scene
        visited_scenes = 0
        errors = 0

        while curr_id and curr_id in self.pkg.scenes and visited_scenes < 10000:
            visited_scenes += 1
            self._jumped_scene_id = None
            scene = self.pkg.scenes[curr_id]
            self._play_scene(scene)
            if self._jumped_scene_id is not None:
                curr_id = self._jumped_scene_id
            else:
                matched_edge = next(
                    (
                        edge
                        for edge in scene.next
                        if evaluate_condition(edge.condition, self.variables)
                    ),
                    None,
                )
                curr_id = matched_edge.to if matched_edge else None

        self.trace.append(
            {
                "event": "playback_ended",
                "scenes_played": visited_scenes,
                "backlog_entries": len(self.backlog),
                "errors": errors,
            }
        )
        if trace_path is not None:
            trace_path.parent.mkdir(parents=True, exist_ok=True)
            lines = [json.dumps(item, ensure_ascii=False) for item in self.trace]
            trace_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return list(self.trace)

    def resume_from_save(self, save_data: dict[str, Any]) -> tuple[str, int, str]:
        """从存档字典恢复舞台快照并定位到目标场景与块索引。"""
        sc_id, blk_idx, mode = SaveSystem.resolve_resume_position(self.pkg, save_data)
        raw_snap = save_data.get("stage_snapshot")
        if not isinstance(raw_snap, dict):
            raw_snap = {}
        self.stage = StageSnapshot.from_dict(raw_snap)
        available = {
            a.id for a in self.pkg.assets if a.file and a.id not in self.placeholder_assets
        }
        if self.stage.item and self.stage.item["asset"] not in available:
            self.stage.item = None
        if self.stage.event_cg and (
            not isinstance(self.stage.background, str) or self.stage.background not in available
        ):
            self.stage.event_cg = False
            self.stage.background = next(
                (
                    b.asset
                    for b in reversed(self.pkg.scenes[sc_id].blocks[:blk_idx])
                    if isinstance(b, CommandBlock)
                    and b.command == "background"
                    and not b.condition
                    and not b.extensions.get("n2s.event_cg")
                ),
                None,
            )
        if "ambient" not in raw_snap:
            for block in reversed(self.pkg.scenes[sc_id].blocks[:blk_idx]):
                if (
                    isinstance(block, CommandBlock)
                    and block.command == "ambient"
                    and not block.condition
                ):
                    self.stage.apply_command(block, self.placeholder_assets)
                    break
        elif not isinstance(self.stage.ambient, str) or self.stage.ambient not in available:
            self.stage.ambient = None
        raw_vars = save_data.get("variables")
        self.variables = dict(raw_vars) if isinstance(raw_vars, dict) else {}
        self.current_scene_id = sc_id
        self.current_block_index = blk_idx
        self.trace.append(
            {
                "event": "save_resumed",
                "scene_id": sc_id,
                "block_index": blk_idx,
                "resolution_mode": mode,
            }
        )
        return sc_id, blk_idx, mode

    def jump_to_block(
        self,
        scene_id: str,
        block_id: str | None = None,
        *,
        cross_scene: bool = False,
    ) -> tuple[str, int]:
        """通过确定性事件重放器重建目标场景在 ``block_id`` 处的完整舞台与变量状态。"""
        replayer = StoryEventReplayer(self.pkg, vocab=self.vocab)
        res = replayer.replay_to_block(
            scene_id,
            block_id,
            cross_scene=cross_scene,
            choice_decisions=self.choice_decisions,
        )
        self.stage = res.stage
        self.variables = dict(res.variables)
        self.current_scene_id = res.scene_id
        self.current_block_index = res.block_index
        return res.scene_id, res.block_index

    def _play_scene(self, scene: Scene) -> None:
        self.current_scene_id = scene.id
        self.stage.on_stage.clear()
        self.stage.item = None
        self.stage.ambient = None
        self.stage.timeline = scene.timeline
        loc_name = next(
            (loc.display_name for loc in self.pkg.locations if loc.id == scene.location_id),
            None,
        )
        self.trace.append(
            {
                "event": "scene_start",
                "scene_id": scene.id,
                "title": scene.title,
                "timeline": scene.timeline,
                "location_id": scene.location_id,
                "location_name": loc_name,
                "time_of_day": scene.time_of_day,
                "weather": scene.weather,
                "location_card": True,
                "mood": scene.mood,
            }
        )
        for idx, blk in enumerate(scene.blocks):
            self.current_block_index = idx
            self._execute_block(scene.id, blk)
            if self._jumped_scene_id is not None:
                break

    def _execute_block(self, scene_id: str, blk: Any) -> None:
        blk_cond = getattr(blk, "condition", None)
        if blk_cond is not None and not evaluate_condition(blk_cond, self.variables):
            self.trace.append(
                {
                    "event": "skipped_by_condition",
                    "scene_id": scene_id,
                    "block_id": getattr(blk, "id", ""),
                    "condition": blk_cond,
                }
            )
            return
        if isinstance(blk, CommandBlock):
            self.stage.apply_command(
                blk,
                self.placeholder_assets,
                default_variant=self.pkg.scenes[scene_id].character_variants.get(
                    blk.character or ""
                ),
            )
            self.trace.append(
                {
                    "event": "command",
                    "scene_id": scene_id,
                    "block_id": blk.id,
                    "command": blk.command,
                    "asset": blk.asset,
                    "character": blk.character,
                    "action": blk.action,
                    "position": blk.position or blk.to_position,
                    "from_position": blk.from_position,
                    "to_position": blk.to_position,
                    "facing": blk.facing,
                    "backstage": blk.backstage,
                    "duration": blk.duration,
                    "stage_pause": blk.extensions.get("n2s.stage_pause"),
                    "transition": blk.transition.type if blk.transition else None,
                }
            )
        elif isinstance(blk, EffectBlock):
            self._play_effect(scene_id, blk)
        elif isinstance(blk, (DialogueBlock, ThoughtBlock, NarrationBlock)):
            entry, trace = present_text(scene_id, blk, self.stage, self.vocab, self.reading_track)
            self.backlog.append(entry)
            trace["item"] = self.stage.item["asset"] if self.stage.item else None
            self.trace.append(trace)
            self.stage.item = None
        elif isinstance(blk, SetBlock):
            apply_set_block(blk, self.variables)
            self.trace.append(
                {
                    "event": "set",
                    "scene_id": scene_id,
                    "block_id": blk.id,
                    "variable": blk.variable,
                    "op": blk.op,
                    "value": blk.value,
                    "result": self.variables.get(blk.variable),
                }
            )
        elif isinstance(blk, ChoiceBlock):
            self._play_choice(scene_id, blk)

    def _play_effect(self, scene_id: str, blk: EffectBlock) -> None:
        resolved = self.resolve_effect_fallback(blk.effect)
        if resolved is None:
            self.trace.append(
                {
                    "event": "effect",
                    "scene_id": scene_id,
                    "block_id": blk.id,
                    "status": "dropped",
                    "requested": blk.effect,
                    "resolved": None,
                    "reduce_effects": self.reduce_effects,
                }
            )
            return
        clamped = self.clamp_effect_params(resolved, blk.params)
        if blk.action == "start":
            self.stage.persistent_effects[resolved] = clamped
        elif blk.action == "stop":
            self.stage.persistent_effects.pop(resolved, None)
        self.trace.append(
            {
                "event": "effect",
                "scene_id": scene_id,
                "block_id": blk.id,
                "status": "executed" if resolved == blk.effect else "fallback",
                "requested": blk.effect,
                "resolved": resolved,
                "action": blk.action,
                "params": clamped,
                "reduce_effects": self.reduce_effects,
            }
        )

    def _play_choice(self, scene_id: str, blk: ChoiceBlock) -> None:
        if not blk.options:
            return
        pre_choice_snap = StageSnapshot.from_dict(self.stage.to_dict())
        chosen = choose_option(blk, self.variables, self.choice_decisions.get(blk.id))
        apply_option(chosen, self.variables)
        self.trace.append(
            {
                "event": "choice",
                "scene_id": scene_id,
                "block_id": blk.id,
                "prompt": blk.prompt,
                "selected_option": chosen.id,
                "lineage": chosen.lineage,
                "text": chosen.text,
                "to": chosen.to,
                "variables": dict(self.variables),
            }
        )
        for ib in chosen.blocks:
            self._execute_block(scene_id, ib)
        if chosen.to is not None:
            self._jumped_scene_id = chosen.to
        elif chosen.blocks:
            self.stage = pre_choice_snap
            self.trace.append(
                {
                    "event": "choice_gather",
                    "scene_id": scene_id,
                    "block_id": blk.id,
                    "stage_restored": True,
                }
            )


__all__ = [
    "ACTION_TWEEN_SPECS",
    "MOOD_BUBBLES",
    "STRONG_EMOTION_PULSES",
    "PlayerRunner",
    "SaveSystem",
    "StageCharacterState",
    "StageSnapshot",
    "pack_storypack",
]
