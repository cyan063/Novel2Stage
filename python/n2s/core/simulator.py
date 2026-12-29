"""故事包有向图状态空间与双模分支仿真器（阶段一 1.1）。

支持《活侠传》式三类核心叙事结构的确定性图仿真（BFS + 有效条件变量投影）：
1. 条件自动触发剧情（无玩家选择）：块级 ``block.condition`` 自动演播/跳过，
   场景级 ``scene.next`` 按顺序自动匹配首个满足条件的 ``SceneEdge``；
2. 玩家主动选项（``ChoiceBlock``）：在同一状态下对所有满足 ``opt.condition`` 的
   可用选项并行分叉，执行 ``set`` / ``flags`` / ``opt.id`` 赋值；
3. 多分支图结构汇合（DAG / 图收束）：支持场景内微分支汇合（``Inline Gather``）与
   跨场景跳转汇合（``opt.to`` / ``scene.next``），基于后续活跃条件变量投影
   在汇合点自动合并等价状态。
"""

import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from n2s.core.models import (
    ChoiceBlock,
    InlineBlock,
    Scene,
    SceneBlock,
    SetBlock,
    StoryPackage,
)

_SET_KEY_RE = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_]*)([+-])?$")
_COND_BARE_BOOL_RE = re.compile(r"^(!?)([a-zA-Z_][a-zA-Z0-9_]*)$")
_COND_COMPARE_RE = re.compile(
    r"^([a-zA-Z_][a-zA-Z0-9_]*)\s*(==|!=|>=|<=|>|<)\s*"
    r"(true|false|-?\d+(?:\.\d+)?|\"[^\"]*\"|\x27[^\x27]*\x27)$"
)

StateKey = tuple[str, int, tuple[tuple[str, Any], ...]]


def validate_condition_syntax(expr: str) -> bool:
    """校验受控条件表达式语法（支持 &&、||、简写布尔与单原子比较）。"""
    s = expr.strip()
    if not s:
        return False
    for or_part in s.split("||"):
        or_clause = or_part.strip()
        if not or_clause:
            return False
        for and_part in or_clause.split("&&"):
            atom = and_part.strip()
            if not atom:
                return False
            if _COND_BARE_BOOL_RE.match(atom) or _COND_COMPARE_RE.match(atom):
                continue
            return False
    return True


def validate_set_key_syntax(key: str) -> bool:
    """校验 ChoiceOption.set 字典键名语法（如 var、var+、var-）。"""
    return bool(_SET_KEY_RE.match(key))


def _parse_literal(raw: str) -> bool | int | float | str:
    if raw == "true":
        return True
    if raw == "false":
        return False
    if (raw.startswith('"') and raw.endswith('"')) or (raw.startswith("'") and raw.endswith("'")):
        return raw[1:-1]
    if "." in raw:
        return float(raw)
    return int(raw)


def _eval_atom(atom: str, variables: dict[str, object]) -> bool:
    m_bool = _COND_BARE_BOOL_RE.match(atom)
    if m_bool:
        neg, var_name = m_bool.group(1), m_bool.group(2)
        val = bool(variables.get(var_name, False))
        return (not val) if neg == "!" else val
    m_cmp = _COND_COMPARE_RE.match(atom)
    if not m_cmp:
        return False
    var_name, op, raw_lit = m_cmp.group(1), m_cmp.group(2), m_cmp.group(3)
    rhs = _parse_literal(raw_lit)
    default_lhs: object = False if isinstance(rhs, bool) else ("" if isinstance(rhs, str) else 0)
    lhs = variables.get(var_name, default_lhs)
    if op == "==":
        return lhs == rhs
    if op == "!=":
        return lhs != rhs
    if (
        isinstance(lhs, (int, float))
        and isinstance(rhs, (int, float))
        and not isinstance(lhs, bool)
        and not isinstance(rhs, bool)
    ):
        if op == ">=":
            return lhs >= rhs
        if op == "<=":
            return lhs <= rhs
        if op == ">":
            return lhs > rhs
        if op == "<":
            return lhs < rhs
    return False


def evaluate_condition(expr: str | None, variables: dict[str, object]) -> bool:
    """求值受控条件表达式；expr 为 None 或空串时返回 True。"""
    if expr is None or not expr.strip():
        return True
    if not validate_condition_syntax(expr):
        return False
    for or_part in expr.strip().split("||"):
        and_atoms = [a.strip() for a in or_part.strip().split("&&")]
        if all(_eval_atom(atom, variables) for atom in and_atoms):
            return True
    return False


def apply_set_dict(set_map: dict[str, object] | None, variables: dict[str, object]) -> None:
    """应用 ChoiceOption.set 简写字典到运行时变量表。"""
    if not set_map:
        return
    for raw_key, val in set_map.items():
        m = _SET_KEY_RE.match(raw_key)
        if not m:
            continue
        var_name, suffix = m.group(1), m.group(2)
        if suffix == "+" and isinstance(val, (int, float)) and not isinstance(val, bool):
            cur = variables.get(var_name, 0)
            base = cur if isinstance(cur, (int, float)) and not isinstance(cur, bool) else 0
            variables[var_name] = base + val
        elif suffix == "-" and isinstance(val, (int, float)) and not isinstance(val, bool):
            cur = variables.get(var_name, 0)
            base = cur if isinstance(cur, (int, float)) and not isinstance(cur, bool) else 0
            variables[var_name] = base - val
        else:
            variables[var_name] = val


def apply_set_block(block: SetBlock, variables: dict[str, object]) -> None:
    """应用 SetBlock 到运行时变量表。"""
    if block.op == "=":
        variables[block.variable] = block.value
    elif (
        block.op == "+="
        and isinstance(block.value, (int, float))
        and not isinstance(block.value, bool)
    ):
        cur = variables.get(block.variable, 0)
        base = cur if isinstance(cur, (int, float)) and not isinstance(cur, bool) else 0
        variables[block.variable] = base + block.value
    elif (
        block.op == "-="
        and isinstance(block.value, (int, float))
        and not isinstance(block.value, bool)
    ):
        cur = variables.get(block.variable, 0)
        base = cur if isinstance(cur, (int, float)) and not isinstance(cur, bool) else 0
        variables[block.variable] = base - block.value


@dataclass(frozen=True)
class DeadEndRecord:
    """仿真发现的死胡同或死循环记录。"""

    code: str
    scene_id: str
    pointer: str
    message: str
    trace: tuple[str, ...] = ()


@dataclass
class SimulationResult:
    """有界状态空间图仿真结果汇总。"""

    visited_scenes: set[str] = field(default_factory=set)
    visited_states_count: int = 0
    terminal_paths_count: int = 0
    triggered_blocks: set[tuple[str, str]] = field(default_factory=set)
    enabled_options: set[tuple[str, str, str]] = field(default_factory=set)
    taken_edges: set[tuple[str, int]] = field(default_factory=set)
    dead_ends: list[DeadEndRecord] = field(default_factory=list)
    never_true_blocks: list[tuple[str, str, str, str]] = field(default_factory=list)
    never_enabled_options: list[tuple[str, str, str, str, str]] = field(default_factory=list)
    never_taken_edges: list[tuple[str, int, str, str | None]] = field(default_factory=list)
    unreachable_scenes: list[str] = field(default_factory=list)
    state_cycles: list[DeadEndRecord] = field(default_factory=list)
    truncated: bool = False


def extract_condition_variables(expr: str | None) -> set[str]:
    """从受控条件表达式中提取被读取的变量名集合。"""
    if not expr or not expr.strip():
        return set()
    if not validate_condition_syntax(expr):
        return set()
    names: set[str] = set()
    for or_part in expr.strip().split("||"):
        for and_part in or_part.strip().split("&&"):
            atom = and_part.strip()
            m_bool = _COND_BARE_BOOL_RE.match(atom)
            if m_bool:
                names.add(m_bool.group(2))
                continue
            m_cmp = _COND_COMPARE_RE.match(atom)
            if m_cmp:
                names.add(m_cmp.group(1))
    return names


def _scene_condition_variables(scene: Scene) -> set[str]:
    relevant: set[str] = set()
    for edge in scene.next:
        relevant.update(extract_condition_variables(edge.condition))
    for blk in scene.blocks:
        relevant.update(extract_condition_variables(getattr(blk, "condition", None)))
        if isinstance(blk, ChoiceBlock):
            for opt in blk.options:
                relevant.update(extract_condition_variables(opt.condition))
                for ib in opt.blocks:
                    relevant.update(extract_condition_variables(getattr(ib, "condition", None)))
    return relevant


def collect_package_condition_variables(pkg: StoryPackage) -> set[str]:
    """收集故事包所有块、选项与场景边条件中引用的活跃变量全集。"""
    return set().union(*(_scene_condition_variables(scene) for scene in pkg.scenes.values()))


def _live_map_flags(
    pkg: StoryPackage, reads: dict[str, set[str]], relevant: set[str]
) -> tuple[dict[str, int], dict[str, int]]:
    """Propagate potential future reads backwards, including mod edges and map return loops."""
    flags: set[str] = set()
    parents: dict[str, set[str]] = {sid: set() for sid in pkg.scenes}
    for sid, scene in pkg.scenes.items():
        targets = {edge.to for edge in scene.next}
        for block in scene.blocks:
            if isinstance(block, ChoiceBlock):
                targets.update(opt.to for opt in block.options if opt.to is not None)
                if block.extensions.get("presentation") == "exploration_map":
                    for opt in block.options:
                        flags.update(opt.flags)
        for target in targets & parents.keys():
            parents[target].add(sid)
    bits = {flag: 1 << i for i, flag in enumerate(sorted(flags & relevant))}
    if not bits:
        return {}, {}
    # Bitsets keep a long linear novel compact even when it contains hundreds of encounters.
    live = {sid: sum(bits.get(flag, 0) for flag in names) for sid, names in reads.items()}
    queue = deque(sid for sid in reversed(pkg.scenes) if live[sid])
    queued = set(queue)
    while queue:
        sid = queue.popleft()
        queued.remove(sid)
        for parent in parents[sid]:
            combined = live[parent] | live[sid]
            if combined != live[parent]:
                live[parent] = combined
                if parent not in queued:
                    queue.append(parent)
                    queued.add(parent)
    return bits, live


def _project_variables(
    variables: dict[str, Any], relevant_vars: set[str], map_bits: dict[str, int], live: int
) -> tuple[tuple[str, Any], ...]:
    """将当前运行时变量表投影到后续条件关心的变量集合，生成可哈希的规范化元组。"""
    items: list[tuple[str, Any]] = []
    for k, v in variables.items():
        if k not in relevant_vars or (k in map_bits and not map_bits[k] & live):
            continue
        # 过滤掉与未定义等价的默认零值，提升不同分支汇合时的状态合并率
        if (
            v is False
            or (isinstance(v, (int, float)) and not isinstance(v, bool) and v == 0)
            or v == ""
        ):
            continue
        items.append((k, v))
    return tuple(sorted(items))


def _execute_inline_blocks(
    scene_id: str,
    inline_blocks: list[InlineBlock],
    variables: dict[str, Any],
    triggered_blocks: set[tuple[str, str]],
) -> None:
    """在选项分支内部顺序执行内联块（支持条件自动触发与 SetBlock 修改变量）。"""
    for ib in inline_blocks:
        ib_cond = getattr(ib, "condition", None)
        if not evaluate_condition(ib_cond, variables):
            continue
        triggered_blocks.add((scene_id, ib.id))
        if isinstance(ib, SetBlock):
            apply_set_block(ib, variables)


def simulate_package(
    pkg: StoryPackage,
    *,
    max_states: int = 5000,
    initial_variables: dict[str, Any] | None = None,
) -> SimulationResult:
    """对故事包执行基于有向图（DAG/状态图）的有界 BFS 路径仿真。"""
    res = SimulationResult()
    entry_scene = pkg.manifest.entry_scene
    if entry_scene not in pkg.scenes:
        return res

    reads = {sid: _scene_condition_variables(scene) for sid, scene in pkg.scenes.items()}
    relevant_vars = set().union(*reads.values())
    map_bits, live = _live_map_flags(pkg, reads, relevant_vars)

    def state_key(sid: str, idx: int, values: dict[str, Any]) -> StateKey:
        return (sid, idx, _project_variables(values, relevant_vars, map_bits, live.get(sid, 0)))

    init_vars: dict[str, Any] = dict(initial_variables or {})
    init_key = state_key(entry_scene, 0, init_vars)

    # 队列元素: (scene_id, block_idx, vars_dict, trace_tuple, path_state_keys)
    queue: deque[tuple[str, int, dict[str, Any], tuple[str, ...], frozenset[StateKey]]] = deque(
        [(entry_scene, 0, init_vars, (entry_scene,), frozenset({init_key}))]
    )
    visited_states: set[StateKey] = {init_key}
    reported_dead_end_keys: set[tuple[str, str, str]] = set()
    reported_cycle_keys: set[tuple[str, int]] = set()

    while queue:
        if len(visited_states) > max_states:
            res.truncated = True
            break

        sc_id, start_idx, curr_vars, trace, path_keys = queue.popleft()
        scene = pkg.scenes.get(sc_id)
        if scene is None:
            continue

        res.visited_scenes.add(sc_id)
        blocks: list[SceneBlock] = scene.blocks
        idx = start_idx
        branched_at_choice = False

        while idx < len(blocks):
            blk = blocks[idx]
            blk_cond = getattr(blk, "condition", None)
            if not evaluate_condition(blk_cond, curr_vars):
                idx += 1
                continue

            res.triggered_blocks.add((sc_id, blk.id))

            if isinstance(blk, SetBlock):
                apply_set_block(blk, curr_vars)
                idx += 1
                continue

            if isinstance(blk, ChoiceBlock):
                branched_at_choice = True
                enabled_opts = [
                    (opt_i, opt)
                    for opt_i, opt in enumerate(blk.options)
                    if evaluate_condition(opt.condition, curr_vars)
                ]
                if not enabled_opts:
                    de_key = ("CHOICE_ALL_DISABLED", sc_id, blk.id)
                    if de_key not in reported_dead_end_keys:
                        reported_dead_end_keys.add(de_key)
                        res.dead_ends.append(
                            DeadEndRecord(
                                code="CHOICE_ALL_DISABLED",
                                scene_id=sc_id,
                                pointer=f"/blocks/{idx}/options",
                                message=(
                                    f"ChoiceBlock {blk.id!r} in scene {sc_id!r} has all options "
                                    f"disabled under reachable state (path: {' -> '.join(trace)})"
                                ),
                                trace=trace,
                            )
                        )
                    break

                for _opt_i, opt in enabled_opts:
                    res.enabled_options.add((sc_id, blk.id, opt.id))
                    next_vars = dict(curr_vars)
                    if opt.id:
                        next_vars[opt.id] = True
                    for flag_name in opt.flags:
                        if flag_name:
                            next_vars[flag_name] = True
                    apply_set_dict(opt.set, next_vars)
                    _execute_inline_blocks(sc_id, opt.blocks, next_vars, res.triggered_blocks)

                    if opt.to is not None:
                        target_sc = opt.to
                        target_idx = 0
                        next_trace = (*trace, f"{blk.id}:{opt.id}->{target_sc}")
                    else:
                        target_sc = sc_id
                        target_idx = idx + 1
                        next_trace = (*trace, f"{blk.id}:{opt.id}")

                    if target_sc not in pkg.scenes:
                        continue

                    next_key = state_key(target_sc, target_idx, next_vars)
                    if next_key in path_keys:
                        cyc_key = (target_sc, target_idx)
                        if cyc_key not in reported_cycle_keys:
                            reported_cycle_keys.add(cyc_key)
                            res.state_cycles.append(
                                DeadEndRecord(
                                    code="STATE_CYCLE_DETECTED",
                                    scene_id=sc_id,
                                    pointer=f"/blocks/{idx}",
                                    message=(
                                        f"Cycle with identical variable state detected at "
                                        f"{target_sc!r} (block index {target_idx}) "
                                        f"via path {' -> '.join(next_trace)}"
                                    ),
                                    trace=next_trace,
                                )
                            )
                        continue

                    if next_key not in visited_states:
                        visited_states.add(next_key)
                        if len(visited_states) > max_states:
                            res.truncated = True
                            break
                        queue.append(
                            (
                                target_sc,
                                target_idx,
                                next_vars,
                                next_trace,
                                path_keys | {next_key},
                            )
                        )
                break

            idx += 1

        if branched_at_choice or res.truncated:
            continue

        # 场景内所有块顺序执行完毕，处理场景末尾跳转 scene.next
        if not scene.next:
            res.terminal_paths_count += 1
            continue

        matched_edge_idx: int | None = None
        for edge_i, edge in enumerate(scene.next):
            if evaluate_condition(edge.condition, curr_vars):
                matched_edge_idx = edge_i
                break

        if matched_edge_idx is None:
            de_key = ("SCENE_NO_VALID_NEXT", sc_id, "/next")
            if de_key not in reported_dead_end_keys:
                reported_dead_end_keys.add(de_key)
                res.dead_ends.append(
                    DeadEndRecord(
                        code="SCENE_NO_VALID_NEXT",
                        scene_id=sc_id,
                        pointer="/next",
                        message=(
                            f"Scene {sc_id!r} has non-empty next edges, but none matched "
                            f"under reachable state (path: {' -> '.join(trace)})"
                        ),
                        trace=trace,
                    )
                )
            continue

        res.taken_edges.add((sc_id, matched_edge_idx))
        target_sc = scene.next[matched_edge_idx].to
        if target_sc not in pkg.scenes:
            continue

        next_trace = (*trace, target_sc)
        next_key = state_key(target_sc, 0, curr_vars)
        if next_key in path_keys:
            cyc_key = (target_sc, 0)
            if cyc_key not in reported_cycle_keys:
                reported_cycle_keys.add(cyc_key)
                res.state_cycles.append(
                    DeadEndRecord(
                        code="STATE_CYCLE_DETECTED",
                        scene_id=sc_id,
                        pointer=f"/next/{matched_edge_idx}",
                        message=(
                            f"Scene transition cycle with identical variable state detected "
                            f"to {target_sc!r} via path {' -> '.join(next_trace)}"
                        ),
                        trace=next_trace,
                    )
                )
            continue

        if next_key not in visited_states:
            visited_states.add(next_key)
            if len(visited_states) > max_states:
                res.truncated = True
                break
            queue.append((target_sc, 0, curr_vars, next_trace, path_keys | {next_key}))

    res.visited_states_count = len(visited_states)

    # 若未因状态上限截断，汇总全包从未触发的条件块、选项、场景边与场景
    if not res.truncated:
        for sc_id in sorted(pkg.scenes.keys()):
            if sc_id not in res.visited_scenes:
                res.unreachable_scenes.append(sc_id)
                continue
            scene = pkg.scenes[sc_id]
            for b_idx, blk in enumerate(scene.blocks):
                b_ptr = f"/blocks/{b_idx}"
                blk_cond = getattr(blk, "condition", None)
                if blk_cond and (sc_id, blk.id) not in res.triggered_blocks:
                    res.never_true_blocks.append((sc_id, blk.id, f"{b_ptr}/condition", blk_cond))
                if isinstance(blk, ChoiceBlock) and (sc_id, blk.id) in res.triggered_blocks:
                    for opt_i, opt in enumerate(blk.options):
                        o_ptr = f"{b_ptr}/options/{opt_i}"
                        if opt.condition and (sc_id, blk.id, opt.id) not in res.enabled_options:
                            res.never_enabled_options.append(
                                (sc_id, blk.id, opt.id, f"{o_ptr}/condition", opt.condition)
                            )
                        if (sc_id, blk.id, opt.id) in res.enabled_options:
                            for ib_i, ib in enumerate(opt.blocks):
                                ib_cond = getattr(ib, "condition", None)
                                if ib_cond and (sc_id, ib.id) not in res.triggered_blocks:
                                    res.never_true_blocks.append(
                                        (
                                            sc_id,
                                            ib.id,
                                            f"{o_ptr}/blocks/{ib_i}/condition",
                                            ib_cond,
                                        )
                                    )
            for edge_i, edge in enumerate(scene.next):
                if (sc_id, edge_i) not in res.taken_edges:
                    res.never_taken_edges.append((sc_id, edge_i, f"/next/{edge_i}", edge.condition))

    return res
