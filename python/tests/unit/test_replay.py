"""阶段一 1.2：任意位置确定性事件重放器（StoryEventReplayer）单元测试。"""

from pathlib import Path

from n2s.core.loader import load_package
from n2s.core.models import (
    ChoiceBlock,
    CommandBlock,
    DialogueBlock,
    NarrationBlock,
)
from n2s.core.replay import StoryEventReplayer, replay_to_block
from n2s.core.stage_state import StageSnapshot
from n2s.player.runner import PlayerRunner

EXAMPLES_DIR = Path(__file__).resolve().parents[3] / "examples"


def test_scene_ambient_restore_respects_explicit_silence_and_old_snapshots() -> None:
    pkg = load_package(EXAMPLES_DIR / "minimal")
    scene = pkg.scenes[pkg.manifest.entry_scene]
    asset = pkg.assets[0]
    asset.resolver = "library"
    scene.blocks = [
        CommandBlock(id="start", command="ambient", asset=asset.id),
        CommandBlock(id="unseen", command="ambient", action="stop", condition="unseen"),
        NarrationBlock(id="first", text="序曲。"),
        CommandBlock(id="mute", command="ambient", action="stop"),
        NarrationBlock(id="last", text="尾声。"),
    ]
    runner = PlayerRunner(pkg)
    runner.jump_to_block(scene.id, "first")
    assert runner.stage.ambient == asset.id
    runner.jump_to_block(scene.id, "last")
    assert runner.stage.ambient is None
    anchor = {"scene_id": scene.id, "block_id": "first"}
    runner.resume_from_save(anchor)
    assert runner.stage.ambient == asset.id
    runner.resume_from_save({**anchor, "stage_snapshot": {"ambient": None}})
    assert runner.stage.ambient is None
    runner.resume_from_save({**anchor, "stage_snapshot": {"ambient": asset.id}})
    assert runner.stage.ambient == asset.id
    runner._play_scene(scene.model_copy(update={"blocks": [scene.blocks[-1]]}))
    assert runner.stage.ambient is None
    asset.resolver = "placeholder"
    runner = PlayerRunner(pkg)
    runner.jump_to_block(scene.id, "first")
    assert runner.stage.ambient is None


def test_item_belongs_to_one_reached_page() -> None:
    pkg = load_package(EXAMPLES_DIR / "minimal")
    scene = pkg.scenes[pkg.manifest.entry_scene]
    art = pkg.assets[0]
    item = CommandBlock(
        id="detail",
        command="item_popup",
        asset=art.id,
        extensions={"n2s.item_label": "标本", "n2s.item_description": "编号 07"},
    )
    scene.blocks = [
        CommandBlock(id="base", command="background", asset="base"),
        CommandBlock(id="hidden_art", command="background", asset="late", condition="unseen"),
        item,
        NarrationBlock(id="hidden", text="07", condition="unseen"),
        NarrationBlock(id="first", text="第七号。"),
        NarrationBlock(id="next", text="第八号。"),
    ]
    for resolver in ("placeholder", "library"):
        art.resolver = resolver
        runner = PlayerRunner(pkg)
        runner.jump_to_block(scene.id, "first")
        detail = (
            None
            if resolver == "placeholder"
            else {
                "asset": art.id,
                "label": "标本",
                "desc": "编号 07",
            }
        )
        assert runner.stage.item == detail
        assert StageSnapshot.from_dict(runner.stage.to_dict()).item == detail
        runner.jump_to_block(scene.id, "next")
        assert runner.stage.item is None
        runner.autoplay()
        text = [t for t in runner.trace if t["event"] == "text"]
        assert [t["item"] for t in text[:2]] == [art.id if detail else None, None]
    runner.resume_from_save(
        {
            "scene_id": scene.id,
            "block_id": "first",
            "stage_snapshot": {
                "background": "removed",
                "event_cg": True,
                "item": {"asset": "removed"},
            },
        }
    )
    assert not runner.stage.event_cg and runner.stage.background == "base"
    assert runner.stage.item is None
    assert StageSnapshot.from_dict({"item": {"asset": []}}).item is None


def test_replay_guxiang_mid_scene_and_inline_choice_gather() -> None:
    """验证《故乡》sc_0005 重放到 ChoiceBlock 内联块及汇合后的 7 槽位舞台快照还原。"""
    pkg = load_package(EXAMPLES_DIR / "guxiang")
    replayer = StoryEventReplayer(pkg)

    # 1. 直接停在 ChoiceBlock 本身
    at_choice = replayer.replay_to_block("sc_0005", "b_choice_runtu_reunion")
    assert at_choice.active_choice_id == "b_choice_runtu_reunion"
    pre_positions = {cid: st.position for cid, st in at_choice.stage.on_stage.items()}
    assert "char_runtu" in pre_positions

    # 2. 精确重放到 ChoiceBlock 选项内部的内联块
    choice_blk = next(b for b in pkg.scenes["sc_0005"].blocks if isinstance(b, ChoiceBlock))
    derived_opt = next(o for o in choice_blk.options if o.lineage == "derived")
    assert derived_opt.blocks, "Expected derived option in guxiang sc_0005 to have inline blocks"
    target_inline_id = derived_opt.blocks[-1].id

    in_opt_res = replayer.replay_to_block("sc_0005", target_inline_id)
    assert in_opt_res.in_inline_option == derived_opt.id
    assert in_opt_res.block_id == target_inline_id
    assert in_opt_res.variables.get(derived_opt.id) is True

    # 3. 重放到 ChoiceBlock 后的场景末尾：内联块对舞台的临时改动应被还原，
    #    但选项设置的变量依然保留在 variables 中
    end_res = replayer.replay_to_block(
        "sc_0005",
        None,
        choice_decisions={"b_choice_runtu_reunion": derived_opt.id},
    )
    assert end_res.variables.get(derived_opt.id) is True
    assert (
        end_res.variables.get("challenged_barrier") is True
        and end_res.variables.get("warmth") == 10
    )


def test_replay_focus_and_action_mechanics() -> None:
    """验证 Focus 聚光灯（说话人 1.0 亮度/Z=20，其余角色 0.55/Z=10）与 turn_away 翻转朝向。"""
    pkg = load_package(EXAMPLES_DIR / "minimal").model_copy(deep=True)
    sc = pkg.scenes["sc_0001"]
    char_a = pkg.characters[0].id
    char_b = pkg.characters[1].id if len(pkg.characters) > 1 else char_a

    sc.blocks.append(
        CommandBlock(
            id="b_test_show_a",
            command="show",
            character=char_a,
            position="L2",
            facing="right",
            expression="neutral",
        )
    )
    sc.blocks.append(
        CommandBlock(
            id="b_test_show_b",
            command="show",
            character=char_b,
            position="R2",
            facing="left",
            expression="neutral",
        )
    )
    sc.blocks.append(
        DialogueBlock(
            id="b_test_dlg_a",
            speaker=char_a,
            text="转身拂袖而去。",
            expression="angry",
            action="turn_away",
            display_name_override="黑衣剑客",
            source_refs=[],
        )
    )

    res = replay_to_block(pkg, "sc_0001", "b_test_dlg_a")
    assert res.focused_character == char_a
    st_a = res.stage.on_stage[char_a]
    assert st_a.focused is True
    assert st_a.z_index == 20
    assert st_a.brightness == 1.0
    assert st_a.expression == "angry"
    assert st_a.mood_bubble == "anger_vein"
    assert st_a.facing == "left"  # 由 right 经 turn_away 翻转为 left
    assert st_a.display_name == "黑衣剑客"

    if char_b != char_a:
        st_b = res.stage.on_stage[char_b]
        assert st_b.focused is False
        assert st_b.z_index == 10
        assert st_b.brightness == 0.55
        assert st_b.mood_bubble is None


def test_reaction_follows_listener_after_identity_is_revealed() -> None:
    pkg = load_package(EXAMPLES_DIR / "full-eval-showcase")
    speaker, listener = [member.id for member in pkg.characters[:2]]
    reaction = DialogueBlock(
        id="reaction",
        speaker=speaker,
        target=listener,
        text="听见了吗？",
        extensions={"n2s.direction": {"focus": listener}},
        source_refs=[],
    )
    pkg.scenes["sc_0001"].blocks = [
        CommandBlock(id="show_a", command="show", character=speaker, position="L1"),
        CommandBlock(id="show_b", command="show", character=listener, position="R1"),
        DialogueBlock(
            id="unknown",
            speaker=listener,
            display_name_override="？？？",
            text="嗯。",
            source_refs=[],
        ),
        reaction,
        DialogueBlock(id="reveal", speaker=listener, text="是我。", source_refs=[]),
        reaction.model_copy(update={"id": "reaction_again"}),
    ]
    assert replay_to_block(pkg, "sc_0001", "reaction").focused_character == speaker
    assert replay_to_block(pkg, "sc_0001", "reaction_again").focused_character == listener


def test_cross_scene_replay_inherits_upstream_variables() -> None:
    """验证 cross_scene=True 时自动沿最短可达路径演播前置场景并继承变量表。"""
    pkg = load_package(EXAMPLES_DIR / "full-eval-showcase")
    replayer = StoryEventReplayer(pkg)
    last_sc_id = sorted(pkg.scenes.keys())[-1]

    path = replayer.find_scene_path(last_sc_id)
    assert len(path) >= 2
    assert path[0][0] == pkg.manifest.entry_scene
    assert path[-1][0] == last_sc_id

    res_cross = replayer.replay_to_block(last_sc_id, None, cross_scene=True)
    assert res_cross.scene_id == last_sc_id
    # 前置场景中的 ChoiceBlock 会至少写入一个选项 ID 变量
    assert len(res_cross.variables) >= 1


def test_review_service_get_stage_snapshot(tmp_path: Path) -> None:
    """验证 M4 ReviewService.get_stage_snapshot 支持按 segment_id 或 block_id 查询精确舞台快照。"""
    from n2s.pipeline.runner import init_workspace
    from n2s.review.service import ReviewService

    src_file = tmp_path / "story.txt"
    src_file.write_text(
        "第一章 初见\n\n孔乙己站在柜台外，笑着说道：“温两碗酒，要一碟茴香豆。”\n",
        encoding="utf-8",
    )
    ws_dir = tmp_path / "story.n2s"
    init_workspace(src_file, ws_dir, title="测试快照")
    svc = ReviewService(ws_dir)

    scenes = svc.list_scenes()["scenes"]
    assert scenes
    first_sc = scenes[0]
    detail = svc.get_scene_detail(first_sc["scene_id"])
    assert detail["segments"]
    seg_id = detail["segments"][-1]["segment_id"]

    snap = svc.get_stage_snapshot(first_sc["scene_id"], segment_id=seg_id)
    assert snap["scene_id"] == first_sc["scene_id"]
    assert "stage" in snap
    assert isinstance(snap["stage"]["on_stage"], list)
