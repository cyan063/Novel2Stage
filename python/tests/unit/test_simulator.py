"""阶段一 1.1：有向图状态空间与双模分支仿真器（StorySimulator）单元测试。"""

from pathlib import Path

from n2s.core.loader import load_package
from n2s.core.models import (
    ChoiceBlock,
    ChoiceOption,
    NarrationBlock,
    SceneEdge,
    SetBlock,
    SourceRef,
    SourceSpan,
)
from n2s.core.simulator import collect_package_condition_variables, simulate_package
from n2s.core.validate import validate_package

EXAMPLES_DIR = Path(__file__).resolve().parents[3] / "examples"


def _dummy_ref() -> list[SourceRef]:
    return [SourceRef(segment="s_0001_01", char_start=0, char_end=2, match="derived")]


def _dummy_span() -> SourceSpan:
    return SourceSpan(start_paragraph="p_0001", end_paragraph="p_0001")


def test_strict_validation_of_long_linear_graph_and_its_dynamic_variants() -> None:
    pkg = load_package(EXAMPLES_DIR / "minimal")
    template = pkg.scenes[pkg.manifest.entry_scene]
    ids = [f"sc_{i:04d}" for i in range(1, 1501)]
    pkg.manifest.entry_scene = ids[0]
    pkg.chapters[0].scene_ids = ids
    pkg.scenes = {
        key: template.model_copy(
            update={
                "id": key,
                "blocks": [],
                "next": [SceneEdge(to=ids[i + 1])] if i + 1 < len(ids) else [],
            }
        )
        for i, key in enumerate(ids)
    }
    assert validate_package(pkg, strict=True).ok

    middle = pkg.scenes[ids[750]]
    middle.blocks = [
        NarrationBlock(
            id="b_hidden", text="未解锁。", condition="unlocked", source_refs=_dummy_ref()
        )
    ]
    codes = {issue.code for issue in validate_package(pkg, strict=True).issues}
    assert "BLOCK_CONDITION_NEVER_TRUE" in codes

    middle.blocks = []
    pkg.scenes[ids[-1]].next = [SceneEdge(to=ids[0])]
    codes = {issue.code for issue in validate_package(pkg, strict=True).issues}
    assert {"GRAPH_CYCLE", "GRAPH_NO_TERMINAL", "STATE_CYCLE_DETECTED"} <= codes


def test_completed_map_threads_merge_after_their_last_reachable_read() -> None:
    pkg = load_package(EXAMPLES_DIR / "minimal")
    template = pkg.scenes[pkg.manifest.entry_scene]
    pkg.scenes = {}
    pkg.manifest.entry_scene = "hub0"
    for i in range(14):
        flag = f"seen_visit_{i}"
        choice = ChoiceBlock(
            id=f"map{i}",
            extensions={"presentation": "exploration_map"},
            options=[
                ChoiceOption(id=f"leave{i}", text="离开", to=f"follow{i}"),
                ChoiceOption(id=f"visit_{i}", text="交谈", flags=[flag], to=f"follow{i}"),
            ],
        )
        pkg.scenes[f"hub{i}"] = template.model_copy(
            update={"id": f"hub{i}", "blocks": [choice], "next": []}
        )
        reading = NarrationBlock(id=f"line{i}", text="重逢。", condition=flag)
        pkg.scenes[f"follow{i}"] = template.model_copy(
            update={"id": f"follow{i}", "blocks": [reading], "next": [SceneEdge(to=f"hub{i + 1}")]}
        )
    # A mod at the end can still distinguish both histories of the very first encounter.
    ending = [
        NarrationBlock(id="remember", text="故人。", condition="seen_visit_0"),
        NarrationBlock(id="stranger", text="初识。", condition="!seen_visit_0"),
    ]
    pkg.scenes["hub14"] = template.model_copy(update={"id": "hub14", "blocks": ending, "next": []})
    sim = simulate_package(pkg, max_states=100)
    assert not sim.truncated and not sim.dead_ends
    assert ("hub14", "remember") in sim.triggered_blocks
    assert ("hub14", "stranger") in sim.triggered_blocks
    assert not sim.never_true_blocks


def test_condition_driven_auto_plot_without_player_choice() -> None:
    """情况 1：满足条件后直接自动触发剧情（块级与场景边 condition，无玩家选项）。"""
    pkg = load_package(EXAMPLES_DIR / "minimal").model_copy(deep=True)
    sc1 = pkg.scenes["sc_0001"]
    sc2 = pkg.scenes["sc_0002"]
    sc3 = pkg.scenes["sc_0003"]

    sc1.type = "branching"
    sc1.blocks.append(SetBlock(id="b_set_mind", variable="mind", op="+=", value=60))
    sc1.blocks.append(
        NarrationBlock(
            id="b_auto_high_mind",
            text="心性澄明，自动触发顿悟独白。",
            condition="mind >= 50",
            presentation="condensed",
            source_refs=_dummy_ref(),
        )
    )
    sc1.blocks.append(
        NarrationBlock(
            id="b_auto_unreachable",
            text="心性入魔（此路径永不触发）。",
            condition="mind < 0",
            presentation="condensed",
            source_refs=_dummy_ref(),
        )
    )
    # 场景末尾根据变量自动分流（不弹出玩家选项）
    sc1.next = [
        SceneEdge(to="sc_0003", condition="mind >= 50"),
        SceneEdge(to="sc_0002", condition="mind < 50"),
    ]
    sc3.next = []
    sc2.next = []

    sim = simulate_package(pkg)
    assert not sim.dead_ends
    assert ("sc_0001", "b_auto_high_mind") in sim.triggered_blocks
    assert ("sc_0001", "b_auto_unreachable") not in sim.triggered_blocks
    assert "sc_0003" in sim.visited_scenes
    assert "sc_0002" not in sim.visited_scenes

    # strict 校验应报告永不触发的条件块、未走的边与动态不可达场景
    report = validate_package(pkg, strict=True)
    assert report.ok
    codes = {i.code for i in report.issues}
    assert "BLOCK_CONDITION_NEVER_TRUE" in codes
    assert "EDGE_NEVER_TAKEN" in codes
    assert "SCENE_DYNAMICALLY_UNREACHABLE" in codes


def test_choice_all_disabled_and_no_valid_next_dead_ends() -> None:
    """情况 2：检测 CHOICE_ALL_DISABLED 与 SCENE_NO_VALID_NEXT 死胡同。"""
    pkg = load_package(EXAMPLES_DIR / "minimal").model_copy(deep=True)
    sc1 = pkg.scenes["sc_0001"]
    sc2 = pkg.scenes["sc_0002"]
    sc1.type = "branching"
    sc2.type = "branching"

    # sc_0001 有一个 ChoiceBlock，其中一个选项可达（去 sc_0002），另一个需要 sword >= 99 永不可用
    sc1.blocks.append(
        ChoiceBlock(
            id="b_choice_1",
            options=[
                ChoiceOption(
                    id="opt_normal",
                    text="普通推进",
                    lineage="canon",
                    to="sc_0002",
                ),
                ChoiceOption(
                    id="opt_master",
                    text="剑神一击",
                    lineage="derived",
                    condition="sword >= 99",
                    to="sc_0003",
                ),
            ],
        )
    )
    # sc_0002 中的 ChoiceBlock 所有选项条件都不满足 -> CHOICE_ALL_DISABLED
    sc2.blocks.append(
        ChoiceBlock(
            id="b_choice_dead",
            options=[
                ChoiceOption(
                    id="opt_locked_1",
                    text="需要高内力",
                    condition="neili >= 100",
                    set={"ok": True},
                ),
                ChoiceOption(
                    id="opt_locked_2",
                    text="需要高轻功",
                    condition="qinggong >= 100",
                    set={"ok": True},
                ),
            ],
        )
    )

    report = validate_package(pkg, strict=True)
    assert not report.ok
    err_codes = {i.code for i in report.issues if i.level == "error"}
    warn_codes = {i.code for i in report.issues if i.level == "warning"}
    assert "CHOICE_ALL_DISABLED" in err_codes
    assert "BRANCH_NEVER_ENABLED" in warn_codes

    # 再测试 SCENE_NO_VALID_NEXT：移除死锁 ChoiceBlock，但把 sc_0002.next 设为全不满足的条件边
    sc2.blocks.pop()
    sc2.next = [SceneEdge(to="sc_0003", condition="neili >= 100")]
    report2 = validate_package(pkg, strict=True)
    assert not report2.ok
    assert any(i.code == "SCENE_NO_VALID_NEXT" and i.level == "error" for i in report2.issues)


def test_dag_graph_convergence_merges_equivalent_states_and_preserves_distinct_ones() -> None:
    """情况 3：多分支导向相同结果（菱形图 DAG 收束）时的有效变量投影合并与差异变量保留。"""
    pkg = load_package(EXAMPLES_DIR / "minimal").model_copy(deep=True)
    sc1 = pkg.scenes["sc_0001"]
    sc2 = pkg.scenes["sc_0002"]
    sc3 = pkg.scenes["sc_0003"]
    sc1.type = "branching"
    sc2.type = "branching"
    sc3.type = "branching"

    # sc1 有 3 个选项：
    # - opt_a 与 opt_b 虽然设置了不同的无关变量（chat_topic），但对下游真正被 condition 检查的
    #   变量（saved_ally）都设为 True，且都跳转到 sc_0002 -> 在 sc_0002 入口应合并为同一个图状态！
    # - opt_c 将 saved_ally 设为 False 并跳转到 sc_0002 -> 在 sc_0002 入口作为第二个图状态保留！
    sc1.blocks.append(
        ChoiceBlock(
            id="b_fork",
            options=[
                ChoiceOption(
                    id="opt_a",
                    text="全力救援（路线甲）",
                    set={"saved_ally": True, "unused_flavour_a": 1},
                    to="sc_0002",
                ),
                ChoiceOption(
                    id="opt_b",
                    text="暗中策应（路线乙，同救下同伴）",
                    set={"saved_ally": True, "unused_flavour_b": 2},
                    to="sc_0002",
                ),
                ChoiceOption(
                    id="opt_c",
                    text="按兵不动（未救同伴）",
                    set={"saved_ally": False, "unused_flavour_c": 3},
                    to="sc_0002",
                ),
            ],
        )
    )

    # sc2 根据 saved_ally 自动触发不同剧情，然后统一进入终局 sc3
    sc2.blocks.append(
        NarrationBlock(
            id="b_ally_alive",
            text="同伴向你拱手道谢。",
            condition="saved_ally == true",
            presentation="condensed",
            source_refs=_dummy_ref(),
        )
    )
    sc2.blocks.append(
        NarrationBlock(
            id="b_ally_gone",
            text="空荡的庭院里只剩风声。",
            condition="!saved_ally",
            presentation="condensed",
            source_refs=_dummy_ref(),
        )
    )

    # 校验活跃条件变量提取只包含 saved_ally，不包含 unused_flavour_* 或 opt_*
    rel_vars = collect_package_condition_variables(pkg)
    assert rel_vars == {"saved_ally"}

    sim = simulate_package(pkg)
    assert not sim.dead_ends
    assert ("sc_0002", "b_ally_alive") in sim.triggered_blocks
    assert ("sc_0002", "b_ally_gone") in sim.triggered_blocks
    assert not sim.never_true_blocks
    # 状态总数：sc1(1) + sc2(True/False 2个合并后状态) + sc3(True/False 2个状态) = 5（而非 1+3+3=7）
    assert sim.visited_states_count == 5


def test_state_cycle_detection() -> None:
    """检测无状态变化的跨场景死循环环路（STATE_CYCLE_DETECTED）。"""
    pkg = load_package(EXAMPLES_DIR / "minimal").model_copy(deep=True)
    pkg.scenes["sc_0002"].next = [SceneEdge(to="sc_0001")]
    sim = simulate_package(pkg)
    assert len(sim.state_cycles) >= 1
    assert sim.state_cycles[0].code == "STATE_CYCLE_DETECTED"


def test_all_reference_examples_pass_strict_simulation() -> None:
    """验证仓库内全部 6 个参考故事包在启用 StorySimulator 的 strict 模式下 100% 通过。"""
    for ex_name in (
        "minimal",
        "effects-showcase",
        "guxiang",
        "kongyiji",
        "zhufu",
        "full-eval-showcase",
    ):
        report = validate_package(EXAMPLES_DIR / ex_name, strict=True)
        assert report.ok, f"{ex_name} failed strict validation: {report.issues}"
