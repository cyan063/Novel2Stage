"""Story sounds, from the original sentence to the packaged recording."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from n2s.core.library_convention import BUNDLED_SFX_ID
from n2s.core.loader import load_package
from n2s.core.models import AssetRequest, EffectBlock
from n2s.core.models_internal import (
    DirectedEffectIntent,
    DirectedSfxIntent,
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.core.vocab import load_vocab
from n2s.ingest import ingest_text
from n2s.llm import LLMClient
from n2s.pipeline.runner import (
    apply_workspace_assets,
    build_workspace,
    init_workspace,
    load_workspace,
)
from n2s.resolvers import make_silent_wav
from n2s.resolvers.local_library import ResolverChain
from n2s.stages.ai.s6_direction import LLMDirectionResponse, direct_scenes
from n2s.stages.det.s8_assemble import assemble_package
from n2s.studio import StudioService
from n2s.studio.library import scan_directory

ROOT = Path(__file__).resolve().parents[3]


def _direct_fx(text, suggestions, **fields):
    doc = ingest_text(text)
    seg = doc.segments[-1]
    plan = ScenePlan(
        scene_key=doc.paragraphs[0].id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
        title="序",
    )
    annotation = SegmentAnnotation(segment_id=seg.id, **fields)
    scene = (
        doc,
        EntityTable(),
        ScenePlanDocument(scenes=[plan]),
        SceneAnnotationsDocument(annotations=[annotation]),
    )
    llm = Mock(spec=LLMClient)
    llm.complete_structured.return_value = SimpleNamespace(
        value=LLMDirectionResponse.model_validate(
            {"effects": [{"at_segment": seg.id, **s} for s in suggestions]}
        )
    )
    result = direct_scenes(*scene, llm=llm)
    llm.complete_structured.assert_called_once()
    return scene, result


@pytest.mark.parametrize(
    ("first", "second", "third", "fourth"),
    [
        ("展馆安静了。", "光束从穹顶倾泻下来。", "镜面突然迸出强光。", "天窗合上了。"),
        ("余晓仍在等待。", "晨光穿透林隙。", "一道白光刺痛了她的眼。", "林间又陷入昏暗。"),
    ],
)
def test_visual_direction_preserves_sentence_and_persistent_boundaries(
    tmp_path, first, second, third, fourth
):
    scene, result = _direct_fx(
        first + second + third + fourth,
        [
            dict(effect="sunbeams", action="start", evidence_text=second, at_sentence=1),
            dict(effect="flash", evidence_text=third, confidence=0.95),
            dict(effect="screen_shake", evidence_text=third, confidence=0.71),
            dict(effect="sunbeams", action="stop", evidence_text=fourth),
        ],
    )
    assert [(e.effect, e.at_sentence, e.action) for e in result.scenes[0].effects] == [
        ("sunbeams", 1, "start"),
        ("flash", 2, "trigger"),
        ("sunbeams", 3, "stop"),
    ]
    pkg = assemble_package(*scene, tmp_path, direction_doc=result)
    blocks = next(iter(pkg.scenes.values())).blocks
    order = [
        b.action if isinstance(b, EffectBlock) else b.text
        for b in blocks
        if b.type in ("effect", "narration")
    ]
    assert order == [first, "start", second, "trigger", third, "stop", fourth]


@pytest.mark.parametrize(
    ("suggestions", "fields"),
    [
        ([], {}),
        ([dict(effect="flash")], {}),
        ([dict(effect="flash", evidence_text="虚构")], {}),
        ([dict(effect="flash", evidence_text="闪电", at_sentence=0)], {}),
        ([dict(effect="flash", evidence_text="钟响")], {}),
        ([dict(effect="flash", evidence_text="闪电")], {"presence": "offscreen"}),
        ([dict(effect="flash", evidence_text="闪电")], {"edited_text": "换稿。"}),
        ([dict(effect="flash", evidence_text="闪电", at_segment="missing")], {}),
        ([dict(effect="character_hit", evidence_text="闪电", params={"target": "absent"})], {}),
        ([dict(effect="rain", action="stop", evidence_text="闪电")], {}),
    ],
)
def test_completed_window_rejects_unbound_or_conflicting_effects(suggestions, fields):
    _, result = _direct_fx("钟响。闪电划过。钟响。", suggestions, **fields)
    assert not result.scenes[0].effects


def test_foley_covers_both_vocabularies_with_unique_credited_files():
    directory = ROOT / "plugins/libraries" / BUNDLED_SFX_ID
    report = scan_directory(directory)
    manifest = report.manifest
    runtime = ROOT / "runtimes/godot-player/vocab/sfx_tags.json"
    assert json.loads(runtime.read_bytes()) == json.loads(
        (ROOT / "spec/vocab/sfx_tags.json").read_bytes()
    )
    assert {a.tag for a in manifest.assets} == load_vocab().sfx_tags
    assert len(report.items) == len(manifest.assets) == len({a.sha256 for a in manifest.assets})
    for row in manifest.assets:
        license_spec = manifest.licenses[row.license_ref]
        assert license_spec.spdx == "CC0-1.0" and license_spec.author and license_spec.source_url
        assert row.source_file and row.kind == "sfx"
        assert hashlib.sha256((directory / row.file).read_bytes()).hexdigest() == row.sha256


def test_fight_uses_one_paired_sound_but_author_can_order_a_sequence(tmp_path):
    doc = ingest_text(
        "“等会儿推开门。”\n他并未拔剑，桌上摆着铜钱。纪砚拔剑，挥剑，双剑相交。对手重重摔在地上。"
    )
    plan = ScenePlan(
        scene_key=doc.paragraphs[0].id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
        title="接招",
    )
    plans = ScenePlanDocument(scenes=[plan])
    annotations = SceneAnnotationsDocument()
    direction = direct_scenes(doc, EntityTable(), plans, annotations)
    scene = direction.scenes[0]
    assert [(s.tag, s.at_sentence) for s in scene.sfx] == [("sword_clash", 1)]
    scene.sfx = [
        DirectedSfxIntent(tag=tag, at_segment=doc.segments[-1].id, at_sentence=index)
        for tag, index in [
            ("sword_draw", 1),
            ("sword_swing", 1),
            ("sword_clash", 1),
            ("heavy_fall", 2),
        ]
    ]
    scene.effects = [DirectedEffectIntent(effect="impact_slash", at_segment=doc.segments[-1].id)]
    pkg = assemble_package(
        doc, EntityTable(), plans, annotations, tmp_path, direction_doc=direction
    )
    blocks = next(iter(pkg.scenes.values())).blocks
    i = next(i for i, block in enumerate(blocks) if getattr(block, "asset", "") == "sfx.sword_draw")
    draw, swing, slash, clash, text, fall = blocks[i : i + 6]
    assert draw.extensions["n2s.stage_pause"] > 0
    assert swing.asset == "sfx.sword_swing" and not swing.extensions
    assert isinstance(slash, EffectBlock) and slash.extensions["n2s.stage_pause"] == 0.15
    assert clash.asset == "sfx.sword_clash" and not clash.extensions
    assert "双剑相交" in text.text and fall.asset == "sfx.heavy_fall"


def test_two_punches_in_one_sentence_use_one_take_without_extra_pause(tmp_path):
    source = tmp_path / "fight.txt"
    source.write_text("他一拳打在沙袋上，又一拳砸在沙袋上。", encoding="utf8")
    pkg, report = build_workspace(init_workspace(source, tmp_path / "fight.n2s"))
    assert report.ok
    sounds = [
        b for s in pkg.scenes.values() for b in s.blocks if getattr(b, "command", "") == "sfx"
    ]
    assert [b.asset for b in sounds] == ["sfx.punch"]
    assert "n2s.stage_pause" not in sounds[0].extensions


def test_sfx_rotation_project_precedence_and_manual_replacement(tmp_path):
    source = tmp_path / "demo.txt"
    source.write_text(
        "有人敲门。天还早。她坐在床沿。室内很暗。她没有动。又过了一会儿。\n"
        "有人敲门。信在桌上。她瞥了一眼。信封是空的。她很疑惑。院里没有光。\n"
        "有人敲门。她站起来。走廊很长。月色落在脚边。她推开木门。",
        encoding="utf8",
    )
    lib = tmp_path / "local"
    (lib / "sfx").mkdir(parents=True)
    ws = init_workspace(source, tmp_path / "demo.n2s", library_dirs=[lib])
    pkg, report = build_workspace(ws)
    assert report.ok
    sounds = [
        b.asset for s in pkg.scenes.values() for b in s.blocks if getattr(b, "command", "") == "sfx"
    ]
    assert sounds == ["sfx.door_knock", "sfx.door_knock.v2", "sfx.door_knock", "sfx.door_open"]
    effects = [a for a in pkg.assets if a.kind == "sfx"]
    assert len({a.sha256 for a in effects}) == 3 and all(
        a.extensions["bundled_sfx"] for a in effects
    )

    (lib / "sfx/door_open.wav").write_bytes(make_silent_wav(250))
    svc = StudioService(tmp_path, settings_path=tmp_path / "settings.json")
    try:
        rows = svc.get_media("demo")["music"]["sfx"]
        assert [(row["name"], row["count"]) for row in rows] == [("敲门", 2), ("开门", 1)]
        hits = svc.list_library_items("demo", "sfx", "敲门", 0)["items"]
        assert len(hits) == 2 and hits[0]["library"] == f"builtin:{BUNDLED_SFX_ID}"
        svc.select_library_item("demo", {**hits[1], "kind": "sfx", "target": "sfx.door_knock"})
    finally:
        svc.close()
    ws = load_workspace(ws.root)
    assert apply_workspace_assets(
        ws, scope="music", target="sfx.door_knock", on_progress=lambda _: None
    ).ok
    updated = load_package(ws.default_pack_dir)
    knocks = [a for a in updated.assets if a.request.tag == "door_knock"]
    assert len(knocks) == 2 and len({a.sha256 for a in knocks}) == 1
    assert all(a.extensions["library_selected"] for a in knocks)
    rebuilt, report = build_workspace(ws)
    assert report.ok
    assert (
        rebuilt.root / next(a.file for a in rebuilt.assets if a.id == "sfx.door_open")
    ).read_bytes() == make_silent_wav(250)


def test_unknown_sound_does_not_match_different_door_actions(tmp_path):
    request = AssetRequest(kind="sfx", tag="door_bell_custom")
    assets, _, _ = ResolverChain().resolve_all({"sfx.door_bell_custom": (request, "")}, tmp_path)
    assert assets[0].resolver == "placeholder"


def test_numbered_user_takes_are_used_before_bundled_audio(tmp_path):
    library = tmp_path / "library"
    (library / "sfx").mkdir(parents=True)
    takes = [make_silent_wav(150), make_silent_wav(300)]
    for i, recording in enumerate(takes, 1):
        (library / f"sfx/door_open_{i:02}.wav").write_bytes(recording)
    target = tmp_path / "pack"
    request = AssetRequest(kind="sfx", tag="door_open")
    assets, _, _ = ResolverChain(library_dirs=[library]).resolve_all(
        {"sfx.door_open": (request, ""), "sfx.door_open.v2": (request, "")}, target
    )
    assert [(target / asset.file).read_bytes() for asset in assets] == takes
