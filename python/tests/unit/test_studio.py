"""桌面创作工坊服务（``n2s.studio``）与 HTTP API 全链路单元测试。"""

import hashlib
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

import httpx
import pytest

from n2s.core.loader import load_package
from n2s.core.validate import validate_package
from n2s.llm import LLMClient
from n2s.llm.models import LLMEndpoint
from n2s.pipeline.runner import build_workspace
from n2s.pipeline.workspace import load_workspace
from n2s.studio import StudioService, StudioSettings, create_studio_server

PASTE_NOVEL = """第一章 风雪夜归

寒风卷着碎雪拍打窗棂，酒肆里只剩一盏孤灯。

林冲按住腰间佩刀说道：“店主人，切二斤熟牛肉来！”

掌柜赔笑道：“客官稍候，热酒这就端上来。”

第二章 破庙枪声

庙门外脚步声杂乱，火把映红了半边夜空。
"""


def _http_json(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str = "studio-test-token",
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{base_url}{path}", data=data, method=method)
    req.add_header("X-N2S-Token", token)
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=utf-8")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


@pytest.fixture()
def studio_env(tmp_path: Path):
    ws_root = tmp_path / "workspaces"
    plugins_dir = tmp_path / "plugins"
    settings_file = tmp_path / "studio_settings.json"

    def _mock_llm_factory(
        settings: StudioSettings, _cache_dir: Path | None, _offline: bool
    ) -> LLMClient:
        def _handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode("utf-8"))
            msgs = payload.get("messages") or []
            user_txt = str(msgs[-1].get("content", "")) if msgs else ""
            if user_txt == "ping":
                content = json.dumps({"ok": True})
            else:
                # 触发规则回退或返回空候选以测试确定性回退管线
                return httpx.Response(500, json={"error": "mock fallback"})
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": content}}],
                    "usage": {"prompt_tokens": 8, "completion_tokens": 4},
                },
            )

        ep = LLMEndpoint(
            name="mock_ep",
            base_url=settings.base_url,
            model=settings.model,
            locality=settings.locality,
        )
        return LLMClient(
            ep,
            api_key=settings.api_key or "sk-mock",
            allow_remote=settings.allow_remote,
            max_retries=0,
            transport=httpx.MockTransport(_handler),
        )

    svc = StudioService(
        ws_root,
        settings_path=settings_file,
        plugins_dir=plugins_dir,
        token="studio-test-token",
        llm_factory=_mock_llm_factory,
    )
    server, _ = create_studio_server(ws_root, port=0, service=svc)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", svc, tmp_path, plugins_dir
    finally:
        server.shutdown()
        server.server_close()
        svc.close()


def test_studio_auth_settings_masking_and_llm_probe(studio_env) -> None:
    base_url, _svc, tmp_path, _plugins_dir = studio_env

    # 未带正确 token 返回 403
    code, _ = _http_json(base_url, "GET", "/api/studio/health", token="wrong")
    assert code == 403

    code, health = _http_json(base_url, "GET", "/api/studio/health")
    assert code == 200 and health["status"] == "ok"

    # 保存带 API Key 的设置：返回自动脱敏，后续更新不传明文仍保留原密钥
    code, saved = _http_json(
        base_url,
        "PUT",
        "/api/studio/settings",
        body={"api_key": "sk-secret123456", "model": "xiaomi/deepseek-v3.1", "allow_remote": False},
    )
    assert code == 200
    assert saved["api_key_configured"] is True
    assert "********" in saved["api_key"] and "secret" not in saved["api_key"]

    # 未开启 allow_remote 时远程探针被隐私闸门拦截
    code, probe_blocked = _http_json(base_url, "POST", "/api/studio/settings/test-llm", body={})
    assert code == 200 and probe_blocked["ok"] is False
    assert probe_blocked["error_type"] == "PrivacyBlocked"

    # 开启 allow_remote 且回传脱敏占位串时保留原密钥并通过探针
    code, saved2 = _http_json(
        base_url,
        "PUT",
        "/api/studio/settings",
        body={"api_key": saved["api_key"], "allow_remote": True},
    )
    assert code == 200 and saved2["api_key_configured"] is True
    raw_disk = json.loads((tmp_path / "studio_settings.json").read_text(encoding="utf-8"))
    assert raw_disk["api_key"] == "sk-secret123456"

    code, probe_ok = _http_json(base_url, "POST", "/api/studio/settings/test-llm", body={})
    assert code == 200 and probe_ok["ok"] is True
    assert probe_ok["provider"] == "xiaomi"


def test_background_import_reports_progress_before_publishing_project(
    studio_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from n2s.studio.operations import projects

    base_url, svc, tmp_path, _plugins_dir = studio_env
    entered = threading.Event()
    release = threading.Event()
    build_workspace = projects.build_workspace

    def pause_build(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return build_workspace(*args, **kwargs)

    monkeypatch.setattr(projects, "build_workspace", pause_build)
    try:
        code, queued = _http_json(
            base_url,
            "POST",
            "/api/studio/projects/import",
            body={"text_content": PASTE_NOVEL, "project_slug": "asyncnovel", "async": True},
        )
        assert code == 202 and queued["kind"] == "import_project"
        assert entered.wait(5)
        code, progress = _http_json(base_url, "GET", f"/api/studio/jobs/{queued['job_id']}")
        assert code == 200 and progress["status"] == "running"
        assert progress["current_stage"] == "正在识别章回并切分正文"
        assert progress["progress_indeterminate"]
        assert not svc.list_projects()
    finally:
        release.set()

    done = svc.jobs.wait(queued["job_id"], timeout=10)
    assert done is not None and done.status == "succeeded", done
    assert done.summary["source_stats"]["chapters"] == 2
    assert svc.list_projects()[0]["project_id"] == "asyncnovel"

    empty = tmp_path / "empty.txt"
    empty.touch()
    code, failed = _http_json(
        base_url,
        "POST",
        "/api/studio/projects/import",
        body={"source_path": str(empty), "project_slug": "empty", "async": True},
    )
    assert code == 202
    result = svc.jobs.wait(failed["job_id"], timeout=10)
    assert result is not None and result.status == "failed"
    assert [project["project_id"] for project in svc.list_projects()] == ["asyncnovel"]
    assert not (svc.workspace_root / "empty.n2s").exists()


def test_preview_uses_final_chapter_rules_without_creating_a_project(studio_env) -> None:
    base, svc, tmp_path, _ = studio_env
    source = tmp_path / "book.txt"
    text = "正文 第一章 初见\n雨落了。\n正文 第二章 归途\n天晴了。"
    source.write_text(text, encoding="utf-8")
    route = "/api/studio/projects/import"
    for i, options in enumerate(
        [
            {"source_path": str(source)},
            {"text_content": text, "chapter_mode": "single"},
            {"text_content": text, "chapter_mode": "custom", "custom_chapter_patterns": ["^正文"]},
            {
                "text_content": "晨。" * 400 + "\n" + "夜。" * 400,
                "chapter_mode": "length",
                "chapter_target_chars": 1000,
            },
        ]
    ):
        code, preview = _http_json(base, "POST", route + "-preview", body=options)
        assert code == 200 and len(svc.list_projects()) == i
        code, project = _http_json(base, "POST", route, body=options)
        assert code == 201
        plan = svc.quick_start_plan(project["project_id"])
        assert (
            preview["total_chapters"]
            == project["source_stats"]["chapters"]
            == plan["total_chapters"]
            == (1 if i == 1 else 2)
        )
        assert preview["total_chars"] == plan["total_chars"]
        assert preview["first_chars"] == plan["text"]["units"] - plan["brief_chars"]
    invalid = {"text_content": text, "chapter_mode": "custom", "custom_chapter_patterns": ["["]}
    assert _http_json(base, "POST", route + "-preview", body=invalid)[0] == 400


def test_overview_edits_import_settings_without_replacing_source(studio_env) -> None:
    base, svc, tmp, _ = studio_env
    text = "第一章 海岸\n莉莉的第一份观测记录。\n第二章 港口\n小船回来了。"
    _, project = _http_json(
        base,
        "POST",
        "/api/studio/projects/import",
        body={"text_content": text, "chapter_mode": "single", "pov_hint": "third_person"},
    )
    pid = project["project_id"]
    route = f"/api/studio/projects/{pid}/import-settings"
    root = Path(project["workspace_dir"])
    with (root / "n2s.toml").open("a", encoding="utf-8") as f:
        f.write("\n[stages.s4_annotate]\nwindow_paragraphs = 4\n[privacy]\nallow_remote = false\n")
    original = (root / "n2s.toml").read_bytes()
    code, current = _http_json(base, "GET", route)
    assert code == 200 and not current["copy_required"] and current["chapter_mode"] == "single"
    assert current["pov_hint"] == "third_person" and "text_content" not in current
    code, _ = _http_json(base, "POST", route, body={"chapter_mode": "custom"})
    assert code == 400 and (root / "n2s.toml").read_bytes() == original
    text += "\n补记：已收到回信。"
    load_workspace(root).source_file.write_text(text, encoding="utf8")
    values = {
        "title": r"海上\记录",
        "chapter_mode": "auto",
        "quality_tier": "fine",
        "sentence_max_chars": 80,
        "pov_hint": "auto",
        "adaptation_mode": "faithful",
        "encoding": "utf-8",
        "library_dirs": [str(tmp / "art")],
    }
    code, result = _http_json(base, "POST", route, body=values)
    assert code == 200 and result["project_id"] == pid and result["source_stats"]["chapters"] == 2
    _, saved = _http_json(base, "GET", route)
    assert {k: saved[k] for k in values} == values
    assert not saved["copy_required"] and len(svc.list_projects()) == 1
    ws = load_workspace(root)
    assert ws.source_file.read_text(encoding="utf8") == text
    assert ws.stages_config["s4_annotate"]["window_paragraphs"] == 4
    assert "allow_remote = false" in (root / "n2s.toml").read_text(encoding="utf-8")
    assert not (root / "artifacts" / "10_entities_raw.json").exists()


def test_overview_pov_change_reuses_extraction_but_refreshes_cast(studio_env) -> None:
    base, svc, _, _ = studio_env
    _, project = _http_json(
        base,
        "POST",
        "/api/studio/projects/import",
        body={"text_content": "第一章 深空\n我写下了观测报告。\n我把数据传回基地。"},
    )
    root = Path(project["workspace_dir"])
    pid = project["project_id"]

    def build() -> tuple[str, str, bool]:
        build_workspace(load_workspace(root), to_stage="s2")
        cache = json.loads((root / "artifacts" / ".stage_cache.json").read_bytes())
        cast = json.loads((root / "artifacts" / "20_entities.json").read_bytes())
        return (
            cache["s1_entities"]["raw_key"],
            cache["s2_merge"]["raw_key"],
            any(c.get("is_narrator") for c in cast["characters"]),
        )

    extraction, merge, narrator = build()
    assert narrator and svc.projects.import_settings(pid)["copy_required"]
    svc.projects.save_import_settings(pid, {"pov_hint": "third_person"})
    changed = build()
    assert changed[0] == extraction and changed[1] != merge and not changed[2]
    assert build() == changed
    svc.projects.save_import_settings(pid, {"pov_hint": "auto"})
    assert build()[2]


def test_overview_protects_generated_work_and_uses_full_source_for_copy(studio_env) -> None:
    base, svc, _, _ = studio_env
    _, project = _http_json(
        base, "POST", "/api/studio/projects/import", body={"text_content": PASTE_NOVEL}
    )
    pid = project["project_id"]
    route = f"/api/studio/projects/{pid}"
    _http_json(base, "POST", route + "/reingest", body={"selected_chapter_indices": [1]})
    svc.update_work(pid, {"privacy": {"local_only": True}, "budget": {"limit": 5}})
    route += "/import-settings"
    _, settings = _http_json(base, "GET", route)
    assert settings["copy_required"]
    code, original = _http_json(base, "POST", route, body={"quality_tier": "fast"})
    assert code == 200 and original["project_id"] == pid and original["quality_tier"] == "fast"
    root = Path(project["workspace_dir"])
    snapshot = {
        p: p.read_bytes()
        for p in (
            root / "overrides.json",
            root / "n2s.toml",
            root / "artifacts" / "00_source.json",
            root / "work.json",
        )
    }
    changes = {"chapter_mode": "single"}
    code, _ = _http_json(base, "POST", route, body=changes)
    assert code == 400 and len(svc.list_projects()) == 1
    code, copy = _http_json(base, "POST", route, body={**changes, "create_copy": True})
    assert code == 200 and copy["project_id"] != pid and copy["source_stats"]["chapters"] == 1
    assert copy["local_only"] and svc.get_work(copy["project_id"])["budget"]["limit"] == 5
    assert (
        load_workspace(Path(copy["workspace_dir"])).source_file.read_text(encoding="utf8")
        == PASTE_NOVEL
    )
    assert all(path.read_bytes() == data for path, data in snapshot.items())


def test_epub_import_uses_spine_and_keeps_editable_full_source(studio_env) -> None:
    base_url, svc, tmp_path, _ = studio_env
    source = tmp_path / "渡口.EPUB"
    with ZipFile(source, "w", ZIP_DEFLATED) as book:
        book.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:container"><rootfile full-path="OPS/book.opf"/></container>',
        )
        book.writestr(
            "OPS/book.opf",
            '<package xmlns="urn:opf"><manifest><item id="b" href="b.html"/>'
            '<item id="a" href="a%20page.xhtml"/><item id="nav" href="nav.xhtml" properties="nav"/>'
            '<item id="toc" href="toc.ncx"/><item id="list" href="list.html"/>'
            '</manifest><spine toc="toc"><itemref idref="nav"/><itemref idref="list"/>'
            '<itemref idref="a"/><itemref idref="b"/></spine></package>',
        )
        book.writestr(
            "OPS/toc.ncx",
            "<ncx><navPoint><navLabel><text>第一章 渡口</text></navLabel>"
            '<content src="a%20page.xhtml#start"/></navPoint></ncx>',
        )
        book.writestr("OPS/list.html", '<p>目 录</p><p><a href="b.html">第二章</a></p>')
        book.writestr("OPS/b.html", "<h2>归途</h2><p>风停了。</p>")
        book.writestr("OPS/a page.xhtml", "<p>第一章</p><p>渡口</p><p>雨落了。</p>")
    before = source.read_bytes()
    code, preview = _http_json(
        base_url, "POST", "/api/studio/projects/import-preview", body={"source_path": str(source)}
    )
    assert code == 200 and preview["total_chapters"] == 2
    code, project = _http_json(
        base_url, "POST", "/api/studio/projects/import", body={"source_path": str(source)}
    )
    assert code == 201 and project["source_stats"]["chapter_titles"] == ["第一章 渡口", "归途"]
    ws = load_workspace(Path(project["workspace_dir"]))
    assert ws.encoding == "utf-8" and ws.source_file.name == "渡口.txt"
    code, view = _http_json(
        base_url,
        "POST",
        f"/api/studio/projects/{project['project_id']}/reingest",
        body={"selected_chapter_indices": [1]},
    )
    assert code == 200 and len(view["full_chapters"]) == 2
    assert ws.source_file.read_text(encoding="utf-8").strip() == "# 归途\n\n风停了。"
    assert source.read_bytes() == before
    source.write_bytes(b"not an epub")
    code, error = _http_json(
        base_url, "POST", "/api/studio/projects/import", body={"source_path": str(source)}
    )
    assert code == 400 and "EPUB" in error["error"] and len(svc.list_projects()) == 1


def test_long_title_import_keeps_title_and_compacts_workspace_name(studio_env) -> None:
    base_url, _svc, _tmp_path, _plugins_dir = studio_env
    titles = ["风雪夜归录" * 15 + ending for ending in ("上卷", "下卷")]
    ids = []
    for title in titles:
        code, project = _http_json(
            base_url,
            "POST",
            "/api/studio/projects/import",
            body={"text_content": PASTE_NOVEL, "title": title},
        )
        assert code == 201 and project["title"] == title
        assert len(project["project_id"]) <= 48
        ids.append(project["project_id"])
    assert ids[0] != ids[1]

    code, replaced = _http_json(
        base_url,
        "POST",
        "/api/studio/projects/import",
        body={"text_content": PASTE_NOVEL, "title": titles[0], "overwrite": True},
    )
    assert code == 201 and replaced["project_id"] == ids[0]


def test_dual_mode_import_stepwise_jobs_and_standalone_export(studio_env) -> None:
    base_url, svc, tmp_path, plugins_dir = studio_env
    _http_json(base_url, "PUT", "/api/studio/settings", body={"allow_remote": True})

    # 1. 纯文本粘贴导入 + chapter_mode="single"（不拆章）
    code, pasted = _http_json(
        base_url,
        "POST",
        "/api/studio/projects/import",
        body={
            "text_content": PASTE_NOVEL,
            "title": "林教头风雪山神庙",
            "chapter_mode": "single",
            "sentence_max_chars": 60,
            "pov_hint": "third_person",
        },
    )
    assert code == 201
    assert pasted["phase"] == "imported"
    assert pasted["source_stats"]["chapters"] == 1
    assert pasted["source_stats"]["quotes"] >= 2
    pid = pasted["project_id"]

    # 2. 本地文件导入 + 自定义章回正则 chapter_mode="custom"
    custom_file = tmp_path / "custom_chaps.txt"
    custom_file.write_text(
        "【卷一】初入江湖\n\n少年背剑下山。\n\n【卷二】客栈逢雨\n\n掌柜点灯迎客。\n",
        encoding="utf-8",
    )
    code, from_file = _http_json(
        base_url,
        "POST",
        "/api/studio/projects/import",
        body={
            "source_path": str(custom_file),
            "chapter_mode": "custom",
            "custom_chapter_patterns": [r"^【卷[一二]】"],
        },
    )
    assert code == 201 and from_file["source_stats"]["chapters"] == 2

    # 3. 分步任务 1：只跑 S1-S2 提取人物，不触发 S3-S9
    code, job1 = _http_json(
        base_url,
        "POST",
        f"/api/studio/projects/{pid}/jobs",
        body={"kind": "extract_characters", "offline": True},
    )
    assert code == 202
    done1 = svc.jobs.wait(job1["job_id"], timeout=15.0)
    assert done1 is not None and done1.status == "succeeded" and done1.progress == 1.0

    code, proj_mid = _http_json(base_url, "GET", f"/api/studio/projects/{pid}")
    assert code == 200
    assert proj_mid["phase"] == "characters_ready"
    assert proj_mid["playable"] is False
    preview_path = f"/api/studio/projects/{pid}/web-preview"
    assert _http_json(base_url, "POST", preview_path, body={})[0] == 400

    # 在尚未跑 S3 的阶段直接新增角色补丁，验证秒级重算 S2 且不误跑 S3-S9
    code, add_char = _http_json(
        base_url,
        "POST",
        f"/api/studio/projects/{pid}/overrides",
        body={
            "op": "add_character",
            "value": {"display_name": "林冲", "aliases": ["林教头"]},
        },
    )
    assert code == 200, add_char
    assert add_char["project"]["phase"] == "characters_ready"
    code, ents = _http_json(base_url, "GET", f"/api/studio/projects/{pid}/entities")
    assert code == 200
    names = [c["display_name"] for c in ents["effective"]["characters"]]
    assert "林冲" in names

    # 4. 分步任务 2：继续运行 S3-S9 生成完整舞台故事包
    code, job2 = _http_json(
        base_url,
        "POST",
        f"/api/studio/projects/{pid}/jobs",
        body={"kind": "build_story", "offline": True},
    )
    assert code == 202
    done2 = svc.jobs.wait(job2["job_id"], timeout=20.0)
    assert done2 is not None and done2.status == "succeeded"

    code, proj_done = _http_json(base_url, "GET", f"/api/studio/projects/{pid}")
    assert code == 200 and proj_done["phase"] == "story_ready" and proj_done["playable"] is True

    # 5. 三级皮肤/插件扫描：放行合法 PNG 皮肤包，拦截含 .gd 脚本的恶意包
    good_theme = plugins_dir / "themes" / "xuanzhi_scroll"
    (good_theme / "ui").mkdir(parents=True, exist_ok=True)
    (good_theme / "ui" / "box.png").write_bytes(b"\x89PNG\r\n\x1a\nfakepng")
    (good_theme / "theme.json").write_text(
        json.dumps(
            {
                "id": "xuanzhi_scroll",
                "name": "宣纸卷轴",
                "scope": "stage",
                "colors": {"dialogue_bg": "#F5EFE0E6"},
                "assets": {"dialogue_box": "ui/box.png"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    bad_theme = plugins_dir / "themes" / "evil_code"
    bad_theme.mkdir(parents=True, exist_ok=True)
    (bad_theme / "hack.gd").write_text("extends Node\n", encoding="utf-8")
    (bad_theme / "theme.json").write_text(
        json.dumps(
            {"id": "evil_code", "name": "Evil", "assets": {"hook": "hack.gd"}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    code, plug_scan = _http_json(base_url, "GET", "/api/studio/plugins")
    assert code == 200
    by_id = {t["id"]: t for t in plug_scan["themes"]}
    assert by_id["default_ink_dark"]["valid"] is True
    assert by_id["xuanzhi_scroll"]["valid"] is True
    assert by_id["evil_code"]["valid"] is False

    # 6. 配置模拟客户端壳并一键导出独立作品目录（重命名 .exe/.pck + 内嵌舞台皮肤的 game.storypack）
    fake_shell_dir = tmp_path / "shell"
    fake_shell_dir.mkdir(parents=True, exist_ok=True)
    fake_exe = fake_shell_dir / "Novel2StagePlayer.exe"
    fake_pck = fake_shell_dir / "Novel2StagePlayer.pck"
    fake_exe.write_bytes(b"MZ-MOCK-GODOT-SHELL")
    fake_pck.write_bytes(b"GDPC-MOCK-PCK")
    _http_json(
        base_url,
        "PUT",
        "/api/studio/settings",
        body={"player_executable": str(fake_exe)},
    )

    export_out = tmp_path / "dist_game"
    code, exp_res = _http_json(
        base_url,
        "POST",
        f"/api/studio/projects/{pid}/export",
        body={"out_dir": str(export_out), "theme_id": "xuanzhi_scroll"},
    )
    assert code == 200
    assert exp_res["bundled_theme"] == "xuanzhi_scroll"
    assert (export_out / "game.storypack").is_file()
    web = Path(exp_res["web_path"])
    assert b"const staticPlayer = true;" in (web / "index.html").read_bytes()
    assert json.loads((web / "package.json").read_bytes())["scenes"]
    assert (web / "assets/ui_theme/xuanzhi_scroll/ui/box.png").is_file()
    assert not (web / "provenance").exists()
    assert (export_out / "林教头风雪山神庙.exe").is_file()
    assert (export_out / "林教头风雪山神庙.pck").is_file()

    # 导出后的 game.storypack 必须通过 strict 完整性校验且包含封入的皮肤扩展
    val_report = validate_package(export_out / "game.storypack", strict=True)
    assert val_report.ok, [i.model_dump() for i in val_report.issues]
    loaded_exp = load_package(export_out / "game.storypack")
    ui_ext = loaded_exp.manifest.extensions["ui_theme"]
    assert ui_ext["id"] == "xuanzhi_scroll"
    assert ui_ext["assets"]["dialogue_box"] == "assets/ui_theme/xuanzhi_scroll/ui/box.png"

    code, preview = _http_json(base_url, "POST", preview_path, body={})
    assert code == 200 and preview["url"].startswith("http://127.0.0.1:")
    assert _http_json(base_url, "POST", preview_path, body={})[1] == preview
    with urllib.request.urlopen(preview["url"], timeout=5) as page:
        assert b'<body class="published">' in page.read()
    with urllib.request.urlopen(preview["url"] + "api/package", timeout=5) as package:
        assert json.load(package)["scenes"]

    def publish(*targets: str) -> tuple[int, dict[str, Any]]:
        return _http_json(
            base_url,
            "POST",
            f"/api/studio/projects/{pid}/export",
            body={"out_dir": str(export_out), "targets": targets},
        )

    assert publish()[0] == publish("linux")[0] == 400
    assert _http_json(base_url, "GET", "/api/studio/export-options")[1]["windows"]
    code, both = publish("web", "windows")
    assert code == 200, both
    assert both["storypack_path"] is None
    dual = Path(both["web_path"])
    assert (dual / "play.html").is_file()
    assert "./windows.zip" in (dual / "index.html").read_text(encoding="utf-8")
    with ZipFile(dual / "windows.zip") as bundle:
        assert set(bundle.namelist()) == {
            "game.storypack",
            "hashes.json",
            "林教头风雪山神庙.exe",
            "林教头风雪山神庙.pck",
        }
        assert bundle.read(Path(both["executable_path"]).name) == fake_exe.read_bytes()
    code, desktop = publish("windows", "storypack")
    assert code == 200 and desktop["web_path"] is None
    assert Path(desktop["storypack_path"]).is_file()
    assert Path(desktop["executable_path"]).with_name("game.storypack").is_file()
    for custom, expected in [
        ("NUL.exe", "_NUL.exe"),
        ("CON.试读", "_CON.试读.exe"),
        ("初稿: 试播?*/.EXE", "初稿_ 试播_.exe"),
        ("...", "story.exe"),
        ("长" * 270, "长" * 64 + ".exe"),
    ]:
        code, release = _http_json(
            base_url,
            "POST",
            f"/api/studio/projects/{pid}/export",
            body={"out_dir": str(export_out), "targets": ["windows"], "executable_name": custom},
        )
        assert code == 200, release
        exe = Path(release["executable_path"])
        assert exe.name == expected and exe.read_bytes() == fake_exe.read_bytes()
        assert exe.with_suffix(".pck").is_file()
    fake_exe.unlink()
    assert not _http_json(base_url, "GET", "/api/studio/export-options")[1]["windows"]
    assert publish("windows")[0] == 400
    code, online = publish("web")
    assert code == 200 and online["executable_path"] is None
    single = Path(online["web_path"])
    assert single != dual and single.is_dir() and (dual / "windows.zip").is_file()
    page_html = (single / "index.html").read_text(encoding="utf-8")
    assert "./play.html" in page_html and "windows.zip" not in page_html
    assert not list(single.parent.rglob("*.storypack"))
    assert not list(single.parent.rglob("*.exe"))


def test_selected_chapter_export_keeps_unselected_text_local(studio_env) -> None:
    base, svc, tmp, _ = studio_env
    marker = "NOT-FOR-PLAYERS-0237"
    text = f"第一章 早班船\n青禾说道：“船要开了。”\n第二章 木箱\n她看见编号{marker}。"
    code, project = _http_json(
        base, "POST", "/api/studio/projects/import", body={"title": "试读", "text_content": text}
    )
    assert code == 201
    pid = project["project_id"]
    job = svc.generate_chapters(pid, [0], cumulative=True, offline=True)
    assert svc.jobs.wait(job.job_id, timeout=30).status == "succeeded"
    build = load_workspace(svc._project_dir(pid)).default_pack_dir
    manuscript = build / "provenance/normalized.txt"
    assert marker in manuscript.read_text("utf-8")
    (build / "assets/unlisted.png").write_text(marker)
    (build / "overrides.json").write_text(marker)
    shell = tmp / "Player.exe"
    shell.write_bytes(b"MZ-test-embedded-GDPC")
    svc.update_settings({"player_executable": str(shell)})
    route = f"/api/studio/projects/{pid}/export"
    parent = tmp / "out"
    body = {"targets": ["windows", "web", "storypack"], "out_dir": str(parent)}
    for rights in (None, "declared"):
        code, _ = _http_json(
            base, "POST", route, body={**body, "public": True, "source_rights": rights}
        )
        assert code == 400 and not list(parent.glob("*"))
    for public in (False, True):
        request = {**body, "public": True, "source_rights": "original"} if public else body
        code, export = _http_json(base, "POST", route, body=request)
        assert code == 200, export
        archive = Path(export["storypack_path"])
        pkg = load_package(archive)
        assert len(pkg.chapters) == 1 and not pkg.embedded_sources and not pkg.runs.runs
        assert pkg.manifest.visibility == ("public" if public else "private")
        assert validate_package(archive, strict=True, public=True).ok == public
        assert (archive.parent / "windows/game.storypack").read_bytes() == archive.read_bytes()
        web = Path(export["web_path"])
        for path in web.rglob("*"):
            if path.is_file() and path.suffix != ".zip":
                assert marker.encode() not in path.read_bytes()
        with ZipFile(web / "windows.zip") as windows:
            exe = Path(export["executable_path"]).name
            assert windows.getinfo(exe).compress_type == ZIP_DEFLATED
            assert windows.read("game.storypack") == archive.read_bytes()
        with ZipFile(archive) as packed:
            assert (web / "licenses/assets.json").read_bytes() == packed.read(
                "licenses/assets.json"
            )
            hashes = json.loads(packed.read("provenance/hashes.json"))["files"]
            assert set(packed.namelist()) == set(hashes) | {"provenance/hashes.json"}
            assert not any(path.startswith("provenance/") for path in hashes)
            for path, digest in hashes.items():
                data = packed.read(path)
                assert hashlib.sha256(data).hexdigest() == digest and marker.encode() not in data
    assert marker in manuscript.read_text("utf-8")
    assert load_package(build).manifest.source_license.spdx == "LicenseRef-Private"
    with ZipFile(archive, "a") as legacy:
        legacy.writestr("provenance/normalized.txt", marker)
    assert any(i.code == "PRIVATE_FILE" for i in validate_package(archive, public=True).issues)


def test_studio_source_view_reingest_evidence_and_snapshot(tmp_path: Path) -> None:
    import time

    server, svc = create_studio_server(tmp_path / "ws", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    tok = svc.token

    try:
        code, proj = _http_json(
            base,
            "POST",
            "/api/studio/projects/import",
            token=tok,
            body={"title": "双章试水测例", "text_content": PASTE_NOVEL},
        )
        assert code == 201
        pid = proj["project_id"]

        code, src_view = _http_json(base, "GET", f"/api/studio/projects/{pid}/source", token=tok)
        assert code == 200
        assert len(src_view["full_chapters"]) == 2
        assert src_view["active_quote_count"] == 2

        code, re_out = _http_json(
            base,
            "POST",
            f"/api/studio/projects/{pid}/reingest",
            token=tok,
            body={
                "chapter_mode": "auto",
                "sentence_max_chars": 80,
                "selected_chapter_indices": [0],
            },
        )
        assert code == 200
        assert len(re_out["active_chapters"]) == 1
        assert len(re_out["full_chapters"]) == 2
        assert re_out["full_chapters"][0]["selected"] is True
        assert re_out["full_chapters"][1]["selected"] is False

        _, job = _http_json(
            base,
            "POST",
            f"/api/studio/projects/{pid}/jobs",
            token=tok,
            body={"kind": "full_build", "offline": True, "force": True},
        )
        jrec: dict[str, Any] = {}
        for _ in range(60):
            _, jrec = _http_json(base, "GET", f"/api/studio/jobs/{job['job_id']}", token=tok)
            if jrec["status"] in ("succeeded", "failed"):
                break
            time.sleep(0.05)
        assert jrec["status"] == "succeeded"

        code, ents = _http_json(base, "GET", f"/api/studio/projects/{pid}/entities", token=tok)
        assert code == 200
        assert "evidence_samples" in ents and "mention_counts" in ents

        code, sc_ov = _http_json(base, "GET", f"/api/studio/projects/{pid}/scenes", token=tok)
        assert code == 200
        assert sc_ov["dag_diagnostics"] is not None
        assert sc_ov["dag_diagnostics"]["ok"] is True
        first_sid = sc_ov["scenes"][0]["scene_id"]

        code, det = _http_json(
            base, "GET", f"/api/studio/projects/{pid}/scenes/{first_sid}", token=tok
        )
        assert code == 200
        seg0 = det["segments"][0]["segment_id"]

        code, snap = _http_json(
            base,
            "GET",
            f"/api/studio/projects/{pid}/scenes/{first_sid}/snapshot?segment_id={seg0}",
            token=tok,
        )
        assert code == 200
        assert snap["scene_id"] == first_sid
        assert "stage" in snap and "on_stage" in snap["stage"]
    finally:
        server.shutdown()
        server.server_close()
        svc.close()


def test_studio_tool_plugin_execution_and_full_registry(tmp_path: Path) -> None:
    import time

    repo_plugins = Path("plugins").resolve()
    server, svc = create_studio_server(tmp_path / "ws", port=0, plugins_dir=repo_plugins)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    tok = svc.token

    try:
        code, plugs = _http_json(base, "GET", "/api/studio/plugins", token=tok)
        assert code == 200
        assert [fx["id"] for fx in plugs["fx_packs"]] == ["n2s_stage_fx", "cloud_moods"]
        assert any(ad["id"] == "bond_tracker" for ad in plugs["addons"])
        assert any(tl["id"] == "voice_pack_scaffold" for tl in plugs["studio_tools"])
        assert any(md["id"] == "fengxue_he_mod" for md in plugs["mods"])

        _, proj = _http_json(
            base,
            "POST",
            "/api/studio/projects/import",
            token=tok,
            body={"title": "工具插件测例", "text_content": PASTE_NOVEL},
        )
        pid = proj["project_id"]

        _, bjob = _http_json(
            base,
            "POST",
            f"/api/studio/projects/{pid}/jobs",
            token=tok,
            body={"kind": "full_build", "offline": True, "force": True},
        )
        for _ in range(60):
            _, jr = _http_json(base, "GET", f"/api/studio/jobs/{bjob['job_id']}", token=tok)
            if jr["status"] in ("succeeded", "failed"):
                break
            time.sleep(0.05)
        assert jr["status"] == "succeeded"

        code, tjob = _http_json(
            base,
            "POST",
            f"/api/studio/projects/{pid}/jobs",
            token=tok,
            body={
                "kind": "run_tool",
                "tool_id": "voice_pack_scaffold",
                "tool_params": {"generate_synth_preview": True, "max_preview_lines": 5},
            },
        )
        assert code == 202
        trec: dict[str, Any] = {}
        for _ in range(60):
            _, trec = _http_json(base, "GET", f"/api/studio/jobs/{tjob['job_id']}", token=tok)
            if trec["status"] in ("succeeded", "failed"):
                break
            time.sleep(0.05)
        assert trec["status"] == "succeeded", trec.get("error")
        tool_res = trec["summary"]["tool_result"]
        assert Path(tool_res["csv_path"]).is_file()
        assert Path(tool_res["preview_mod_dir"]).joinpath("mod.json").is_file()
    finally:
        server.shutdown()
        server.server_close()
        svc.close()
