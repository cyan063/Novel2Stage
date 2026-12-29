"""Exploration candidates propose a source anchor without changing the story graph."""

import json
from pathlib import Path

import httpx
import pytest

from n2s.core.exploration_map import (
    AUTOMATIC_EXPLORATION_FILE,
    AutomaticExploration,
    AutomaticExplorationEntry,
    ExplorationPlan,
    ExplorationVisit,
    ExplorationWindow,
    exploration_plan_path,
)
from n2s.core.ids import sha256_text
from n2s.core.io import atomic_write_json, dump_canonical_json
from n2s.core.models import ChoiceBlock
from n2s.core.models_internal import (
    EntityCharacter,
    EntityLocation,
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.core.scene_lighting import TIME_CUE
from n2s.core.simulator import apply_set_dict, evaluate_condition
from n2s.ingest import ingest
from n2s.llm import LLMClient, LLMEndpoint
from n2s.llm.prompts import load_prompt
from n2s.pipeline import build_workspace, init_workspace, runner
from n2s.pipeline.automatic_exploration import (
    ExplorationProposals,
    ProposedVisit,
    _validated_window,
    plan_automatic_exploration,
)
from n2s.pipeline.exploration import exploration_candidates
from n2s.review.service import ReviewService
from n2s.stages.det.s8_assemble import assemble_package
from n2s.studio.models import JobSubmitRequest
from n2s.studio.service import StudioService


def test_exploration_candidates_only_include_adjacent_present_time_jumps(tmp_path: Path) -> None:
    novel = tmp_path / "story.txt"
    novel.write_text(
        "众人散了。\n数日后，他们重新聚首。\n"
        "他想起了童年。\n多年以前，他曾住在这里。\n"
        "回过神，他仍在等人。\n他仍坚持把信送出去。\n",
        encoding="utf-8",
    )
    source = ingest(novel)
    scenes = [
        ScenePlan(
            scene_key=paragraph.id,
            chapter_id=source.chapters[0].id,
            start_paragraph=paragraph.id,
            end_paragraph=paragraph.id,
            title=f"场景{index}",
            time_of_day="dusk",
        )
        for index, paragraph in enumerate(source.paragraphs)
    ]
    scenes[1].continuity = "time_jump"
    scenes[2].timeline = "flashback"
    scenes[2].continuity = "time_jump"
    scenes[3].timeline = "flashback"
    scenes[4].continuity = "time_jump"
    scenes[5].continuity = "continuous"

    candidates = exploration_candidates(ScenePlanDocument(scenes=scenes), source)

    assert len(candidates) == 1
    assert candidates[0]["before_text"] == "众人散了。"
    assert candidates[0]["after_text"] == "数日后，他们重新聚首。"
    assert candidates[0]["after_segment_id"] == source.segments[0].id
    assert exploration_candidates(ScenePlanDocument(scenes=[scenes[0], scenes[4]]), source) == []
    same_scene = scenes[0].model_copy(update={"end_paragraph": scenes[1].end_paragraph})
    candidates = exploration_candidates(ScenePlanDocument(scenes=[same_scene]), source)
    assert len(candidates) == 1
    assert candidates[0]["before_scene_key"] == candidates[0]["after_scene_key"]
    assert "数日后" in candidates[0]["reason"]


@pytest.mark.parametrize(
    ("text", "changes", "expected"),
    [
        ("时间不知不觉来到了下午。", {}, "morning"),
        ("人群早已散去。日头偏西，钟敲了三下。", {1: "afternoon"}, "afternoon"),
        ("无人应答。暮色四合。繁星满天。", {1: "dusk", 2: "night"}, "night"),
    ],
)
def test_exploration_inherits_the_period_at_the_anchor(tmp_path, text, changes, expected):
    novel = tmp_path / "lighting.txt"
    novel.write_text(
        f"清晨，阿青在渡口等船。\n{text}\n次日，两人收拾行囊。\n",
        encoding="utf-8",
    )
    source = ingest(novel)
    first, cue, last = source.paragraphs
    anchor = next(s for s in source.segments if s.paragraph_id == cue.id)
    entities = EntityTable(
        characters=[EntityCharacter(id="char_qing", display_name="阿青")],
        locations=[EntityLocation(id="loc_dock", display_name="渡口")],
    )
    plans = ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=first.id,
                chapter_id=source.chapters[0].id,
                start_paragraph=first.id,
                end_paragraph=cue.id,
                title="渡口等船",
                location_id="loc_dock",
                time_of_day="morning",
            ),
            ScenePlan(
                scene_key=last.id,
                chapter_id=source.chapters[0].id,
                start_paragraph=last.id,
                end_paragraph=last.id,
                title="翌日启程",
                location_id="loc_dock",
                time_of_day="dawn",
            ),
        ]
    )
    candidate = next(c for c in exploration_candidates(plans, source) if c["can_insert"])
    pack = assemble_package(
        source,
        entities,
        plans,
        SceneAnnotationsDocument(
            annotations=[SegmentAnnotation(segment_id=anchor.id, time_changes=changes)]
            if changes
            else []
        ),
        tmp_path / "pack",
        exploration=ExplorationPlan(
            windows=[
                ExplorationWindow(
                    after_segment_id=anchor.id,
                    anchor_sha256=candidate["anchor_sha256"],
                    next_paragraph_id=last.id,
                    visits=[
                        ExplorationVisit(
                            character_id="char_qing",
                            location_id="loc_dock",
                            dialogue=["船一会儿就到了。"],
                        )
                    ],
                )
            ]
        ),
    )
    start = pack.scenes[pack.manifest.entry_scene]
    assert start.time_of_day == "morning"
    assert [
        (b.source_refs[0].char_start, b.extensions[TIME_CUE])
        for b in start.blocks
        if TIME_CUE in b.extensions
    ] == [(anchor.sentences[i].char_start, period) for i, period in changes.items()]
    hub = pack.scenes[start.next[0].to]
    assert hub.time_of_day == expected
    assert pack.scenes[hub.blocks[0].options[1].to].time_of_day == expected
    assert pack.scenes[hub.blocks[0].options[0].to].time_of_day == "dawn"


def test_exploration_presentation_survives_review_rebuild(tmp_path: Path) -> None:
    novel = tmp_path / "story.txt"
    novel.write_text("客人散了。\n窗外的积雪开始融化。\n", encoding="utf-8")
    workspace = init_workspace(novel, tmp_path / "story.n2s", title="冬日")
    build_workspace(workspace)
    review = ReviewService(workspace, token="test")
    anchor = review.get_scene_detail("sc_0001")["segments"][0]["segment_id"]
    presentation = {
        "presentation": "exploration_map",
        "continue_option_id": "winter_continue",
    }

    review.add_override(
        {
            "op": "insert_choice",
            "anchor": {"segment": anchor},
            "value": {
                "extensions": presentation,
                "options": [
                    {
                        "id": "winter_continue",
                        "text": "继续原著",
                        "lineage": "canon",
                        "flags": ["winter_continued"],
                    },
                    {
                        "id": "winter_visit",
                        "text": "出门看看",
                        "blocks": [
                            {"id": "winter_walk", "type": "narration", "text": "我走到门外。"}
                        ],
                    },
                ],
            },
        }
    )

    scene = review.load_story_package().scenes["sc_0001"]
    choice = next(block for block in scene.blocks if isinstance(block, ChoiceBlock))
    assert choice.extensions == presentation


def test_studio_confirms_and_removes_exploration_window(tmp_path: Path) -> None:
    novel = tmp_path / "story.txt"
    novel.write_text("阿青在渡口歇一晚。\n次日，阿青独自上路。\n", encoding="utf-8")
    ws = init_workspace(novel, tmp_path / "story.n2s", title="阿青")
    build_workspace(ws)
    studio = StudioService(tmp_path, settings_path=tmp_path / "settings.json", token="test")
    try:
        overview = studio.get_project_scenes_overview("story")
        (candidate,) = overview["scenes"][0]["exploration_candidates"]
        assert candidate["can_insert"]
        (character,) = candidate["character_ids"]
        payload = {
            "after_segment_id": candidate["after_segment_id"],
            "anchor_sha256": candidate["anchor_sha256"],
            "next_paragraph_id": candidate["next_paragraph_id"],
            "visits": [
                {
                    "character_id": character,
                    "location_id": candidate["before_location_id"],
                    "dialogue": ["晚些时候再一起走吧。"],
                }
            ],
        }
        assert studio.save_exploration_window("story", payload) == {"saved": True}
        assets = studio.rebuild_assets("story")
        assert studio.jobs.wait(assets.job_id, timeout=15).summary["validation_ok"]
        review = ReviewService(ws, token="test")
        package = review.load_story_package()
        assert package.scenes[package.manifest.entry_scene].next[0].to == "sc_0002"
        submitted = studio.submit_job(
            "story", JobSubmitRequest(kind="apply_exploration", offline=True)
        )
        job = studio.jobs.wait(submitted.job_id, timeout=15)
        assert job is not None and job.status == "succeeded" and job.summary["validation_ok"], job
        package = review.load_story_package()
        assert package.scenes[package.manifest.entry_scene].next[0].to.startswith("sc_explore_")
        assert studio.save_exploration_window("story", {**payload, "visits": []}) == {
            "saved": False
        }
        rebuilt, report = build_workspace(ws, from_stage="s8_assemble")
        assert report.ok
        assert rebuilt.scenes[rebuilt.manifest.entry_scene].next[0].to == "sc_0002"
    finally:
        studio.close()


def test_authored_followups_survive_rebuild_and_skip_empty_maps(tmp_path: Path) -> None:
    novel = tmp_path / "story.txt"
    novel.write_text(
        "阿青在渡口歇一晚。\n次日，阿青在渡口等船。\n几天后，阿青上路。\n", encoding="utf-8"
    )
    ws = init_workspace(novel, tmp_path / "story.n2s", title="渡口")
    build_workspace(ws)
    studio = StudioService(tmp_path, settings_path=tmp_path / "settings.json", token="test")
    try:

        def candidates():
            return [
                item
                for scene in studio.get_project_scenes_overview("story")["scenes"]
                for item in scene["exploration_candidates"]
            ]

        first, second = candidates()
        visit = {
            "character_id": first["character_ids"][0],
            "location_id": first["before_location_id"],
            "dialogue": ["河里涨水了。"],
        }

        def save(window, *visits):
            return studio.save_exploration_window("story", {**window, "visits": list(visits)})

        # Older workspaces have no explicit ID. Editing their labels must keep their save address.
        save(first, visit)
        lead = candidates()[0]["visits"][0]
        assert lead["id"].startswith("explore_")
        lead["label"] = "看水痕"
        ask = {**visit, "id": "visit_ask", "after_visit": lead["id"], "label": "问潮"}
        later = {**visit, "id": "visit_later", "after_visit": "visit_ask", "label": "候船"}
        save(first, ask, lead)
        save(second, later)

        saved = exploration_plan_path(ws.root).read_bytes()
        for window, changed in (
            (first, []),
            (first, [ask, {**lead, "after_visit": "visit_ask"}]),
            (first, [{**lead, "after_visit": "visit_later"}, ask]),
            (second, [{**later, "id": lead["id"]}]),
            (second, [{**later, "after_visit": "visit_missing"}]),
        ):
            with pytest.raises(ValueError, match="拜访"):
                save(window, *changed)
            assert exploration_plan_path(ws.root).read_bytes() == saved

        package, report = build_workspace(ws, from_stage="s8_assemble")
        assert report.ok
        start = package.scenes[package.manifest.entry_scene]
        hub = package.scenes[start.next[0].to]
        exit_option, followup, beginning = hub.blocks[0].options
        assert beginning.id == lead["id"] and beginning.to == f"sc_{lead['id']}"
        assert not evaluate_condition(followup.condition, {})
        state = {beginning.id: True, **dict.fromkeys(beginning.flags, True)}
        assert evaluate_condition(followup.condition, state)
        state.update({followup.id: True, **dict.fromkeys(followup.flags, True)})
        apply_set_dict(exit_option.set, state)
        assert not state[followup.id]
        original = package.scenes[exit_option.to]
        conditional, direct = original.next
        assert direct.to == "sc_0003" and direct.condition is None
        assert not evaluate_condition(conditional.condition, {})
        assert evaluate_condition(conditional.condition, state)
        last_hub = package.scenes[conditional.to]
        assert last_hub.blocks[0].options[0].to == direct.to
        assert evaluate_condition(last_hub.blocks[0].options[1].condition, state)

        # A stale prior anchor also removes its dependent visits from the playable package.
        plan = ExplorationPlan.model_validate_json(saved)
        first_window = next(
            w for w in plan.windows if w.after_segment_id == first["after_segment_id"]
        )
        first_window.anchor_sha256 = "stale"
        atomic_write_json(exploration_plan_path(ws.root), plan)
        rebuilt, report = build_workspace(ws, from_stage="s8_assemble")
        assert report.ok
        assert set(rebuilt.scenes) == {"sc_0001", "sc_0002", "sc_0003"}
    finally:
        studio.close()


@pytest.mark.parametrize("decision", ["visit", "skip", "wrong_location"])
def test_chapter_build_plans_optional_exploration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, decision: str
) -> None:
    novel = tmp_path / "story.txt"
    novel.write_text("阿青在渡口歇一晚。\n次日，阿青独自上路。\n", encoding="utf-8")
    workspace = init_workspace(novel, tmp_path / "story.n2s", title="阿青")
    build_workspace(workspace)

    annotate = runner.annotate_segments
    direct = runner.direct_scenes
    monkeypatch.setattr(
        runner, "annotate_segments", lambda *args, **kw: annotate(*args, **{**kw, "llm": None})
    )
    monkeypatch.setattr(
        runner, "direct_scenes", lambda *args, **kw: direct(*args, **{**kw, "llm": None})
    )
    requests = []

    def complete(request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["messages"][1]["content"]
        candidates = json.loads(prompt.split("<candidates>")[1].split("</candidates>")[0])
        (candidate,) = candidates
        requests.append(candidate["anchor"])
        assert candidate["characters"][0]["id"] == "char_aqing"
        assert "次日" in candidate["after"]
        visit = {
            "character_id": "char_aqing",
            "location_id": (
                "loc_unrelated" if decision == "wrong_location" else candidate["location_id"]
            ),
            "label": "渡口歇脚",
            "dialogue": ["晚些时候风会小些。"],
        }
        result = {
            "windows": (
                [] if decision == "skip" else [{"anchor": candidate["anchor"], "visits": [visit]}]
            )
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    endpoint = LLMEndpoint(
        name="test", base_url="http://127.0.0.1:9/v1", model="test", locality="local"
    )
    with LLMClient(endpoint, transport=httpx.MockTransport(complete)) as client:
        package, report = build_workspace(
            workspace, llm=client, from_stage="s4_annotate", auto_exploration=True
        )
    assert report.ok
    assert len(requests) == 1
    entry = package.scenes[package.manifest.entry_scene]
    if decision != "visit":
        assert entry.next[0].to == "sc_0002"
        return

    map_scene = package.scenes[entry.next[0].to]
    choice = map_scene.blocks[0]
    assert isinstance(choice, ChoiceBlock)
    leave, visit = choice.options
    assert leave.to == "sc_0002"
    assert package.scenes[visit.to].next[0].to == map_scene.id
    assert ReviewService(workspace).list_scenes()["scenes"][0]["exploration_candidates"][0][
        "automatic"
    ]
    rebuilt, report = build_workspace(workspace, from_stage="s8_assemble")
    assert report.ok and map_scene.id in rebuilt.scenes

    studio = StudioService(tmp_path, settings_path=tmp_path / "settings.json", token="test")
    try:
        assert studio.save_exploration_window(
            "story", {"after_segment_id": requests[0], "visits": []}
        ) == {"saved": False}
    finally:
        studio.close()
    rebuilt, report = build_workspace(workspace, from_stage="s8_assemble")
    assert report.ok and map_scene.id not in rebuilt.scenes


def test_automatic_followup_requires_the_other_verified_speaker() -> None:
    context = {
        "anchor": "p_000001.s01",
        "anchor_sha256": "hash",
        "next_paragraph_id": "p_000002",
        "location_id": "loc_dock",
        "characters": [{"id": "char_qing"}, {"id": "char_liu"}],
    }
    visits = [
        ProposedVisit(character_id=cid, location_id="loc_dock", label=label, dialogue=[line])
        for cid, label, line in [
            ("char_liu", "辨水声", "她说的那处石滩，我也听见了。"),
            ("char_qing", "听潮", "船娘知道水声是从哪里来的。"),
        ]
    ]
    window = _validated_window(context, visits, "char_liu")
    followup, lead = window.visits
    assert followup.after_visit == lead.option_id(window.after_segment_id, {})
    assert lead.after_visit is None
    assert _validated_window(context, visits, "char_absent") is None
    assert _validated_window(context, visits[:1], "char_liu") is None


def test_an_offline_v1_window_requires_the_same_source_context(tmp_path: Path, monkeypatch) -> None:
    context = {
        "anchor": "p_000001.s01",
        "anchor_sha256": "hash",
        "next_paragraph_id": "p_000002",
        "location_id": "loc_dock",
        "characters": [{"id": "char_qing"}],
        "before": "傍晚歇脚",
    }
    visit = ProposedVisit(
        character_id="char_qing", location_id="loc_dock", label="听潮", dialogue=["这里安静。"]
    )
    legacy = load_prompt("exploration", "v1")
    template = sha256_text(
        legacy.system + legacy.user + dump_canonical_json(ExplorationProposals.model_json_schema())
    )
    fingerprint = sha256_text(template + dump_canonical_json(context))
    cache = AutomaticExploration(
        entries={
            context["anchor"]: AutomaticExplorationEntry(
                fingerprint=fingerprint, window=_validated_window(context, [visit])
            )
        }
    )
    atomic_write_json(tmp_path / AUTOMATIC_EXPLORATION_FILE, cache)
    monkeypatch.setattr(
        "n2s.pipeline.automatic_exploration._candidate_contexts", lambda *a: [context]
    )
    novel = tmp_path / "story.txt"
    novel.write_text("风过渡口。", encoding="utf-8")
    args = (
        tmp_path,
        ingest(novel),
        ScenePlanDocument(),
        SceneAnnotationsDocument(),
        EntityTable(),
        ExplorationPlan(),
    )
    assert (
        plan_automatic_exploration(*args, included=None, requested=set(), llm=None, issues=[])
        == cache
    )
    context["before"] = "众人已经离开"
    assert not plan_automatic_exploration(
        *args, included=None, requested=set(), llm=None, issues=[]
    ).entries
