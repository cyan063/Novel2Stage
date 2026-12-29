from pathlib import Path

import pytest

from n2s.core.loader import load_package
from n2s.core.models import ChoiceBlock, ChoiceOption, DialogueBlock
from n2s.core.models_internal import (
    DirectedChoiceIntent,
    EntityCharacter,
    EntityLocation,
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
)
from n2s.core.validate import validate_package
from n2s.ingest import ingest, ingest_text
from n2s.pipeline import runner
from n2s.pipeline.runner import build_workspace, init_workspace, load_workspace
from n2s.stages.det.s8_assemble import assemble_package
from n2s.studio.image_gen import FakeImageBackend
from n2s.studio.image_jobs import GenTarget, generate_targets
from n2s.studio.models import ImportProjectRequest
from n2s.studio.service import StudioService

NOVEL = """第一章 清晨

林舟说道：“第一章的对白。”

第二章 午后

宋雨说道：“第二章的对白。”

第三章 夜色

顾岭说道：“第三章的对白。”
"""


def test_concurrent_character_edit_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "novel.txt"
    source.write_text(NOVEL, encoding="utf-8")
    ws = init_workspace(source, tmp_path / "book.n2s")
    merge = runner.merge_cast
    edited = '{"entries":[{"id":"late","op":"add_character","value":{"display_name":"小江"}}]}'

    def edit_during_merge(*args, **kwargs):
        result = merge(*args, **kwargs)
        ws.overrides_path.write_text(edited, encoding="utf-8")
        return result

    monkeypatch.setattr(runner, "merge_cast", edit_during_merge)
    with pytest.raises(ValueError, match="已保留新修改"):
        build_workspace(ws, to_stage="s2_merge")
    assert ws.overrides_path.read_text(encoding="utf-8") == edited


def test_selection_reuses_loaded_package_and_stages_assets_without_old_scenes(
    tmp_path, monkeypatch
) -> None:
    src = tmp_path / "novel.txt"
    src.write_text(NOVEL, encoding="utf-8")
    ws = init_workspace(src, tmp_path / "novel.n2s", encoding="utf-8")
    digest = ingest(ws.source_file).normalized_sha256

    def select(chapter):
        return runner.build_chapter_selection(ws, [chapter], expected_source_sha256=digest)

    original, report = select("ch_0001")
    assert report.ok
    scenes = ws.default_pack_dir / "story/scenes"
    extra = scenes / "extra.png"
    extra.write_bytes(b"unchanged")
    validated = []
    validate = runner.validate_package

    def record_validation(package, **kwargs):
        validated.append(package)
        assert kwargs["strict"]
        return validate(package, **kwargs)

    monkeypatch.setattr(runner, "validate_package", record_validation)
    reused, report = select("ch_0001")
    assert report.ok and reused.scenes == original.scenes
    assert len(validated) == 1 and validated[0] is reused
    asset = ws.default_pack_dir / original.assets[0].file
    data = asset.read_bytes()
    asset.write_bytes(data + b"changed")
    _, changed = select("ch_0001")
    assert not changed.ok and "ASSET_HASH_MISMATCH" in {i.code for i in changed.issues}
    asset.write_bytes(data)

    def inspect_staging(staged, **kwargs):
        staged_scenes = staged.default_pack_dir / "story/scenes"
        assert not list(staged_scenes.glob("*.json"))
        assert (staged_scenes / extra.name).read_bytes() == extra.read_bytes()
        assert (staged.default_pack_dir / "story/assets.json").is_file()
        raise ValueError("stop before publication")

    monkeypatch.setattr(runner, "build_workspace", inspect_staging)
    with pytest.raises(ValueError, match="stop before publication"):
        select("ch_0002")
    assert load_package(ws.default_pack_dir).scenes == original.scenes


def test_chapter_selection_only_publishes_valid_map_regions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from n2s.core.exploration_map import load_map_hierarchy, map_hierarchy_path
    from n2s.core.models_internal import RawLocationCandidate

    extract = runner.extract_entities

    def with_sites(source, **kwargs):
        raw = extract(source, **kwargs)
        raw.locations.extend(
            RawLocationCandidate(name=f"码头{i}", regions=["北岸"], mention_count=1)
            for i in range(14)
        )
        return raw

    monkeypatch.setattr(runner, "extract_entities", with_sites)
    service = StudioService(tmp_path / "workspaces")
    try:
        project = service.import_project(ImportProjectRequest(title="分区", text_content=NOVEL))
        ws = load_workspace(Path(project["workspace_dir"]))

        def generate():
            job = service.generate_chapters(
                project["project_id"], [0], cumulative=True, offline=True
            )
            return service.jobs.wait(job.job_id, timeout=30)

        validate = runner.validate_package
        with monkeypatch.context() as failed:
            failed.setattr(
                runner,
                "validate_package",
                lambda *a, **kw: validate(*a, **kw).model_copy(update={"ok": False}),
            )
            assert generate().status == "failed"
        assert not map_hierarchy_path(ws.root).exists()
        result = generate()
        assert result.status == "succeeded", result.error
        region = load_map_hierarchy(ws.root).areas[1]
        package = load_package(ws.default_pack_dir)
        area = package.manifest.extensions["exploration_map"]["areas"][region.id]
        assert area["name"] == "北岸" and len(area["location_ids"]) == 14
    finally:
        service.close()


def test_chapter_selection_backfills_and_reports_new_visual_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = StudioService(tmp_path / "workspaces")
    fake = FakeImageBackend()
    service.set_image_backend_factory(lambda _config: fake)
    text = NOVEL.replace("宋雨说道：", "林舟怒道：‘住手！’\n\n宋雨说道：").replace(
        "‘住手！’", "“住手！”"
    )
    # 本用例检查需要定妆的角色。只说一句的临时角色默认不产生素材缺口。
    for name in ("林舟", "宋雨", "顾岭"):
        text = text.replace(f"{name}说道：", f"{name}说：“等一等。”\n\n{name}说道：")
    project = service.import_project(ImportProjectRequest(title="选章作品", text_content=text))
    pid = project["project_id"]
    ws = load_workspace(Path(project["workspace_dir"]))
    s1_inputs: list[list[str]] = []
    extract = runner.extract_entities

    def capture(source, **kwargs):
        s1_inputs.append([chapter.id for chapter in source.chapters])
        return extract(source, **kwargs)

    monkeypatch.setattr(runner, "extract_entities", capture)

    def generate(indices: list[int]):
        job = service.generate_chapters(pid, indices, cumulative=True, offline=True)
        result = service.jobs.wait(job.job_id, timeout=30)
        assert result is not None
        return result

    try:
        first = generate([2, 0])
        assert first.status == "succeeded", first.error
        before = load_package(ws.default_pack_dir)
        assert len(first.summary["visual_gaps"]["masters"]) == 2
        assert first.summary["visual_gaps"]["expressions"] == []
        assert service.get_chapters(pid)["skipped_ranges"] == [{"first": 2, "last": 2}]
        assert service.estimate_chapters(pid, [0, 1], cumulative=True)["chapter_indices"] == [1]
        first_scene, third_scene = (chapter.scene_ids[0] for chapter in before.chapters)
        lin = next(
            character.id for character in before.characters if character.display_name == "林舟"
        )

        assert generate_targets(ws.root, fake, [GenTarget(lin, "neutral")]).generated
        location = service.get_media(pid)["backgrounds"][0]["location"]
        background = service.make_background_candidates(pid, location, count=1)
        candidate = service.jobs.wait(background.job_id, timeout=30)
        assert candidate is not None and candidate.status == "succeeded", candidate
        service.adopt_background(pid, location, candidate.summary["candidates"][0]["id"])
        apply = service.rebuild_assets(pid)
        assert service.jobs.wait(apply.job_id, timeout=30).summary["validation_ok"]
        retained = {
            asset.id: asset.sha256
            for asset in load_package(ws.default_pack_dir).assets
            if asset.kind in ("portrait", "background") and asset.resolver == "local_library"
        }
        assert retained[f"ch.{lin}.neutral"]
        assert service.get_assets(pid)["visual_gaps"]["backgrounds"] == []

        with monkeypatch.context() as rejected:
            validate = runner.validate_package

            def fail_validation(*args, **kwargs):
                return validate(*args, **kwargs).model_copy(update={"ok": False})

            rejected.setattr(runner, "validate_package", fail_validation)
            assert generate([1]).status == "failed"
        assert [chapter.id for chapter in load_package(ws.default_pack_dir).chapters] == [
            "ch_0001",
            "ch_0003",
        ]

        appended = generate([0, 1])
        assert appended.status == "succeeded", appended.error
        assert s1_inputs == [["ch_0001", "ch_0003"], ["ch_0002"], ["ch_0002"]]
        after = load_package(ws.default_pack_dir)
        assert after.manifest.package_id == before.manifest.package_id
        assert [chapter.id for chapter in after.chapters] == ["ch_0001", "ch_0002", "ch_0003"]
        assert after.chapters[0].scene_ids[0] == first_scene
        assert after.chapters[2].scene_ids[0] == third_scene
        assert after.scenes[first_scene].next[0].to == after.chapters[1].scene_ids[0]
        assert service.get_chapters(pid)["skipped_ranges"] == []
        assert {
            asset.id: asset.sha256 for asset in after.assets if asset.id in retained
        } == retained
        assert [
            row["character_name"] for row in appended.summary["new_visual_gaps"]["masters"]
        ] == ["宋雨"]
        assert [
            (row["character"], row["expression"])
            for row in appended.summary["new_visual_gaps"]["expressions"]
        ] == [(lin, "angry")]
        assert appended.summary["new_visual_gaps"]["backgrounds"] == []
        assert {
            row["scene_id"] for row in service.get_project_scenes_overview(pid)["scenes"]
        } == set(after.scenes)

        assert generate_targets(ws.root, fake, [GenTarget(lin, "angry")]).generated
        apply = service.rebuild_assets(pid)
        assert service.jobs.wait(apply.job_id, timeout=30).summary["validation_ok"]
        assert service.get_assets(pid)["visual_gaps"]["expressions"] == []
    finally:
        service.close()


def test_chapter_selection_reuses_a_compatible_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = StudioService(tmp_path / "workspaces")
    try:
        project = service.import_project(
            ImportProjectRequest(title="试玩转作品", text_content=NOVEL)
        )
        pid = project["project_id"]
        preview = service.generate_chapters(pid, [0, 1], offline=True)
        assert service.jobs.wait(preview.job_id, timeout=30).status == "succeeded"
        extract = runner.extract_entities

        def only_new(source, **kwargs):
            assert [chapter.id for chapter in source.chapters] == ["ch_0003"]
            return extract(source, **kwargs)

        monkeypatch.setattr(runner, "extract_entities", only_new)
        build = service.generate_chapters(pid, [0, 1, 2], cumulative=True, offline=True)
        final = service.jobs.wait(build.job_id, timeout=30)
        assert final is not None and final.status == "succeeded", final
        pack = load_package(Path(final.summary["pack_dir"]))
        assert [chapter.id for chapter in pack.chapters] == ["ch_0001", "ch_0002", "ch_0003"]
        assert all(row["in_project"] for row in service.get_chapters(pid)["chapters"])
    finally:
        service.close()


def test_assets_reuse_existing_preview_with_long_workspace_and_source_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_root = tmp_path / ("works-" + "w" * max(1, 158 - len(str(tmp_path))))
    ws_dir = ws_root / ("existing-workspace-title-" + "n" * 22 + ".n2s")
    source = tmp_path / ("t" * max(14, 205 - len(str(ws_dir))) + ".txt")
    source.write_text(NOVEL, encoding="utf-8")
    ws = init_workspace(source, ws_dir, title="长文件名试玩")
    service = StudioService(ws_root)
    try:
        preview = service.generate_chapters(ws_dir.stem, [0, 1], offline=True)
        assert service.jobs.wait(preview.job_id, timeout=30).status == "succeeded"
        assets = service.get_assets(ws_dir.stem, include_preview=True)
        assert not assets["pack_ready"] and assets["preview_indices"] == [0, 1]
        assert assets["items"] == []

        def must_reuse(*_args, **_kwargs):
            raise AssertionError("Reusing a preview must not extract or re-plan chapters")

        monkeypatch.setattr(runner, "extract_entities", must_reuse)
        monkeypatch.setattr(runner, "plan_scenes", must_reuse)
        promote = service.generate_chapters(
            ws_dir.stem, assets["preview_indices"], cumulative=True, reuse_preview_only=True
        )
        done = service.jobs.wait(promote.job_id, timeout=30)
        assert done is not None and done.status == "succeeded", done
        assert ws.default_pack_dir.name == "story.storypack"
        assert (ws.chapter_preview_dir(["ch_0001", "ch_0002"]) / "manifest.json").is_file()
        assert service.get_assets(ws_dir.stem, include_preview=True)["pack_ready"]
        assert service.get_portraits(ws_dir.stem)["characters"]
        assert service.get_media(ws_dir.stem)["backgrounds"]
    finally:
        service.close()


def test_regenerate_chapter_in_existing_full_package_keeps_other_scenes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "novel.txt"
    source.write_text(NOVEL, encoding="utf-8")
    ws = init_workspace(source, tmp_path / "novel.n2s")
    before, report = build_workspace(ws)
    assert before is not None and report is not None and report.ok

    doc = ingest(ws.source_file)
    target = doc.chapters[1]
    target_segments = {seg.id for seg in doc.segments if seg.paragraph_id in target.paragraph_ids}
    original_annotate = runner.annotate_segments
    calls = []

    def capture(*args, **kwargs):
        calls.append(kwargs["only_segment_ids"])
        return original_annotate(*args, **kwargs)

    monkeypatch.setattr(runner, "annotate_segments", capture)
    after, report = runner.build_chapter_selection(
        ws, [target.id], expected_source_sha256=doc.normalized_sha256, force=True
    )
    assert after is not None and report is not None and report.ok
    assert calls == [target_segments]
    assert after.manifest.package_id == before.manifest.package_id
    assert after.chapters == before.chapters
    assert {sc.id: sc for sc in after.scenes.values() if sc.chapter_id != target.id} == {
        sc.id: sc for sc in before.scenes.values() if sc.chapter_id != target.id
    }


def test_preview_keeps_full_source_anchors_and_release(tmp_path: Path) -> None:
    source = tmp_path / "book.txt"
    source.write_text(NOVEL, encoding="utf-8")
    ws = init_workspace(source, tmp_path / "book.n2s")
    full_source = ingest(ws.source_file)
    selected = full_source.chapters[1]
    expected_segments = {
        seg.id: seg for seg in full_source.segments if seg.paragraph_id in selected.paragraph_ids
    }
    release, release_report = build_workspace(ws)
    assert release is not None and release_report is not None and release_report.ok
    full_artifact = (ws.artifacts_dir / "00_source.json").read_bytes()
    release_manifest = (ws.default_pack_dir / "manifest.json").read_bytes()
    overrides = ws.overrides_path.read_bytes()

    preview, report = build_workspace(ws, chapter_ids=[selected.id])

    assert preview is not None and report is not None and report.ok
    assert [chapter.id for chapter in preview.chapters] == [selected.id]
    assert preview.manifest.package_id != release.manifest.package_id
    assert preview.sources.sources[0].normalized_sha256 == full_source.normalized_sha256
    refs = [
        ref
        for scene in preview.scenes.values()
        for block in scene.blocks
        for ref in getattr(block, "source_refs", [])
    ]
    assert refs
    for ref in refs:
        source_segment = expected_segments[ref.segment]
        assert source_segment.char_start <= ref.char_start < ref.char_end <= source_segment.char_end
    assert ws.source_file.read_bytes() == source.read_bytes()
    assert (ws.artifacts_dir / "00_source.json").read_bytes() == full_artifact
    assert (ws.default_pack_dir / "manifest.json").read_bytes() == release_manifest
    assert ws.overrides_path.read_bytes() == overrides
    raw_annotations = SceneAnnotationsDocument.model_validate_json(
        (ws.chapter_preview_artifacts([selected.id]) / "40_annotations.raw.json").read_text(
            encoding="utf-8"
        )
    )
    assert {ann.segment_id for ann in raw_annotations.annotations} == set(expected_segments)

    with pytest.raises(ValueError, match="consecutive chapters"):
        build_workspace(ws, chapter_ids=[full_source.chapters[0].id, full_source.chapters[2].id])


def test_studio_builds_separate_playable_previews_for_nonadjacent_chapters(
    tmp_path: Path, monkeypatch
) -> None:
    service = StudioService(tmp_path / "workspaces")
    project = service.import_project(ImportProjectRequest(title="分章试玩", text_content=NOVEL))
    project_id = project["project_id"]
    ws = load_workspace(Path(project["workspace_dir"]))
    original = ws.source_file.read_bytes()

    starts = []
    extract = runner.extract_entities

    def observe(doc, **kwargs):
        starts.append(service.jobs.active_job_for_project(project_id).progress)
        return extract(doc, **kwargs)

    monkeypatch.setattr(runner, "extract_entities", observe)
    job = service.generate_chapters(project_id, [0, 2], offline=True)
    final = service.jobs.wait(job.job_id, timeout=60.0)

    assert final is not None and final.status == "succeeded", final
    assert 0 < starts[0] < 0.5 < starts[1] < 1
    monkeypatch.setattr(runner, "extract_entities", extract)
    rows = service.get_chapters(project_id)["chapters"]
    assert rows[0]["pack_dir"] != rows[2]["pack_dir"]
    assert "pack_dir" not in rows[1]
    assert "独立舞台" in rows[2]["preview_notice"]
    for row in (rows[0], rows[2]):
        pkg = load_package(Path(row["pack_dir"]))
        assert [chapter.id for chapter in pkg.chapters] == [row["id"]]
        assert row["scene_id"] == pkg.manifest.entry_scene
    assert not ws.default_pack_dir.exists()
    assert ws.source_file.read_bytes() == original
    assert len(service.get_project_source_view(project_id)["active_chapters"]) == 3

    project_entities = service.get_project_entities(project_id)
    assert not project_entities["ready"] and project_entities["effective"]["characters"] == []
    workshop = service.get_workshop_entities(project_id)
    first, third = workshop["preview_scopes"]
    assert [first["label"], third["label"]] == ["第 1 章试玩", "第 3 章试玩"]
    assert workshop["preview_scope"] == first["id"]
    assert not workshop["has_project_entities"]
    assert any(c["display_name"] == "林舟" for c in workshop["effective"]["characters"])
    picked = service.get_workshop_entities(project_id, third["id"])
    assert picked["preview_scope"] == third["id"]
    assert any(c["display_name"] == "顾岭" for c in picked["effective"]["characters"])
    assert not any(c["display_name"] == "林舟" for c in picked["effective"]["characters"])
    assert not (ws.artifacts_dir / "20_entities.json").exists()

    build_workspace(ws, to_stage="s2_merge")
    workshop = service.get_workshop_entities(project_id)
    assert workshop["has_project_entities"] and workshop["preview_scope"] == ""
    assert workshop["effective"] == service.get_project_entities(project_id)["effective"]
    assert (
        service.get_workshop_entities(project_id, third["id"])["effective"] == picked["effective"]
    )


def test_shorter_preview_replaces_play_targets_only_for_selected_chapters(tmp_path: Path) -> None:
    service = StudioService(tmp_path / "workspaces")
    project = service.import_project(ImportProjectRequest(title="缩短试玩", text_content=NOVEL))
    project_id = project["project_id"]

    for indices in ([0, 1, 2], [0, 1]):
        job = service.generate_chapters(project_id, indices, offline=True)
        final = service.jobs.wait(job.job_id, timeout=60.0)
        assert final is not None and final.status == "succeeded", final

    first, second, third = service.get_chapters(project_id)["chapters"]
    assert first["pack_dir"] == second["pack_dir"] != third["pack_dir"]
    assert [row["preview_end_chapter"] for row in (first, second, third)] == [2, 2, 3]
    shortened = load_package(Path(first["pack_dir"]))
    assert [chapter.id for chapter in shortened.chapters] == [first["id"], second["id"]]
    assert shortened.manifest.entry_scene == first["scene_id"]
    assert shortened.scenes[first["scene_id"]].next[0].to == second["scene_id"]
    assert not shortened.scenes[second["scene_id"]].next


def test_preview_omits_only_options_that_jump_outside_the_selection(tmp_path: Path) -> None:
    document = ingest_text(NOVEL)
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=chapter.paragraph_ids[0],
                chapter_id=chapter.id,
                title=chapter.title,
                location_id="loc_book",
                start_paragraph=chapter.paragraph_ids[0],
                end_paragraph=chapter.paragraph_ids[-1],
            )
            for chapter in document.chapters
        ]
    )
    entities = EntityTable(
        characters=[EntityCharacter(id="char_unknown", display_name="？？？")],
        locations=[EntityLocation(id="loc_book", display_name="书中场景")],
    )
    first_line = next(segment for segment in document.segments if segment.kind == "quote")
    outside = ChoiceOption(id="opt_outside", text="直接跳到第三章", to="sc_0003")
    direction = SceneDirectionDocument(
        scenes=[
            SceneDirection(
                scene_key=plans.scenes[0].scene_key,
                choices=[
                    DirectedChoiceIntent(
                        id="choice_keep_available",
                        at_segment=first_line.id,
                        options=[
                            outside,
                            ChoiceOption(id="opt_inside", text="继续到第二章", to="sc_0002"),
                        ],
                    ),
                    DirectedChoiceIntent(
                        id="choice_keep_source_text",
                        at_segment=first_line.id,
                        replace_segment=True,
                        options=[outside],
                    ),
                ],
            )
        ]
    )
    issues = []

    preview = assemble_package(
        document,
        entities,
        plans,
        SceneAnnotationsDocument(),
        tmp_path / "preview",
        chapter_ids={chapter.id for chapter in document.chapters[:2]},
        direction_doc=direction,
        issues=issues,
    )

    blocks = preview.scenes["sc_0001"].blocks
    assert any(
        isinstance(block, DialogueBlock) and block.text == first_line.text for block in blocks
    )
    choice = next(block for block in blocks if isinstance(block, ChoiceBlock))
    assert [option.to for option in choice.options] == ["sc_0002"]
    assert sum(issue.code == "PREVIEW_CHOICE_OUTSIDE_SCOPE" for issue in issues) == 2
    assert validate_package(preview, strict=True).ok
