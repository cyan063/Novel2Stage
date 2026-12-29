"""S1–S9 阶段流水线与 `n2s init` / `n2s build` / `n2s import` 端到端测试。"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from typer.testing import CliRunner

from n2s.cli.main import app
from n2s.core import validate_package
from n2s.core.models_internal import (
    DirectedBeat,
    DirectedMusicCue,
    EntitiesRawDocument,
    EntityCharacter,
    EntityTable,
    RawCharacterCandidate,
    RawLocationCandidate,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.ingest import ingest_text
from n2s.llm import LLMClient
from n2s.stages.ai.continuity import ContinuityFrame, ContinuityResponse
from n2s.stages.ai.s1_entities import extract_entities
from n2s.stages.ai.s2_merge import merge_entities
from n2s.stages.ai.s3_scenes import S3Config, _infer_env_from_paragraphs, plan_scenes
from n2s.stages.ai.s4_annotate import annotate_segments
from n2s.stages.ai.s6_direction import LLMDirectionResponse, direct_scenes
from n2s.stages.det.s5_staging import S5Config, StageTracker, is_center_epigraph

runner = CliRunner()


def test_s6_music_cues_cover_later_windows_and_preserve_active_track() -> None:
    doc = ingest_text("\n".join(f"客人等到了第{i}晚。" for i in range(42)))
    first, later, final = doc.segments[1], doc.segments[40], doc.segments[41]
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=doc.paragraphs[0].id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=doc.paragraphs[0].id,
                end_paragraph=doc.paragraphs[-1].id,
                title="深夜候客",
            )
        ]
    )
    llm = Mock(spec=LLMClient)
    llm.complete_structured.side_effect = [
        SimpleNamespace(
            value=LLMDirectionResponse(
                music_tag="warm_slow",
                beats=[DirectedBeat(at_segment=first.id, kind="accent")],
                music_cues=[DirectedMusicCue(at_segment=first.id, tag="mysterious_slow")],
            )
        ),
        SimpleNamespace(
            value=LLMDirectionResponse(
                music_tag="joyful_fast",
                beats=[
                    DirectedBeat(at_segment=first.id, at_sentence=1, kind="accent"),
                    DirectedBeat(at_segment=later.id, kind="listener"),
                    DirectedBeat(at_segment=final.id, kind="accent"),
                ],
                music_cues=[
                    DirectedMusicCue(at_segment=first.id, action="stop"),
                    DirectedMusicCue(at_segment=later.id, tag="mysterious_slow"),
                    DirectedMusicCue(at_segment=final.id, at_sentence=1, action="stop"),
                    DirectedMusicCue(at_segment=final.id, action="stop"),
                ],
            )
        ),
    ]
    direction = direct_scenes(
        doc, EntityTable(), plans, SceneAnnotationsDocument(), llm=llm
    ).scenes[0]
    second_prompt = llm.complete_structured.call_args_list[1].kwargs["prompt"]
    assert "当前音乐为 mysterious_slow" in second_prompt.user
    assert "全幕共 42 个片段，本窗从第 41 个开始" in second_prompt.user
    assert doc.segments[0].text in second_prompt.user
    assert f"上窗结尾 <source>{doc.segments[39].text}" in second_prompt.user
    assert (
        f"下窗开头 <source>{later.text}"
        in llm.complete_structured.call_args_list[0].kwargs["prompt"].user
    )
    assert f"{first.id} 第1句 accent" in second_prompt.user
    assert [(beat.at_segment, beat.kind) for beat in direction.beats] == [
        (first.id, "accent"),
        (final.id, "accent"),
    ]
    assert direction.music_tag == "warm_slow"
    assert [(cue.at_segment, cue.action) for cue in direction.music_cues] == [
        (first.id, "play"),
        (final.id, "stop"),
    ]


def test_portrait_evidence_survives_entity_extraction() -> None:
    from n2s.stages.ai.s1_entities import _S1LLMResponse

    doc = ingest_text("我是她姐姐。林舟是我的妹妹，她带着一个男孩。")
    llm = Mock(spec=LLMClient)
    llm.complete.return_value.parsed = _S1LLMResponse.model_validate(
        {
            "characters": [
                {"name": "我", "gender": "女"},
                {"name": "林舟", "description": "带着一个男孩", "gender": "女"},
            ]
        }
    )
    table = merge_entities(extract_entities(doc, llm), doc)
    llm.complete.assert_called_once()
    for name in ("我", "林舟"):
        tags = next(c.style_tags for c in table.characters if c.display_name == name)
        assert "female" in tags and "male" not in tags


def test_appearance_anchors_are_grounded_and_outfits_do_not_change_the_master():
    from n2s.core.library_convention import portrait_prompt
    from n2s.resolvers.local_library import AssetMatchContext
    from n2s.stages.ai.s1_entities import _S1LLMResponse

    doc = ingest_text(
        "第一章 过境\n顾云是银发青年，左眉有痣。\n旁边坐着一位紫瞳少女。\n"
        "第二章 伪装\n顾云戴上黑发头套，灰瞳映着灯光。顾云今天穿西装。"
    )
    llm = Mock(spec=LLMClient)

    def response(anchors, prompts):
        person = {"name": "顾云", "appearance_anchors": anchors, "variant_prompts": prompts}
        return SimpleNamespace(parsed=_S1LLMResponse.model_validate({"characters": [person]}))

    suit = "修身西装，白衬衫，蓝领带"
    llm.complete.side_effect = [
        response(
            {
                "hair_color": "银发",
                "eye_color": "紫瞳",
                "age_group": "青年",
                "signature": "左眉有痣",
            },
            {"default": "素色常服"},
        ),
        response(
            {"hair_color": "黑发", "eye_color": "灰瞳"}, {"outfit_西装": suit, "default": suit}
        ),
    ]
    raw = extract_entities(doc, llm)
    assert "eye_color" not in raw.characters[0].appearance_anchors
    # Selecting an earlier chapter after a later one yields this raw cache order.
    raw.characters.reverse()
    table = merge_entities(raw, doc)
    person = next(c for c in table.characters if c.display_name == "顾云")
    assert person.appearance_anchors == {
        "hair_color": "银发",
        "eye_color": "灰瞳",
        "age_group": "青年",
        "signature": "左眉有痣",
    }
    assert "young_adult" in person.style_tags
    assert not set(person.style_tags) & {"suit", "tie", "shirt"}
    assert person.variant_prompts["default"] == "素色常服"
    assert "蓝领带" in person.variant_prompts["outfit_西装"]
    query = " ".join(AssetMatchContext.from_entities(table).portrait_queries[person.id])
    assert all(trait in query for trait in person.appearance_anchors.values())
    assert "西装" not in query
    elder = portrait_prompt(person.appearance_anchors, "elder", "老年")
    assert "青年" not in elder and "老年" in elder and "左眉有痣" in elder


def test_location_geography_uses_verified_names_only() -> None:
    from n2s.stages.ai.s1_entities import _S1LLMResponse

    doc = ingest_text("我穿过北区，在云楼的前厅停下，又走进后院。")
    llm = Mock(spec=LLMClient)
    llm.complete.return_value.parsed = _S1LLMResponse.model_validate(
        {
            "characters": [],
            "locations": [
                {"name": "前厅", "regions": ["北区"], "landmark": "云楼"},
                {"name": "后院", "regions": ["未出现"], "landmark": "未知楼"},
            ],
        }
    )
    locations = merge_entities(extract_entities(doc, llm), doc).locations
    assert [(site.regions, site.landmark) for site in locations] == [(["北区"], "云楼"), ([], "")]


def test_same_owner_rooms_and_outfit_synonyms_share_ids_without_losing_prompt():
    doc = ingest_text("林青穿着白棉布裙，走进林青的房间。")
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name="林青",
                mention_count=2,
                variants=["default", "outfit_白棉布裙", "outfit_白棉布裙子", "outfit_黑棉布裙"],
                variant_prompts={"outfit_白棉布裙子": "白裙，蓝色腰带"},
            )
        ],
        locations=[
            RawLocationCandidate(name=n, mention_count=1)
            for n in ("林青房间", "中国·林青的房间", "林青的房间", "林青的书房", "酒店房间")
        ],
    )
    table = merge_entities(raw, doc)
    assert len(table.locations) == 3
    ch = next(c for c in table.characters if c.display_name == "林青")
    assert ch.variants == ["default", "outfit_白棉布裙", "outfit_黑棉布裙"]
    assert ch.variant_prompts["outfit_白棉布裙"] == "白裙，蓝色腰带"


def test_narrator_requires_prose_evidence_even_when_model_suggests_me():
    raw = EntitiesRawDocument(characters=[RawCharacterCandidate(name="我", mention_count=2)])
    for text, expected in [
        ("林舟说：“我走了。”他忘我地工作。", False),
        ("林舟收到我校寄来的录取通知。\n他高兴地喊，我考上了！", False),
        ("小林说：“出发。”\n我跟着她走进大厅。", True),
        ("我回到城里。她向我招手。", True),
    ]:
        table = merge_entities(raw, ingest_text(text))
        assert any(c.is_narrator for c in table.characters) is expected


def test_s1_and_s2_variants_and_id_registry() -> None:
    text = (
        "我回到阔别二十年的鲁镇老屋。\n"
        "少年闰土在海边沙地刺猹。\n"
        "中年闰土恭敬地站在老屋里，叫道：“老爷！……”\n"
        "闰土哥叹了口气。"
    )
    doc = ingest_text(text)
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name="少年闰土", aliases=["闰土哥"], mention_count=2),
            RawCharacterCandidate(name="中年闰土", aliases=["闰土"], mention_count=2),
            RawCharacterCandidate(name="幻觉角色", aliases=[], mention_count=0),
        ],
        locations=[
            RawLocationCandidate(name="鲁镇老屋", mention_count=2),
        ],
    )
    table = merge_entities(raw, doc)
    char_ids = {c.id for c in table.characters}
    assert "char_narrator_self" in char_ids
    assert "char_runtu" in char_ids

    runtu = next(c for c in table.characters if c.id == "char_runtu")
    assert "youth" in runtu.variants
    assert "middle_aged" in runtu.variants
    assert runtu.first_named_paragraph == "p_000002"

    # 重跑时传入 id_registry，ID 必须保持一致
    table2 = merge_entities(raw, doc, existing_registry=table.id_registry)
    assert [c.id for c in table.characters] == [c.id for c in table2.characters]


def test_model_baseline_expression_uses_the_workspace_vocabulary() -> None:
    from n2s.core.vocab import load_vocab

    doc = ingest_text("苏禾等在门边，邵元跟着走来。")
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name="苏禾", mention_count=1, default_expression="smug"),
            RawCharacterCandidate(name="邵元", mention_count=1, default_expression="anticipating"),
        ]
    )
    for vocab, expected in (
        (load_vocab(), "neutral"),
        (load_vocab(extra_vocab={"expressions": ["anticipating"]}), "anticipating"),
    ):
        table = merge_entities(raw, doc, vocab=vocab)
        cast = {c.display_name: c for c in table.characters}
        assert cast["苏禾"].default_expression == "proud"
        assert cast["邵元"].default_expression == expected
        assert all(set(c.expressions) <= vocab.expressions for c in table.characters)


def test_s3_period_cue_requires_a_transition():
    from n2s.core.scene_lighting import narrative_time_cue

    assert narrative_time_cue("转眼已到深夜。") == "late_night"
    assert narrative_time_cue("他问起明天下午的安排。") is None


def test_weather_fallback_requires_narrated_weather() -> None:
    for text, expected in [
        ("“明天要下雪。”苏映雪笑了，露出雪白的牙齿。", "unknown"),
        ("灯光像是一场小雪，阴影里只有雨伞和雾灯。", "unknown"),
        ("窗外下起了大雪。", "snow"),
        ("外面下着雨。", "rain"),
        ("大雨倾盆。", "heavy_rain"),
    ]:
        assert _infer_env_from_paragraphs(ingest_text(text).paragraphs)[2] == expected


def test_offline_chunk_boundary_keeps_the_same_scene_until_a_real_cut():
    doc = ingest_text(
        "林舟拿起杯子。\n灯还亮着。\n窗外无风。\n许青接过杯子。\n她喝了口水。\n两人又聊了几句。\n第二天，许青独自出门。"
    )
    cast = EntityTable(
        characters=[
            EntityCharacter(id="a", display_name="林舟"),
            EntityCharacter(id="b", display_name="许青"),
        ]
    )
    scenes = plan_scenes(doc, cast, cfg=S3Config(fallback_scene_paragraphs=3)).scenes
    assert [(s.start_paragraph, s.continuity) for s in scenes[1:]] == [
        ("p_000004", "continuous"),
        ("p_000007", "time_jump"),
    ]


def test_s3_scene_validation_and_flashback_variant() -> None:
    text = (
        "第一章 归途\n\n"
        "我冒了严寒，回到相隔二千余里的故乡去。\n"
        "天色很是阴晦，冷风吹进船舱。\n"
        "我的脑里忽然闪出一幅神异的图画来：少年闰土在深蓝的天空中刺猹。\n"
        "那时候的闰土心里有无穷无尽的希奇的事。"
    )
    doc = ingest_text(text)
    raw = extract_entities(doc, work_title="故乡")
    raw.characters.append(
        RawCharacterCandidate(
            name="闰土",
            variants=["default", "youth", "middle_aged"],
            mention_count=2,
        )
    )
    entities = merge_entities(raw, doc)
    plans = plan_scenes(doc, entities, work_title="故乡")
    assert len(plans.scenes) >= 1
    assert plans.scenes[0].start_paragraph == "p_000001"
    assert plans.scenes[-1].end_paragraph == doc.paragraphs[-1].id


def test_grounded_one_paragraph_memory_returns_to_empty_platform() -> None:
    from n2s.stages.ai.s3_scenes import _LLMSceneItem, _S3LLMResponse

    doc = ingest_text("阿梨在空站台等车。\n她想起昨天阿舟在这里挥手。\n广播响起，站台已经空了。")
    raw = EntitiesRawDocument(
        characters=[RawCharacterCandidate(name=name, mention_count=2) for name in ("阿梨", "阿舟")]
    )
    entities = merge_entities(raw, doc)
    items = [
        _LLMSceneItem(
            start_paragraph=p.id,
            title="站台",
            location="站台",
            timeline=timeline,
            scope="shot",
            evidence_text=p.text[:4],
            characters_present=cast,
        )
        for p, timeline, cast in zip(
            doc.paragraphs,
            ("present", "flashback", "present"),
            (["阿梨"], ["阿舟"], []),
            strict=True,
        )
    ]
    llm = Mock(spec=LLMClient)
    frames = [
        ContinuityFrame(
            first=i,
            last=i,
            evidence=item.evidence_text,
            time=time,
            place="站台",
            cast=item.characters_present,
            change="time",
        )
        for i, (item, time) in enumerate(zip(items, ("now", "remembered", "now"), strict=True), 1)
    ]
    llm.complete.side_effect = [
        SimpleNamespace(parsed=_S3LLMResponse(scenes=[items[0]])),
        SimpleNamespace(parsed=ContinuityResponse(frames=frames)),
    ]
    plans = plan_scenes(doc, entities, llm=llm).scenes
    assert [s.timeline for s in plans] == ["present", "flashback", "present"]
    assert plans[-1].characters_present == []
    tracker = StageTracker(scene_plan=plans[-1], entities=entities, cfg=S5Config())
    broadcast = SegmentAnnotation(
        segment_id=doc.segments[-1].id,
        block_type="dialogue",
        speaker=entities.characters[0].id,
        presence="offscreen",
    )
    assert not tracker.commands_before_segment(broadcast)
    present = broadcast.model_copy(update={"presence": "on_stage"})
    assert [
        c.character for c in tracker.commands_before_segment(present) if c.command == "show"
    ] == [present.speaker]


def test_time_evidence_overrides_continuous_shots_in_compatible_api_output() -> None:
    from n2s.stages.ai.s3_scenes import _LLMSceneItem, _S3LLMResponse

    doc = ingest_text(
        "我在站台等车。\n我想起上周在车库遇到的人。\n那人向我借伞。\n一声广播，我抬头看表。"
    )
    shots = [
        _LLMSceneItem(
            start_paragraph=f"[{p.id}] (ch=ch_0001) {p.text}",
            title="车站",
            location="车站",
            evidence_text=p.text[:4],
            continuity="continuous",
        )
        for p in doc.paragraphs
    ]
    llm = Mock(spec=LLMClient)
    llm.complete.side_effect = [
        SimpleNamespace(
            parsed=_S3LLMResponse(
                scenes=shots,
                timeline_changes=[shots[1].model_copy(update={"timeline": "flashback"}), shots[3]],
            )
        ),
        SimpleNamespace(parsed=ContinuityResponse(frames=[])),
    ]
    scenes = plan_scenes(doc, EntityTable(), llm=llm).scenes
    assert [(s.start_paragraph, s.end_paragraph, s.timeline) for s in scenes] == [
        ("p_000001", "p_000001", "present"),
        ("p_000002", "p_000003", "flashback"),
        ("p_000004", "p_000004", "present"),
    ]


def test_narrated_encounter_before_a_later_introduction_reveals_the_name() -> None:
    from n2s.stages.ai.s2_merge import _find_first_mention

    doc = ingest_text("我还没有碰见叶青。\n我在码头碰见了叶青。\n她说：“我叫叶青。”")
    assert _find_first_mention("叶青", doc, "我叫叶青。") == ("p_000002", "p_000002.s01")


def test_s4_and_s5_staging_narration_actor_and_target_protection() -> None:
    text = (
        "孔乙己便涨红了脸，额上的青筋条条绽出，争辩道：“窃书不能算偷……”\n"
        "掌柜笑着对孔乙己说：“孔乙己，你又偷了东西了！”\n"
        "众人也都哄笑起来。"
    )
    doc = ingest_text(text, known_names=["孔乙己", "掌柜"])
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name="孔乙己", mention_count=3),
            RawCharacterCandidate(name="掌柜", mention_count=1),
        ],
        locations=[RawLocationCandidate(name="咸亨酒店", mention_count=1)],
    )
    entities = merge_entities(raw, doc)
    plans = plan_scenes(doc, entities, work_title="孔乙己")
    anns = annotate_segments(doc, entities, work_title="孔乙己")
    assert len(anns.annotations) == len(doc.segments)

    tracker = StageTracker(
        scene_plan=plans.scenes[0],
        entities=entities,
        cfg=S5Config(max_on_stage=3, idle_blocks=5),
    )
    # 旁白中有 actor + expression + action，应提前触发 show + act（分配 L1，从 SL 滑入）
    cmds1 = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000001.s01",
            block_type="narration",
            actor="char_kongyiji",
            expression="awkward",
            action="step_forward",
        )
    )
    assert any(
        c.command == "show" and c.character == "char_kongyiji" and c.position == "L1" for c in cmds1
    )
    assert any(c.from_position == "SL" for c in cmds1 if c.command == "show")
    assert any(c.command == "act" and c.action == "step_forward" for c in cmds1)

    # 第二个角色掌柜进场并对孔乙己说话：孔乙己锁槽 L1 不被重排 move，掌柜分配 R1 朝左相对而视
    cmds2 = tracker.commands_before_segment(
        SegmentAnnotation(
            segment_id="p_000002.s02",
            block_type="dialogue",
            speaker="char_zhanggui",
            target="char_kongyiji",
            expression="happy",
            action="nod",
        )
    )
    assert not any(c.command == "move" and c.character == "char_kongyiji" for c in cmds2)
    assert any(
        c.command == "show"
        and c.character == "char_zhanggui"
        and c.position == "R1"
        and c.facing == "left"
        for c in cmds2
    )


def test_only_source_titles_get_automatic_center_layout() -> None:
    assert is_center_epigraph("第一章 夜渡", True, "title")
    for line in ("雨停了。", "过了十多天", "次日，他去了码头。", "万籁俱寂。", "寒光一闪！", "啊!"):
        assert not is_center_epigraph(line, True, "narration")
        assert not is_center_epigraph(line, False, "narration")


def test_cli_import_guxiang_produces_valid_storypack(tmp_path: Path) -> None:
    out_pack = tmp_path / "guxiang.storypack"
    res = runner.invoke(
        app,
        [
            "import",
            "eval/gold/guxiang/source.txt",
            "-o",
            str(out_pack),
            "--offline",
        ],
    )
    assert res.exit_code == 0, res.stdout
    assert "validation=OK" in res.stdout

    report = validate_package(out_pack, strict=True)
    assert report.ok is True
    assert [i for i in report.issues if i.level == "error"] == []


def test_cli_init_and_build_kongyiji(tmp_path: Path) -> None:
    ws_dir = tmp_path / "kongyiji.n2s"
    res_init = runner.invoke(
        app,
        ["init", "eval/gold/kongyiji/source.txt", "-o", str(ws_dir), "--title", "孔乙己"],
    )
    assert res_init.exit_code == 0
    assert (ws_dir / "n2s.toml").is_file()
    assert (ws_dir / "overrides.json").is_file()

    res_build = runner.invoke(app, ["build", str(ws_dir), "--offline"])
    assert res_build.exit_code == 0, res_build.stdout
    assert "validation=OK" in res_build.stdout


def test_s1_s2_anonymous_label_and_s3_llm_characters_present() -> None:
    from types import SimpleNamespace

    from n2s.stages.ai.s3_scenes import _LLMSceneItem, _S3LLMResponse

    text = (
        "一个圆规似的中年妇人站在门外冷笑。\n"
        "母亲对我说：“这是斜对门的杨二嫂，你还认得么？水生今天没来。”"
    )
    doc = ingest_text(text, known_names=["母亲", "杨二嫂", "水生"])
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name="杨二嫂",
                aliases=["圆规"],
                default_anonymous_label="圆规似的中年妇人",
                first_named_quote="这是斜对门的杨二嫂",
                mention_count=1,
            ),
            RawCharacterCandidate(name="母亲", mention_count=1),
            RawCharacterCandidate(name="水生", mention_count=1),
        ],
        locations=[RawLocationCandidate(name="故乡老屋", mention_count=1)],
    )
    entities = merge_entities(raw, doc)
    yang = next(c for c in entities.characters if c.display_name == "杨二嫂")
    assert yang.default_anonymous_label == "圆规似的中年妇人"
    assert yang.first_named_paragraph == "p_000002"
    assert yang.first_named_segment_id == "p_000002.s02"

    class FakeS3LLM:
        def __init__(self) -> None:
            self.endpoint = SimpleNamespace(model="fake-s3", name="fake")

        def complete(self, prompt, output_model, sampling=None):
            if output_model is ContinuityResponse:
                return SimpleNamespace(parsed=ContinuityResponse(frames=[]))
            return SimpleNamespace(
                parsed=_S3LLMResponse(
                    scenes=[
                        _LLMSceneItem(
                            start_paragraph="p_000001",
                            title="杨二嫂来访",
                            evidence_text=doc.paragraphs[0].text,
                            location="故乡老屋",
                            timeline="present",
                            time_of_day="afternoon",
                            weather="overcast",
                            mood=["comic"],
                            # 水生仅在对话中被提及，不在 characters_present 中
                            characters_present=["我", "母亲", "杨二嫂"],
                            character_variants={"杨二嫂": "default"},
                        )
                    ]
                )
            )

    plans = plan_scenes(doc, entities, llm=FakeS3LLM(), work_title="故乡")
    assert len(plans.scenes) == 1
    sc = plans.scenes[0]
    assert "char_yangersao" in sc.characters_present
    assert "char_muqin" in sc.characters_present
    assert "char_shuisheng" not in sc.characters_present


def test_s2_location_residence_merge_and_state_variants_and_s3_long_flashback() -> None:
    """验证 S2 宅邸同义地点归并、多阶段状态变体推断，以及 S3 长倒叙守恒与单段现实唤醒切幕。"""
    from n2s.core.models_internal import (
        EntitiesRawDocument,
        RawCharacterCandidate,
        RawLocationCandidate,
    )
    from n2s.ingest import ingest_text
    from n2s.stages.ai.s2_merge import merge_entities
    from n2s.stages.ai.s3_scenes import plan_scenes

    raw_text = "\n\n".join(
        [
            "我回到鲁四老爷的宅子里。",
            "昨天遇见祥林嫂，她手里提着竹篮和破碗，脸上瘦削不堪，沦为乞丐。",
            "然而先前所见所闻的她的半生事迹的断片，至此也联成一片了。",
            "祥林嫂不是鲁镇人，头上扎着白头绳，青布衫，初来四叔家做工。",
            "但有一年的秋季，祥林嫂竟又站在四叔家的堂前了，眼角带着泪痕，说起阿毛被狼衔去。",
            "冬至的祭祖时节，祥林嫂坦然去拿酒杯，被四婶喝止，从此像木刻似的，捐门槛也无用。",
            "我给那些因为在近旁而极响的爆竹声惊醒，知道四叔家正在祝福。",
        ]
    )
    doc = ingest_text(raw_text)
    raw_ent = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name="鲁四老爷",
                aliases=["四叔"],
                description="讲理学的老监生",
                mention_count=3,
                mention_paragraphs=["p_000001", "p_000004", "p_000007"],
            ),
            RawCharacterCandidate(
                name="祥林嫂",
                aliases=[],
                description="逃到鲁镇做女工的寡妇，后沦为乞丐",
                mention_count=5,
                mention_paragraphs=["p_000002", "p_000004", "p_000005", "p_000006"],
            ),
        ],
        locations=[
            RawLocationCandidate(
                name="鲁四老爷的宅子",
                aliases=["四叔的宅子里"],
                mention_count=1,
                mention_paragraphs=["p_000001"],
            ),
            RawLocationCandidate(
                name="四叔家",
                aliases=[],
                mention_count=3,
                mention_paragraphs=["p_000004", "p_000005", "p_000007"],
            ),
        ],
    )
    ent = merge_entities(raw_ent, doc)
    # 1. 鲁四老爷的宅子 与 四叔家 应归并为同一个地点 四叔家
    assert len(ent.locations) == 1
    assert ent.locations[0].display_name == "四叔家"
    assert "鲁四老爷的宅子" in ent.locations[0].aliases

    # 2. 祥林嫂应自动获得 4 个阶段变体，而四叔只有 default
    xls = next(c for c in ent.characters if c.display_name == "祥林嫂")
    sishu = next(c for c in ent.characters if c.display_name == "四叔")
    assert set(xls.variants) >= {"default", "early_widow", "bereaved", "stricken", "beggar"}
    assert sishu.variants == ["default"]

    # 3. S3 长篇倒叙守恒与篇末单段唤醒切幕
    plans = plan_scenes(doc, ent)
    starts = [s.start_paragraph for s in plans.scenes]
    assert "p_000001" in starts
    assert "p_000003" in starts
    assert "p_000005" in starts
    assert "p_000006" in starts
    assert "p_000007" in starts
    sc_by_start = {s.start_paragraph: s for s in plans.scenes}
    assert sc_by_start["p_000001"].timeline == "present"
    assert sc_by_start["p_000003"].timeline == "flashback"
    assert sc_by_start["p_000003"].character_variants.get(xls.id) == "early_widow"
    assert sc_by_start["p_000005"].character_variants.get(xls.id) == "bereaved"
    assert sc_by_start["p_000006"].character_variants.get(xls.id) == "stricken"
    assert sc_by_start["p_000007"].timeline == "present"


def test_s1_s2_persona_traits_and_variant_prompts(
    tmp_path: Path,
) -> None:
    """验证 S1/S2 抽取归并 persona/catchphrases/habits/variant_prompts 及其在成品中的保留。"""
    from n2s.stages.det.s8_assemble import assemble_package

    novel = (
        "我冒了严寒，回到故乡老屋。\n\n"
        "少年闰土在海边沙地看瓜，神采飞扬地叫道：“迅哥儿！”\n\n"
        "中年闰土站在老屋堂前，凄苦地叫道：“老爷！……”"
    )
    doc = ingest_text(novel)
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name="少年闰土",
                aliases=["闰土哥"],
                variants=["default", "youth"],
                variant_prompts={
                    "youth": (
                        "十一二岁紫色圆脸少年，戴小毡帽银项圈；神采飞扬，机敏热情，亲密直呼“迅哥儿”"
                    )
                },
                group="runtu_family",
                default_expression="neutral",
                description="叙述者儿时的海边挚友",
                persona="少年时机敏健谈、热情爽朗",
                catchphrases=[
                    "少年时说话爽朗直率，亲密直呼“迅哥儿”",
                    "爱讲海边捕鸟看瓜的新奇见闻",
                ],
                habits=[
                    "熟悉海边捕鸟看瓜等农事",
                    "动作敏捷利落",
                ],
                mention_count=2,
                mention_paragraphs=["p_000002"],
            ),
            RawCharacterCandidate(
                name="中年闰土",
                aliases=["闰土"],
                variants=["default", "middle_aged"],
                variant_prompts={
                    "middle_aged": (
                        "身材佝偻的中年农夫，灰黄皱纹脸，破毡帽薄棉衣；瑟缩麻木，改口尊称“老爷”"
                    )
                },
                group="runtu_family",
                default_expression="bitter",
                description="中年后沦为贫困麻木的佃农",
                persona="中年后麻木拘谨、严守尊卑",
                catchphrases=[
                    "中年后不善言辞，欲言又止多停顿",
                    "对故友改口尊称“老爷”",
                    "常叹气感慨生计艰难",
                    "多余的第5条会被截断",
                ],
                habits=[
                    "常年随身带着长烟管",
                    "愁苦局促时习惯摇头叹息、瑟缩站立",
                    "省吃俭用精打细算",
                ],
                mention_count=2,
                mention_paragraphs=["p_000003"],
            ),
        ],
        locations=[
            RawLocationCandidate(name="故乡老屋", mention_count=2, mention_paragraphs=["p_000001"]),
        ],
    )

    entities = merge_entities(raw, doc)
    runtu = next(c for c in entities.characters if c.id == "char_runtu")
    assert runtu.group == "runtu_family"
    assert runtu.default_expression == "bitter"
    assert "少年时机敏健谈" in runtu.persona and "中年后麻木拘谨" in runtu.persona
    assert 2 <= len(runtu.catchphrases) <= 4
    assert "对故友改口尊称“老爷”" in runtu.catchphrases
    assert 2 <= len(runtu.habits) <= 4
    assert "常年随身带着长烟管" in runtu.habits
    assert "银项圈" in runtu.variant_prompts["youth"]
    assert "破毡帽薄棉衣" in runtu.variant_prompts["middle_aged"]

    plans = plan_scenes(doc, entities, work_title="故乡")
    anns = annotate_segments(doc, entities, work_title="故乡")
    pkg = assemble_package(doc, entities, plans, anns, tmp_path / "out.storypack", title="故乡")
    spec = next(c for c in pkg.characters if c.id == "char_runtu")
    assert spec.persona == runtu.persona
    assert spec.catchphrases == runtu.catchphrases
    assert spec.habits == runtu.habits
    assert spec.group == "runtu_family"
    assert spec.default_expression == "bitter"
    assert spec.variant_prompts["youth"] == runtu.variant_prompts["youth"]
