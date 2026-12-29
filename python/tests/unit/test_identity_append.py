"""Chapter selection must retain the same identity and reveal point as a full build."""

import json
from types import SimpleNamespace

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.models import CommandBlock, DialogueBlock, OverrideEntry, OverridesFile
from n2s.core.validate import validate_package
from n2s.ingest import ingest
from n2s.pipeline import runner
from n2s.stages.ai.s1_entities import extract_entities
from n2s.stages.ai.s2_merge import merge_entities


@pytest.mark.parametrize("failures", [1, 5])
def test_chapter_commit_keeps_overrides_and_package_in_sync(tmp_path, monkeypatch, failures):
    from n2s.core import io

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    edits, package = tmp_path / "overrides.json", tmp_path / "release.storypack"
    new_edits, new_package = scratch / edits.name, scratch / package.name
    for file, directory, version in ((edits, package, 1), (new_edits, new_package, 2)):
        atomic_write_json(file, {"version": version})
        atomic_write_json(directory / "manifest.json", {"version": version})
    replace = io.os.replace
    calls = []

    def busy(source, target):
        if source == package and len(calls) < failures:
            calls.append(target)
            error = PermissionError("busy")
            error.winerror = 32
            raise error
        replace(source, target)

    monkeypatch.setattr(io.os, "replace", busy)
    monkeypatch.setattr(io.time, "sleep", lambda _: None)
    paths = [(new_edits, edits), (new_package, package)]
    if failures == 1:
        runner._commit_build(scratch, paths)
        expected = 2
    else:
        with pytest.raises(PermissionError):
            runner._commit_build(scratch, paths)
        expected = 1
    assert len(calls) == failures
    for path in (edits, package / "manifest.json"):
        assert json.loads(path.read_bytes()) == {"version": expected}


@pytest.mark.parametrize("manual", ["auto", "manual", "reversed"])
def test_cross_chapter_identity_preserves_early_name_and_raw_turns(tmp_path, monkeypatch, manual):
    source = tmp_path / "serial.txt"
    first = "北辰的登记名为苏亦安。"
    second = "苏亦安的工作代号是北辰。"
    source.write_text(
        f"第一章 登记\n北辰说：“材料收到了。”\n{first}\n"
        f"第二章 交接\n{second}\n苏亦安说：“可以移交了。”",
        encoding="utf-8",
    )
    extracted = []
    reviewed = []

    class Model:
        def complete(self, prompt, output_model, **kwargs):
            assert (first in prompt.user) != (second in prompt.user)
            name, alias = ("北辰", "苏亦安") if first in prompt.user else ("苏亦安", "北辰")
            extracted.append(name)
            return SimpleNamespace(
                parsed=output_model(characters=[{"name": name, "aliases": [alias]}])
            )

        def complete_structured(self, *, stage, prompt, output_model):
            assert stage == "s2_merge"
            reviewed.append(prompt.user)
            return SimpleNamespace(
                value=output_model(
                    same_entity=manual != "manual",
                    canonical_name="北辰" if manual == "reversed" else "苏亦安",
                    confidence=0.99,
                    first_named_quote=None,
                )
            )

    def extract(doc, llm, **options):
        return extract_entities(doc, llm=Model(), **options)

    def merge(raw, doc, *, llm, **options):
        return merge_entities(raw, doc, llm=Model(), **options)

    monkeypatch.setattr(runner, "extract_entities", extract)
    monkeypatch.setattr(runner, "merge_entities", merge)

    def build(ws, chapter=None):
        if chapter:
            package, report = runner.build_chapter_selection(
                ws, [chapter], expected_source_sha256=ingest(ws.source_file).normalized_sha256
            )
        else:
            package, report = runner.build_workspace(ws)
        assert report.ok and validate_package(package.root, strict=True).ok
        return package

    def dialogue(package):
        return [
            (block.speaker, block.display_name_override)
            for scene in package.scenes.values()
            for block in scene.blocks
            if isinstance(block, DialogueBlock)
        ]

    def finish(ws, chapter=None):
        package = build(ws, chapter)
        if manual != "auto":
            turns = dialogue(package)
            assert (turns[0][0] == turns[1][0]) == (manual == "reversed")
            ids = json.loads((ws.artifacts_dir / "20_entities.json").read_bytes())["id_registry"]
            edit = OverrideEntry(
                id="review", op="merge_characters", target=ids["苏亦安"], sources=[ids["北辰"]]
            )
            atomic_write_json(ws.overrides_path, OverridesFile(entries=[edit]))
            raw_path = ws.artifacts_dir / "40_annotations.raw.json"
            raw = raw_path.read_bytes()
            package = build(ws, chapter)
            assert raw_path.read_bytes() == raw
        table = json.loads((ws.artifacts_dir / "20_entities.json").read_bytes())
        owner = table["id_registry"]["苏亦安"]
        assert table["id_redirects"][table["id_registry"]["北辰"]] == owner
        assert dialogue(package) == [(owner, "北辰"), (owner, None)]
        person = next(c for c in package.characters if c.id == owner)
        assert person.first_named_segment_id == "p_000003.s01"
        assert person.extensions["n2s.profiles"][0]["through"] == person.first_named_segment_id
        entrance = next(
            block
            for block in package.scenes[package.manifest.entry_scene].blocks
            if isinstance(block, CommandBlock)
            and block.command == "show"
            and block.character == owner
        )
        assert entrance.extensions["n2s.anonymous"] and entrance.variant is None
        return owner

    whole = runner.init_workspace(source, tmp_path / "whole.n2s", encoding="utf-8")
    expected = finish(whole)
    serial = runner.init_workspace(source, tmp_path / "serial.n2s", encoding="utf-8")
    assert len(dialogue(build(serial, "ch_0001"))) == 1
    raw = serial.artifacts_dir / "40_annotations.raw.json"
    prior = json.loads(raw.read_bytes())["annotations"]
    assert finish(serial, "ch_0002") == expected
    assert json.loads(raw.read_bytes())["annotations"][: len(prior)] == prior
    assert extracted == ["北辰", "苏亦安"] * 2
    assert len(reviewed) == 2 and all(first in text and second in text for text in reviewed)
