"""Apply segment annotations to the current cast and emit stage commands."""

from dataclasses import dataclass, field
from itertools import permutations
from typing import Literal

from n2s.core.entrance import Departure, Entrance, default_timing, time_phases
from n2s.core.ids import block_id
from n2s.core.models import CommandBlock, TransitionSpec
from n2s.core.models_internal import (
    EntityCharacter,
    EntityTable,
    ScenePlan,
    Segment,
    SegmentAnnotation,
    StageEvent,
)
from n2s.stages.ai.quote_roles import REPORTED
from n2s.stages.det.stage_layout import (
    _SLOT_ORDER,
    _UNPLACED_ROLES,
    DEFAULT_ALLOCATION_ORDER,
    LEFT_WING_SLOTS,
    RIGHT_WING_SLOTS,
    SLOT_X,
    STAGE_SLOTS,
    S5Config,
    _default_facing,
    _facing_toward,
    _offscreen_anchor,
    _OnStageSlot,
    _relation_cost,
    _turn_origin,
    resolve_baseline_expression,
)
from n2s.stages.identity import is_attribution_lead


def _group_timing(side, positions, expression, action):
    # 同侧队列按最远落点统一步速，避免队尾追上前面的人。
    edge = -1 if side == "left" else len(STAGE_SLOTS)
    span = max(abs(_SLOT_ORDER[pos] - edge) for pos in positions)
    pace = default_timing(expression, action)
    pace.duration_ms = round(pace.duration_ms * (1 + 0.16 * (span - 1)))
    return pace


@dataclass
class StageTracker:
    """跟踪同一场景内的站位，七槽布局兼容没有精确坐标的标注。"""

    scene_plan: ScenePlan
    entities: EntityTable
    cfg: S5Config = field(default_factory=S5Config)
    seg_order: dict[str, int] = field(default_factory=dict)
    para_order: dict[str, int] = field(default_factory=dict)
    seg_to_para: dict[str, str] = field(default_factory=dict)
    companion_of: dict[str, str] = field(default_factory=dict)
    relations: dict[tuple[str, str], str] = field(default_factory=dict)
    narrator_mode: Literal["interactive", "introspective", "offstage"] = "offstage"
    on_stage: list[_OnStageSlot] = field(default_factory=list)
    out_of_view: set[str] = field(default_factory=set)
    offscreen_waiting: dict[str, Literal["SL", "SR"]] = field(default_factory=dict)
    portals: dict[str, str] = field(default_factory=dict)
    # A routed exit remembers the door side and the vacated slot until re-entry.
    exited_in_scene: dict[str, tuple[str, str] | None] = field(default_factory=dict)
    reveal_after: set[str] = field(default_factory=set)
    initial_commands: list[CommandBlock] = field(default_factory=list)
    effective_present: set[str] = field(default_factory=set)
    step: int = 0
    _cmd_seq: int = 0
    _deferred_presence_anchor: str | None = None

    _characters: dict[str, EntityCharacter] = field(init=False)

    def __post_init__(self) -> None:
        self._characters = {c.id: c for c in self.entities.characters}
        if not self.effective_present:
            self.effective_present = set(self.scene_plan.characters_present)

    def _next_cmd_id(self, seg_id: str) -> str:
        self._cmd_seq += 1
        return block_id(seg_id, "command", self._cmd_seq)

    def _can_show_portrait(self, char_id: str | None, *, is_narration: bool = False) -> bool:
        if not char_id or char_id in ("char_unknown", "char_crowd", "char_narrator"):
            return False
        if is_narration and self.effective_present and char_id not in self.effective_present:
            return False
        character = self._characters.get(char_id)
        return character is not None and (
            not character.is_narrator or self.narrator_mode in ("interactive", "introspective")
        )

    def _find_slot(self, char_id: str) -> _OnStageSlot | None:
        for slot in self.on_stage:
            if slot.character_id == char_id:
                return slot
        return None

    def _is_before_named(self, char_id: str, seg_id: str) -> bool:
        """判断当前片段是否早于该角色首次道出真名的位置（用于名字栏防剧透代称）。"""
        char_obj = self._characters.get(char_id)
        if char_obj is None or char_obj.is_narrator:
            return False
        if char_obj.first_named_segment_id and self.seg_order:
            cur_idx = self.seg_order.get(seg_id)
            named_idx = self.seg_order.get(char_obj.first_named_segment_id)
            if cur_idx is not None and named_idx is not None:
                if cur_idx == named_idx:
                    return seg_id in self.reveal_after or bool(char_obj.default_anonymous_label)
                return cur_idx < named_idx
        if char_obj.first_named_paragraph and self.para_order:
            para_id = self.seg_to_para.get(seg_id) or seg_id.split(".")[0]
            cur_p = self.para_order.get(para_id)
            named_p = self.para_order.get(char_obj.first_named_paragraph)
            if cur_p is not None and named_p is not None:
                return cur_p < named_p
        return False

    def _allocate_slot(
        self,
        partner_pos: str | None = None,
        *,
        char_id: str | None = None,
        is_companion: bool = False,
    ) -> str:
        """为新上台角色挑选槽位（支持实际同行与互动对象）。"""
        occupied = {s.position for s in self.on_stage}
        if char_id and char_id in self.companion_of:
            leader_slot = self._find_slot(self.companion_of[char_id])
            if leader_slot is not None:
                l_ord = _SLOT_ORDER.get(leader_slot.position, 3)
                pref = (
                    (*RIGHT_WING_SLOTS, "M", *LEFT_WING_SLOTS)
                    if l_ord >= 4
                    else (*LEFT_WING_SLOTS, "M", *RIGHT_WING_SLOTS)
                )
                for candidate in pref:
                    if candidate not in occupied:
                        return candidate
        if char_id and not is_companion:
            for slot in self.on_stage:
                bond = self.relations.get(tuple(sorted((char_id, slot.character_id))))
                if bond and not slot.backstage:
                    partner_pos = slot.position
                    is_companion = bond == "close"
                    break
        if partner_pos is not None:
            p_ord = _SLOT_ORDER.get(partner_pos, 3)
            if is_companion:
                # 随行同伴（如 R1 闰土拖出身后的水生）：分配在同一翼外侧槽位（R2 -> R3）
                if p_ord >= 4:
                    pref = (*RIGHT_WING_SLOTS, "M", *LEFT_WING_SLOTS)
                else:
                    pref = (*LEFT_WING_SLOTS, "M", *RIGHT_WING_SLOTS)
            elif p_ord <= 3:
                # 互动对象在左翼或正中（如对 L1 的“我”说话），优先分配右翼槽位相对而视
                pref = (*RIGHT_WING_SLOTS, "M", *LEFT_WING_SLOTS)
            else:
                # 互动对象在右翼（如母亲对 R1 的闰土说话），优先分配左翼槽位（L2 -> L3）与“我”同侧
                pref = (*LEFT_WING_SLOTS, "M", *RIGHT_WING_SLOTS)
        elif not self.on_stage and len(self.effective_present) == 1:
            pref = ("M", *DEFAULT_ALLOCATION_ORDER)
        else:
            pref = DEFAULT_ALLOCATION_ORDER

        for candidate in pref:
            if candidate not in occupied:
                return candidate
        return "R3"

    def _stage_capacity(self) -> int:
        return max(1, min(self.cfg.max_on_stage, len(STAGE_SLOTS)))

    def _event_ids(self, ids: list[str]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(self.entities.id_redirects.get(cid, cid) for cid in ids))

    def _group_leader(self, ann, primary, subjects):
        leader = self.entities.id_redirects.get(ann.with_character, ann.with_character)
        if primary in subjects and leader in subjects and primary != leader:
            return leader
        return None

    def _event_layout(self, event: StageEvent, subjects: tuple[str, ...]) -> dict[str, str]:
        """Plan the whole event before mutating any occupied slots."""
        current = {s.character_id: s.position for s in self.on_stage}
        if event.kind == "swap":
            if len(subjects) != 2 or any(cid not in current for cid in subjects):
                return {}
            first, second = subjects
            return {first: current[second], second: current[first]}
        anchors = self._event_ids(event.anchors)
        if any(
            cid in subjects
            or cid in self.out_of_view
            or cid in self.exited_in_scene
            or not self._can_show_portrait(cid)
            for cid in anchors
        ):
            return {}
        movable = tuple(cid for cid in subjects if event.kind == "move" or cid not in current)
        movable += tuple(cid for cid in anchors if cid not in current)
        if not movable:
            return {}
        occupied = {position for cid, position in current.items() if cid not in movable}
        if len(occupied) + len(movable) > self._stage_capacity():
            return {}
        free = tuple(pos for pos in DEFAULT_ALLOCATION_ORDER if pos not in occupied)
        if movable == subjects and len(subjects) == 1 and not event.relation:
            if event.x is not None:
                return {subjects[0]: min(free, key=lambda pos: abs(SLOT_X[pos] - event.x))}
            previous = self.exited_in_scene.get(subjects[0])
            if previous and not anchors and previous[1] in free:
                return {subjects[0]: previous[1]}
        if not current and len(movable) == 1 and event.relation is None:
            free = ("M", *(pos for pos in free if pos != "M"))
        best: dict[str, str] = {}
        best_rank: tuple[int, int] | None = None
        for slots in permutations(free, len(movable)):
            placement = dict(zip(movable, slots, strict=True))
            order = tuple(_SLOT_ORDER[placement.get(cid) or current[cid]] for cid in subjects)
            anchor_order = tuple(_SLOT_ORDER[placement.get(cid) or current[cid]] for cid in anchors)
            cost = _relation_cost(event.relation, order, anchor_order)
            if cost is None:
                continue
            movement = sum(
                abs(_SLOT_ORDER[current[cid]] - _SLOT_ORDER[pos])
                for cid, pos in placement.items()
                if cid in current
            )
            rank = (cost, movement)
            if best_rank is None or rank < best_rank:
                best, best_rank = placement, rank
        return best

    def _stage_event_commands(
        self, ann: SegmentAnnotation, primary: str | None
    ) -> list[CommandBlock]:
        cmds: list[CommandBlock] = []
        for event in ann.staging_events:
            if event.kind == "look":
                continue
            subjects = self._event_ids(event.subjects)
            if event.kind == "exit":
                # 退场句可能是人物在本镜头的唯一画面。
                if (
                    event.at_sentence is None
                    or not event.evidence_text
                    or ann.presence == "offscreen"
                    or ann.condition
                    or ann.needs_review
                ):
                    continue
                subjects = tuple(
                    cid
                    for cid in subjects
                    if cid not in self.offscreen_waiting
                    and cid not in self.out_of_view
                    and cid not in self.exited_in_scene
                )
                if not subjects:
                    continue
            if event.kind == "offscreen":
                for cid in subjects:
                    self.out_of_view.add(cid)
                    hidden = self._hide_character(cid, ann.segment_id, cut=True)
                    if hidden is not None:
                        cmds.append(hidden)
                continue
            if not all(
                self._can_show_portrait(cid)
                and (
                    event.kind == "enter"
                    or (event.kind == "place" and ann.evidence == "override")
                    or (cid not in self.exited_in_scene and cid not in self.out_of_view)
                    or (
                        event.kind == "place"
                        and cid not in self.out_of_view
                        and event.at_sentence is not None
                        and event.evidence_text
                        and not (ann.condition or ann.needs_review)
                    )
                )
                for cid in subjects
            ):
                continue
            anchors = self._event_ids(event.anchors)
            if event.kind == "move" and event.distance is not None and event.x is None:
                mover = self._find_slot(subjects[0]) if len(subjects) == 1 else None
                target = self._find_slot(anchors[0]) if len(anchors) == 1 else None
                if not mover or not target or mover.backstage or target.backstage:
                    continue
                side = -1 if mover.screen_x < target.screen_x else 1
                x = round(target.screen_x + side * event.distance, 6)
                event = event.model_copy(update={"x": min(0.95, max(0.05, x))})
            layout = self._event_layout(event, subjects)
            origin = event.origin or self.portals.get(event.portal)
            if event.kind == "enter" and layout:
                if not origin and not event.portal and len(subjects) == 1:
                    previous = self.exited_in_scene.get(subjects[0])
                    if previous:
                        origin = previous[0]
                if not origin and (event.portal or len(subjects) > 1):
                    first = next((layout[c] for c in subjects if c in layout), "M")
                    origin = "right" if _offscreen_anchor(first) == "SR" else "left"
                if event.portal and origin:
                    self.portals[event.portal] = origin
            swap_x = {s.character_id: s.x for s in self.on_stage} if event.kind == "swap" else {}
            group_pace = None
            if (
                event.kind == "enter"
                and origin in ("left", "right")
                and len(subjects) > 1
                and layout
            ):
                # The guide walks furthest so the follower never has to pass them.
                leader = self._group_leader(ann, primary, subjects)
                if (
                    leader
                    and len(layout) == len(subjects) == 2
                    and not event.relation
                    and not anchors
                ):
                    layout[leader], layout[primary] = sorted(
                        layout.values(), key=_SLOT_ORDER.__getitem__, reverse=origin == "left"
                    )
                group_pace = _group_timing(
                    origin, layout.values(), event.entry_expression or ann.expression, ann.action
                )
            for cid, position in layout.items():
                slot = self._find_slot(cid)
                directed = subjects == (cid,)
                x = event.x if directed else None
                depth = event.depth if directed else None
                if slot is not None:
                    if event.kind == "swap":
                        partner = next(other for other in subjects if other != cid)
                        x = swap_x[partner]
                    elif x is None and slot.position == position:
                        x = slot.x
                    depth = slot.depth if depth is None else depth
                    if (slot.position, slot.x, slot.depth) != (position, x, depth):
                        distance = abs(_SLOT_ORDER[position] - _SLOT_ORDER[slot.position])
                        if x is not None or slot.x is not None:
                            distance = abs((x or SLOT_X[position]) - slot.screen_x) / 0.14
                        pace = default_timing(ann.expression, ann.action)
                        beats = 0.5 + 0.28 * distance
                        if event.kind == "swap":
                            # Leave time to pass behind the other actor and turn back.
                            beats += 0.4
                            slot.facing = _facing_toward(position, layout[partner], "none")
                        elif len(anchors) == 1 and (anchor := self._find_slot(anchors[0])):
                            slot.facing = (
                                "left" if (x or SLOT_X[position]) > anchor.screen_x else "right"
                            )
                        slot.position, slot.x, slot.depth = position, x, depth
                        cmds.append(
                            CommandBlock(
                                id=self._next_cmd_id(ann.segment_id),
                                command="move",
                                character=cid,
                                to_position=position,
                                facing=slot.facing,
                                extensions=slot.placement(explicit=event.depth is not None),
                                duration=round(
                                    (event.duration_ms or pace.duration_ms * beats) / 1000, 3
                                ),
                            )
                        )
                    continue
                character = self._characters[cid]
                variant = self.scene_plan.character_variants.get(cid)
                slot = _OnStageSlot(
                    character_id=cid,
                    position=position,
                    facing=_default_facing(position),
                    expression=resolve_baseline_expression(character, variant),
                    variant=variant,
                    backstage=ann.presence == "silhouette" and cid == (ann.actor or ann.speaker),
                    x=x,
                    depth=depth or 0,
                    last_active_step=self.step,
                )
                self.on_stage.append(slot)
                self.out_of_view.discard(cid)
                self.exited_in_scene.pop(cid, None)
                self.offscreen_waiting.pop(cid, None)
                is_entry = event.kind == "enter" and cid in subjects
                extensions = slot.placement()
                from_position = None
                if is_entry:
                    is_primary = cid == primary
                    if event.entry_expression:
                        slot.expression = event.entry_expression
                    elif is_primary and ann.action in ("enter", "rush_in") and ann.expression:
                        slot.expression = ann.expression
                    step = group_pace or default_timing(
                        slot.expression, ann.action if is_primary else "enter"
                    )
                    wing = _offscreen_anchor(position)
                    origin = origin or ("right" if wing == "SR" else "left")
                    if origin in ("left", "right") and not ann.target:
                        slot.facing = "left" if origin == "right" else "right"
                    entrance = Entrance(
                        origin=origin, arc=event.arc, steps=time_phases(event.phases, step, origin)
                    )
                    extensions["n2s.entrance"] = entrance.model_dump(exclude_none=True)
                    extensions["n2s.entrance_sentence"] = event.at_sentence or 0
                    from_position = {"left": "SL", "right": "SR"}.get(origin)
                    transition = TransitionSpec(
                        type="slide", duration=sum(s.duration_ms for s in entrance.steps) / 1000
                    )
                elif event.at_sentence is not None:
                    transition = TransitionSpec(type="fade", duration=0.35)
                else:
                    transition = TransitionSpec(type="instant", duration=0)
                cmds.append(
                    CommandBlock(
                        id=self._next_cmd_id(ann.segment_id),
                        command="show",
                        character=cid,
                        position=position,
                        from_position=from_position,
                        facing=slot.facing,
                        variant=variant,
                        expression=slot.expression,
                        backstage=slot.backstage,
                        transition=transition,
                        extensions=extensions,
                    )
                )
        return cmds

    def _look_commands(self, ann: SegmentAnnotation) -> list[CommandBlock]:
        cmds: list[CommandBlock] = []
        for event in ann.staging_events:
            if event.kind != "look":
                continue
            anchors = [
                slot.screen_x
                for cid in self._event_ids(event.anchors)
                if (slot := self._find_slot(cid)) is not None
            ]
            if not anchors:
                continue
            for cid in self._event_ids(event.subjects):
                slot = self._find_slot(cid)
                if slot is None:
                    continue
                delta = sum(anchors) - slot.screen_x * len(anchors)
                if not delta:
                    continue
                facing = "right" if delta > 0 else "left"
                if facing != slot.facing:
                    slot.facing = facing
                    cmds.append(
                        CommandBlock(
                            id=self._next_cmd_id(ann.segment_id),
                            command="move",
                            character=cid,
                            to_position=slot.position,
                            facing=facing,
                            duration=0.2,
                        )
                    )
        return cmds

    def _hide_character(
        self, cid: str, seg_id: str, *, fall: bool = False, cut: bool = False
    ) -> CommandBlock | None:
        slot = self._find_slot(cid)
        if slot is None:
            return None
        self.on_stage.remove(slot)
        transition = (
            TransitionSpec(type="instant", duration=0)
            if cut
            else TransitionSpec(type="drop", duration=0.45)
            if fall
            else TransitionSpec(type="slide", duration=0.35)
        )
        return CommandBlock(
            id=self._next_cmd_id(seg_id),
            command="hide",
            character=cid,
            to_position=None if cut or fall else _offscreen_anchor(slot.position),
            transition=transition,
        )

    def restore_from_snapshot(self, snapshot: list[_OnStageSlot], anchor_seg_id: str) -> None:
        """从跨场景舞台栈或上一同地场景恢复在台角色（0s instant，100% 原槽位与原朝向）。"""
        cap = self._stage_capacity()
        for saved in snapshot[:cap]:
            cid = self.entities.id_redirects.get(saved.character_id, saved.character_id)
            if not self._can_show_portrait(cid) or self._find_slot(cid) is not None:
                continue
            variant = self.scene_plan.character_variants.get(cid, saved.variant)
            backstage = saved.backstage
            slot = _OnStageSlot(
                character_id=cid,
                position=saved.position,
                x=saved.x,
                depth=saved.depth,
                facing=saved.facing,
                expression=saved.expression,
                variant=variant,
                backstage=backstage,
                last_active_step=self.step,
            )
            self.on_stage.append(slot)
            self.initial_commands.append(
                CommandBlock(
                    id=self._next_cmd_id(anchor_seg_id),
                    command="show",
                    character=cid,
                    variant=variant,
                    expression=slot.expression,
                    backstage=backstage,
                    position=slot.position,
                    facing=slot.facing,
                    extensions=slot.placement(),
                    transition=TransitionSpec(type="instant", duration=0.0),
                )
            )

    @staticmethod
    def _has_human_stage_presence(ann: SegmentAnnotation) -> bool:
        if ann.presence in ("offscreen", "exit"):
            return False
        if ann.stage_from_events:
            return any(e.kind in ("place", "enter", "move", "swap") for e in ann.staging_events)
        return bool(ann.staging_events) or any(
            cid and cid not in _UNPLACED_ROLES for cid in (ann.speaker, ann.actor)
        )

    def _emit_presence_seed(
        self,
        anchor_seg_id: str,
        ann: SegmentAnnotation,
        transition: TransitionSpec,
    ) -> list[CommandBlock]:
        """为已在屋内的角色生成初始或迟滞淡入布景命令。"""
        emitted: list[CommandBlock] = []
        if (
            self.narrator_mode == "interactive"
            and "char_narrator_self" not in self.out_of_view
            and "char_narrator_self" not in self.exited_in_scene
            and ann.presence == "on_stage"
            and not any("char_narrator_self" in e.subjects for e in ann.staging_events)
            and "char_narrator_self" in (ann.actor, ann.speaker)
            and self._can_show_portrait("char_narrator_self")
            and self._find_slot("char_narrator_self") is None
            and len(self.on_stage) < self._stage_capacity()
        ):
            n_obj = self._characters.get("char_narrator_self")
            n_expr = n_obj.default_expression if n_obj else "neutral"
            n_var = self.scene_plan.character_variants.get("char_narrator_self")
            self.on_stage.append(
                _OnStageSlot(
                    character_id="char_narrator_self",
                    position="L1",
                    facing="right",
                    expression=n_expr,
                    variant=n_var,
                    backstage=False,
                    last_active_step=self.step,
                )
            )
            emitted.append(
                CommandBlock(
                    id=self._next_cmd_id(anchor_seg_id),
                    command="show",
                    character="char_narrator_self",
                    variant=n_var,
                    expression=n_expr,
                    backstage=False,
                    position="L1",
                    facing="right",
                    transition=transition.model_copy(),
                )
            )

        explicit_subjects = {
            cid
            for event in ann.staging_events
            if event.kind in ("place", "enter", "move", "offscreen")
            for cid in self._event_ids(event.subjects)
        }
        if ann.presence != "on_stage" or ann.action in ("enter", "rush_in"):
            return emitted
        raw_primary = ann.speaker if ann.block_type in ("dialogue", "thought") else ann.actor
        primary = self.entities.id_redirects.get(raw_primary, raw_primary) if raw_primary else None
        target = self.entities.id_redirects.get(ann.target, ann.target) if ann.target else None
        if target == primary:
            target = None

        # 无条件的开场站位沿用布景时机，带句内锚点的事件由 seed_initial_presence 排除。
        if (
            ann.staging_events
            and not ann.condition
            and all(event.kind == "place" for event in ann.staging_events)
        ):
            for cmd in self._stage_event_commands(ann, primary):
                cmd.transition = transition.model_copy()
                emitted.append(cmd)

        is_narr = ann.block_type == "narration"
        p_char = self._characters.get(primary)
        is_narrator_char = bool(p_char and p_char.is_narrator)
        can_seed_primary = (
            primary is not None
            and primary not in explicit_subjects
            and primary not in self.out_of_view
            and primary not in self.exited_in_scene
            and self._can_show_portrait(primary, is_narration=is_narr)
            and self._find_slot(primary) is None
            and (
                ann.block_type == "dialogue"
                or (
                    is_narr
                    and (
                        not is_narrator_char
                        or (ann.expression is not None and ann.expression != "neutral")
                        or ann.action != "none"
                    )
                )
            )
        )
        if can_seed_primary and primary is not None:
            if len(self.on_stage) >= self._stage_capacity():
                return emitted
            t_slot = self._find_slot(target) if target else None
            pos = self._allocate_slot(t_slot.position if t_slot else None, char_id=primary)
            facing = _facing_toward(pos, t_slot.position if t_slot else None, ann.action)
            variant = self.scene_plan.character_variants.get(primary)
            # 仅当该片段本身即当前布景锚点时才直接带出非基线表情，
            # 避免把后句情绪提前挂到开场站桩上
            expr = (
                ann.expression
                if (
                    ann.segment_id == anchor_seg_id
                    and ann.expression
                    and ann.expression != "neutral"
                )
                else resolve_baseline_expression(p_char, variant)
            )
            self.on_stage.append(
                _OnStageSlot(
                    character_id=primary,
                    position=pos,
                    facing=facing,
                    expression=expr,
                    variant=variant,
                    backstage=False,
                    last_active_step=self.step,
                )
            )
            emitted.append(
                CommandBlock(
                    id=self._next_cmd_id(anchor_seg_id),
                    command="show",
                    character=primary,
                    variant=variant,
                    expression=expr,
                    backstage=False,
                    position=pos,
                    facing=facing,
                    transition=transition.model_copy(),
                    extensions=_turn_origin(ann) if ann.segment_id == anchor_seg_id else {},
                )
            )
        return emitted

    def seed_initial_presence(
        self,
        scene_segments: list[Segment],
        ann_by_seg: dict[str, SegmentAnnotation],
    ) -> None:
        """仅当首个在场片段前没有独立叙述时，才在场景起点布景。"""
        if self.narrator_mode == "introspective":
            return
        for index, seg in enumerate(scene_segments):
            ann = ann_by_seg.get(seg.id)
            if ann is None or not self._has_human_stage_presence(ann):
                continue
            if ann.stage_from_events or any(e.at_sentence is not None for e in ann.staging_events):
                return
            lead = scene_segments[0]
            if index == 0 or (
                index == 1 and is_attribution_lead(lead, seg, ann_by_seg.get(lead.id))
            ):
                instant = TransitionSpec(type="instant", duration=0.0)
                self.initial_commands.extend(self._emit_presence_seed(lead.id, ann, instant))
            else:
                self._deferred_presence_anchor = seg.id
            return

    def commands_for_sentences(
        self, ann: SegmentAnnotation, sentence_count: int = 1
    ) -> dict[int, list[CommandBlock]]:
        """Advance blocking in source order, including secondary actors with later entrances."""
        groups: dict[int, list[StageEvent]] = {}
        actor_line = None
        for event in ann.staging_events:
            line = event.at_sentence or 0
            groups.setdefault(line, []).append(event)
            if ann.actor in event.subjects and (actor_line is None or line < actor_line):
                actor_line = line
        if actor_line is None and ann.actor and self._find_slot(ann.actor) is not None:
            actor_line = 0
            groups.setdefault(0, [])
        primary = self.entities.id_redirects.get(ann.actor, ann.actor) if ann.actor else None
        result: dict[int, list[CommandBlock]] = {}
        for line, events in sorted(groups.items()):
            local = ann.model_copy(update={"staging_events": events})
            if line != actor_line:
                local.actor = None
                local.target = None
                local.action = "none"
            elif local.target and not self._find_slot(local.target):
                if not any(local.target in e.subjects or local.target in e.anchors for e in events):
                    local.target = None
            commands = self.commands_before_segment(local)
            if commands:
                result.setdefault(line, []).extend(commands)
            # S8 将句前命令按序播放。退场先腾出槽位，再处理下一句的登场。
            if line + 1 < sentence_count:
                for event in events:
                    if event.kind == "exit" and event.at_sentence is not None:
                        hidden = self._exit_group(event, ann, primary)
                        if hidden:
                            result.setdefault(line + 1, []).extend(hidden)
        return result

    def _enter_primary(self, primary, target, ann, seg_id, cmds) -> None:
        leader_id = self.companion_of.get(primary)
        leader_slot = self._find_slot(leader_id) if leader_id else None
        target_slot = self._find_slot(target) if target else None
        my_pos = self._allocate_slot(
            (
                leader_slot.position
                if leader_slot
                else (target_slot.position if target_slot else None)
            ),
            char_id=primary,
            is_companion=(leader_slot is not None),
        )
        previous = self.exited_in_scene.pop(primary, None)
        waiting_wing = self.offscreen_waiting.pop(primary, None)
        if previous:
            side, position = previous
            waiting_wing = "SR" if side == "right" else "SL"
            if not any(slot.position == position for slot in self.on_stage):
                my_pos = position
        facing = (
            leader_slot.facing
            if leader_slot is not None
            else _facing_toward(my_pos, target_slot.position if target_slot else None, ann.action)
        )
        c_obj = self._characters.get(primary)
        variant = self.scene_plan.character_variants.get(primary)
        expr = (
            ann.expression
            if (ann.expression and ann.expression != "neutral")
            else resolve_baseline_expression(c_obj, variant)
        )
        backstage = ann.presence == "silhouette"

        is_introspective_fade = (
            (primary == "char_narrator_self" and self.narrator_mode == "introspective")
            or self.scene_plan.timeline == "imagined"
            or my_pos in ("M", "center")
        )
        is_slide_entry = (
            not is_introspective_fade
            or waiting_wing is not None
            or ann.action
            in (
                "enter",
                "rush_in",
                "step_forward",
                "jump",
            )
        )
        from_pos = (waiting_wing or _offscreen_anchor(my_pos)) if is_slide_entry else None
        extensions = {} if leader_slot else _turn_origin(ann)
        if is_slide_entry:
            dur = 0.38
            if ann.action in ("enter", "rush_in") and not backstage:
                step = default_timing(expr, ann.action)
                entrance = Entrance(origin="right" if from_pos == "SR" else "left", steps=[step])
                extensions["n2s.entrance"] = entrance.model_dump(exclude_none=True)
                dur = step.duration_ms / 1000
            trans = TransitionSpec(type="slide", duration=dur)
        else:
            trans = TransitionSpec(type="fade", duration=0.35)

        self.on_stage.append(
            _OnStageSlot(
                character_id=primary,
                position=my_pos,
                facing=facing,
                expression=expr,
                variant=variant,
                backstage=backstage,
                last_active_step=self.step,
            )
        )
        cmds.append(
            CommandBlock(
                id=self._next_cmd_id(seg_id),
                command="show",
                character=primary,
                variant=variant,
                expression=expr,
                backstage=backstage,
                position=my_pos,
                from_position=from_pos,
                facing=facing,
                transition=trans,
                extensions=extensions,
            )
        )

    def _update_primary(self, primary, target, ann, seg_id, cmds) -> None:
        # 已在台角色：检查遮挡变化、原地转向、表情变化
        slot = self._find_slot(primary)
        if slot is not None:
            target_slot = self._find_slot(target) if target else None
            new_facing = slot.facing
            if target_slot or ann.action == "turn_away":
                new_facing = _facing_toward(
                    slot.position,
                    target_slot.position if target_slot else None,
                    ann.action,
                )
            now_backstage = ann.presence == "silhouette"
            if slot.backstage != now_backstage:
                slot.backstage = now_backstage
                slot.facing = new_facing
                if ann.expression:
                    slot.expression = ann.expression
                cmds.append(
                    CommandBlock(
                        id=self._next_cmd_id(seg_id),
                        command="show",
                        character=primary,
                        variant=slot.variant,
                        expression=slot.expression,
                        backstage=now_backstage,
                        position=slot.position,
                        facing=slot.facing,
                        extensions=_turn_origin(ann),
                        transition=TransitionSpec(type="fade", duration=0.3),
                    )
                )
            else:
                if new_facing != slot.facing:
                    slot.facing = new_facing
                    cmds.append(
                        CommandBlock(
                            id=self._next_cmd_id(seg_id),
                            command="move",
                            character=primary,
                            to_position=slot.position,
                            facing=new_facing,
                            extensions=_turn_origin(ann),
                            duration=0.2,
                        )
                    )
                if (
                    ann.block_type == "narration"
                    and ann.expression
                    and ann.expression != slot.expression
                ):
                    slot.expression = ann.expression
                    cmds.append(
                        CommandBlock(
                            id=self._next_cmd_id(seg_id),
                            command="expression",
                            character=primary,
                            expression=ann.expression,
                        )
                    )
                elif ann.block_type in ("dialogue", "thought") and ann.expression:
                    slot.expression = ann.expression

    def commands_before_segment(self, ann: SegmentAnnotation) -> list[CommandBlock]:
        """根据当前片段标注推导需插入在该片段前的舞台命令列表。"""
        self.step += 1
        cmds: list[CommandBlock] = []
        seg_id = ann.segment_id
        if self._deferred_presence_anchor == seg_id:
            self._deferred_presence_anchor = None
            cmds.extend(
                self._emit_presence_seed(
                    seg_id,
                    ann,
                    TransitionSpec(type="fade", duration=0.35),
                )
            )

        raw_primary = ann.speaker if ann.block_type in ("dialogue", "thought") else ann.actor
        primary = self.entities.id_redirects.get(raw_primary, raw_primary) if raw_primary else None
        target = self.entities.id_redirects.get(ann.target, ann.target) if ann.target else None
        if target == primary or (
            target and self.effective_present and target not in self.effective_present
        ):
            target = None

        if (
            primary is not None
            and ann.action in ("enter", "rush_in")
            and ann.presence == "on_stage"
        ):
            self.out_of_view.discard(primary)
        stage_commands = self._stage_event_commands(ann, primary)
        cmds.extend(stage_commands)

        # 1. 刷新在台角色活跃步数（常驻不因闲置踢下台，仅用于满员时的淘汰优先级）
        for cid in (primary, target):
            if cid:
                slot = self._find_slot(cid)
                if slot is not None:
                    slot.last_active_step = self.step

        # 画外发言也可能发生在上一句仍可见的角色身上。
        if primary and (ann.presence == "offscreen" or primary in self.out_of_view):
            if hidden := self._hide_character(primary, seg_id, cut=True):
                cmds.append(hidden)
            if self._can_show_portrait(primary, is_narration=(ann.block_type == "narration")):
                target_slot = self._find_slot(target) if target else None
                expected_pos = self._allocate_slot(
                    target_slot.position if target_slot else None, char_id=primary
                )
                self.offscreen_waiting[primary] = _offscreen_anchor(expected_pos)
            return self.mask_unrevealed(cmds + self._look_commands(ann), seg_id)

        # 3. 判断主角是否需要登场（心理描写不强制进场；旁白有在场 actor + 非默认表情/动作时进场）
        should_enter = False
        is_narr_block = ann.block_type == "narration"
        is_exit_segment = ann.presence == "exit" or any(
            event.kind == "exit" and primary in self._event_ids(event.subjects)
            for event in ann.staging_events
        )
        if (
            self._can_show_portrait(primary, is_narration=is_narr_block)
            and self._find_slot(primary or "") is None
        ):
            p_char = self._characters.get(primary)
            is_narrator_char = bool(p_char and p_char.is_narrator)
            if primary in self.exited_in_scene and ann.action not in ("enter", "rush_in"):
                should_enter = (
                    ann.block_type == "dialogue"
                    and ann.presence == "on_stage"
                    and not (is_exit_segment or ann.condition or ann.needs_review)
                    and ann.speaker_basis not in REPORTED
                    and ann.evidence
                    in ("grounded_exchange", "explicit_tag", "continuation", "llm", "override")
                )
            else:
                if ann.block_type == "dialogue":
                    should_enter = True
                elif (
                    ann.block_type == "thought"
                    and primary == "char_narrator_self"
                    and self.narrator_mode == "introspective"
                ):
                    should_enter = True
                elif (
                    is_narr_block
                    and not is_exit_segment
                    and ann.presence in ("on_stage", "silhouette")
                    and (
                        not is_narrator_char
                        or (ann.expression is not None and ann.expression != "neutral")
                        or ann.action != "none"
                    )
                ):
                    should_enter = True

        if should_enter and primary is not None and len(self.on_stage) >= self._stage_capacity():
            # 7 槽已满时不淘汰任何在台角色；新发言角色留在 SL/SR 以画外音演播
            target_slot = self._find_slot(target) if target else None
            expected_pos = self._allocate_slot(
                target_slot.position if target_slot else None, char_id=primary
            )
            self.offscreen_waiting[primary] = _offscreen_anchor(expected_pos)
            should_enter = False

        if ann.with_character and primary:
            w_cid = self.entities.id_redirects.get(ann.with_character, ann.with_character)
            if w_cid and w_cid != primary:
                self.companion_of[primary] = w_cid

        if should_enter and primary is not None:
            self._enter_primary(primary, target, ann, seg_id, cmds)
        elif primary is not None:
            self._update_primary(primary, target, ann, seg_id, cmds)

        cmds.extend(self._look_commands(ann))
        # 4. 若当前主角在台上且带有舞台微动作（非纯出入场移动），插入 act 命令
        already_moved = ann.action in ("step_forward", "step_back") and any(
            cmd.command == "move" and cmd.character == primary for cmd in stage_commands
        )
        if (
            primary is not None
            and self._find_slot(primary) is not None
            and ann.action not in ("none", "enter", "rush_in", "leave", "flee")
            and not already_moved
            and not (ann.action == "fall" and is_exit_segment)
        ):
            cmds.append(
                CommandBlock(
                    id=self._next_cmd_id(seg_id),
                    command="act",
                    character=primary,
                    action=ann.action,
                )
            )

        return self.mask_unrevealed(cmds, seg_id)

    def mask_unrevealed(self, cmds: list[CommandBlock], seg_id: str) -> list[CommandBlock]:
        for cmd in cmds:
            if (
                cmd.command == "show"
                and cmd.character
                and self._is_before_named(cmd.character, seg_id)
            ):
                cmd.extensions["n2s.anonymous"] = True
        return cmds

    def _exit_group(
        self, event: StageEvent, ann: SegmentAnnotation, primary: str | None
    ) -> list[CommandBlock]:
        subjects = self._event_ids(event.subjects)
        departure = event.departure.to_route() if event.departure else None
        slots = {s.character_id: s for s in self.on_stage if s.character_id in subjects}
        if departure is None and slots and (len(subjects) > 1 or event.portal):
            side = self.portals.get(event.portal)
            leader = slots.get(self._group_leader(ann, primary, subjects))
            if not side and leader and not leader.backstage:
                side = "right" if leader.screen_x > 0.5 else "left"
            if not side:
                first = next(slots[cid] for cid in subjects if cid in slots)
                side = "right" if _offscreen_anchor(first.position) == "SR" else "left"
            if len(slots) > 1 and side in ("left", "right"):
                step = _group_timing(
                    side, (s.position for s in slots.values()), ann.expression, ann.action
                )
            else:
                step = default_timing(ann.expression, ann.action)
            departure = Departure(destination=side, steps=[step])
        commands = []
        for cid in subjects:
            self.exited_in_scene[cid] = None
            fall = cid == primary and ann.action == "fall"
            hidden = self._hide_character(cid, ann.segment_id, fall=fall)
            if hidden is None:
                continue
            commands.append(hidden)
            if fall:
                continue
            if departure:
                if event.portal:
                    self.portals[event.portal] = departure.destination
                hidden.extensions["n2s.exit"] = departure.model_dump(exclude_none=True)
                hidden.to_position = {"left": "SL", "right": "SR"}.get(departure.destination)
                hidden.transition = TransitionSpec(
                    type="slide", duration=sum(step.duration_ms for step in departure.steps) / 1000
                )
            if hidden.to_position in ("SL", "SR"):
                side = "left" if hidden.to_position == "SL" else "right"
                self.exited_in_scene[cid] = (side, slots[cid].position)
        return commands

    def commands_after_segment(
        self, ann: SegmentAnnotation, sentence_count: int = 1
    ) -> list[CommandBlock]:
        """根据当前片段标注推导需插入在该片段文本块之后的离场/退场命令。"""
        cmds: list[CommandBlock] = []
        seg_id = ann.segment_id
        raw_primary = ann.speaker if ann.block_type in ("dialogue", "thought") else ann.actor
        primary = self.entities.id_redirects.get(raw_primary, raw_primary) if raw_primary else None
        explicit_exits = {
            cid
            for event in ann.staging_events
            if event.kind == "exit"
            for cid in self._event_ids(event.subjects)
        }
        # Keep first mention order when one event names several departing characters.
        for event in ann.staging_events:
            if event.kind == "exit" and (
                event.at_sentence is None or event.at_sentence + 1 >= sentence_count
            ):
                cmds.extend(self._exit_group(event, ann, primary))
        should_exit = ann.presence == "exit" or ann.action in ("leave", "flee")
        for slot in self.on_stage:
            if slot.backstage or (
                slot.character_id == primary and (should_exit or ann.presence == "silhouette")
            ):
                continue
            character = self._characters.get(slot.character_id)
            if (
                character
                and character.first_named_segment_id == seg_id
                and self._is_before_named(slot.character_id, seg_id)
            ):
                cmds.append(
                    CommandBlock(
                        id=self._next_cmd_id(seg_id),
                        command="show",
                        character=slot.character_id,
                        variant=slot.variant,
                        expression=slot.expression,
                        position=slot.position,
                        facing=slot.facing,
                        transition=TransitionSpec(type="instant", duration=0.0),
                    )
                )
        if primary is None or not should_exit or primary in explicit_exits:
            return cmds

        subjects = [primary]
        if ann.action != "fall" and self._find_slot(primary):
            subjects.extend(
                slot.character_id
                for slot in self.on_stage
                if self.companion_of.get(slot.character_id) == primary
            )
        cmds.extend(self._exit_group(StageEvent(kind="exit", subjects=subjects), ann, primary))
        return cmds
