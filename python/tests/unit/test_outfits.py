"""Outfit edits cross the authoring, rendering and distribution boundaries."""

import json
from zipfile import ZipFile

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package
from n2s.core.models_internal import ScenePlan, ScenePlanDocument
from n2s.ingest import ingest_text
from n2s.pipeline.outfits import cg_outfits
from n2s.pipeline.workspace import load_workspace
from n2s.player.archive import pack_storypack
from n2s.stages.ai.cast_profiles import outfit_changes
from n2s.stages.ai.s3_scenes import carry_outfits
from n2s.studio.image_gen import FakeImageBackend
from n2s.studio.image_jobs import read_reference
from n2s.studio.models import ImportProjectRequest
from n2s.studio.service import StudioService

TEXT = """第一章 入学

林青说：“我到了。”

林青换上了白色的校服，走进教室。

林青笑着说：“今天真好！”

第二天，林青走进院子。

林青换上黑西服。

林青说：“出发。”

第二章 归家

林青说：“明天见。”

林青换回常服。
"""
PID = "wardrobe"
CID = "char_linqing"


@pytest.fixture()
def project(tmp_path):
    studio = StudioService(tmp_path, settings_path=tmp_path / "settings.json")
    fake = FakeImageBackend()
    studio.set_image_backend_factory(lambda _: fake)
    studio.update_settings({"backends": {"image": "comfyui"}, "unit_prices": {"image": 0.5}})
    try:
        studio.import_project(
            ImportProjectRequest(project_slug=PID, title="换装", text_content=TEXT)
        )
        finish(studio, studio.generate_chapters(PID, [0], offline=True, cumulative=True))
        yield studio, fake, load_workspace(tmp_path / f"{PID}.n2s")
    finally:
        studio.close()


def finish(studio, job):
    result = studio.jobs.wait(job.job_id, timeout=60)
    assert result.status == "succeeded", result.error


def test_plan_uses_visible_cast_and_respects_manual_roles(project):
    studio, _, _ = project
    cast = {
        "effective": {
            "characters": [
                {"id": "char_narrator_self", "display_name": "我", "is_narrator": True},
                {"id": CID, "display_name": "林青"},
                {"id": "guest", "display_name": "路人"},
            ]
        },
        "mention_counts": {"guest": 100, "char_narrator_self": 200},
    }
    roles = studio.portraits._character_info(PID, entities=cast)[0]
    assert roles == {CID: "lead", "guest": "extra", "char_narrator_self": "extra"}
    studio.set_character_importance(PID, CID, "extra")
    assert not studio.quick_start_plan(PID)["masters"]["characters"]


def test_one_scene_guest_requires_opt_in_for_paid_portraits(project, monkeypatch):
    studio, fake, _ = project
    pid = studio.import_project(
        ImportProjectRequest(
            title="山亭",
            text_content="林青说：“请进。”\n赵松说：“谢谢。”\n林青说：“外面冷。”",
        )
    )["project_id"]
    finish(studio, studio.generate_chapters(pid, [0], offline=True, cumulative=True))
    plan = studio.quick_start_plan(pid)["masters"]
    assert plan["character_names"] == ["林青"]
    assert plan["estimate"]["amount"] == 0.5
    studio.set_character_importance(pid, "char_zhaosong", "support")
    updated = studio.quick_start_plan(pid)["masters"]
    assert set(updated["character_names"]) == {"林青", "赵松"}
    assert updated["estimate"]["amount"] == 1 and not fake.calls

    # An explicit package request still owns its slot even if the profile now links to a peer.
    entities = studio.get_project_entities(pid)
    guest = next(c for c in entities["effective"]["characters"] if c["id"] == "char_zhaosong")
    guest["portrait_source_id"] = CID
    monkeypatch.setattr(studio.reviews, "get_project_entities", lambda pid: entities)
    assert studio.quick_start_plan(pid)["masters"] == updated


def test_shared_looks_are_priced_once_at_their_owner(project, monkeypatch):
    from n2s.studio.operations import portraits

    studio, fake, _ = project
    baseline = studio.quick_start_plan(PID)["masters"]
    entities = studio.get_project_entities(PID)
    cast = entities["effective"]["characters"]
    owner = next(c for c in cast if c["id"] == CID)
    owner["portrait_source_id"] = CID
    guest = "char_yuan"
    cast.append({**owner, "id": guest, "display_name": "小袁"})
    monkeypatch.setattr(studio.reviews, "get_project_entities", lambda pid: entities)
    choices = portraits.scene_choices

    def shared_choices(*args):
        rows = choices(*args)
        rows[guest] = rows[CID]
        return rows

    monkeypatch.setattr(portraits, "scene_choices", shared_choices)
    studio.set_character_importance(PID, guest, "key")
    assert studio.quick_start_plan(PID)["masters"] == baseline
    studio.set_character_importance(PID, CID, "extra")
    plan, targets = studio.portraits.master_plan(PID, expressions="all")
    assert not targets and plan["estimate"]["amount"] == 0
    with pytest.raises(ValueError, match="费用"):
        studio.generate_masters(PID, baseline)
    assert not fake.calls

    studio.set_character_importance(PID, CID, "support")
    locked = baseline["outfits"][0]
    monkeypatch.setattr(studio.portraits, "_locked_files", lambda ws: {locked})
    plan, targets = studio.portraits.master_plan(PID)
    assert plan["characters"] == [CID] and plan["outfits"] == baseline["outfits"][1:]
    assert plan["estimate"]["amount"] == 1
    finish(studio, studio.generate_masters(PID, plan))
    assert [r.label for r in fake.calls] == [t.key for t in targets]
    assert studio.ledger.work_spent(PID) == pytest.approx(1)
    redo = studio.quick_start_plan(PID)["masters"]["redo"]
    assert redo["characters"] == [CID] and redo["outfits"] == plan["outfits"]


def test_named_looks_keep_scene_choice_after_rebuild_and_export(project):
    studio, _, ws = project

    def change(op, **data):
        return studio.change_outfit(PID, CID, {"op": op, **data})["variant"]

    def cast():
        return studio.get_portraits(PID)["characters"][0]

    assert {slot["id"] for slot in cast()["variants"]} == {
        "default",
        "outfit_白色校服",
        "outfit_黑色西装",
    }
    scenes = cast()["scenes"]
    assert [s["variant"] for s in scenes] == [
        "default",
        "outfit_白色校服",
        "default",
        "outfit_黑色西装",
    ]
    anchors = [s["anchor"] for s in scenes]
    look = change("create", label="冬装")
    assert change("rename", variant=look, label="冬季校服") == look
    with pytest.raises(ValueError, match="同名"):
        change("create", label="冬季校服")
    with pytest.raises(ValueError, match="出场"):
        change("assign", variant=look, anchors=["bad"])
    with pytest.raises(ValueError, match="默认"):
        change("delete", variant="default")
    change("assign", variant=look, anchors=anchors[:2])
    before = (ws.root / "outfits.json").read_bytes()
    with pytest.raises(ValueError, match="替代"):
        change("delete", variant=look)
    assert (ws.root / "outfits.json").read_bytes() == before

    finish(studio, studio.generate_chapters(PID, [1], offline=True, cumulative=True))
    finish(studio, studio.generate_chapters(PID, [0], offline=True, force=True, cumulative=True))
    assert sum(s["manual"] for s in cast()["scenes"]) == 2
    assert next(v for v in cast()["variants"] if v["id"] == look)["scene_count"] == 2
    rows = studio.get_project_scenes_overview(PID)["scenes"]
    assert all(s["character_variants"][CID] == look for s in rows[:2])
    pkg = load_package(ws.default_pack_dir)
    assert pkg.characters
    scene = pkg.scenes[rows[1]["scene_id"]]
    assert any(getattr(b, "variant", None) == look for b in scene.blocks)
    with ZipFile(pack_storypack(ws.default_pack_dir, ws.root / "sample.storypack")) as archive:
        assert "outfits.json" not in archive.namelist()
        folder = pkg.manifest.files.scenes.rstrip("/")
        data = json.loads(archive.read(f"{folder}/{scene.id}.json"))
        assert data["character_variants"][CID] == look

    change("delete", variant=look, replacement="default")
    assert all(v["id"] != look for v in cast()["variants"])
    pkg = load_package(ws.default_pack_dir)
    assert not any(a.request.variant == look for a in pkg.assets)
    assert pkg.scenes[scene.id].character_variants[CID] == "default"
    change("assign", variant="outfit_白色校服", anchors=anchors[1:2], follow=True)
    assert [s["variant"] for s in cast()["scenes"][:4]] == [
        "default",
        "outfit_白色校服",
        "outfit_白色校服",
        "outfit_黑色西装",
    ]


def test_quote_reference_order_and_fallback_coverage(project):
    studio, fake, ws = project
    quote = studio.quick_start_plan(PID)
    plan = quote["masters"]
    art = quote["art_plan"]
    assert art["categories"]["portrait"] == {"total": 1, "missing": 1, "amount": 0.5}
    assert art["categories"]["outfit"] == {"total": 2, "missing": 2, "amount": 1.0}
    assert not art["default_price"] and not fake.calls
    assert plan["estimate"]["amount"] == 1.5 and len(plan["outfits"]) == 2
    assert plan["expressions"]["key"] == [f"{CID}/outfit_白色校服/happy"]
    assert art["expressions"]["key"]["amount"] == 0.5
    assert art["expressions"]["names"][0]["expression"] == "happy"
    assert art["expressions"]["names"][0]["name"] in art["names"]["outfit"]
    assert art["estimate"]["amount"] >= 1.5
    selection = {"outfits": False, "expressions": "key", "count": 1}
    with pytest.raises(ValueError, match="费用"):
        studio.generate_masters(PID, dict(plan, selection=dict(selection, count=2)))
    finish(studio, studio.generate_masters(PID, dict(plan, selection=selection)))
    assert len(fake.calls) == 1
    finish(studio, studio.rebuild_assets(PID))
    coverage = studio.get_assets(PID)["coverage"]["portrait"]
    assert coverage["fallback"] >= 2 and coverage["real"] == 1
    plan, _ = studio.portraits.master_plan(PID)
    assert plan["characters"] == [] and plan["estimate"]["amount"] == 1
    finish(studio, studio.generate_masters(PID, plan))
    assert len(fake.calls) == 3
    assert all(req.reference == read_reference(ws.root, CID) for req in fake.calls[1:])
    assert any("黑色西装" in req.prompt for req in fake.calls[1:])
    quote = studio.quick_start_plan(PID)
    for kind in ("portrait", "outfit"):
        assert quote["art_plan"]["categories"][kind]["missing"] == 0
    redo = quote["masters"]["redo"]
    selection = {"outfits": True, "expressions": "key", "count": 1}
    finish(studio, studio.generate_masters(PID, dict(redo, selection=selection)))
    assert len(fake.calls) == 4
    assert fake.calls[-1].expression_edit
    assert fake.calls[-1].reference == read_reference(ws.root, CID, variant="outfit_白色校服")
    assert studio.ledger.work_spent(PID) == pytest.approx(2.0)


def test_failed_master_skips_dependent_looks_and_charges_only_submitted_images(project):
    studio, fake, _ = project
    fake.fail_on.add(f"{CID}/default/neutral")
    plan, _ = studio.portraits.master_plan(PID)
    job = studio.generate_masters(PID, dict(plan, selection={"expressions": "all", "count": 4}))
    assert studio.jobs.wait(job.job_id, timeout=30).status == "failed"
    assert [r.label for r in fake.calls] == [f"{CID}/default/neutral"]
    assert studio.ledger.work_spent(PID) == 0


def test_continuity_stops_at_flashback(project):
    _, _, ws = project
    assert not outfit_changes("如果林青换上校服，林青拿着礼服。", ["林青"])
    scenes = ScenePlanDocument.model_validate_json(
        (ws.artifacts_dir / "30_scenes.json").read_bytes()
    ).scenes
    for scene in scenes[2:]:
        scene.character_variants.clear()
        scene.continuity = "continuous"
    scenes[-1].timeline = "flashback"
    carry_outfits(scenes)
    assert scenes[2].character_variants[CID] == "outfit_白色校服"
    assert CID not in scenes[-1].character_variants


@pytest.mark.parametrize("variant", ["outfit_防护服", "look_02"])
def test_continuity_across_chapters_requires_adjacent_scenes_and_respects_reset(variant):
    doc = ingest_text("第一章 一\n甲。\n第二章 二\n乙。\n第三章 三\n丙。")

    def scene(chapter, **fields):
        pid = chapter.paragraph_ids[-1]
        return ScenePlan(
            scene_key=pid,
            title="航程",
            chapter_id=chapter.id,
            start_paragraph=pid,
            end_paragraph=pid,
            characters_present=[CID],
            continuity="continuous",
            **fields,
        )

    a, b, c = doc.chapters
    start = scene(a, character_variants={CID: variant})
    next_scene = scene(b)
    carry_outfits([start, next_scene], doc)
    assert next_scene.character_variants == {CID: variant}
    gap = scene(c)
    carry_outfits([start, gap], doc)
    assert not gap.character_variants
    jump = scene(b)
    jump.continuity = "time_jump"
    carry_outfits([start, jump], doc)
    assert not jump.character_variants
    reset = scene(b, character_variants={CID: "default"})
    final = scene(c)
    carry_outfits([start, reset, final], doc)
    assert reset.character_variants == {CID: "default"} and not final.character_variants


def test_anchors_and_current_costume_reach_portraits_and_cg_after_edit(project):
    studio, fake, ws = project
    anchors = {
        "hair_color": "银发",
        "eye_color": "灰瞳",
        "age_group": "青年",
        "signature": "左眉痣",
    }
    uniform = "outfit_白色校服"
    fields = {
        "description": "穿棕色夹克的学生",
        "appearance_anchors": anchors,
        "variant_prompts": {"default": "棕色夹克", uniform: "蓝边校服"},
    }
    entries = [
        {"id": field, "op": "set_character_field", "target": CID, "field": field, "value": value}
        for field, value in fields.items()
    ]
    entries.append(
        {
            "id": "manual",
            "op": "set_event_cg",
            "anchor": {"segment": "p_000004.s02"},
            "value": {"turns": 2},
        }
    )
    atomic_write_json(ws.overrides_path, {"entries": entries})
    finish(studio, studio.generate_chapters(PID, [0], offline=True, cumulative=True, force=True))
    person = studio.get_portraits(PID)["characters"][0]
    slots = {v["id"]: v["prompt"] for v in person["variants"]}
    assert "棕色夹克" in slots["default"] and "蓝边校服" not in slots["default"]
    assert "棕色夹克" not in slots[uniform] and "蓝边校服" in slots[uniform]
    pkg = load_package(ws.default_pack_dir)
    assert {
        asset.request.prompt_hint
        for asset in pkg.assets
        if asset.request.character == CID and asset.request.variant == uniform
    } == {slots[uniform]}
    (cg,) = [r for r in studio.get_media(PID)["illustrations"] if r["kind"] == "cg"]
    (member,) = cg["cast"]
    assert member["variant"] == uniform and member["appearance"] == slots[uniform]
    look = studio.change_outfit(PID, CID, {"op": "create", "label": "夜行衣"})["variant"]
    studio.change_outfit(
        PID,
        CID,
        {
            "op": "assign",
            "variant": look,
            "anchors": [person["scenes"][1]["anchor"]],
        },
    )
    (edited,) = studio.get_background_editor(PID, cg["location"])["cast"]
    assert "夜行衣" in edited["appearance"] and "夹克" not in edited["appearance"]
    studio.save_portrait_prompt(PID, CID, f"variant:{look}", "暗纹短袍")
    studio.make_portrait_candidates(PID, CID, variant=look, count=1)
    candidate = fake.calls[-1].prompt
    finish(studio, studio.generate_assets(PID, CID, expressions=["neutral"], variant=look))
    portrait = fake.calls[-1].prompt
    finish(studio, studio.make_background_candidates(PID, cg["location"], count=1))
    prompt = fake.calls[-1].prompt
    for text in (candidate, portrait, prompt):
        assert text.count("暗纹短袍") == 1 and "夜行衣" in text
        assert "夹克" not in text and "校服" not in text
    for text in (*slots.values(), candidate, portrait, prompt):
        assert all(text.count(value) == 1 for value in anchors.values())
    with ZipFile(pack_storypack(ws.default_pack_dir, ws.root / "public.storypack")) as archive:
        released = json.loads(archive.read(pkg.manifest.files.characters))
        assert all(not c.get("appearance_anchors") for c in released["characters"])

    # A legacy tag is only a fallback for a missing cast, never for an explicitly empty one.
    (scene,) = [s for s in pkg.scenes.values() if s.character_variants.get(CID) == uniform]
    (command,) = [b for b in scene.blocks if getattr(b, "asset", None) == cg["location"]]
    command.extensions["n2s.cg_characters"] = []
    assert cg_outfits(pkg)[command.asset] == {}
    del command.extensions["n2s.cg_characters"]
    assert cg_outfits(pkg)[command.asset] == {CID: uniform}
    person = next(c for c in pkg.characters if c.id == CID)
    original = person.first_named_segment_id
    person.first_named_segment_id = "p_000004.s02"
    assert cg_outfits(pkg)[command.asset] == {}
    person.first_named_segment_id = original
    duplicate = scene.model_copy(deep=True)
    duplicate.character_variants[CID] = look
    pkg.scenes["another"] = duplicate
    assert cg_outfits(pkg)[command.asset] == {}
