"""大厅（Home）后端进度描述与客户端契约的静态检查（设计文档 6.16.2）。

本机没有 Godot 可执行文件，客户端脚本以静态契约测试锁定 Mod 兼容性相关约束。
"""

import re
from pathlib import Path

import pytest

from n2s.studio import PHASE_FLOW, describe_phase

HOME_DIR = Path("runtimes/godot-player/scripts/home")
REQUIRED_KEYS = {
    "progress",
    "status_text",
    "status_tone",
    "next_action",
    "next_action_text",
    "resume_page",
    "pending_count",
}


@pytest.mark.parametrize("phase", PHASE_FLOW)
def test_describe_phase_has_all_client_fields(phase: str) -> None:
    info = describe_phase(phase, chapter_count=3)
    assert REQUIRED_KEYS <= set(info)
    assert 0.0 <= info["progress"] <= 1.0
    assert info["status_tone"] in {"neutral", "info", "success", "warning", "danger", "accent"}


def test_describe_phase_progress_is_monotonic() -> None:
    values = [describe_phase(p)["progress"] for p in PHASE_FLOW]
    assert values == sorted(values)
    assert values[0] == 0.0 and values[-1] == 1.0


def test_describe_phase_unknown_phase_degrades_without_error() -> None:
    info = describe_phase("some_future_phase")
    assert REQUIRED_KEYS <= set(info)
    assert info["status_text"] == "some_future_phase"
    assert info["next_action"] == ""
    assert describe_phase("")["status_text"] == "未知"


def test_describe_phase_returns_independent_copies() -> None:
    first = describe_phase("imported")
    first["progress"] = 99
    assert describe_phase("imported")["progress"] == 0.2


def test_project_summary_exposes_progress_fields(tmp_path: Path) -> None:
    from n2s.studio import StudioService

    svc = StudioService(tmp_path / "ws", settings_path=tmp_path / "s.json", token="t")
    try:
        created = svc.import_project(
            __import__("n2s.studio", fromlist=["ImportProjectRequest"]).ImportProjectRequest(
                text_content="第一章 雪夜\n\n沈舟说道：“风雪太急。”\n", title="大厅测试"
            )
        )
        assert REQUIRED_KEYS <= set(created)
        assert created["phase"] == "imported"
        assert created["next_action"] == "extract_characters"
        listed = svc.list_projects()
        assert listed and REQUIRED_KEYS <= set(listed[0])
    finally:
        svc.close()


def _read(name: str) -> str:
    return (HOME_DIR / name).read_text(encoding="utf-8")


def test_registry_external_actions_are_whitelisted_subset_of_core() -> None:
    src = _read("home_registry.gd")
    core = re.search(r"CORE_ACTIONS: Array\[String\] = \[(.*?)\]", src, re.S)
    external = re.search(r"EXTERNAL_ACTIONS: Array\[String\] = \[(.*?)\]", src, re.S)
    assert core and external
    core_set = set(re.findall(r'"([a-z_]+)"', core.group(1)))
    external_set = set(re.findall(r'"([a-z_]+)"', external.group(1)))
    assert external_set <= core_set
    assert "quit" not in external_set and "continue" not in external_set


def test_registry_namespaces_third_party_entries_and_blocks_core_override() -> None:
    src = _read("home_registry.gd")
    assert '"%s:%s" % [owner, str(entry["id"])]' in src
    assert "if owner != CORE_OWNER:" in src
    assert "unregister_owner" in src
    assert "MAX_ENTRIES" in src


def test_registry_rejects_scripts_and_callbacks_from_entries() -> None:
    src = _read("home_registry.gd")
    assert "Callable" not in src
    assert "load(" not in src and "preload(" not in src.replace(
        'preload("res://scripts/home/home_registry.gd")', ""
    )
    assert "GDScript" not in src


def test_home_view_is_registry_driven_and_phase_agnostic() -> None:
    src = _read("home_view.gd")
    assert "_register_core_entries" in src and "registry.entries_in" in src
    for phase in PHASE_FLOW:
        assert f'"{phase}"' not in src, f"home_view must not hardcode phase {phase}"
    assert "UITheme" in src
    assert not re.search(r"Color\(\s*[\d.]+\s*,", src), "no hardcoded colors; use UITheme tokens"
    assert not re.search(r'Color\.from_string\("#', src)
    assert "refresh_theme" in src


def test_home_view_consumes_theme_assets_with_fallback() -> None:
    src = _read("home_view.gd")
    assert 'UITheme.has_asset("logo")' in src
    assert 'UITheme.has_asset("title_bg")' in src


def test_main_routes_home_before_workshop_and_keeps_cli_paths() -> None:
    src = Path("runtimes/godot-player/scripts/main.gd").read_text(encoding="utf-8")
    assert "_build_home" in src and "_on_home_action" in src
    for flag in ("--no-home", "--home-shot", "--studio-shots", "--repro-project", "--smoke-test"):
        assert flag in src
    assert "skip_home" in src
    assert "addon_manifests" in src and "home_entries" in src


def test_studio_view_keeps_legacy_test_interfaces() -> None:
    src = Path("runtimes/godot-player/scripts/studio/studio_view.gd").read_text(encoding="utf-8")
    for token in (
        "project_list",
        "_ShelfFacade",
        "boot_studio",
        "_load_project_at",
        "home_requested",
    ):
        assert token in src


def test_delete_project_removes_workspace_directory(tmp_path: Path) -> None:
    from n2s.studio import ImportProjectRequest, StudioService

    svc = StudioService(tmp_path / "ws", settings_path=tmp_path / "s.json", token="t")
    try:
        created = svc.import_project(
            ImportProjectRequest(
                text_content="第一章 雪夜\n\n沈舟说道：“风雪太急。”\n", title="待删除"
            )
        )
        pid = created["project_id"]
        assert len(svc.list_projects()) == 1
        res = svc.delete_project(pid)
        assert res["deleted"] == pid
        assert svc.list_projects() == []
    finally:
        svc.close()


def test_update_project_meta_renames_title_and_updates_work_fields(tmp_path: Path) -> None:
    from n2s.studio import ImportProjectRequest, StudioService

    svc = StudioService(tmp_path / "ws", settings_path=tmp_path / "s.json", token="t")
    try:
        created = svc.import_project(
            ImportProjectRequest(
                text_content="第一章 雪夜\n\n沈舟说道：“风雪太急。”\n", title="旧书名"
            )
        )
        pid = created["project_id"]
        updated = svc.update_project_meta(
            pid,
            {
                "title": "新书名",
                "genre_preset": "wuxia",
                "quality_tier": "fine",
                "local_only": True,
            },
        )
        assert updated["title"] == "新书名"
        assert updated["genre_preset"] == "wuxia"
        assert updated["quality_tier"] == "fine"
        assert updated["local_only"] is True
    finally:
        svc.close()
