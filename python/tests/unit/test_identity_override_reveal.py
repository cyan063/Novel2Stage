from pathlib import Path

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.models import (
    CommandBlock,
    DialogueBlock,
    OverrideAnchor,
    OverrideEntry,
    OverridesFile,
)
from n2s.core.models_internal import (
    EntityCharacter,
    EntityLocation,
    EntityTable,
    MergeDecision,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.ingest import ingest_text
from n2s.pipeline import apply_entity_overrides, init_workspace, load_workspace
from n2s.review import ReviewService
from n2s.stages.ai.s4_speakers import rebind_confirmed_speakers
from n2s.stages.det.s8_assemble import assemble_package
from n2s.studio.models import ImportProjectRequest
from n2s.studio.service import StudioService


def _pending_merge(name, alias, disclosure):
    doc = ingest_text(f"名单上有{name}。\n{alias}说：“到我了。”\n{disclosure}\n{name}说：“走吧。”")
    people = []
    for cid, label in (("primary", name), ("earlier", alias)):
        first = next(s for s in doc.segments if label in s.text)
        people.append(
            EntityCharacter(
                id=cid,
                display_name=label,
                first_named_paragraph=first.paragraph_id,
                first_named_segment_id=first.id,
            )
        )
    decision = MergeDecision(
        canonical_id="primary",
        canonical_name=name,
        candidate_id="earlier",
        merged_names=[name, alias],
        evidence_paragraphs=[doc.paragraphs[2].id],
        evidence_excerpt=disclosure,
        needs_review=True,
    )
    table = EntityTable(characters=people, merge_decisions=[decision])
    entry = OverrideEntry(id="review", op="merge_characters", target="primary", sources=["earlier"])
    return doc, table, entry


@pytest.mark.parametrize(
    "name, alias, disclosure",
    [
        ("郑原", "牧星", "牧星低声道：“我叫郑原。”"),
        ("穆遥", "长笛手", "长笛手的参赛证上写着穆遥。"),
    ],
)
def test_review_persists_verified_reveal_and_legacy_merge_replays_it(
    tmp_path, name, alias, disclosure
):
    doc, table, entry = _pending_merge(name, alias, disclosure)
    reveal = next(
        s for s in doc.segments if s.paragraph_id == doc.paragraphs[2].id and name in s.text
    )
    old = apply_entity_overrides(table, OverridesFile(entries=[entry]), doc)
    assert old.characters[0].first_named_segment_id == reveal.id
    assert old.characters[0].default_anonymous_label == alias

    source = tmp_path / "source.txt"
    source.write_text(doc.text, encoding="utf-8")
    ws = init_workspace(source, tmp_path / "review.n2s", encoding="utf-8")
    atomic_write_json(ws.artifacts_dir / "00_source.json", doc)
    atomic_write_json(ws.artifacts_dir / "20_entities.json", table)
    ReviewService(ws, auto_init=False).add_override(entry.model_dump(), auto_rebuild=False)
    saved = OverridesFile.model_validate_json(ws.overrides_path.read_bytes())
    anchor = saved.entries[0].anchor
    assert (
        anchor and anchor.segment == reveal.id and anchor.text == reveal.text and anchor.text_sha1
    )
    # An append can replace the raw decisions after review of the effective cast.
    table.merge_decisions.clear()
    result = apply_entity_overrides(table, saved, doc)
    assert result.characters == old.characters
    assert result.id_redirects == {"earlier": "primary"}


@pytest.mark.parametrize("case", ["forged", "ambiguous", "renamed", "explicit"])
def test_review_never_guesses_a_reveal_or_replaces_an_explicit_anchor(case):
    doc, table, entry = _pending_merge("宁远", "船长", "船长说：“我是宁远。”")
    decision = table.merge_decisions[0]
    expected = doc.segments[0]
    if case == "forged":
        decision.evidence_excerpt = "船长叫宁远。"
    elif case == "ambiguous":
        table.merge_decisions.append(decision.model_copy())
    elif case == "renamed":
        table.characters[1].display_name = "副手"
    else:
        expected = doc.segments[-2]
        entry.anchor = OverrideAnchor(segment=expected.id)
    result = apply_entity_overrides(table, OverridesFile(entries=[entry]), doc)
    assert result.characters[0].first_named_segment_id == expected.id
    assert result.id_redirects == {"earlier": "primary"}


@pytest.mark.parametrize(
    "line, prior_label, expected",
    [
        ("船长说：“我叫宁远。”", None, "船长"),
        ("船长说：“我叫宁远。”", "领航员", "领航员"),
        ("船长说：“我叫宁远。”", "宁远", "船长"),
        ("宁远说：“叫我船长。”", None, None),
        ("宁远说：“叫我船长。”", "宁远", None),
        ("宁远说：“叫我船长。”", "领航员", "领航员"),
        ("宁远的职务是船长。", "领航员", "领航员"),
    ],
)
@pytest.mark.parametrize("reversed_merge", [True, False])
def test_same_paragraph_label_requires_an_earlier_segment(
    line, prior_label, expected, reversed_merge
):
    doc = ingest_text(line)
    first = next(s for s in doc.segments if "船长" in s.text)
    reveal = next(s for s in doc.segments if "宁远" in s.text)
    owner = EntityCharacter(
        id="alias",
        display_name="船长",
        first_named_paragraph=first.paragraph_id,
        first_named_segment_id=first.id,
    )
    table = EntityTable(characters=[owner], id_registry={"船长": "alias", "宁远": "primary"})
    if reversed_merge:
        owner.aliases = ["宁远"]
        owner.default_anonymous_label = prior_label
        table.id_redirects["primary"] = "alias"
    else:
        table.characters.append(
            EntityCharacter(
                id="primary",
                display_name="宁远",
                default_anonymous_label=prior_label,
                first_named_paragraph=reveal.paragraph_id,
                first_named_segment_id=reveal.id,
            )
        )
    entry = OverrideEntry(id="edit", op="merge_characters", target="primary", sources=["alias"])
    result = apply_entity_overrides(table, OverridesFile(entries=[entry]), doc)
    (person,) = result.characters
    assert person.first_named_segment_id == reveal.id
    assert person.default_anonymous_label == expected
    assert result.id_redirects == {"alias": "primary"}


def test_storyboard_does_not_restore_hidden_name_or_costume(tmp_path, monkeypatch):
    doc, table, entry = _pending_merge("宁远", "船长", "船长说：“我是宁远。”")
    cast = apply_entity_overrides(table, OverridesFile(entries=[entry]), doc)
    cast.characters[0].variants = ["default", "youth"]
    cast.locations = [EntityLocation(id="loc", display_name="甲板")]
    studio = StudioService(tmp_path / "projects")
    project = studio.import_project(ImportProjectRequest(title="远航", text_content=doc.text))
    ws = load_workspace(Path(project["workspace_dir"]))
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=doc.paragraphs[0].id,
                chapter_id=doc.chapters[0].id,
                start_paragraph=doc.paragraphs[0].id,
                end_paragraph=doc.paragraphs[-1].id,
                title="启程",
                location_id="loc",
                characters_present=["primary"],
                character_variants={"primary": "youth"},
            )
        ]
    )
    atomic_write_json(ws.artifacts_dir / "30_scenes.json", plans)
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=s.id, block_type="dialogue", speaker="earlier")
            for s in doc.segments
            if s.kind == "quote"
        ]
    )
    rebind_confirmed_speakers(annotations, doc, cast)
    pkg = assemble_package(doc, cast, plans, annotations, ws.default_pack_dir)
    scene = pkg.scenes[pkg.manifest.entry_scene]
    before, intro, after = [b for b in scene.blocks if isinstance(b, DialogueBlock)]

    def snapshot(line):
        data = studio.get_project_scene_snapshot(project["project_id"], scene.id, block_id=line.id)
        (actor,) = data["stage"]["on_stage"]
        return actor["anonymous"], actor["display_name"], actor["variant"]

    assert snapshot(before) == snapshot(intro) == (True, "船长", "default")
    assert snapshot(after) == (False, "宁远", "youth")
    monkeypatch.setattr(ReviewService, "load_story_package", lambda self: pkg)
    for unsafe in (None, "宁远"):
        before.display_name_override = unsafe
        assert snapshot(before) == (True, "？？？", "default")
    named = next(
        b for b in scene.blocks if isinstance(b, CommandBlock) and b.command == "show" and b.variant
    )
    named.backstage = True
    anonymous, _, variant = snapshot(named)
    assert not anonymous and variant == "youth"
