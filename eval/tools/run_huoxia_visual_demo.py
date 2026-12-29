"""一键生成《活侠传·唐门夜战》v0.5.1 双模分支 + 跨幕因果旗标 + 舞台检视包并启动 Web 播放器。"""

import sys
from pathlib import Path

from n2s.core.models import DialogueBlock, OverrideAnchor, OverrideEntry, OverridesFile, SourceRef
from n2s.core.models_internal import (
    DirectedEffectIntent,
    DirectedSfxIntent,
    EntityCharacter,
    EntityLocation,
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.core.validate import validate_package
from n2s.ingest import ingest_text
from n2s.pipeline.overrides import apply_annotation_overrides, apply_direction_overrides
from n2s.player.runner import PlayerRunner
from n2s.player.web import serve_web_player
from n2s.stages.det.s5_staging import stage_all_scenes
from n2s.stages.det.s8_assemble import assemble_package


def build_huoxia_demo(out_dir: Path = Path("build/huoxia_visual_test")) -> Path:
    text = "\n".join(
        [
            "山雨欲来，狂风吹得唐门正心堂外的檐铃叮当作响，烛火在夜色里摇曳不定。",
            "赵活对夏侯兰说：“师父，弟子巡夜回来了！”",
            "夏侯兰看着赵活说：“嗯，站好，莫要毛躁。”",
            "门外忽然传来狂傲的笑声：“哈哈哈，蜀中唐门不过如此！”",
            "神秘高手破门冲入，对赵活喝道：“接招吧！”",
            "赵活心中暗想：“此人内力深厚，不可力敌……”",
            "神秘高手冷笑道：“记住，老夫乃是申屠龙！”",
            "赵活忽然忆起昔年在大雪山苦练的往事：“那时师父教我的雪山剑法，正好破他！”",
            "回过神来，赵活对申屠龙喝道：“看招！”",
            "夏侯兰忽然并指如剑，对赵活柔声道：“痴儿，方才你舍命护我，这一剑为师助你！”",
            "大师兄唐布衣上前对申屠龙笑道：“小师弟，算我一个！”",
            "小师妹唐默铃也赶来对赵活喊道：“三师兄小心！”",
            "堂外众弟子齐声呐喊道：“誓死护卫唐门！”",
            "申屠龙受创跌倒在地，当场败退。",
            "随后唐布衣走出厅门离去。",
        ]
    )

    doc = ingest_text(
        text,
        known_names=["赵活", "夏侯兰", "申屠龙", "唐布衣", "唐默铃", "众弟子"],
    )
    entities = EntityTable(
        characters=[
            EntityCharacter(
                id="char_zhao",
                display_name="赵活",
                name_color="#C0803A",
                variants=["default", "youth"],
                expressions=["neutral", "happy", "surprised", "angry", "awkward", "hurt"],
            ),
            EntityCharacter(
                id="char_xia",
                display_name="夏侯兰",
                name_color="#5B8FF9",
                expressions=["neutral", "serious", "happy", "sad"],
            ),
            EntityCharacter(
                id="char_shentu",
                display_name="申屠龙",
                name_color="#D94E4E",
                first_named_segment_id="p_000007.s02",
                default_anonymous_label="神秘高手",
                expressions=["neutral", "proud", "angry", "hurt"],
            ),
            EntityCharacter(
                id="char_tang",
                display_name="唐布衣",
                name_color="#45B39D",
                expressions=["neutral", "happy", "proud"],
            ),
            EntityCharacter(
                id="char_moling",
                display_name="唐默铃",
                name_color="#E879F9",
                expressions=["neutral", "afraid", "happy"],
            ),
            EntityCharacter(
                id="char_crowd",
                display_name="众弟子",
                name_color="#94A3B8",
            ),
        ],
        locations=[
            EntityLocation(id="loc_tangmen_tang", display_name="唐门正心堂"),
            EntityLocation(id="loc_snow", display_name="大雪山绝顶"),
        ],
    )

    scene_plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key="p_000001",
                chapter_id="ch_0001",
                start_paragraph="p_000001",
                end_paragraph="p_000007",
                title="第一幕：正心堂强敌夜闯",
                location_id="loc_tangmen_tang",
                timeline="present",
                time_of_day="night",
                weather="storm",
                mood=["tense"],
                characters_present=["char_zhao", "char_xia", "char_shentu"],
            ),
            ScenePlan(
                scene_key="p_000008",
                chapter_id="ch_0001",
                start_paragraph="p_000008",
                end_paragraph="p_000008",
                title="第二幕：雪山往事（回忆压栈）",
                location_id="loc_snow",
                timeline="flashback",
                time_of_day="morning",
                weather="snow",
                mood=["melancholy"],
                characters_present=["char_zhao"],
                character_variants={"char_zhao": "youth"},
            ),
            ScenePlan(
                scene_key="p_000009",
                chapter_id="ch_0001",
                start_paragraph="p_000009",
                end_paragraph="p_000015",
                title="第三幕：重返正心堂（弹栈恢复与决战）",
                location_id="loc_tangmen_tang",
                timeline="present",
                time_of_day="night",
                weather="rain",
                mood=["tense"],
                characters_present=[
                    "char_zhao",
                    "char_xia",
                    "char_shentu",
                    "char_tang",
                    "char_moling",
                ],
            ),
        ]
    )

    raw_anns = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id="p_000001.s01", block_type="narration"),
            SegmentAnnotation(
                segment_id="p_000002.s02",
                block_type="dialogue",
                speaker="char_zhao",
                target="char_xia",
                expression="happy",
                action="bow",
            ),
            SegmentAnnotation(
                segment_id="p_000003.s02",
                block_type="dialogue",
                speaker="char_xia",
                target="char_zhao",
                expression="serious",
                action="nod",
            ),
            SegmentAnnotation(
                segment_id="p_000004.s02",
                block_type="dialogue",
                speaker="char_shentu",
                target="char_zhao",
                expression="proud",
                presence="offscreen",
            ),
            SegmentAnnotation(
                segment_id="p_000005.s02",
                block_type="dialogue",
                speaker="char_shentu",
                target="char_zhao",
                expression="angry",
                action="rush_in",
                delivery="shout",
            ),
            SegmentAnnotation(
                segment_id="p_000006.s02",
                block_type="thought",
                speaker="char_zhao",
                expression="surprised",
            ),
            SegmentAnnotation(
                segment_id="p_000007.s02",
                block_type="dialogue",
                speaker="char_shentu",
                target="char_zhao",
                expression="proud",
            ),
            SegmentAnnotation(
                segment_id="p_000008.s02",
                block_type="dialogue",
                speaker="char_zhao",
                expression="happy",
            ),
            SegmentAnnotation(
                segment_id="p_000009.s02",
                block_type="dialogue",
                speaker="char_zhao",
                target="char_shentu",
                expression="angry",
                action="step_forward",
                delivery="shout",
            ),
            SegmentAnnotation(
                segment_id="p_000010.s02",
                block_type="dialogue",
                speaker="char_xia",
                target="char_zhao",
                expression="happy",
                action="step_forward",
            ),
            SegmentAnnotation(
                segment_id="p_000011.s02",
                block_type="dialogue",
                speaker="char_tang",
                target="char_shentu",
                expression="happy",
                action="enter",
            ),
            SegmentAnnotation(
                segment_id="p_000012.s02",
                block_type="dialogue",
                speaker="char_moling",
                target="char_zhao",
                expression="afraid",
                action="enter",
            ),
            SegmentAnnotation(
                segment_id="p_000013.s02",
                block_type="dialogue",
                speaker="char_crowd",
                target="char_zhao",
                expression="angry",
                presence="offscreen",
                delivery="shout",
            ),
            SegmentAnnotation(
                segment_id="p_000014.s01",
                block_type="narration",
                actor="char_shentu",
                expression="hurt",
                action="fall",
                presence="exit",
            ),
            SegmentAnnotation(
                segment_id="p_000015.s01",
                block_type="narration",
                actor="char_tang",
                action="leave",
                presence="exit",
            ),
        ]
    )

    raw_directions = SceneDirectionDocument(
        scenes=[
            SceneDirection(
                scene_key="p_000001",
                music_tag="tense_mid",
                sfx=[
                    DirectedSfxIntent(tag="wind", at_segment="p_000001.s01"),
                    DirectedSfxIntent(tag="door_open", at_segment="p_000005.s02"),
                ],
                effects=[
                    DirectedEffectIntent(
                        effect="lightning",
                        action="trigger",
                        at_segment="p_000005.s02",
                        params={"count": 2},
                    )
                ],
            ),
            SceneDirection(
                scene_key="p_000008",
                music_tag="melancholy_slow",
                effects=[
                    DirectedEffectIntent(
                        effect="snow",
                        action="start",
                        params={"intensity": 0.6},
                    )
                ],
            ),
            SceneDirection(
                scene_key="p_000009",
                music_tag="danger_fast",
                sfx=[
                    DirectedSfxIntent(tag="impact", at_segment="p_000009.s02"),
                    DirectedSfxIntent(tag="heavy_fall", at_segment="p_000014.s01"),
                    DirectedSfxIntent(tag="footsteps", at_segment="p_000015.s01"),
                ],
                effects=[
                    DirectedEffectIntent(
                        effect="screen_shake",
                        action="trigger",
                        at_segment="p_000014.s01",
                        params={"amplitude": 12, "duration": 0.3},
                    )
                ],
            ),
        ]
    )

    # 使用 Mod 补丁（Overrides）非侵入式注入：
    # 1) 第一幕 p_000006.s02 后插入 b_choice_guard（记录 shielded_master 与 xia_affinity+=10）
    # 2) 第三幕 p_000010（夏侯兰双剑合璧段）挂载平面前置条件 condition="shielded_master"
    # 3) 第三幕 p_000013.s02 之后的决胜抉择 b_choice_finisher（前置解锁师徒合击“雪山飞狐”）
    mod_overrides = OverridesFile(
        entries=[
            OverrideEntry(
                id="mod_cond_xia_1",
                op="set_block_field",
                anchor=OverrideAnchor(segment="p_000010.s01"),
                field="condition",
                value="shielded_master",
            ),
            OverrideEntry(
                id="mod_cond_xia_2",
                op="set_block_field",
                anchor=OverrideAnchor(segment="p_000010.s02"),
                field="condition",
                value="shielded_master",
            ),
            OverrideEntry(
                id="mod_choice_1",
                op="insert_choice",
                anchor=OverrideAnchor(segment="p_000006.s02", scene_start="p_000001"),
                value={
                    "id": "b_choice_guard",
                    "at_segment": "p_000006.s02",
                    "position": "after",
                    "prompt": "申屠龙掌力排山倒海袭来，你决定——",
                    "options": [
                        {
                            "id": "opt_shield_master",
                            "text": "挺身挡在师父夏侯兰身前！",
                            "lineage": "derived",
                            "flags": ["shielded_master"],
                            "set": {"xia_affinity+": 10},
                            "blocks": [
                                DialogueBlock(
                                    id="b_inline_shield_1",
                                    speaker="char_zhao",
                                    target="char_xia",
                                    expression="hurt",
                                    action="step_forward",
                                    delivery="shout",
                                    text="师父快退，弟子来挡！",
                                    presentation="condensed",
                                    source_refs=[
                                        SourceRef(
                                            segment="p_000006.s02",
                                            char_start=0,
                                            char_end=5,
                                            match="derived",
                                        )
                                    ],
                                ).model_dump(mode="json"),
                                DialogueBlock(
                                    id="b_inline_shield_2",
                                    speaker="char_xia",
                                    target="char_zhao",
                                    expression="surprised",
                                    text="傻徒儿，你……！（夏侯兰好感 +10，解锁后续【双剑合璧】）",
                                    presentation="condensed",
                                    source_refs=[
                                        SourceRef(
                                            segment="p_000006.s02",
                                            char_start=0,
                                            char_end=5,
                                            match="derived",
                                        )
                                    ],
                                ).model_dump(mode="json"),
                            ],
                        },
                        {
                            "id": "opt_dodge",
                            "text": "施展轻功闪向堂柱之后（原著线）",
                            "lineage": "canon",
                            "flags": ["dodged_away"],
                            "blocks": [
                                DialogueBlock(
                                    id="b_inline_dodge_1",
                                    speaker="char_zhao",
                                    expression="awkward",
                                    action="step_back",
                                    text="好汉不吃眼前亏，先避其锋芒！",
                                    presentation="condensed",
                                    source_refs=[
                                        SourceRef(
                                            segment="p_000006.s02",
                                            char_start=0,
                                            char_end=5,
                                            match="derived",
                                        )
                                    ],
                                ).model_dump(mode="json")
                            ],
                        },
                    ],
                },
            ),
            OverrideEntry(
                id="mod_choice_2",
                op="insert_choice",
                anchor=OverrideAnchor(segment="p_000013.s02", scene_start="p_000009"),
                value={
                    "id": "b_choice_finisher",
                    "at_segment": "p_000013.s02",
                    "position": "after",
                    "prompt": "决胜时刻已至，你将以何招破敌——",
                    "options": [
                        {
                            "id": "opt_joint_strike",
                            "text": "与夏侯兰施展师徒合击绝学「雪山飞狐」！",
                            "lineage": "derived",
                            "condition": "shielded_master && xia_affinity >= 10",
                            "disabled_hint": "需第一幕选择【挺身挡在师父身前】且夏侯兰好感 ≥ 10",
                            "flags": ["used_snow_fox_joint_strike"],
                            "blocks": [
                                DialogueBlock(
                                    id="b_inline_joint",
                                    speaker="char_zhao",
                                    target="char_shentu",
                                    expression="proud",
                                    delivery="shout",
                                    text="师父，看我们的雪山飞狐双剑合璧！",
                                    presentation="condensed",
                                    source_refs=[
                                        SourceRef(
                                            segment="p_000013.s02",
                                            char_start=0,
                                            char_end=5,
                                            match="derived",
                                        )
                                    ],
                                ).model_dump(mode="json")
                            ],
                        },
                        {
                            "id": "opt_normal_darts",
                            "text": "全力掷出唐门漫天暗器（常规破敌）",
                            "lineage": "canon",
                            "flags": ["used_tangmen_darts"],
                            "blocks": [
                                DialogueBlock(
                                    id="b_inline_darts",
                                    speaker="char_zhao",
                                    target="char_shentu",
                                    expression="angry",
                                    delivery="shout",
                                    text="尝尝我唐门菩萨发家的厉害！",
                                    presentation="condensed",
                                    source_refs=[
                                        SourceRef(
                                            segment="p_000013.s02",
                                            char_start=0,
                                            char_end=5,
                                            match="derived",
                                        )
                                    ],
                                ).model_dump(mode="json")
                            ],
                        },
                    ],
                },
            ),
        ]
    )

    anns = apply_annotation_overrides(raw_anns, mod_overrides, doc)
    directions = apply_direction_overrides(raw_directions, scene_plans, mod_overrides, doc)

    staged = stage_all_scenes(doc, entities, scene_plans, anns)
    assemble_package(
        doc,
        entities,
        scene_plans,
        anns,
        out_dir,
        staged_doc=staged,
        direction_doc=directions,
        title="活侠传·唐门夜战（v0.5.1 双模分支与因果前置检视）",
    )
    report = validate_package(out_dir, strict=True)
    assert report.ok, report.issues
    return out_dir


def main() -> None:
    out_dir = build_huoxia_demo()
    print(f"检视包已生成并通过 strict 校验: {out_dir.resolve()}")

    # 路线 A：第一幕选 opt_shield_master -> 解锁第三幕夏侯兰助战与师徒合击
    player_a = PlayerRunner(out_dir)
    player_a.autoplay(
        choice_decisions={
            "b_choice_guard": "opt_shield_master",
            "b_choice_finisher": "opt_joint_strike",
        }
    )
    print(f"\n[路线 A：挺身护师] 最终状态表 variables = {player_a.variables}")
    for entry in player_a.backlog:
        if any(k in entry["text"] for k in ("弟子来挡", "傻徒儿", "方才你舍命护我", "雪山飞狐")):
            print(f"  -> ({entry['scene_id']}) {entry['speaker']}: {entry['text']}")

    # 路线 B：第一幕选 opt_dodge -> 第三幕夏侯兰助战台词自动跳过，决胜一击只能选常规暗器
    player_b = PlayerRunner(out_dir)
    trace_b = player_b.autoplay(
        choice_decisions={
            "b_choice_guard": "opt_dodge",
            "b_choice_finisher": "opt_joint_strike",  # 因不满足前置条件将自动回退到可用的常规暗器线
        }
    )
    skipped_b = [e for e in trace_b if e.get("event") == "skipped_by_condition"]
    print(
        f"\n[路线 B：闪身自保] 最终状态表 variables = {player_b.variables} "
        f"(因未满足 condition 自动跳过 {len(skipped_b)} 个前置专属块)"
    )
    for entry in player_b.backlog:
        if any(
            k in entry["text"] for k in ("先避其锋芒", "方才你舍命护我", "雪山飞狐", "菩萨发家")
        ):
            print(f"  -> ({entry['scene_id']}) {entry['speaker']}: {entry['text']}")

    if "--build-only" not in sys.argv:
        serve_web_player(out_dir, open_browser=True)


if __name__ == "__main__":
    main()
