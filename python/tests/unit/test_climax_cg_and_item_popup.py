"""Phase 2.1 关键叙事信物特写（item_popup）与每章高潮破框事件 CG 单元测试。"""

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.models import CommandBlock
from n2s.core.models_internal import (
    DirectedBeat,
    DirectedCgIntent,
    DirectedItemPopupIntent,
    EntityCharacter,
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    StagedScenePlan,
    StagedScenesDocument,
)
from n2s.core.stage_state import StageSnapshot
from n2s.core.validate import validate_package
from n2s.ingest import ingest_text
from n2s.ingest.config import IngestConfig
from n2s.llm import LLMClient
from n2s.pipeline import import_novel, init_workspace
from n2s.pipeline.outfits import cg_outfits
from n2s.pipeline.runner import build_chapter_selection
from n2s.stages.ai.s6_direction import LLMDirectionResponse, direct_scenes
from n2s.stages.det.s8_assemble import assemble_package
from n2s.studio.assets_view import build_requirements, visual_gaps
from n2s.studio.background_jobs import event_cg_request, item_popup_request
from n2s.studio.image_gen import (
    DebugPlaceholderImageBackend,
    FakeImageBackend,
    HttpImageBackend,
    ImageRequest,
    _portrait_sheet,
    _solid_png,
    decode_png_rgba,
    png_size,
    prepare_style_reference,
)
from n2s.studio.media_view import media_coverage, special_visuals
from n2s.studio.models import ImportProjectRequest
from n2s.studio.service import StudioService

CLIMAX_AND_RELIC_NOVEL = (
    "第一章 断桥破局\n\n"
    "寒夜暴雨如注，破庙外狂风呼啸，残烛在供桌上明灭不定。\n\n"
    "沈青崖从怀中摸出半块染血玉佩放在桌上，沉声道：“师姐，这便是当年留下的唯一铁证。”\n\n"
    "苏映雪展开《断剑残卷》细看片刻，又取出青铜令牌，随后握紧了腰牌，还翻开古旧账册。\n\n"
    "窗外一道闪电劈落，金刀门主破门而入，寒光一闪拔剑怒喝：“把《断剑残卷》交出来，否则今夜谁也别想活！”\n\n"
    "沈青崖横剑挡在身前，大声喝道：“休想！”\n\n"
    "激战过后，庙外风声渐歇，二人收剑入鞘。\n\n"
    "黎明微光透进破庙，二人踏雪远去。\n"
)


def test_long_chapter_ranks_cg_candidates_and_separates_duplicate_ids():
    from n2s.stages.ai.direction_pacing import _pace_chapters

    doc = ingest_text("\n\n".join(["风" * 500 + "。"] * 21))
    first = doc.paragraphs[0].id
    plan = ScenePlan(
        scene_key=first,
        chapter_id=doc.chapters[0].id,
        title="风",
        start_paragraph=first,
        end_paragraph=doc.paragraphs[-1].id,
    )
    d = SceneDirection(
        scene_key=first,
        event_cgs=[
            DirectedCgIntent(
                at_segment=doc.segments[i].id, cg_id="wind", characters=["a"] if i else []
            )
            for i in (0, 9, 19)
        ],
    )
    _pace_chapters(
        ScenePlanDocument(scenes=[plan]),
        {p.id: i for i, p in enumerate(doc.paragraphs)},
        doc,
        {p.id: [s for s in doc.segments if s.paragraph_id == p.id] for p in doc.paragraphs},
        [d],
        None,
        {},
    )
    assert {c.at_segment for c in d.event_cgs} == {doc.segments[i].id for i in (9, 19)}
    assert len({c.cg_id for c in d.event_cgs}) == 2


def _plan(doc, start, end, cast=()):
    first = doc.paragraphs[start]
    return ScenePlan(
        scene_key=first.id,
        chapter_id=first.chapter_id,
        title="记录",
        start_paragraph=first.id,
        end_paragraph=doc.paragraphs[end].id,
        characters_present=list(cast),
    )


def _director(**kwargs):
    llm = Mock(spec=LLMClient)
    llm.complete_structured.return_value = SimpleNamespace(value=LLMDirectionResponse(**kwargs))
    return llm


@pytest.mark.parametrize("text", ["“早，今天轮到你值班！”", "“各位道友，好久不见！”"])
def test_opening_needs_emphasis_even_if_nominated_but_quiet_reveal_is_eligible(text):
    doc = ingest_text(f"第一章 重返\n\n{text}\n\n“核对了吗？”\n\n“名单上只有我。”")
    plan = _plan(doc, 0, -1, ["lin"])
    plan.mood = ["tense"]
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id,
                speaker="lin",
                block_type="dialogue",
                evidence="llm",
            )
            for s in doc.segments
            if s.kind == "quote"
        ]
    )
    cgs = [
        DirectedCgIntent(at_segment=s.id, cg_id="same", characters=["lin"]) for s in doc.segments
    ]
    cast = EntityTable(characters=[EntityCharacter(id="lin", display_name="林赫")])
    args = doc, cast, ScenePlanDocument(scenes=[plan]), rows
    assert not direct_scenes(*args, llm=_director(event_cgs=cgs)).scenes[0].event_cgs
    beat = DirectedBeat(at_segment=cgs[-1].at_segment, kind="accent")
    selected = direct_scenes(*args, llm=_director(event_cgs=cgs, beats=[beat]))
    assert [c.at_segment for c in selected.scenes[0].event_cgs] == [beat.at_segment]


def test_retained_scene_reserves_popups_and_cgs_before_earlier_rerun():
    doc = ingest_text("通讯恢复。\n\n遥测值归零。\n\n舱内只剩回声。")
    a, b, c = (s.id for s in doc.segments)
    first, kept = _plan(doc, 0, 1), _plan(doc, 2, 2)
    saved = SceneDirection(
        scene_key=kept.scene_key,
        beats=[],
        item_popups=[DirectedItemPopupIntent(at_segment=c, item_id="key", label="记录卡")],
        event_cgs=[DirectedCgIntent(at_segment=c, cg_id="old_gallery")],
    )
    before = saved.model_copy(deep=True)
    llm = _director(
        item_popups=[DirectedItemPopupIntent(at_segment=a, item_id="orb", label="玻璃球")],
        event_cgs=[DirectedCgIntent(at_segment=b, cg_id="old_gallery")],
    )
    fresh, retained = direct_scenes(
        doc,
        EntityTable(),
        ScenePlanDocument(scenes=[first, kept]),
        SceneAnnotationsDocument(),
        llm=llm,
        only_scenes={first.scene_key},
        previous=SceneDirectionDocument(scenes=[saved]),
    ).scenes
    assert not fresh.event_cgs and not fresh.item_popups
    assert retained == saved == before
    llm.complete_structured.assert_called_once()


def test_long_chapter_keeps_gallery_ids_by_anchor_not_rank_or_model_name():
    doc = ingest_text("\n".join(["潮" * 900 + "。"] * 72), IngestConfig(allow_long=True))
    plan = _plan(doc, 0, -1)
    args = doc, EntityTable(), ScenePlanDocument(scenes=[plan]), SceneAnnotationsDocument()
    anchors = [doc.segments[i].id for i in (2, 3, 10, 18, 26, 34, 42, 50, 58)]

    def run(name, order, **kwargs):
        cgs = [DirectedCgIntent(at_segment=sid, cg_id=name) for sid in order]
        return direct_scenes(*args, llm=_director(event_cgs=cgs), **kwargs)

    first = run("the_wave", anchors)
    expected = [anchors[0], *anchors[2:7]]
    assert [cg.at_segment for cg in first.scenes[0].event_cgs] == expected
    ids = [cg.cg_id for cg in first.scenes[0].event_cgs]
    assert len(set(ids)) == 6
    assert run("different", reversed(anchors)) == first
    first.scenes[0].event_cgs[1].cg_id = "legacy_unlock"
    rebuilt = run("new", anchors, previous=first, only_scenes={plan.scene_key})
    assert rebuilt == first


def test_explicit_empty_window_suppresses_rule_illustrations():
    doc = ingest_text(CLIMAX_AND_RELIC_NOVEL)
    plan = _plan(doc, 0, -1)
    plan.mood = ["tense"]
    args = doc, EntityTable(), ScenePlanDocument(scenes=[plan]), SceneAnnotationsDocument()
    offline = direct_scenes(*args).scenes[0]
    assert offline.item_popups and offline.event_cgs
    directed = direct_scenes(*args, llm=_director(item_popups=[], event_cgs=[])).scenes[0]
    assert not directed.item_popups and not directed.event_cgs


def test_cast_is_bound_to_public_stage_at_the_cue_including_reveal_turn(tmp_path):
    doc = ingest_text("飞船正在靠港。\n值班员交回密钥。\n“我是洛闻。”\n港区恢复供电。")
    start, before, reveal, after = doc.segments
    pilot, visitor, absent, voice = "char_an", "char_luo", "char_mo", "char_shi"
    people = EntityTable(
        characters=[
            EntityCharacter(id=pilot, display_name="安羽", variants=["default", "outfit_舱外服"]),
            EntityCharacter(
                id=visitor,
                display_name="洛闻",
                aliases=["苍隼"],
                first_named_segment_id=reveal.id,
                default_anonymous_label="值班员",
            ),
            EntityCharacter(id=absent, display_name="莫辰"),
            EntityCharacter(id=voice, display_name="史南"),
        ],
        id_redirects={"char_old": pilot},
    )
    plan = _plan(doc, 0, -1, [visitor, voice, pilot, absent])
    plan.character_variants[pilot] = "outfit_舱外服"
    plans = ScenePlanDocument(scenes=[plan])
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=before.id, actor=voice, presence="offscreen"),
            SegmentAnnotation(segment_id=reveal.id, block_type="dialogue", speaker=visitor),
        ]
    )

    def show(cid, **kw):
        return CommandBlock(id=f"b_{cid}", command="show", character=cid, **kw)

    staged = StagedScenePlan(
        scene_key=plan.scene_key,
        initial_commands=[
            show(pilot),
            show(visitor, extensions={"n2s.anonymous": True}),
            show(absent),
            show(voice, backstage=True),
        ],
        commands_after_segment={
            start.id: [CommandBlock(id="b_exit", command="hide", character=absent)],
            reveal.id: [show(visitor)],
        },
    )
    stages = StagedScenesDocument(scenes=[staged])
    nominees = ["char_unknown", "char_old", pilot, visitor, absent, voice]
    for seg in (before, reveal, after):
        cg = DirectedCgIntent(
            at_segment=seg.id,
            cg_id="secret",
            title="洛闻的决定",
            prompt_hint="苍隼、莫辰和史南围住安羽",
            characters=nominees,
        )
        llm = _director(event_cgs=[cg], beats=[DirectedBeat(at_segment=seg.id, kind="accent")])
        direction = direct_scenes(doc, people, plans, annotations, llm=llm, staging=stages)
        assert f"{pilot}=outfit_舱外服" in llm.complete_structured.call_args.kwargs["prompt"].user
        (chosen,) = direction.scenes[0].event_cgs
        expected = [pilot, visitor] if seg == after else [pilot]
        assert chosen.characters == expected and chosen.cg_id != "secret"
        assert all(name not in chosen.prompt_hint for name in ("莫辰", "史南", "苍隼"))
        assert ("洛闻" in chosen.title) == (seg == after)
        # Direct assembly can also receive an older or manually supplied direction.
        direction.scenes[0].event_cgs = [cg]
        pkg = assemble_package(
            doc,
            people,
            plans,
            annotations,
            tmp_path / seg.id,
            staged_doc=stages,
            direction_doc=direction,
        )
        (image,) = [a for a in pkg.assets if a.kind == "cg"]
        assert image.request.tags == expected
        assert image.request.prompt_hint == chosen.prompt_hint
        assert cg.characters == nominees
        assert cg_outfits(pkg)[image.id] == {
            c: plan.character_variants.get(c, "default") for c in expected
        }


def test_popup_budget_reserves_short_later_chapter_and_orders_proposals():
    doc = ingest_text(
        "第一章 到达\n印记。\n第二章 出发\n暗纹。\n第三章 归来\n" + "波" * 11000 + "。\n遗物。"
    )
    plans = ScenePlanDocument(scenes=[_plan(doc, 0, 1), _plan(doc, 2, 3), _plan(doc, 4, 6)])
    a, b, c, d = [
        s.id for s in doc.segments if s.paragraph_id in {doc.paragraphs[i].id for i in (1, 3, 5, 6)}
    ]

    def popup(seg, key, label):
        return DirectedItemPopupIntent(at_segment=seg, item_id=key, label=label)

    llm = _director(
        item_popups=[
            popup(d, "box", "礼盒"),
            popup(c, "seal", "图章"),
            popup(c, "stamp", "图章"),
            popup(a, "stone", "碎石"),
            popup(b, "card", "芯片"),
        ]
    )
    args = doc, EntityTable(), plans, SceneAnnotationsDocument()
    full = direct_scenes(*args, llm=llm)
    assert [[ip.item_id for ip in sc.item_popups] for sc in full.scenes] == [
        ["stone"],
        [],
        ["seal", "box"],
    ]
    prior = SceneDirectionDocument(
        scenes=[
            SceneDirection(
                scene_key=plans.scenes[1].scene_key,
                beats=[],
                item_popups=[popup(b, "card", "芯片")],
            )
        ]
    )
    appended = direct_scenes(
        *args, llm=llm, previous=prior, only_scenes={plans.scenes[0].scene_key}
    )
    assert [[ip.item_id for ip in sc.item_popups] for sc in appended.scenes] == [
        [],
        ["card"],
        ["seal", "box"],
    ]


def test_chapter_append_and_forced_rebuild_preserve_gallery_and_overrides(tmp_path, monkeypatch):
    text = CLIMAX_AND_RELIC_NOVEL + "\n第二章 延续\n林青说：“先等一等。”\n林青展开密信。"
    src = tmp_path / "gallery.txt"
    src.write_text(text, encoding="utf8")
    doc = ingest_text(text)
    ws = init_workspace(src, tmp_path / "gallery.n2s")

    def build(index, force=False):
        pkg, report = build_chapter_selection(
            ws,
            [doc.chapters[index].id],
            expected_source_sha256=doc.normalized_sha256,
            force=force,
        )
        assert report.ok
        return [
            b
            for scene in pkg.scenes.values()
            for b in scene.blocks
            if b.extensions.get("n2s.event_cg")
        ]

    (initial,) = build(0)
    raw_path = ws.artifacts_dir / "60_direction.raw.json"
    raw = json.loads(raw_path.read_bytes())
    old = raw["scenes"][0]["event_cgs"][0]
    assert initial.asset == f"cg.{old['cg_id']}"
    old["cg_id"] = "ch_0001_climax"
    atomic_write_json(raw_path, raw)
    atomic_write_json(ws.artifacts_dir / "60_direction.json", raw)
    atomic_write_json(
        ws.overrides_path,
        {
            "entries": [
                {
                    "id": "hold",
                    "op": "set_event_cg",
                    "anchor": {"segment": old["at_segment"]},
                    "value": {"turns": 3},
                }
            ]
        },
    )
    for index, force in [(1, False), (0, True), (1, False)]:
        (cue,) = build(index, force)
        assert (
            json.loads(raw_path.read_bytes())["scenes"][0]["event_cgs"][0]["cg_id"] == old["cg_id"]
        )
        assert cue.asset == "cg.ch_0001_climax", (index, force)
        assert cue.extensions["n2s.cg_turns"] == 3
    with monkeypatch.context() as patch:
        patch.setattr("n2s.stages.ai.direction_pacing._score_climax_segment", lambda *a, **kw: None)
        (manual,) = build(0, True)
        assert not json.loads(raw_path.read_bytes())["scenes"][0]["event_cgs"]
        assert manual.asset == cue.asset
    (automatic,) = build(0, True)
    assert automatic.asset == cue.asset
    assert validate_package(ws.default_pack_dir, strict=True).ok


def test_planned_media_only_fills_missing_images_and_checks_quote(tmp_path):

    studio = StudioService(tmp_path / "works", settings_path=tmp_path / "settings.json")
    backend = FakeImageBackend()
    studio.set_image_backend_factory(lambda _: backend)
    try:
        pid = studio.import_project(
            ImportProjectRequest(title="断桥", text_content=CLIMAX_AND_RELIC_NOVEL)
        )["project_id"]
        job = studio.generate_chapters(pid, [0], cumulative=True, offline=True)
        assert studio.jobs.wait(job.job_id, timeout=30).status == "succeeded"
        brief = "巡检员柯宁和船长在舷梯两侧争执。"
        studio.update_work(pid, {"story_brief": brief})
        image = base64.b64encode(_solid_png(32, 48, (10, 80, 120))).decode()
        studio.set_asset_plan_content(
            pid, {"style_reference": {"kind": "file", "id": "crew.png", "image": image}}
        )
        plan = studio.quick_start_plan(pid)
        masters = plan["masters"]
        make = studio.backgrounds.make_background_candidates
        for kind in ("background", "cg", "item"):
            targets = list(plan["art_plan"]["targets"][kind])
            assert targets
            keys = targets if kind == "background" else targets[0]
            quote = dict(
                backend=masters["backend"],
                model=masters["model"],
                unit_price=masters["estimate"]["unit_price"],
                style_reference=masters["style_reference"],
                count=len(targets) if kind == "background" else 1,
            )
            with pytest.raises(ValueError, match="费用"):
                make(pid, keys, production=dict(quote, unit_price=-1))
            job = make(pid, keys, production=quote)
            result = studio.jobs.wait(job.job_id, timeout=30)
            assert result.status == "succeeded", result.error
            for req in backend.calls[-quote["count"] :]:
                assert req.reference is None and not req.extra_references
                assert brief not in req.prompt
                if kind == "item":
                    assert "只呈现物件" in req.prompt
            with pytest.raises(ValueError, match="素材已变更"):
                make(pid, keys, production=quote)
        assert studio.jobs.wait(studio.rebuild_assets(pid).job_id, timeout=30).summary[
            "validation_ok"
        ]
        assert not any(studio.quick_start_plan(pid)["art_plan"]["targets"].values())
    finally:
        studio.close()


def test_adopt_story_illustrations(tmp_path):
    studio = StudioService(tmp_path / "works")
    backend = FakeImageBackend()
    studio.set_image_backend_factory(lambda _: backend)
    project = studio.import_project(
        ImportProjectRequest(title="断桥", text_content=CLIMAX_AND_RELIC_NOVEL)
    )
    pid = project["project_id"]

    def finish(job):
        result = studio.jobs.wait(job.job_id, timeout=30)
        assert result.status == "succeeded", result.error
        return result.summary

    try:
        finish(studio.generate_chapters(pid, [0], cumulative=True, offline=True))
        rows = studio.get_media(pid)["illustrations"]
        assert {r["kind"] for r in rows} == {"item", "cg"}
        cg = next(r for r in rows if r["kind"] == "cg")
        cg_count = sum(row["kind"] == "cg" for row in rows)
        art = studio.quick_start_plan(pid)["art_plan"]
        assert art["categories"]["cg"]["total"] == art["categories"]["cg"]["missing"] == cg_count
        assert art["categories"]["item"]["missing"] == len(rows) - cg_count
        assert art["names"]["item"] == [r["name"] for r in rows if r["kind"] == "item"]
        assert not backend.calls
        cast = cg["cast"]
        assert len(cast) >= 2 and not any(c["ready"] for c in cast)
        portraits = [_solid_png(32, 48, color) for color in [(255, 0, 0), (0, 0, 255)]]
        for member, image in zip(cast[:2], portraits, strict=True):
            path = tmp_path / "works" / f"{pid}.n2s" / "generated" / "ch" / member["id"]
            path.mkdir(parents=True, exist_ok=True)
            (path / "neutral.png").write_bytes(image)
        (path / "_prompts.json").write_text('{"variant:default":"青衣银簪"}', encoding="utf-8")
        editor = studio.get_background_editor(pid, cg["location"])
        assert not editor["preview_character"]
        ids = [c["id"] for c in cast[:2]]
        assert [m["id"] for m in editor["cast"] if m["ready"]] == ids
        choice = {"kind": "cast", "ids": ids[1:]}
        finish(
            studio.make_background_candidates(pid, cg["location"], count=1, reference_choice=choice)
        )
        assert backend.calls[-1].reference == prepare_style_reference(portraits[1])
        assert not backend.calls[-1].extra_references
        invalid = {"kind": "cast", "ids": ["char_unrelated"]}
        job = studio.make_background_candidates(
            pid, cg["location"], count=1, reference_choice=invalid
        )
        assert studio.jobs.wait(job.job_id, timeout=30).status == "failed"
        for row in rows:
            key = row["location"]
            batch = finish(studio.make_background_candidates(pid, key, count=1))
            if row["kind"] == "cg":
                req = backend.calls[-1]
                old_cg = batch["candidates"][0]["id"]
                assert f"{cast[1]['name']}：青衣银簪" in req.prompt
                assert [req.reference, *req.extra_references] == list(
                    map(prepare_style_reference, portraits)
                )
                assert batch["candidates"][0]["reference_ids"] == ids
                for i, member in enumerate(cast[:2], 1):
                    assert f"第{i}张为{member['name']}" in req.prompt
            studio.adopt_background(pid, key, batch["candidates"][0]["id"])
            assert studio.read_background_preview(pid, key)
        assert studio.quick_start_plan(pid)["art_plan"]["categories"]["cg"]["missing"] == 0
        assert finish(studio.rebuild_assets(pid))["validation_ok"]
        media = studio.get_media(pid)
        assert not media["background_reference"]
        for row in media["illustrations"]:
            assert row["selected"] and not row["pending"], row

        look = studio.change_outfit(pid, ids[1], {"op": "create", "label": "夜行衣"})["variant"]
        actor = next(c for c in studio.get_portraits(pid)["characters"] if c["id"] == ids[1])
        studio.change_outfit(
            pid,
            ids[1],
            {
                "op": "assign",
                "anchors": [s["anchor"] for s in actor["scenes"]],
                "variant": look,
            },
        )
        editor = studio.get_background_editor(pid, cg["location"])
        changed = editor["cast"][1]
        assert changed["variant"] == look and not changed["ready"]
        assert not any(r["id"] == ids[1] for r in editor["style_references"])
        with pytest.raises(ValueError, match="造型"):
            studio.adopt_background(pid, cg["location"], old_cg)
        stale = {"kind": "portrait", "id": ids[1], "variant": "default"}
        count = len(backend.calls)
        job = studio.make_background_candidates(
            pid, cg["location"], count=1, reference_choice=stale
        )
        assert studio.jobs.wait(job.job_id, timeout=30).status == "failed"
        assert len(backend.calls) == count
        night = _solid_png(32, 48, (0, 255, 0))
        (path / f"{look}_neutral.png").write_bytes(night)
        fresh = finish(
            studio.make_background_candidates(pid, cg["location"], count=1, reference_choice=choice)
        )
        assert backend.calls[-1].reference == prepare_style_reference(night)
        assert "夜行衣" in backend.calls[-1].prompt
        assert "青衣银簪" not in backend.calls[-1].prompt
        studio.adopt_background(pid, cg["location"], fresh["candidates"][0]["id"])
    finally:
        studio.close()


def test_square_illustration_never_gets_portrait_matting_even_after_relabel(monkeypatch):
    output = _solid_png(80, 80, (40, 30, 20))
    calls = []

    def capture(url, *, body, **kwargs):
        calls.append(json.loads(body))
        return json.dumps({"data": [{"b64_json": base64.b64encode(output).decode()}]}).encode()

    monkeypatch.setattr("n2s.studio.image_gen._http", capture)
    req = item_popup_request("item.dial", "刻度盘", "磨砂铝")
    req.label = "char_artist/default/neutral"
    stages = []
    req.on_stage = stages.append
    for model in ("gemini", "seedream-5", "gpt-image-1", "generic"):
        backend = HttpImageBackend("https://example.invalid", "mock", model)
        assert backend.generate(req).png == output
    assert calls[0]["generationConfig"]["imageConfig"] == {"aspectRatio": "1:1"}
    assert [call["size"] for call in calls[1:]] == ["2048x2048", "1024x1024", "1024x1024"]
    assert "background" not in calls[2] and "正在抠图" not in stages
    debug = DebugPlaceholderImageBackend()
    assert png_size(debug.generate(req).png) == (640, 640)
    portrait = ImageRequest(prompt="portrait", label="bg/another/candidate")
    assert debug.generate(portrait).model == debug.model


def test_cg_backend_preserves_cast_order_and_landscape(monkeypatch):
    red, blue = (_solid_png(32, 48, rgb) for rgb in [(255, 0, 0), (0, 0, 255)])
    req = event_cg_request("fight", "桥上对决", reference=red, extra_references=(blue,))
    output = _solid_png(160, 90, (80, 90, 100))
    calls = []

    def capture(url, *, body, **kwargs):
        calls.append(json.loads(body))
        return json.dumps({"data": [{"b64_json": base64.b64encode(output).decode()}]}).encode()

    monkeypatch.setattr("n2s.studio.image_gen._http", capture)
    for model in ("gemini", "seedream-5"):
        assert HttpImageBackend("https://example.test", "key", model).generate(req).png == output
    parts = calls[0]["contents"][0]["parts"]
    assert calls[0]["generationConfig"]["imageConfig"]["aspectRatio"] == "16:9"
    assert [base64.b64decode(p["inlineData"]["data"]) for p in parts[:-1]] == [red, blue]
    assert [base64.b64decode(s.split(",")[1]) for s in calls[1]["image"]] == [red, blue]
    assert calls[1]["size"] == "2560x1440"
    width, height, pixels = decode_png_rgba(_portrait_sheet((red, blue)))
    assert (width, height) == (64, 48)
    assert pixels[:4] == bytes((255, 0, 0, 255)) and pixels[-4:] == bytes((0, 0, 255, 255))


def test_item_popup_and_chapter_climax_cg_with_strict_density_caps(tmp_path: Path) -> None:
    novel_file = tmp_path / "climax.txt"
    novel_file.write_text(CLIMAX_AND_RELIC_NOVEL, encoding="utf-8")

    pack_dir, pkg, report = import_novel(novel_file, tmp_path / "climax.storypack")
    assert report.ok
    assert validate_package(pack_dir, strict=True).ok

    all_cmds = [
        blk for sc in pkg.scenes.values() for blk in sc.blocks if isinstance(blk, CommandBlock)
    ]
    item_cmds = [c for c in all_cmds if c.command == "item_popup"]
    cg_cmds = [
        c
        for c in all_cmds
        if c.command == "background" and c.extensions.get("n2s.event_cg") is True
    ]
    cg_end_cmds = [
        c
        for c in all_cmds
        if c.command == "background" and c.extensions.get("n2s.event_cg_end") is True
    ]

    # 1. 信物特写：短章严格裁剪在 <= 3 次以内（即使原文连续出现了 5 件器物）
    assert 1 <= len(item_cmds) <= 3
    labels = [str(c.extensions.get("n2s.item_label", "")) for c in item_cmds]
    assert any("玉佩" in lbl for lbl in labels)

    # 短章只选一张，结束后恢复场景背景。
    assert len(cg_cmds) == 1
    assert len(cg_end_cmds) == 1

    # 3. 占位资产与 Studio 媒体视图 100% 齐备且可玩
    item_assets = [a for a in pkg.assets if a.kind == "item"]
    cg_assets = [a for a in pkg.assets if a.kind == "cg"]
    assert len(item_assets) == len(item_cmds)
    assert len(cg_assets) == 1
    assert (pack_dir / cg_assets[0].file).is_file()
    assert (pack_dir / item_assets[0].file).is_file()

    stage = StageSnapshot()
    placeholder = {a.id for a in pkg.assets if a.resolver == "placeholder"}
    backdrop = cg_end_cmds[0]
    stage.apply_command(backdrop, placeholder)
    stage.apply_command(cg_cmds[0], placeholder)
    assert stage.background == backdrop.asset
    stage.apply_command(cg_cmds[0], placeholder - {cg_assets[0].id})
    assert stage.background == cg_assets[0].id
    stage.apply_command(backdrop, placeholder)
    assert stage.background == backdrop.asset

    reqs = build_requirements(pack_dir, {})
    gaps = visual_gaps(reqs["items"])
    assert len(gaps["cgs"]) == 1
    assert len(gaps["items"]) == len(item_cmds)

    specials = special_visuals(reqs["items"])
    cov = media_coverage(reqs["items"])
    assert len(specials["cgs"]) == 1
    assert cov["cg"]["total"] == 1
    assert cov["item"]["total"] == len(item_cmds)

    cg_img_req = event_cg_request(
        "ch_001_climax",
        specials["cgs"][0]["prompt_hint"],
        character_descriptions=["沈青崖：玄衣青年剑客"],
    )
    assert cg_img_req.width == 2560 and cg_img_req.height == 1440
    assert "沈青崖" in cg_img_req.prompt

    ip_img_req = item_popup_request("prop_jade", "染血玉佩", "从怀中摸出半块染血玉佩")
    assert ip_img_req.width == 1024 and ip_img_req.height == 1024
