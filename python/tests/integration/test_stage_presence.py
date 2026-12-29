"""Follow the same dialogue block IDs through all four stage implementations."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from test_godot_studio_smoke import GODOT_PROJECT, _godot_or_skip
from test_web_scene_direction import _check_browser

from n2s.core.loader import load_package
from n2s.core.models import CommandBlock, DialogueBlock
from n2s.core.models_internal import (
    EntityCharacter,
    EntityLocation,
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    StageEvent,
)
from n2s.core.replay import replay_to_block
from n2s.core.validate import validate_package
from n2s.ingest import ingest_text
from n2s.player import web
from n2s.stages.det.s8_assemble import assemble_package
from n2s.stages.det.stage_layout import SLOT_X


@pytest.fixture(scope="module", params=["offscreen", "left", "right"])
def performance(tmp_path_factory, request):
    # The same words are heard first on stage, then off screen.
    route = request.param
    if route == "offscreen":
        name, place, slot = "林岚", "实验室", "M"
        doc = ingest_text(
            "林岚站在我面前，指着手机里的照片问：“看得清吗？”\n“看得清吗？”\n“我回来了。”"
        )
    else:
        name, place, slot, line, leave = {
            "left": ("俞清", "展厅", "L2", "轮到我了吗？", "俞清离开了展厅。"),
            "right": ("周宁", "码头", "R2", "可以起航吗？", "周宁退到舱外。"),
        }[route]
        doc = ingest_text(f"“{line}”\n{leave}\n“{line}”\n“{line}”")
    actor = EntityCharacter(id="char_lead", display_name=name)
    location = EntityLocation(id="loc_stage", display_name=place)
    plan = ScenePlan(
        scene_key=doc.paragraphs[0].id,
        chapter_id=doc.chapters[0].id,
        start_paragraph=doc.paragraphs[0].id,
        end_paragraph=doc.paragraphs[-1].id,
        title=location.display_name,
        location_id=location.id,
        characters_present=[actor.id],
    )
    rows = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(
                segment_id=s.id,
                block_type="dialogue" if s.kind == "quote" else "narration",
                speaker=actor.id if s.kind == "quote" else None,
                actor=actor.id if s.kind == "narration" else None,
                presence="offscreen" if s == doc.segments[-2] else "on_stage",
                evidence="llm",
            )
            for s in doc.segments
        ]
    )
    if route != "offscreen":
        first_row, second_row, remote_row, back_row = rows.annotations
        first_row.staging_events = [StageEvent(kind="place", subjects=[actor.id], x=SLOT_X[slot])]
        second_row.presence = "exit"
        second_row.staging_events = [StageEvent(kind="exit", subjects=[actor.id], portal="p1")]
        remote_row.evidence = back_row.evidence = "grounded_exchange"
    pack = tmp_path_factory.mktemp("presence") / "presence.storypack"
    assemble_package(
        doc,
        EntityTable(characters=[actor], locations=[location]),
        ScenePlanDocument(scenes=[plan]),
        rows,
        pack,
        direction_doc=SceneDirectionDocument(),
    )
    pkg = load_package(pack)
    report = validate_package(pkg, strict=True, target_runtime="godot")
    assert report.ok, report
    scene = pkg.scenes[pkg.manifest.entry_scene]
    first, remote, back = [b for b in scene.blocks if isinstance(b, DialogueBlock)]
    assert first.text == remote.text and first.speaker == remote.speaker == back.speaker == actor.id
    return pkg, [[first.id, {actor.id: slot}], [remote.id, {}], [back.id, {actor.id: slot}]], route


def test_python_presence(performance):
    pkg, expected, route = performance
    blocks = pkg.scenes[pkg.manifest.entry_scene].blocks
    remote = next(i for i, b in enumerate(blocks) if b.id == expected[1][0])
    hide = blocks[remote - 1]
    assert isinstance(hide, CommandBlock) and hide.command == "hide"
    if route == "offscreen":
        assert hide.transition.type == "instant"
    else:
        assert hide.extensions["n2s.exit"]["destination"] == route
        show = blocks[remote + 1]
        assert isinstance(show, CommandBlock) and show.command == "show"
        assert show.from_position == hide.to_position == {"left": "SL", "right": "SR"}[route]
    for bid, actors in expected:
        stage = replay_to_block(pkg, pkg.manifest.entry_scene, bid).stage
        assert {cid: a.position for cid, a in stage.on_stage.items() if a.visible} == actors, bid


@pytest.mark.parametrize("mode", ["runner", "canvas"])
def test_godot_presence(tmp_path: Path, performance, mode):
    pkg, expected, _ = performance
    trace = tmp_path / "trace.jsonl"
    args = ["--", "--package", pkg.root, "--autoplay", "--trace", trace]
    if mode == "canvas":
        probe = Path(__file__).with_name("godot_stage_presence_probe.gd")
        args = ["--script", probe, "--", pkg.root, trace]
    proc = subprocess.run(
        [_godot_or_skip(), "--headless", "--path", GODOT_PROJECT, *args],
        env={**os.environ, "APPDATA": str(tmp_path), "XDG_DATA_HOME": str(tmp_path)},
        capture_output=True,
        encoding="utf-8",
        timeout=25,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0 and "SCRIPT ERROR" not in output, output
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8-sig").splitlines()]
    if mode == "runner":
        expected = [[bid, sorted(actors)] for bid, actors in expected]
        assert events[-1]["event"] == "playback_ended"
        events = [
            [e["block_id"], sorted(e["visible_characters"])]
            for e in events
            if e.get("type") == "dialogue"
        ]
    assert events == expected


def test_web_presence(tmp_path: Path, performance):
    pkg, expected, route = performance
    probe = """
    window.fetch = async () => Response.json(PACKAGE);
    init().then(() => {
      const seen = [], expected = EXPECTED;
      for (let i = 0; i < currScene.blocks.length * 2; i++) {
        const block = currScene.blocks.find(b => b.id === currBlockId);
        if (block?.type === "dialogue" && seen.at(-1)?.[0] !== block.id) {
          const nodes = document.querySelectorAll("#char-layer .char-slot");
          const visible = [...nodes].filter(el => el.getClientRects().length && !el.hidden);
          const positions = {};
          for (const el of visible) {
            const cid = el.dataset.charId, slot = onStage[cid].position;
            if (el.style.left !== POS_X[slot]) throw Error(block.id + ": " + el.style.left);
            positions[cid] = slot;
          }
          seen.push([block.id, positions]);
          if (seen.length === expected.length) break;
        }
        stepForward();
      }
      if (JSON.stringify(seen) !== JSON.stringify(expected)) throw Error(JSON.stringify(seen));
      if (!TEST_TRANSITIONS) return;
      const hide = currScene.blocks.find(b => b.command === "hide");
      for (const [type, duration, wanted] of [
        ["instant", 1, null], ["cut", 1, null], ["none", 1, null],
        ["drop", 0, null], ["drop", 0.45, "exit-drop"]
      ]) {
        hide.transition = {type, duration};
        jumpToSceneBlock(currScene.id, expected[0][0]);
        stepForward();
        if (currBlockId === expected[0][0]) stepForward();
        const exit = document.querySelector("#char-layer .char-slot");
        const animation = exit ? getComputedStyle(exit).animationName : null;
        if (currBlockId !== expected[1][0] || animation !== wanted)
          throw Error(JSON.stringify({type, duration, animation, currBlockId}));
      }
    }).then(() => document.body.dataset.result = "ok")
      .catch(error => document.body.dataset.result = error.stack);
    """
    probe = probe.replace("TEST_TRANSITIONS", json.dumps(route == "offscreen"))
    script = probe.replace("EXPECTED", json.dumps(expected)).replace(
        "PACKAGE", web._serialize_pkg(pkg).decode()
    )
    page = tmp_path / "player.html"
    page.write_text(
        web.load_player_html().decode().replace("    init();", script), encoding="utf-8"
    )
    _check_browser(tmp_path, page.as_uri())
