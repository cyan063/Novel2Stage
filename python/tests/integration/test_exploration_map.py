"""Exercise the one installed Godot exploration addon with two different story packages."""

import json
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest

from n2s.cli.main import _resolve_godot_bin
from n2s.core.exploration_map import (
    ExplorationPlan,
    ExplorationVisit,
    ExplorationWindow,
    MapArea,
    MapHierarchy,
    bundle_map,
    map_hierarchy_path,
    save_map,
)
from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package
from n2s.core.models import ChoiceBlock, DialogueBlock
from n2s.core.models_internal import (
    EntityCharacter,
    EntityLocation,
    EntityTable,
    SceneAnnotationsDocument,
)
from n2s.core.validate import validate_package
from n2s.ingest import ingest
from n2s.pipeline.exploration import exploration_candidates
from n2s.resolvers.placeholder import make_solid_png
from n2s.stages.ai.s3_scenes import plan_scenes
from n2s.stages.det.s8_assemble import assemble_package

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_linked_visits_in_ferry_lantern(tmp_path: Path) -> None:
    godot = _resolve_godot_bin(console=True)
    if godot is None:
        pytest.skip("Godot console binary not installed locally")
    package = tmp_path / "ferry"
    shutil.copytree(REPO_ROOT / "examples" / "ferry-lantern", package)
    manifest = json.loads((package / "manifest.json").read_bytes())
    manifest["package_id"] = f"urn:n2s:{uuid4()}"
    atomic_write_json(package / "manifest.json", manifest)
    assert validate_package(package, strict=True).ok
    result = subprocess.run(
        [
            str(godot),
            "--headless",
            "--path",
            str(REPO_ROOT / "runtimes" / "godot-player"),
            "--script",
            str(Path(__file__).with_name("godot_exploration_map_probe.gd")),
            "--",
            str(package),
            manifest["entry_scene"],
            "sc_0003",
            str(REPO_ROOT / "plugins"),
            "--followups",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=35,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "EXPLORATION_MAP_OK" in result.stdout
    assert "SCRIPT ERROR" not in result.stderr


@pytest.mark.parametrize(
    ("example", "source_id"), [("guxiang", "sc_0005"), ("effects-showcase", "sc_0001")]
)
def test_same_map_addon_resumes_two_story_packages(
    tmp_path: Path, example: str, source_id: str
) -> None:
    godot = _resolve_godot_bin(console=True)
    if godot is None:
        pytest.skip("Godot console binary not installed locally")

    package = tmp_path / "package"
    shutil.copytree(REPO_ROOT / "examples" / example, package)
    manifest_file = package / "manifest.json"
    manifest = json.loads(manifest_file.read_bytes())
    manifest["package_id"] = f"urn:n2s:{uuid4()}"
    atomic_write_json(manifest_file, manifest)
    scene = json.loads((package / "story" / "scenes" / f"{source_id}.json").read_bytes())
    following = scene["next"][0]["to"]
    marker = {}
    probe_args = []
    if example == "guxiang":
        data_path = package / "story" / "characters.json"
        data = json.loads(data_path.read_bytes())
        character = next(c for c in data["characters"] if c["id"] == "char_honger")
        character["first_named_segment_id"] = None
        atomic_write_json(data_path, data)
        save_map(
            tmp_path,
            make_solid_png(640, 400, (216, 203, 168, 255)),
            {
                "locations": [{"id": scene["location_id"], "x": 0.24, "y": 0.66}],
                "license": {"spdx": "CC0-1.0", "confirmed_by_user": True},
            },
        )
        bundle_map(load_package(package), package, tmp_path)
        marker = {"character_ids": [character["id"]], "location_id": "loc_stale_pin"}
        probe_args = [character["display_name"]]
    mod = package / "mods" / "map_fixture"
    (mod / "scenes").mkdir(parents=True)
    atomic_write_json(
        mod / "mod.json", {"id": "map_fixture", "target_package_id": manifest["package_id"]}
    )
    atomic_write_json(
        mod / "scene_patches.json",
        {
            "patches": [
                {
                    "op": "insert_blocks_after",
                    "scene_id": source_id,
                    "after_block_id": scene["blocks"][-1]["id"],
                    "blocks": [
                        {
                            "id": "map_fixture_choice",
                            "type": "choice",
                            "prompt": "现在可以到附近走一趟。",
                            "extensions": {
                                "presentation": "exploration_map",
                                "continue_option_id": "map_fixture_continue",
                            },
                            "options": [
                                {
                                    "id": "map_fixture_continue",
                                    "text": "继续原著",
                                    "lineage": "canon",
                                    "to": following,
                                },
                                {
                                    "id": "map_fixture_visit",
                                    "text": "去看看",
                                    "to": "sc_map_fixture",
                                    "condition": "!hide_map_destination",
                                    "set": {"map_fixture_visited": True},
                                    "extensions": marker,
                                },
                            ],
                        }
                    ],
                }
            ]
        },
    )
    atomic_write_json(
        mod / "scenes" / "sc_map_fixture.json",
        {
            **scene,
            "id": "sc_map_fixture",
            "type": "linear",
            "blocks": [
                {"id": "map_fixture_line", "type": "narration", "text": "在路边多坐了一会儿。"}
            ],
            "next": [{"to": following}],
        },
    )
    result = subprocess.run(
        [
            str(godot),
            "--headless",
            "--path",
            str(REPO_ROOT / "runtimes" / "godot-player"),
            "--script",
            str(Path(__file__).with_name("godot_exploration_map_probe.gd")),
            "--",
            str(package),
            source_id,
            following,
            str(REPO_ROOT / "plugins"),
            *probe_args,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=35,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "EXPLORATION_MAP_OK" in result.stdout
    assert "SCRIPT ERROR" not in result.stderr


@pytest.mark.parametrize("hierarchical", [False, True])
def test_authored_exploration_returns_until_player_leaves(
    tmp_path: Path, hierarchical: bool
) -> None:
    novel = tmp_path / "story.txt"
    novel.write_text(
        "傍晚，阿青和阿远在渡口歇一晚。\n次日，两人收拾行囊上路。\n",
        encoding="utf-8",
    )
    source = ingest(novel)
    entities = EntityTable(
        locations=[
            EntityLocation(id="loc_ferry", display_name="渡口"),
            EntityLocation(id="loc_ferry_store", display_name="渡口货栈"),
        ],
        characters=[
            EntityCharacter(id="char_qing", display_name="阿青"),
            EntityCharacter(id="char_yuan", display_name="阿远"),
        ],
    )
    plans = plan_scenes(source, entities)
    (candidate,) = exploration_candidates(plans, source)
    assert candidate["can_insert"]
    previous = plans.scenes[0]
    previous.characters_present = ["char_qing", "char_yuan"]
    package_dir = tmp_path / "package"
    pack = assemble_package(
        source,
        entities,
        plans,
        SceneAnnotationsDocument(),
        package_dir,
        exploration=ExplorationPlan(
            windows=[
                ExplorationWindow(
                    after_segment_id=candidate["after_segment_id"],
                    anchor_sha256=candidate["anchor_sha256"],
                    next_paragraph_id=candidate["next_paragraph_id"],
                    visits=[
                        ExplorationVisit(
                            character_id="char_qing",
                            location_id="loc_ferry",
                            dialogue=["河边风大，早点歇息。"],
                        ),
                        ExplorationVisit(
                            character_id="char_yuan",
                            location_id="loc_ferry_store",
                            dialogue=["明早我在渡口等你。"],
                        ),
                    ],
                )
            ]
        ),
    )
    assert validate_package(package_dir, strict=True).ok
    start = pack.scenes[pack.manifest.entry_scene]
    hub = pack.scenes[start.next[0].to]
    choice = hub.blocks[0]
    assert isinstance(choice, ChoiceBlock)
    assert len(choice.options) == 3
    assert list(pack.chapters[0].scene_ids) == [start.id, choice.options[0].to]
    for option in choice.options[1:]:
        visit = pack.scenes[option.to]
        assert visit.next[0].to == hub.id
        line = next(block for block in visit.blocks if isinstance(block, DialogueBlock))
        assert line.source_refs[0].match == "derived"
        assert line.source_refs[0].segment == candidate["after_segment_id"]

    godot = _resolve_godot_bin(console=True)
    if godot is None:
        pytest.skip("Godot console binary not installed locally")
    child = "area_123456789abc"
    district = "area_aaaaaaaaaaaa"
    quiet = "area_bbbbbbbbbbbb"
    save_map(
        tmp_path,
        make_solid_png(640, 400, (216, 203, 168, 255)),
        {
            "locations": [{"id": "loc_ferry"}, {"id": "loc_ferry_store"}],
            "positions": {"loc_ferry": [0.45, 0.5], "loc_ferry_store": [0.45, 0.5]},
            "license": {"spdx": "CC0-1.0", "confirmed_by_user": True},
        },
        child if hierarchical else "root",
    )
    if hierarchical:
        atomic_write_json(
            map_hierarchy_path(tmp_path),
            MapHierarchy(
                areas=[
                    MapArea(id="root", name="河谷"),
                    MapArea(id=district, name="河谷南岸", parent_id="root"),
                    MapArea(id=quiet, name="对岸坡地", parent_id="root"),
                    MapArea(
                        id=child,
                        name="渡口",
                        parent_id=district,
                        location_ids=["loc_ferry", "loc_ferry_store"],
                    ),
                ]
            ),
        )
        save_map(
            tmp_path,
            make_solid_png(640, 400, (168, 203, 216, 255)),
            {
                "locations": [{"id": district}, {"id": quiet}],
                "positions": {district: [0.4, 0.5], quiet: [0.75, 0.5]},
                "license": {"spdx": "CC0-1.0", "confirmed_by_user": True},
            },
        )
        pack.manifest.extensions["ui_theme"] = {"components": {"map.notice": {"bg": "#B84272"}}}
    bundle_map(pack, package_dir, tmp_path)
    assert validate_package(package_dir, strict=True).ok
    result = subprocess.run(
        [
            str(godot),
            "--headless",
            "--path",
            str(REPO_ROOT / "runtimes" / "godot-player"),
            "--script",
            str(Path(__file__).with_name("godot_exploration_map_probe.gd")),
            "--",
            str(package_dir),
            hub.id,
            choice.options[0].to,
            str(REPO_ROOT / "plugins"),
            "--free",
            *([child, district, quiet] if hierarchical else []),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=35,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "EXPLORATION_MAP_OK" in result.stdout
    assert "SCRIPT ERROR" not in result.stderr
