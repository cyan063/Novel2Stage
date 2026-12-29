"""故事包确定性事件重放器与任意块舞台快照重建（阶段一 1.2）。

给定故事包中的任意 ``(scene_id, block_id)``（含 ``ChoiceOption.blocks`` 内部的内联块），
零副作用、毫秒级推演出该时刻的 7 槽位立绘状态、Focus 聚光灯、背景、音频、持续特效与变量表，
统一服务于 M4 审校台任意位置实时预览、播放器 Backlog 精确跳转与自动化测试断言。"""

from collections import deque
from dataclasses import dataclass
from typing import Any

from n2s.core.choices import apply_option, choose_option
from n2s.core.models import (
    ChoiceBlock,
    ChoiceOption,
    CommandBlock,
    DialogueBlock,
    EffectBlock,
    NarrationBlock,
    Scene,
    SetBlock,
    StoryPackage,
    ThoughtBlock,
)
from n2s.core.simulator import apply_set_block, evaluate_condition
from n2s.core.stage_state import ACTION_TWEEN_SPECS as ACTION_TWEEN_SPECS
from n2s.core.stage_state import MOOD_BUBBLES as MOOD_BUBBLES
from n2s.core.stage_state import STRONG_EMOTION_PULSES as STRONG_EMOTION_PULSES
from n2s.core.stage_state import StageCharacterState as StageCharacterState
from n2s.core.stage_state import StageSnapshot, present_line_focus
from n2s.core.vocab import Vocab, load_vocab


@dataclass
class ReplayPointResult:
    """重放到指定块时刻的完整快照与上下文信息。"""

    scene_id: str
    block_id: str | None
    block_index: int
    stage: StageSnapshot
    variables: dict[str, Any]
    focused_character: str | None = None
    active_choice_id: str | None = None
    in_inline_option: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "scene_id": self.scene_id,
            "block_id": self.block_id,
            "block_index": self.block_index,
            "focused_character": self.focused_character,
            "active_choice_id": self.active_choice_id,
            "in_inline_option": self.in_inline_option,
            "stage": self.stage.to_dict(),
            "variables": dict(self.variables),
        }


class StoryEventReplayer:
    """确定性故事事件重放器（支持单场景与跨场景路径快照重建）。"""

    def __init__(self, pkg: StoryPackage, *, vocab: Vocab | None = None) -> None:
        self.pkg = pkg
        self.vocab = vocab or load_vocab()
        self.placeholder_assets = {row.id for row in pkg.assets if row.resolver == "placeholder"}

    def find_scene_path(self, target_scene_id: str) -> list[tuple[str, dict[str, str]]]:
        """用 BFS 寻找从 ``entry_scene`` 到 ``target_scene_id`` 的最短可达场景链及所需选项决策。"""
        entry = self.pkg.manifest.entry_scene
        if target_scene_id not in self.pkg.scenes or entry not in self.pkg.scenes:
            return []
        if entry == target_scene_id:
            return [(entry, {})]

        queue: deque[tuple[str, list[tuple[str, dict[str, str]]]]] = deque([(entry, [(entry, {})])])
        visited: set[str] = {entry}

        while queue:
            curr_sc_id, path = queue.popleft()
            scene = self.pkg.scenes.get(curr_sc_id)
            if scene is None:
                continue

            # 1. 检查场景内 ChoiceOption.to 跳转
            for blk in scene.blocks:
                if isinstance(blk, ChoiceBlock):
                    for opt in blk.options:
                        if opt.to and opt.to in self.pkg.scenes and opt.to not in visited:
                            updated_last = (curr_sc_id, {**path[-1][1], blk.id: opt.id})
                            next_path = [*path[:-1], updated_last, (opt.to, {})]
                            if opt.to == target_scene_id:
                                return next_path
                            visited.add(opt.to)
                            queue.append((opt.to, next_path))

            # 2. 检查场景末尾 scene.next 边
            for edge in scene.next:
                if edge.to in self.pkg.scenes and edge.to not in visited:
                    next_path = [*path, (edge.to, {})]
                    if edge.to == target_scene_id:
                        return next_path
                    visited.add(edge.to)
                    queue.append((edge.to, next_path))

        return [(target_scene_id, {})]

    def replay_to_block(
        self,
        scene_id: str,
        block_id: str | None = None,
        *,
        cross_scene: bool = False,
        choice_decisions: dict[str, str | int] | None = None,
        initial_variables: dict[str, Any] | None = None,
    ) -> ReplayPointResult:
        """重放到 ``(scene_id, block_id)`` 执行完毕后的精确舞台与变量快照。

        - 若 ``block_id`` 为 ``None``，则重放完整个 ``scene_id`` 的全部块；
        - 若 ``block_id`` 位于某个 ``ChoiceOption.blocks`` 内联块中，
          会自动进入该选项并停在该内联块；
        - 若 ``cross_scene=True``，会先沿从 ``entry_scene`` 到 ``scene_id`` 的最短路径演播前置场景，
          以继承前置场景累积的变量与未显式覆盖的全局状态。
        """
        target_sc_id = scene_id if scene_id in self.pkg.scenes else self.pkg.manifest.entry_scene
        variables: dict[str, Any] = dict(initial_variables or {})
        decisions: dict[str, str | int] = dict(choice_decisions or {})
        stage = StageSnapshot()

        if cross_scene:
            sc_path = self.find_scene_path(target_sc_id)
            for prefix_sc_id, auto_decisions in sc_path[:-1]:
                merged_dec = {**auto_decisions, **decisions}
                prefix_scene = self.pkg.scenes[prefix_sc_id]
                self._replay_scene_internal(
                    prefix_scene,
                    target_block_id=None,
                    stage=stage,
                    variables=variables,
                    decisions=merged_dec,
                )

        scene = self.pkg.scenes[target_sc_id]
        return self._replay_scene_internal(
            scene,
            target_block_id=block_id,
            stage=stage,
            variables=variables,
            decisions=decisions,
        )

    def _replay_scene_internal(
        self,
        scene: Scene,
        *,
        target_block_id: str | None,
        stage: StageSnapshot,
        variables: dict[str, Any],
        decisions: dict[str, str | int],
    ) -> ReplayPointResult:
        stage.on_stage.clear()
        stage.persistent_effects.clear()
        stage.item = None
        stage.ambient = None
        stage.timeline = scene.timeline
        focused_cid: str | None = None
        active_choice_id: str | None = None
        in_inline_option: str | None = None
        last_idx = 0
        last_blk_id: str | None = None

        def focus_char(cid: str | None, new_expr: str | None = None) -> None:
            nonlocal focused_cid
            focused_cid = cid if cid in stage.on_stage else None
            stage.focus(cid, new_expr)

        def execute_non_choice(blk: Any) -> None:
            if isinstance(blk, CommandBlock):
                stage.apply_command(
                    blk,
                    self.placeholder_assets,
                    default_variant=scene.character_variants.get(blk.character or ""),
                )
                if blk.command == "hide" and blk.character and focused_cid == blk.character:
                    focus_char(None)
            elif isinstance(blk, EffectBlock):
                spec = self.vocab.effects.get(blk.effect)
                if spec and spec.kind == "persistent":
                    if blk.action == "start":
                        stage.persistent_effects[blk.effect] = dict(blk.params or {})
                    elif blk.action == "stop":
                        stage.persistent_effects.pop(blk.effect, None)
            elif isinstance(blk, SetBlock):
                apply_set_block(blk, variables)
            elif isinstance(blk, (DialogueBlock, ThoughtBlock, NarrationBlock)):
                spk = blk.speaker if isinstance(blk, (DialogueBlock, ThoughtBlock)) else blk.actor
                focus = present_line_focus(blk, spk, stage)
                if focus != spk and spk in stage.on_stage and blk.expression:
                    stage.on_stage[spk].expression = blk.expression
                focus_char(focus, blk.expression if focus == spk else None)
                stage.apply_action(spk, blk.action)
                stage.settle_performances(blk, self.vocab)
                if blk.id != target_block_id:
                    stage.item = None

        for idx, blk in enumerate(scene.blocks):
            last_idx = idx
            last_blk_id = blk.id
            is_target_top = target_block_id is not None and blk.id == target_block_id

            # 检查目标块是否位于当前 ChoiceBlock 的某个选项内联块中
            target_opt_for_inline: ChoiceOption | None = None
            if isinstance(blk, ChoiceBlock) and target_block_id is not None and not is_target_top:
                for opt in blk.options:
                    if any(ib.id == target_block_id for ib in opt.blocks):
                        target_opt_for_inline = opt
                        break

            blk_cond = getattr(blk, "condition", None)
            # 若明确指定预览 target_block_id，即使默认变量下前置条件未开启也演播该块
            if (
                blk_cond is not None
                and not is_target_top
                and target_opt_for_inline is None
                and not evaluate_condition(blk_cond, variables)
            ):
                continue

            if isinstance(blk, ChoiceBlock):
                if is_target_top:
                    active_choice_id = blk.id
                    break

                if not blk.options:
                    continue

                pre_choice_snap = StageSnapshot.from_dict(stage.to_dict())
                pre_focused = focused_cid

                if target_opt_for_inline is not None:
                    chosen = target_opt_for_inline
                else:
                    chosen = choose_option(blk, variables, decisions.get(blk.id))

                apply_option(chosen, variables)

                hit_inline = False
                for ib in chosen.blocks:
                    is_target_ib = target_block_id is not None and ib.id == target_block_id
                    ib_cond = getattr(ib, "condition", None)
                    if (
                        ib_cond is not None
                        and not is_target_ib
                        and not evaluate_condition(ib_cond, variables)
                    ):
                        continue
                    execute_non_choice(ib)
                    if is_target_ib:
                        last_blk_id = ib.id
                        in_inline_option = chosen.id
                        hit_inline = True
                        break

                if hit_inline:
                    break

                # 若选项无跨场景跳转，内联块演完后恢复进入 ChoiceBlock 前的舞台快照（Inline Gather）
                if chosen.to is None and chosen.blocks:
                    stage = pre_choice_snap
                    focused_cid = pre_focused
                elif chosen.to is not None and target_block_id is None:
                    break
                continue

            execute_non_choice(blk)
            if is_target_top:
                break

        return ReplayPointResult(
            scene_id=scene.id,
            block_id=last_blk_id,
            block_index=last_idx,
            stage=stage,
            variables=variables,
            focused_character=focused_cid,
            active_choice_id=active_choice_id,
            in_inline_option=in_inline_option,
        )


def replay_to_block(
    pkg: StoryPackage,
    scene_id: str,
    block_id: str | None = None,
    *,
    cross_scene: bool = False,
    choice_decisions: dict[str, str | int] | None = None,
    initial_variables: dict[str, Any] | None = None,
    vocab: Vocab | None = None,
) -> ReplayPointResult:
    """便捷函数：重放故事包至指定场景与块，返回 ``ReplayPointResult``。"""
    replayer = StoryEventReplayer(pkg, vocab=vocab)
    return replayer.replay_to_block(
        scene_id,
        block_id,
        cross_scene=cross_scene,
        choice_decisions=choice_decisions,
        initial_variables=initial_variables,
    )
