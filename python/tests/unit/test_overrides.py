"""M1 补丁层（18 种 OverrideOp）、原文变更重定位引擎、S6 后处理与增量构建单元测试。"""

import json
from pathlib import Path

from typer.testing import CliRunner

from n2s.cli.main import app
from n2s.core import (
    DialogueBlock,
    EffectBlock,
    NarrationBlock,
    OverrideAnchor,
    OverrideEntry,
    OverridesFile,
    atomic_write_json,
    load_package,
    sha1_text,
    validate_package,
)
from n2s.core.models_internal import (
    DirectedEffectIntent,
    DirectedSfxIntent,
    EntitiesRawDocument,
    Issue,
    RawCharacterCandidate,
    RawLocationCandidate,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.ingest import ingest_text
from n2s.pipeline import (
    apply_annotation_overrides,
    apply_direction_overrides,
    apply_entity_overrides,
    apply_scene_overrides,
    build_workspace,
    init_workspace,
)
from n2s.stages.ai.s2_merge import merge_entities
from n2s.stages.ai.s3_scenes import plan_scenes
from n2s.stages.ai.s4_annotate import annotate_segments
from n2s.stages.ai.s6_direction import postprocess_scene_direction

runner = CliRunner()


def test_all_6_entity_override_ops() -> None:
    text = (
        "我回到鲁镇老屋。\n"
        "闰土站在门口，闰土哥叹了口气。\n"
        "杨二嫂尖声叫道：“阿呀呀！”\n"
        "宏儿和水生在院子里玩耍。"
    )
    doc = ingest_text(text)
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name="闰土",
                aliases=["闰土哥", "小水生"],
                mention_count=2,
                appearance_anchors={"hair_color": "黑发"},
                variant_prompts={"default": "布衫"},
            ),
            RawCharacterCandidate(
                name="闰土叔",
                mention_count=1,
                appearance_anchors={"hair_color": "白发", "eye_color": "黑瞳"},
                variant_prompts={"outfit_蓑衣": "草编蓑衣", "default": "白衣"},
            ),
            RawCharacterCandidate(name="杨二嫂", aliases=["豆腐西施"], mention_count=1),
        ],
        locations=[RawLocationCandidate(name="鲁镇老屋", mention_count=1)],
    )
    base_table = merge_entities(raw, doc)

    overrides = OverridesFile(
        entries=[
            OverrideEntry(
                id="ov_rename",
                op="rename_character",
                target="char_yangersao",
                value="杨二嫂（豆腐西施）",
            ),
            OverrideEntry(
                id="ov_merge",
                op="merge_characters",
                target="char_runtu",
                sources=["char_runtushu"],
            ),
            OverrideEntry(
                id="ov_split",
                op="split_character",
                target="char_runtu",
                value={
                    "id": "char_shuisheng",
                    "display_name": "水生",
                    "aliases": ["小水生"],
                    "appearance_anchors": {"age_group": "少年"},
                },
            ),
            OverrideEntry(
                id="ov_alias",
                op="set_alias",
                target="char_runtu",
                value="老闰土",
            ),
            OverrideEntry(
                id="ov_field",
                op="set_character_field",
                target="char_runtu",
                field="default_expression",
                value="bitter",
            ),
            OverrideEntry(
                id="ov_add",
                op="add_character",
                value={
                    "id": "char_honger",
                    "display_name": "宏儿",
                    "aliases": ["小宏儿"],
                    "appearance_anchors": {"signature": "圆脸"},
                },
            ),
        ]
    )

    updated = apply_entity_overrides(base_table, overrides, doc)
    by_id = {c.id: c for c in updated.characters}

    assert "char_runtushu" not in by_id
    assert updated.id_redirects.get("char_runtushu") == "char_runtu"
    assert by_id["char_yangersao"].display_name == "杨二嫂（豆腐西施）"
    assert "杨二嫂" in by_id["char_yangersao"].aliases
    assert "char_shuisheng" in by_id
    assert "小水生" not in by_id["char_runtu"].aliases
    assert "老闰土" in by_id["char_runtu"].aliases
    assert by_id["char_runtu"].default_expression == "bitter"
    assert "char_honger" in by_id
    assert by_id["char_honger"].display_name == "宏儿"
    owner = by_id["char_runtu"]
    assert owner.appearance_anchors == {"hair_color": "黑发", "eye_color": "黑瞳"}
    assert owner.variant_prompts["default"] == "布衫"
    assert "outfit_蓑衣" in owner.variants and owner.variant_prompts["outfit_蓑衣"] == "草编蓑衣"
    assert by_id["char_shuisheng"].appearance_anchors == {"age_group": "少年"}
    assert by_id["char_honger"].appearance_anchors == {"signature": "圆脸"}


def test_all_3_scene_override_ops() -> None:
    text = (
        "第一章 故乡\n\n"
        "我冒了严寒回到故乡。\n\n"
        "清晨，母亲同我谈起搬家的事。\n\n"
        "午后，闰土终于来了。\n\n"
        "傍晚，我们坐船离开。"
    )
    doc = ingest_text(text)
    entities = merge_entities(EntitiesRawDocument(), doc)
    base_scenes = plan_scenes(doc, entities, work_title="故乡")
    assert len(base_scenes.scenes) == 1

    # 1. split_scene 在 p_000003 切出第 2 个场景，再在 p_000004 切出第 3 个场景
    # 2. set_scene_field 修改第 2 个场景的 weather 与 title
    # 3. merge_scene_with_next 将第 2 个场景与第 3 个场景合并回一起
    p3 = next(p for p in doc.paragraphs if p.id == "p_000003")
    p4 = next(p for p in doc.paragraphs if p.id == "p_000004")

    overrides = OverridesFile(
        entries=[
            OverrideEntry(
                id="ov_split_1",
                op="split_scene",
                anchor=OverrideAnchor(paragraph="p_000003", text_sha1=sha1_text(p3.text)),
                value={"title": "清晨谈话", "time_of_day": "morning"},
                created_at="2026-11-26T10:00:00Z",
            ),
            OverrideEntry(
                id="ov_split_2",
                op="split_scene",
                anchor=OverrideAnchor(paragraph="p_000004", text_sha1=sha1_text(p4.text)),
                value="午后重逢",
                created_at="2026-11-26T10:01:00Z",
            ),
            OverrideEntry(
                id="ov_set_field",
                op="set_scene_field",
                anchor=OverrideAnchor(scene_start="p_000003"),
                field="weather",
                value="snow",
                created_at="2026-11-26T10:02:00Z",
            ),
            OverrideEntry(
                id="ov_merge_next",
                op="merge_scene_with_next",
                anchor=OverrideAnchor(scene_start="p_000003"),
                created_at="2026-11-26T10:03:00Z",
            ),
        ]
    )

    issues: list[Issue] = []
    updated = apply_scene_overrides(base_scenes, overrides, doc, issues)
    assert len(updated.scenes) == 2
    assert updated.scenes[0].start_paragraph == "p_000001"
    assert updated.scenes[0].end_paragraph == "p_000002"
    assert updated.scenes[1].start_paragraph == "p_000003"
    assert updated.scenes[1].end_paragraph == doc.paragraphs[-1].id
    assert updated.scenes[1].title == "清晨谈话"
    assert updated.scenes[1].weather == "snow"
    assert issues == []


def test_relation_override_is_validated_and_bound_to_its_original_participants():
    doc = ingest_text("“你也来了。”")
    (seg,) = doc.segments
    row = SegmentAnnotation(
        segment_id=seg.id,
        block_type="dialogue",
        speaker="char_a",
        target="char_b",
        bond_change="hostile",
        confidence=0.91,
        evidence="llm",
    )
    anns = SceneAnnotationsDocument(annotations=[row])
    issues = []

    def apply(field, value, op="set_block_field"):
        edit = OverrideEntry(
            id="ov_test",
            op=op,
            field=field,
            value=value,
            anchor=OverrideAnchor(segment=seg.id, text_sha1=sha1_text(seg.text), text=seg.text),
        )
        return apply_annotation_overrides(
            anns, OverridesFile(entries=[edit]), doc, issues
        ).annotations[0]

    expression = apply("expression", "happy")
    assert (expression.bond_change, expression.evidence) == ("hostile", "llm")
    assert apply("bond_change", "close").bond_change == "close"
    assert apply("bond_change", None).bond_change is None
    assert apply("target", "char_c").bond_change is None
    assert apply(None, "char_b", "set_speaker").bond_change is None
    assert apply(None, "narration", "set_block_type").bond_change is None
    assert not issues
    assert apply("bond_change", "unknown") == row
    assert [issue.code for issue in issues] == ["OVR_INVALID_BOND"]
    assert apply("time_changes", {"0": "dawn"}) == row
    assert issues[-1].code == "OVR_INVALID_TIME"


def test_time_changes_use_only_valid_source_sentence_indices_and_periods():
    doc = ingest_text("潮水退去。四周渐渐明亮。")
    (seg,) = doc.segments
    row = SegmentAnnotation(segment_id=seg.id, time_changes={0: "night"})
    annotations = SceneAnnotationsDocument(annotations=[row])

    def apply(value):
        entry = OverrideEntry(
            id="ov_period",
            op="set_block_field",
            field="time_changes",
            value=value,
            anchor=OverrideAnchor(segment=seg.id),
        )
        issues = []
        result = apply_annotation_overrides(
            annotations, OverridesFile(entries=[entry]), doc, issues
        )
        return result.annotations[0].time_changes, [issue.code for issue in issues]

    assert apply({"1": "dawn"}) == ({1: "dawn"}, [])
    assert apply({}) == ({}, [])
    for value in (
        ["night"],
        {"1": "other"},
        {"0": "unknown"},
        {"0": "dawn", "2": "night"},
        {"-1": "dusk"},
    ):
        assert apply(value) == ({0: "night"}, ["OVR_INVALID_TIME"])


def test_all_5_annotation_override_ops_and_anchor_relocation() -> None:
    orig_text = (
        "第一章 老屋\n\n"
        "我推开老屋的门，心里十分凄凉。\n\n"
        "“阿！闰土哥，你来了？”\n\n"
        "“老爷！……”他恭敬地站着说。\n\n"
        "屋外渐渐下起了大雪，北风呼啸。"
    )
    doc1 = ingest_text(orig_text)
    raw = EntitiesRawDocument(
        characters=[RawCharacterCandidate(name="闰土", mention_count=2)],
        locations=[RawLocationCandidate(name="老屋", mention_count=1)],
    )
    entities = merge_entities(raw, doc1)
    anns1 = annotate_segments(doc1, entities, work_title="故乡")

    seg_quote1 = next(s for s in doc1.segments if "闰土哥" in s.text)
    seg_quote2 = next(s for s in doc1.segments if "老爷" in s.text)
    seg_narr = next(s for s in doc1.segments if "大雪" in s.text)
    seg_intro = next(s for s in doc1.segments if "推开老屋" in s.text)

    overrides = OverridesFile(
        entries=[
            OverrideEntry(
                id="ov_spk",
                op="set_speaker",
                anchor=OverrideAnchor(
                    segment=seg_quote2.id,
                    text_sha1=sha1_text(seg_quote2.text),
                    text=seg_quote2.text,
                ),
                value="char_runtu",
            ),
            OverrideEntry(
                id="ov_btype",
                op="set_block_type",
                anchor=OverrideAnchor(
                    segment=seg_quote1.id,
                    text_sha1=sha1_text(seg_quote1.text),
                    text=seg_quote1.text,
                ),
                value="thought",
            ),
            OverrideEntry(
                id="ov_bfield",
                op="set_block_field",
                anchor=OverrideAnchor(
                    segment=seg_quote2.id,
                    text_sha1=sha1_text(seg_quote2.text),
                    text=seg_quote2.text,
                ),
                field="expression",
                value="bitter",
            ),
            OverrideEntry(
                id="ov_pres",
                op="set_presentation",
                anchor=OverrideAnchor(
                    segment=seg_intro.id,
                    text_sha1=sha1_text(seg_intro.text),
                    text=seg_intro.text,
                ),
                value="excerpt",
            ),
            OverrideEntry(
                id="ov_edit",
                op="edit_text",
                anchor=OverrideAnchor(
                    segment=seg_narr.id,
                    text_sha1=sha1_text(seg_narr.text),
                    text=seg_narr.text,
                ),
                value="窗外大雪纷飞。",
            ),
        ]
    )

    issues1: list[Issue] = []
    patched1 = apply_annotation_overrides(anns1, overrides, doc1, issues1)
    by_seg1 = {a.segment_id: a for a in patched1.annotations}
    assert by_seg1[seg_quote2.id].speaker == "char_runtu"
    assert by_seg1[seg_quote2.id].expression == "bitter"
    assert by_seg1[seg_quote1.id].block_type == "thought"
    assert by_seg1[seg_intro.id].presentation == "excerpt"
    assert by_seg1[seg_narr.id].edited_text == "窗外大雪纷飞。"
    assert by_seg1[seg_narr.id].presentation == "condensed"
    assert issues1 == []

    # 模拟作者改稿：插入新段落（段落号顺延），且轻微修改“老爷！……”句（相似度 >= 0.9），
    # 同时彻底重写“推开老屋的门”句（使其无法重定位而进入 orphaned）
    edited_novel = (
        "第一章 老屋\n\n"
        "新增的一段楔子：船慢慢靠岸了。\n\n"
        "此段已被作者完全重写成另一件毫不相干的往事。\n\n"
        "“阿！闰土哥，你来了？”\n\n"
        "“老爷！……”他恭敬地站立着说。\n\n"
        "屋外渐渐下起了大雪，北风呼啸。"
    )
    doc2 = ingest_text(edited_novel)
    anns2 = annotate_segments(doc2, entities, work_title="故乡")
    issues2: list[Issue] = []
    patched2 = apply_annotation_overrides(anns2, overrides, doc2, issues2)
    by_seg2 = {a.segment_id: a for a in patched2.annotations}

    codes = [i.code for i in issues2]
    assert "OVR_ANCHOR_RELOCATED" in codes
    assert "OVR_ORPHANED" in codes

    # ov_pres 对应的原句被彻底改写，必须被标记为 orphaned
    ov_pres_entry = next(e for e in overrides.entries if e.id == "ov_pres")
    assert ov_pres_entry.orphaned is True

    # 其余 4 条补丁（含段落顺延的哈希匹配和 >=0.9 相似度匹配）均成功重定位并生效！
    new_quote2 = next(s for s in doc2.segments if "老爷" in s.text)
    assert by_seg2[new_quote2.id].speaker == "char_runtu"
    assert by_seg2[new_quote2.id].expression == "bitter"


def test_all_4_direction_override_ops_and_s6_postprocess() -> None:
    text = "第一章 酒馆\n\n孔乙己排出九文大钱。\n\n忽然天空中划过一道闪电，众人哄笑起来。"
    doc = ingest_text(text)
    raw = EntitiesRawDocument(
        characters=[RawCharacterCandidate(name="孔乙己", mention_count=1)],
        locations=[RawLocationCandidate(name="咸亨酒店", mention_count=1)],
    )
    entities = merge_entities(raw, doc)
    plans = plan_scenes(doc, entities, work_title="孔乙己")
    plans.scenes[0].weather = "rain"

    # 测试 S6 规则编排 + 后处理（含非法特效丢弃、参数越界裁剪、天气 rain 自动补齐）
    raw_dir = SceneDirection(
        scene_key=plans.scenes[0].scene_key,
        music_tag="nonexistent_music",
        sfx=[
            DirectedSfxIntent(tag="coin_drop", at_segment=doc.segments[1].id),
            DirectedSfxIntent(tag="invalid_sfx", at_segment=doc.segments[1].id),
        ],
        effects=[
            DirectedEffectIntent(
                effect="lightning",
                action="trigger",
                at_segment=doc.segments[2].id,
                params={"count": 99},
            ),
            DirectedEffectIntent(
                effect="unknown_effect",
                action="trigger",
                at_segment=doc.segments[2].id,
            ),
        ],
    )
    cleaned = postprocess_scene_direction(
        raw_dir,
        plans.scenes[0],
        doc.segments,
        {c.id for c in entities.characters},
    )
    assert cleaned.music_tag == "comic_mid"
    assert len(cleaned.sfx) == 1 and cleaned.sfx[0].tag == "coin_drop"
    eff_names = [e.effect for e in cleaned.effects]
    assert "rain" in eff_names
    assert "lightning" in eff_names
    lightning_eff = next(e for e in cleaned.effects if e.effect == "lightning")
    assert lightning_eff.params["count"] == 3  # 裁剪到 [1, 3] 上限

    # 测试 4 种演出与资产补丁：add_effect, set_effect_param, remove_effect, set_asset
    dir_doc = SceneDirectionDocument(scenes=[cleaned])
    overrides = OverridesFile(
        entries=[
            OverrideEntry(
                id="ov_add_eff",
                op="add_effect",
                anchor=OverrideAnchor(
                    scene_start=plans.scenes[0].scene_key,
                    segment=doc.segments[1].id,
                ),
                value={
                    "effect": "screen_shake",
                    "action": "trigger",
                    "params": {"amplitude": 12, "duration": 0.3},
                },
            ),
            OverrideEntry(
                id="ov_set_param",
                op="set_effect_param",
                anchor=OverrideAnchor(
                    scene_start=plans.scenes[0].scene_key,
                    effect="rain",
                    nth=0,
                ),
                field="intensity",
                value=0.85,
            ),
            OverrideEntry(
                id="ov_rm_eff",
                op="remove_effect",
                anchor=OverrideAnchor(
                    scene_start=plans.scenes[0].scene_key,
                    effect="lightning",
                    nth=0,
                ),
            ),
            OverrideEntry(
                id="ov_set_asset",
                op="set_asset",
                target="bgm.calm_slow",
                value="bgm.melancholy_slow",
            ),
        ]
    )
    patched_dir = apply_direction_overrides(dir_doc, plans, overrides, doc)
    sc_dir = patched_dir.scenes[0]
    assert all(e.effect != "lightning" for e in sc_dir.effects)
    assert any(e.effect == "screen_shake" for e in sc_dir.effects)
    rain_eff = next(e for e in sc_dir.effects if e.effect == "rain")
    assert rain_eff.params["intensity"] == 0.85
    assert patched_dir.asset_overrides["bgm.calm_slow"] == "bgm.melancholy_slow"


def test_incremental_build_preserves_overrides_and_records_runs(tmp_path: Path) -> None:
    ws_dir = tmp_path / "kongyiji.n2s"
    ws = init_workspace(
        Path("eval/gold/kongyiji/source.txt"),
        ws_dir,
        title="孔乙己",
    )

    # 第一次全量构建
    pkg1, report1 = build_workspace(ws)
    assert pkg1 is not None and report1 is not None and report1.ok is True
    assert (ws.artifacts_dir / "20_entities.raw.json").is_file()
    assert (ws.artifacts_dir / "30_scenes.raw.json").is_file()
    assert (ws.artifacts_dir / "40_annotations.raw.json").is_file()
    assert (ws.artifacts_dir / "50_staging.json").is_file()
    assert (ws.artifacts_dir / "60_direction.raw.json").is_file()
    assert (ws.artifacts_dir / ".stage_cache.json").is_file()

    # 第二次无改动构建：应 100% 命中阶段缓存
    pkg2, report2 = build_workspace(ws)
    assert pkg2 is not None and report2 is not None and report2.ok is True
    latest_run = pkg2.runs.runs[-1]
    cached_stages = {s.stage: s.cache_hit_rate for s in latest_run.stages}
    assert cached_stages["s0_ingest"] == 1.0
    assert cached_stages["s1_entities"] == 1.0
    assert cached_stages["s2_merge"] == 1.0
    assert cached_stages["s3_scenes"] == 1.0
    assert cached_stages["s4_annotate"] == 1.0
    assert cached_stages["s5_staging"] == 1.0
    assert cached_stages["s6_direction"] == 1.0

    # 写入人工补丁（修改第一句对白说话人、编辑第一段文本、添加屏幕震动特效）
    anns = SceneAnnotationsDocument.model_validate_json(
        (ws.artifacts_dir / "40_annotations.json").read_text(encoding="utf-8")
    )
    scenes_doc = ScenePlanDocument.model_validate_json(
        (ws.artifacts_dir / "30_scenes.json").read_text(encoding="utf-8")
    )
    first_scene = scenes_doc.scenes[0]
    first_dialogue = next(
        a
        for a in anns.annotations
        if a.block_type == "dialogue"
        and a.segment_id.split(".")[0] >= first_scene.start_paragraph
        and a.segment_id.split(".")[0] <= first_scene.end_paragraph
    )
    first_narr = next(a for a in anns.annotations if a.block_type == "narration")
    first_scene_key = first_scene.scene_key

    overrides = OverridesFile(
        entries=[
            OverrideEntry(
                id="ov_1",
                op="set_speaker",
                anchor=OverrideAnchor(segment=first_dialogue.segment_id),
                value="char_kongyiji",
            ),
            OverrideEntry(
                id="ov_2",
                op="edit_text",
                anchor=OverrideAnchor(segment=first_narr.segment_id),
                value="鲁镇咸亨酒店的格局，是和别处不同的。",
            ),
            OverrideEntry(
                id="ov_3",
                op="add_effect",
                anchor=OverrideAnchor(
                    scene_start=first_scene_key,
                    segment=first_dialogue.segment_id,
                ),
                value={
                    "effect": "screen_shake",
                    "action": "trigger",
                    "params": {"amplitude": 10, "duration": 0.25},
                },
            ),
        ]
    )
    atomic_write_json(ws.overrides_path, overrides)

    # 通过 CLI 执行带 --from s4 --to s9 --scene sc_0001 的局部重跑
    res = runner.invoke(
        app,
        [
            "build",
            str(ws_dir),
            "--from",
            "s4",
            "--to",
            "s9",
            "--scene",
            "sc_0001",
            "--offline",
        ],
    )
    assert res.exit_code == 0, res.stdout
    assert "validation=OK" in res.stdout

    rebuilt_pkg = load_package(ws.default_pack_dir)
    sc1_blocks = rebuilt_pkg.scenes["sc_0001"].blocks

    # 验证人工修改在重跑后 100% 保留：
    assert any(
        isinstance(b, DialogueBlock)
        and b.speaker == "char_kongyiji"
        and b.speaker_evidence == "override"
        for b in sc1_blocks
    )
    assert any(
        isinstance(b, NarrationBlock)
        and b.text == "鲁镇咸亨酒店的格局，是和别处不同的。"
        and b.presentation == "condensed"
        and b.source_refs[0].match == "derived"
        for b in sc1_blocks
    )
    assert any(isinstance(b, EffectBlock) and b.effect == "screen_shake" for b in sc1_blocks)

    # 验证 runs/ 目录下已生成真实运行记录
    run_files = list(ws.runs_dir.glob("run_*.json"))
    assert len(run_files) >= 3
    run_data = json.loads(run_files[-1].read_text(encoding="utf-8"))
    assert "stages" in run_data and len(run_data["stages"]) >= 7
    assert validate_package(ws.default_pack_dir, strict=True).ok is True


def test_b3_clustering_metric_and_gold_scene_starts() -> None:
    from n2s.eval.metrics import score_b3_clustering
    from n2s.eval.models import Character, GoldDocument

    gold_chars = [
        Character(id="char_runtu", names=["闰土", "闰土哥", "少年闰土"]),
        Character(id="char_yang", names=["杨二嫂", "豆腐西施"]),
    ]
    # 完全一致时 P=R=F1=1.0
    exact = score_b3_clustering(gold_chars, gold_chars)
    assert exact.evaluated is True
    assert exact.f1 == 1.0

    # 欠合并时 Precision=1.0，Recall < 1.0
    under_merged = [
        Character(id="c1", names=["闰土", "闰土哥"]),
        Character(id="c2", names=["少年闰土"]),
        Character(id="c3", names=["杨二嫂", "豆腐西施"]),
    ]
    partial = score_b3_clustering(gold_chars, under_merged)
    assert partial.precision == 1.0
    assert 0.5 < partial.recall < 1.0
    assert 0.6 < partial.f1 < 1.0

    # 检查三大金标语料的 scene_starts 均已补齐且合法
    for work_id in ("guxiang", "zhufu", "kongyiji"):
        gold = GoldDocument.model_validate_json(
            Path(f"eval/gold/{work_id}/gold.json").read_text(encoding="utf-8")
        )
        assert len(gold.scene_starts) >= 1
        assert gold.scene_starts[0] == "p_000001"


def test_direction_choice_overrides_and_replace_segment_assembly(tmp_path: Path) -> None:
    from n2s.core.io import atomic_write_json
    from n2s.core.models import ChoiceBlock, DialogueBlock
    from n2s.pipeline.runner import build_workspace, init_workspace

    sample_text = (
        "我回到故乡老屋。\n闰土站在门口，恭敬地叫道：“老爷！……”\n我怔了一下，不知如何回答。"
    )
    novel_file = tmp_path / "story.txt"
    novel_file.write_text(sample_text, encoding="utf-8")
    ws_dir = tmp_path / "choice_ws.n2s"
    ws = init_workspace(novel_file, ws_dir, title="分支测试")
    build_workspace(ws)

    source_doc = ingest_text(sample_text)
    quote_seg = next(s for s in source_doc.segments if s.kind == "quote")

    ov = OverridesFile(
        entries=[
            OverrideEntry(
                id="ov_choice_1",
                op="insert_choice",
                target="b_choice_runtu",
                anchor=OverrideAnchor(
                    segment=quote_seg.id,
                    text_sha1=sha1_text(quote_seg.text),
                    text=quote_seg.text,
                ),
                value={
                    "replace_segment": True,
                    "prompt": "闰土恭敬地叫了一声，此时该如何回应？",
                    "canon_option_text": "默然受礼（原著正史）",
                    "options": [
                        {
                            "id": "opt_if_hug",
                            "text": "一把扶起闰土：休提什么老爷！（IF·改命）",
                            "lineage": "derived",
                            "condition": "courage >= 0",
                            "disabled_hint": "需勇气 ≥ 0",
                            "set": {"courage+": 10, "broke_barrier": True},
                            "blocks": [
                                {
                                    "id": "b_if_dlg_1",
                                    "type": "dialogue",
                                    "speaker": "char_runtu",
                                    "expression": "surprised",
                                    "text": "“迅哥儿……你当真不嫌我？”",
                                }
                            ],
                        }
                    ],
                },
                created_at="2026-11-27T10:00:00Z",
            ),
            OverrideEntry(
                id="ov_choice_update",
                op="update_choice",
                target="b_choice_runtu",
                field="prompt",
                value="面对隔膜，你决定——",
                created_at="2026-11-27T10:01:00Z",
            ),
        ]
    )
    atomic_write_json(ws.overrides_path, ov)

    pkg, report = build_workspace(ws, from_stage="s6")
    assert report.ok is True, [i.model_dump() for i in report.issues if i.level == "error"]
    sc1 = pkg.scenes["sc_0001"]
    assert sc1.type == "branching"
    choice_blocks = [b for b in sc1.blocks if isinstance(b, ChoiceBlock)]
    assert len(choice_blocks) == 1
    cb = choice_blocks[0]
    assert cb.prompt == "面对隔膜，你决定——"
    assert len(cb.options) == 2
    assert cb.options[0].lineage == "canon"
    assert cb.options[0].text == "默然受礼（原著正史）"
    assert len(cb.options[0].blocks) == 1
    assert isinstance(cb.options[0].blocks[0], DialogueBlock)
    assert cb.options[0].blocks[0].source_refs[0].match == "exact"

    assert cb.options[1].lineage == "derived"
    assert cb.options[1].blocks[0].source_refs[0].match == "derived"
    assert cb.options[1].blocks[0].presentation == "condensed"
