"""P5b：Mod 内容包页与特效包随包导出的真实 Godot 往返（本机无 Godot 时跳过）。"""

import json
import subprocess
import threading
from pathlib import Path

import pytest

from n2s.cli.main import _resolve_godot_bin
from n2s.pipeline.runner import build_workspace, init_workspace, load_workspace
from n2s.resolvers import make_silent_wav
from n2s.studio import StudioService, create_studio_server
from n2s.studio.content_packs import ContentPackRegistry

REPO_ROOT = Path(__file__).resolve().parents[3]
GODOT_PROJECT = REPO_ROOT / "runtimes" / "godot-player"
TOKEN = "packs-rt"


def _write(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _sample_library(root: Path) -> Path:
    (root / "bg").mkdir(parents=True)
    (root / "bg" / "tavern_night.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    return root


def test_godot_pack_previews_without_project(tmp_path: Path) -> None:
    godot = _resolve_godot_bin(console=True)
    if godot is None:
        pytest.skip("Godot 4 binary not installed locally")
    folder = tmp_path / "fx" / "sample"
    _write(
        folder / "fx.json",
        {
            "id": "sample",
            "name": "自定义预览",
            "particle_presets": {"sakura": {"amount": 30}},
            "transition_masks": {"wipe": "sample.png"},
            "flipbooks": {
                "dust_puff": {
                    "file": "sample.png",
                    "frames": 1,
                    "fps": 2,
                    "height": 0.25,
                    "anchor": "feet",
                }
            },
        },
    )
    (folder / "sample.png").write_bytes(
        (REPO_ROOT / "examples/minimal/assets/backgrounds/boat_dusk.png").read_bytes()
    )
    packs = tmp_path / "packs.json"
    _write(packs, ContentPackRegistry(tmp_path).scan())
    result = subprocess.run(
        [
            str(godot),
            "--headless",
            "--path",
            str(GODOT_PROJECT),
            "--script",
            str(Path(__file__).with_name("godot_packs_probe.gd")),
            "--",
            str(packs),
        ],
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PACK_PREVIEWS_OK" in result.stdout, result.stderr
    assert "SCRIPT ERROR" not in result.stderr, result.stderr


def test_godot_library_preview_without_project(tmp_path: Path) -> None:
    godot = _resolve_godot_bin(console=True)
    if godot is None:
        pytest.skip("Godot 4 binary not installed locally")
    server, svc = create_studio_server(
        tmp_path, token=TOKEN, settings_path=tmp_path / "settings.json"
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        mixed = tmp_path / "mixed"
        (mixed / "cg").mkdir(parents=True)
        (mixed / "voice").mkdir()
        (mixed / "cg" / "重逢.png").write_bytes(
            (REPO_ROOT / "examples/minimal/assets/backgrounds/boat_dusk.png").read_bytes()
        )
        (mixed / "voice" / "对白.wav").write_bytes(make_silent_wav(2000))
        _write(
            mixed / "library.json",
            {
                "assets": [
                    {
                        "file": "cg/重逢.png",
                        "tags": ["索引:相见", "Encounter", "初雪", "男", "male"],
                    },
                    {"file": "voice/对白.wav", "tags": ["MALE"]},
                ]
            },
        )
        svc.libraries.register("mixed", mixed, name="混合包10", kind="cg")
        art = tmp_path / "art"
        (art / "cg").mkdir(parents=True)
        (art / "cg/重逢.png").write_bytes((mixed / "cg/重逢.png").read_bytes())
        _write(
            art / "library.json",
            {
                "assets": [
                    {
                        "file": "cg/重逢.png",
                        "tags": ["相见", "encounter", "female"],
                        "generated": True,
                    }
                ]
            },
        )
        svc.libraries.register("art", art, name="混合包2", kind="cg")
        init_workspace(
            REPO_ROOT / "eval/gold/kongyiji/source.txt", tmp_path / "story.n2s", title="孔乙己"
        )
        svc.set_asset_plan_libraries("story", ["mixed"])
        result = subprocess.run(
            [
                str(godot),
                "--headless",
                "--path",
                str(GODOT_PROJECT),
                "--script",
                str(Path(__file__).with_name("godot_library_probe.gd")),
                "--",
                f"http://127.0.0.1:{server.server_address[1]}",
                TOKEN,
            ],
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "LIBRARY_PREVIEW_OK" in result.stdout, result.stderr
        assert "SCRIPT ERROR" not in result.stderr, result.stderr
    finally:
        server.shutdown()
        server.server_close()
        svc.close()


def test_godot_packs_roundtrip(tmp_path: Path) -> None:
    godot_bin = _resolve_godot_bin(console=True) or _resolve_godot_bin(console=False)
    if godot_bin is None:
        pytest.skip("Godot 4 binary not installed locally")

    ws_root = tmp_path / "ws"
    ws_root.mkdir()
    init_workspace(
        REPO_ROOT / "eval" / "gold" / "kongyiji" / "source.txt",
        ws_root / "kongyiji.n2s",
        title="孔乙己",
    )
    build_workspace(load_workspace(ws_root / "kongyiji.n2s"), llm=None)
    plugins = tmp_path / "plugins"
    _write(
        plugins / "fx" / "petals" / "fx.json",
        {"id": "petals", "name": "花瓣", "particle_presets": {"sakura": {"amount": 30}}},
    )
    _write(
        plugins / "styles" / "calm" / "style.json",
        {"id": "calm", "name": "平静", "guides": {"s4_annotate": "情绪取向偏克制。"}},
    )
    _write(
        plugins / "presets" / "quiet" / "preset.json",
        {"id": "quiet", "name": "安静", "fx": ["petals"], "style": "calm"},
    )
    svc = StudioService(
        ws_root, settings_path=tmp_path / "settings.json", plugins_dir=plugins, token=TOKEN
    )
    svc.import_library_dir(
        {
            "source_dir": str(_sample_library(tmp_path / "lib_src")),
            "library_id": "rt-lib",
            "name": "往返库",
            "kind": "background",
            "license_spdx": "CC0-1.0",
        }
    )
    server, _ = create_studio_server(ws_root, port=0, service=svc, plugins_dir=plugins)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        proc = subprocess.run(
            [
                str(godot_bin),
                "--headless",
                "--path",
                str(GODOT_PROJECT),
                "--",
                "--studio-url",
                f"http://127.0.0.1:{server.server_address[1]}",
                "--studio-token",
                TOKEN,
                "--experimental-work-plan",
                "--packs-roundtrip",
                "kongyiji",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
        assert "PACKS_ROUNDTRIP_OK" in proc.stdout
        assert "SCRIPT ERROR" not in proc.stderr, proc.stderr
        work = json.loads((ws_root / "kongyiji.n2s" / "work.json").read_text(encoding="utf-8"))
        assert work["asset_plan"]["preset"] == "quiet"
        assert work["asset_plan"]["fx"] == ["petals"]
        assert not work["asset_plan"].get("style")
        assert not (ws_root / "kongyiji.n2s" / "style.json").exists()
    finally:
        server.shutdown()
        server.server_close()
        svc.close()
