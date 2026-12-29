"""Godot 4 双态桌面客户端（Studio 主界面 + 舞台无头回放）真机冒烟集成测试。"""

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from n2s.cli.main import _resolve_godot_bin
from n2s.core.io import dump_canonical_json
from n2s.studio import create_studio_server

REPO_ROOT = Path(__file__).resolve().parents[3]
GODOT_PROJECT = REPO_ROOT / "runtimes" / "godot-player"


def _godot_or_skip() -> Path:
    binary = _resolve_godot_bin(console=True) or _resolve_godot_bin(console=False)
    if binary is None:
        pytest.skip("Godot 4 binary not installed locally")
    return binary


@pytest.mark.skipif(os.name != "nt", reason="Windows Studio process lifetime")
def test_studio_exits_when_owner_disappears(tmp_path: Path) -> None:
    handshake = tmp_path / "ready.json"
    with subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE
    ) as owner:
        args = [
            sys.executable,
            "-m",
            "n2s.cli.main",
            "studio",
            "--workspace-root",
            str(tmp_path),
            "--handshake-file",
            str(handshake),
            "--owner-pid",
            str(owner.pid),
        ]
        with subprocess.Popen(args, stdout=subprocess.DEVNULL) as studio:
            try:
                deadline = time.monotonic() + 15
                while not handshake.exists() and time.monotonic() < deadline:
                    assert studio.poll() is None
                    time.sleep(0.05)
                assert handshake.exists()
                owner.communicate(timeout=5)
                assert studio.wait(timeout=5) == 0
            finally:
                if studio.poll() is None:
                    studio.kill()


@pytest.mark.skipif(os.name != "nt", reason="Windows console control events")
def test_godot_ctrl_c_during_studio_request(tmp_path: Path) -> None:
    # Keep the request pending so Ctrl+C lands in a running Studio scene.
    with socket.create_server(("127.0.0.1", 0)) as studio:
        studio.settimeout(30)
        log = tmp_path / "godot.log"
        args = [
            sys.executable,
            "-c",
            "import sys\nfrom n2s.cli.main import _run_godot\nsys.exit(_run_godot(sys.argv[1:]))",
            str(_godot_or_skip()),
            "--headless",
            "--verbose",
            "--path",
            str(GODOT_PROJECT),
            "--log-file",
            str(log),
            "--",
            "--studio-url",
            f"http://127.0.0.1:{studio.getsockname()[1]}",
        ]
        hidden = subprocess.STARTUPINFO()
        hidden.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        hidden.wShowWindow = subprocess.SW_HIDE
        with subprocess.Popen(
            args,
            env={**os.environ, "APPDATA": str(tmp_path)},
            creationflags=subprocess.CREATE_NEW_CONSOLE,
            startupinfo=hidden,
        ) as launcher:
            try:
                connection, _ = studio.accept()
                with connection:
                    # Attach the sender to the test console before broadcasting Ctrl+C.
                    sender = (
                        "import ctypes, os, signal, sys\n"
                        "k = ctypes.windll.kernel32\n"
                        "k.FreeConsole()\n"
                        "if not k.AttachConsole(int(sys.argv[1])): raise ctypes.WinError()\n"
                        "if not k.SetConsoleCtrlHandler(None, True): raise ctypes.WinError()\n"
                        "os.kill(0, signal.CTRL_C_EVENT)\n"
                    )
                    subprocess.run(
                        [sys.executable, "-c", sender, str(launcher.pid)],
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        check=True,
                        timeout=10,
                    )
                    assert launcher.wait(timeout=10) == 130
            finally:
                if launcher.poll() is None:
                    subprocess.run(["taskkill", "/f", "/t", "/pid", str(launcher.pid)], check=False)
        output = log.read_text(encoding="utf-8")
        assert "Novel2Stage launcher requested shutdown." in output, output
        assert "ERROR:" not in output, output


@pytest.mark.parametrize("via_title", [False, True])
def test_godot_interactive_close(tmp_path: Path, via_title: bool) -> None:
    probe = tmp_path / "close.gd"
    probe.write_text(
        """extends SceneTree
func _initialize():
    run.call_deferred()

func run():
    var app = load("res://scenes/main.tscn").instantiate()
    root.add_child(app)
    await process_frame
    print("CLOSE_READY")
    if OS.get_cmdline_user_args().has("--from-title"):
        app.interactive_player.title_overlay.quit_game_requested.emit()
    else:
        root.close_requested.emit()
    await create_timer(2.0, true, false, true).timeout
    quit(1)
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            str(_godot_or_skip()),
            "--headless",
            "--path",
            str(GODOT_PROJECT),
            "--script",
            str(probe),
            "--",
            "--package",
            str(REPO_ROOT / "examples" / "minimal"),
            *(["--from-title"] if via_title else []),
        ],
        env={**os.environ, "APPDATA": str(tmp_path), "XDG_DATA_HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=25,
        check=False,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0 and "CLOSE_READY" in output, output
    assert "ERROR:" not in output and "leaked at exit" not in output, output


def test_godot_directed_reading_and_listener_focus(tmp_path: Path) -> None:
    proc = subprocess.run(
        [
            str(_godot_or_skip()),
            "--headless",
            "--path",
            str(GODOT_PROJECT),
            "--script",
            str(Path(__file__).with_name("godot_scene_direction_probe.gd")),
            "--",
            str(REPO_ROOT / "examples" / "full-eval-showcase"),
        ],
        env={**os.environ, "APPDATA": str(tmp_path), "XDG_DATA_HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=25,
        check=False,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0 and "SCENE_DIRECTION_OK" in output, output
    assert "ERROR:" not in output, output


def test_godot_chapter_and_scene_transitions(tmp_path: Path) -> None:
    pack = tmp_path / "intro.storypack"
    shutil.copytree(REPO_ROOT / "examples" / "full-eval-showcase", pack)
    story = pack / "story"
    chapters = [
        {"id": "ch_0001", "order": 1, "title": "第一章 夜渡", "scene_ids": ["sc_0001", "sc_0002"]},
        {"id": "ch_0002", "order": 2, "title": "第二章 晨钟", "scene_ids": ["sc_0003"]},
        {"id": "ch_0003", "order": 3, "title": "尾声", "scene_ids": ["sc_0004"]},
    ]
    (story / "chapters.json").write_text(dump_canonical_json({"chapters": chapters}), "utf-8")
    lines = [
        [("# 第一章 夜渡", "center"), ("船靠岸了。", "default")],
        [("桥边有人等候。", "default")],
        [("第二章 晨钟", "center"), ("三年后……", "center")],
        [("最后一班船离开了码头。", "default")],
    ]
    for idx, scene_path in enumerate(sorted((story / "scenes").glob("*.json"))):
        scene = json.loads(scene_path.read_text("utf-8"))
        scene["chapter_id"] = next(c["id"] for c in chapters if scene["id"] in c["scene_ids"])
        background = scene["blocks"][0]
        assert background["command"] == "background"
        background["transition"] = {"type": "wipe_lr", "duration": 0.8}
        scene["blocks"] = [
            background,
            *[
                {"type": "narration", "id": f"b_{idx}_{n}", "text": text, "layout": layout}
                for n, (text, layout) in enumerate(lines[idx])
            ],
        ]
        if idx == 1:
            scene["blocks"].append(
                {
                    "id": "b_cross_chapter",
                    "type": "choice",
                    "prompt": "继续渡河？",
                    "options": [{"id": "opt_cross", "text": "渡河", "to": "sc_0003"}],
                }
            )
        if idx == 2:
            scene["blocks"].insert(
                1,
                {"id": "b_optional", "type": "narration", "text": "支线", "condition": "trust > 5"},
            )
        scene["next"] = [{"to": f"sc_{idx + 2:04}"}] if idx + 1 < len(lines) else []
        scene_path.write_text(dump_canonical_json(scene), "utf-8")

    proc = subprocess.run(
        [
            str(_godot_or_skip()),
            "--headless",
            "--path",
            str(GODOT_PROJECT),
            "--script",
            str(Path(__file__).with_name("godot_scene_intro_probe.gd")),
            "--",
            str(pack),
        ],
        env={**os.environ, "APPDATA": str(tmp_path), "XDG_DATA_HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=25,
        check=False,
    )
    output = proc.stdout + "\n" + proc.stderr
    assert proc.returncode == 0 and "SCENE_INTRO_OK" in output and "ERROR:" not in output, output


def test_godot_generation_progress_and_controls() -> None:
    proc = subprocess.run(
        [
            str(_godot_or_skip()),
            "--headless",
            "--path",
            str(GODOT_PROJECT),
            "--script",
            str(Path(__file__).with_name("godot_generation_probe.gd")),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    output = proc.stdout + "\n" + proc.stderr
    assert proc.returncode == 0 and "GENERATION_OK" in output, output
    assert "ERROR:" not in output, output


def test_godot_light_theme_selection_contrast_and_switching() -> None:
    proc = subprocess.run(
        [
            str(_godot_or_skip()),
            "--headless",
            "--path",
            str(GODOT_PROJECT),
            "--script",
            str(Path(__file__).with_name("godot_light_theme_probe.gd")),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    output = proc.stdout + "\n" + proc.stderr
    assert proc.returncode == 0 and "LIGHT_THEME_OK" in output, output
    assert "ERROR:" not in output, output


def test_godot_dialogue_reveal_and_fps_limit() -> None:
    proc = subprocess.run(
        [
            str(_godot_or_skip()),
            "--headless",
            "--path",
            str(GODOT_PROJECT),
            "--script",
            str(Path(__file__).with_name("godot_dialogue_probe.gd")),
            "--",
            str(REPO_ROOT / "examples" / "minimal"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    assert "DIALOGUE_REVEAL_AND_FPS_OK" in proc.stdout


def test_godot_modal_buttons_fit_after_resize() -> None:
    proc = subprocess.run(
        [
            str(_godot_or_skip()),
            "--headless",
            "--fixed-fps",
            "60",
            "--path",
            str(GODOT_PROJECT),
            "--script",
            str(Path(__file__).with_name("godot_modal_layout_probe.gd")),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=45,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    assert "MODAL_LAYOUT_OK" in proc.stdout and "SCRIPT ERROR:" not in proc.stderr, proc.stderr


def test_godot_modal_focus_survives_freed_controls() -> None:
    proc = subprocess.run(
        [
            str(_godot_or_skip()),
            "--headless",
            "--fixed-fps",
            "60",
            "--path",
            str(GODOT_PROJECT),
            "--script",
            str(Path(__file__).with_name("godot_modal_focus_probe.gd")),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    output = proc.stdout + "\n" + proc.stderr
    assert proc.returncode == 0, output
    assert "MODAL_FOCUS_OK" in proc.stdout
    assert "ERROR:" not in output, output


def test_godot_stage_autoplay_and_studio_smoke(tmp_path: Path) -> None:
    godot_bin = _godot_or_skip()

    # 1. 验证 CLI --package 舞台模式无头回放零报错写出 trace
    trace_out = tmp_path / "trace.jsonl"
    stage_proc = subprocess.run(
        [
            str(godot_bin),
            "--headless",
            "--path",
            str(GODOT_PROJECT),
            "--",
            "--package",
            str((REPO_ROOT / "examples" / "minimal").resolve()),
            "--autoplay",
            "--trace",
            str(trace_out),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=25,
        check=False,
    )
    assert stage_proc.returncode == 0, stage_proc.stderr
    assert trace_out.is_file() and '"playback_ended"' in trace_out.read_text(encoding="utf-8")

    # 2. 验证 Studio 桌面主界面连接本地守护服务、宣纸皮肤换肤、纯文本导入与人物提取
    server, svc = create_studio_server(
        tmp_path / "ws",
        port=0,
        plugins_dir=REPO_ROOT / "plugins",
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        studio_proc = subprocess.run(
            [
                str(godot_bin),
                "--headless",
                "--path",
                str(GODOT_PROJECT),
                "--",
                "--studio-url",
                f"http://127.0.0.1:{port}",
                "--studio-token",
                svc.token,
                "--smoke-test",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        assert studio_proc.returncode == 0, studio_proc.stdout + "\n" + studio_proc.stderr
        assert "SHOWCASE_OK" in studio_proc.stdout
        assert "STUDIO_SMOKE_OK" in studio_proc.stdout
    finally:
        server.shutdown()
        server.server_close()
        svc.close()
