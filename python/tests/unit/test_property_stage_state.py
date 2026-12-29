"""Compare real seeks and JSON save restores with uninterrupted playback at every block."""

import json
import os
from copy import deepcopy

import pytest
from hypothesis import example, given, seed, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from n2s.core.models import (
    CommandBlock,
    DialogueBlock,
    Manifest,
    Scene,
    SceneEdge,
    SetBlock,
    StoryPackage,
)
from n2s.core.models_internal import (
    EntityCharacter,
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
    StageEvent,
)
from n2s.ingest import ingest_text
from n2s.player import PlayerRunner, SaveSystem
from n2s.stages.det.s5_staging import stage_all_scenes


def _book(*groups):
    scenes = {}
    for i, blocks in enumerate(groups):
        key = f"sc_{i}"
        scenes[key] = Scene(
            id=key,
            chapter_id="ch_1",
            title=key,
            source_span={"from": key, "to": key},
            blocks=blocks,
            next=[SceneEdge(to=f"sc_{i + 1}")] if i + 1 < len(groups) else [],
        )
    return StoryPackage(
        manifest=Manifest(
            package_id="stage",
            title="Stage",
            entry_scene="sc_0",
            source_license={"spdx": "LicenseRef-Private"},
            created_at="2026-01-01T00:00:00Z",
        ),
        scenes=scenes,
    )


@pytest.mark.parametrize("cross_scene", [False, True])
def test_rewind_does_not_apply_future_variables(cross_scene):
    pkg = _book(
        [
            CommandBlock(id="in", command="show", character="b", position="L1"),
            CommandBlock(id="out", command="hide", character="b", condition="later"),
            DialogueBlock(id="before", speaker="b", text="…"),
            SetBlock(id="later", variable="later", value=True),
            CommandBlock(id="end", command="hide", character="b", condition="later"),
        ]
    )
    runner = PlayerRunner(pkg)
    runner.autoplay()
    assert not runner.stage.on_stage and runner.variables["later"]
    runner.jump_to_block("sc_0", "before", cross_scene=cross_scene)
    assert runner.stage.on_stage["b"].visible
    assert runner.variables == {}


@pytest.mark.parametrize("masked", [False, True])
def test_show_cannot_read_a_future_name_or_restore_a_masked_variant(masked):
    pkg = _book(
        [
            CommandBlock(
                id="in",
                command="show",
                character="a",
                position="M",
                extensions={"n2s.anonymous": masked},
            ),
            DialogueBlock(id="label", speaker="a", text="…", display_name_override="Visitor"),
        ]
    )
    pkg.scenes["sc_0"].character_variants["a"] = "alt"
    normal = PlayerRunner(pkg)
    normal.autoplay()
    actor = normal.stage.on_stage["a"]
    assert actor.variant == (None if masked else "alt")
    assert actor.display_name == "Visitor"
    seek = PlayerRunner(pkg)
    seek.jump_to_block("sc_0", "in")
    assert seek.stage.on_stage["a"].display_name is None
    seek.jump_to_block("sc_0", "label")
    assert seek.stage == normal.stage


@seed(int(os.environ.get("N2S_FUZZ_SEED", "270201")))
@settings(max_examples=40, deadline=None)
@example(hint=None)
@example(hint="")
@example(hint="1")
@given(
    hint=st.one_of(
        st.none(),
        st.lists(st.integers(), max_size=2),
        st.text(st.characters(exclude_categories=("Nd",))),
        st.integers(),
        st.integers().map(str),
    )
)
def test_resume_hint_cannot_break_an_exact_id_or_deleted_block(hint):
    pkg = _book([CommandBlock(id=cid, command="show", character=cid) for cid in ("a", "b")])
    saved = {"scene_id": "sc_0", "block_id": "b", "block_index_hint": hint}
    assert SaveSystem.resolve_resume_position(pkg, saved) == ("sc_0", 1, "exact_block_id")
    saved["block_id"] = "gone"
    scene, index, mode = SaveSystem.resolve_resume_position(pkg, saved)
    assert scene == "sc_0"
    assert index == (1 if hint in (1, "1") else 0)
    assert mode == ("fallback_index_hint" if hint in (0, 1, "0", "1") else "fallback_scene_start")


def _shots(ids, side, moves, label, variant, gated):
    doc = ingest_text("A。\nB。\nC。\nD。\nE。\nF。")
    a, b, c = ids
    cast = EntityTable(
        characters=[
            EntityCharacter(
                id=cid,
                display_name=cid,
                first_named_segment_id=doc.segments[2].id if cid == a else None,
            )
            for cid in ids
        ]
    )
    events = [
        ("enter", ids),
        ("place", ids),
        ("offscreen", [c]),
        ("exit", [a, b]),
        ("enter", [a, c]),
        ("place", [b, c]),
    ]
    plans, annotations = [], []
    for seg, (kind, subjects) in zip(doc.segments, events, strict=True):
        key = seg.paragraph_id
        plans.append(
            ScenePlan(
                scene_key=key,
                chapter_id=doc.chapters[0].id,
                title=key,
                scope="shot",
                start_paragraph=key,
                end_paragraph=key,
                location_id="loc",
                continuity="time_jump" if seg is doc.segments[-1] else "continuous",
                characters_present=ids,
            )
        )
        annotations.append(
            SegmentAnnotation(
                segment_id=seg.id,
                actor=subjects[0],
                presence=kind if kind in ("offscreen", "exit") else "on_stage",
                staging_events=[
                    StageEvent(
                        kind=kind,
                        subjects=subjects,
                        origin=side if kind == "enter" else None,
                        portal="p" if kind in ("enter", "exit") else None,
                    )
                ],
            )
        )
    shots = stage_all_scenes(
        doc,
        cast,
        ScenePlanDocument(scenes=plans),
        SceneAnnotationsDocument(annotations=annotations),
    ).scenes
    groups = []
    for i, (shot, seg) in enumerate(zip(shots, doc.segments, strict=True)):
        blocks = [*shot.initial_commands, *shot.commands_by_segment.get(seg.id, [])]
        if i == 1:
            assert {
                cmd.character
                for cmd in shot.initial_commands
                if "n2s.continues_from" in cmd.extensions
            } == set(ids)
        if i == 5:
            assert not any("n2s.continues_from" in cmd.extensions for cmd in blocks)
        if i == 0 and gated:
            blocks.append(CommandBlock(id="later", command="hide", character=b, condition="named"))
        if i == 2:
            blocks.append(SetBlock(id="named", variable="named", value=True))
        if i == 4:
            for j, (who, slot, x, action) in enumerate(moves):
                cid = (a, c)[who]
                blocks.extend(
                    [
                        CommandBlock(
                            id=f"m{j}",
                            command="move",
                            character=cid,
                            to_position=slot,
                            extensions={"n2s.position": {"x": x / 100, "depth": 1 - x / 100}}
                            if x
                            else {},
                        ),
                        CommandBlock(id=f"a{j}", command="act", character=cid, action=action),
                    ]
                )
        blocks.append(
            DialogueBlock(
                id=f"line{i}",
                text=seg.text,
                speaker=c if i == 2 else (b if i == 5 else a),
                display_name_override=label if i < 2 else None,
                extensions={
                    "n2s.direction": {
                        "performances": [
                            {
                                "actor": a,
                                "after_text": seg.text,
                                "after_chars": len(seg.text),
                                "steps": [{"action": "turn_away"}, {"action": "step_forward"}],
                            }
                        ]
                    }
                }
                if i == 4
                else {},
            )
        )
        blocks.extend(shot.commands_after_segment.get(seg.id, []))
        if i == 3:
            exits = [cmd for cmd in blocks if getattr(cmd, "command", None) == "hide"]
            assert {cmd.character for cmd in exits} == {a, b}
            assert {cmd.extensions["n2s.exit"]["destination"] for cmd in exits} == {side}
        groups.append(blocks)
    pkg = _book(*groups)
    if variant:
        pkg.scenes["sc_0"].character_variants[a] = "alt"
    return pkg


class _RecordingPlayer(PlayerRunner):
    def __init__(self, pkg):
        super().__init__(pkg)
        self.history = []

    def _execute_block(self, scene_id, blk):
        super()._execute_block(scene_id, blk)
        if not blk.condition:
            self.history.append(
                (
                    scene_id,
                    self.current_block_index,
                    blk.id,
                    deepcopy(self.stage),
                    self.variables.copy(),
                )
            )


@seed(int(os.environ.get("N2S_FUZZ_SEED", "270201")))
class StagePlayback(RuleBasedStateMachine):
    @initialize(
        ids=st.permutations(["a", "b", "c"]),
        side=st.sampled_from(["left", "right"]),
        moves=st.lists(
            st.tuples(
                st.integers(0, 1),
                st.sampled_from(["L1", "R1", "M", "SL", "SR"]),
                st.sampled_from([None, 5, 42, 95]),
                st.sampled_from(["step_back", "step_forward", "turn_away"]),
            ),
            max_size=6,
        ),
        label=st.sampled_from([None, "？？？", "Visitor"]),
        variant=st.booleans(),
        gated=st.booleans(),
    )
    def start(self, ids, side, moves, label, variant, gated):
        self.pkg = _shots(ids, side, moves, label, variant, gated)
        normal = _RecordingPlayer(self.pkg)
        normal.autoplay()
        self.history = normal.history
        lines = {
            key: snap.on_stage for _, _, key, snap, _ in self.history if key.startswith("line")
        }
        a, b, c = ids
        for cid in ids:
            before, after = lines["line0"][cid], lines["line1"][cid]
            assert before.visible and after.visible
            assert (before.position, before.facing) == (after.position, after.facing)
        assert lines["line1"][a].anonymous and not lines["line2"][a].anonymous
        assert c not in lines["line2"] and c not in lines["line3"]
        assert set(lines["line3"]) == {a, b}
        assert a not in lines["line5"]
        self.player = PlayerRunner(self.pkg)
        self.saved = []
        self.position = 0
        self._seek(0)

    def _seek(self, index):
        scene, _, block, _, _ = self.history[index]
        self.player.jump_to_block(scene, block, cross_scene=True)
        self.position = index

    @precondition(lambda self: self.position + 1 < len(self.history))
    @rule()
    def step(self):
        self.position += 1
        scene, index, _, _, _ = self.history[self.position]
        target = self.pkg.scenes[scene]
        if scene != self.player.current_scene_id:
            self.player._play_scene(
                target.model_copy(update={"blocks": target.blocks[: index + 1]})
            )
        else:
            for i in range(self.player.current_block_index + 1, index + 1):
                self.player.current_block_index = i
                self.player._execute_block(scene, target.blocks[i])

    @rule(data=st.data())
    def skip(self, data):
        self.player.skip_mode = True
        self._seek(data.draw(st.integers(self.position, len(self.history) - 1)))
        self.player.skip_mode = False

    @rule()
    def finish_interrupted_performance(self):
        index = next(i for i, row in enumerate(self.history) if row[2] == "line4")
        self._seek(index - 1)
        line = self.pkg.scenes["sc_4"].blocks[-1]
        if self.player.stage.on_stage[line.speaker].visible:
            self.player.stage.apply_action(line.speaker, "turn_away")
        self._seek(index)

    @rule(data=st.data())
    def rewind(self, data):
        self._seek(data.draw(st.integers(0, self.position)))

    @rule()
    def save(self):
        scene, index, block, _, _ = self.history[self.position]
        data = SaveSystem.create_save(
            self.pkg, scene, block, index, self.player.stage, self.player.variables
        )
        self.saved.append((self.position, json.dumps(data)))

    @precondition(lambda self: bool(self.saved))
    @rule(data=st.data(), removed_id=st.booleans())
    def restore(self, data, removed_id):
        self.position, encoded = self.saved[data.draw(st.integers(0, len(self.saved) - 1))]
        saved = json.loads(encoded)
        if removed_id:
            saved["block_id"] = "deleted"
        _, _, resolution = self.player.resume_from_save(saved)
        assert resolution == ("fallback_index_hint" if removed_id else "exact_block_id")

    @invariant()
    def matches_prefix(self):
        scene, index, _, expected, variables = self.history[self.position]
        assert (self.player.current_scene_id, self.player.current_block_index) == (scene, index)
        assert self.player.stage == expected
        assert self.player.variables == variables


TestStagePlayback = StagePlayback.TestCase
TestStagePlayback.settings = settings(
    max_examples=80, stateful_step_count=32, deadline=None, database=None
)
