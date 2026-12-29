"""Audit saved stage and ledger references offline, without modifying the workspace."""

import argparse
import json
from collections import Counter, defaultdict
from itertools import pairwise, zip_longest
from pathlib import Path

from n2s.core.loader import load_package
from n2s.core.models_internal import (
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlanDocument,
    SourceDocument,
    StagedScenesDocument,
    performance_sentences,
)
from n2s.core.stage_state import StageSnapshot
from n2s.player.runner import PlayerRunner
from n2s.stages.ai.quote_roles import REPORTED
from n2s.stages.det.s5_staging import scene_cast
from n2s.stages.identity import is_attribution_lead

UNPLACED = {"char_unknown", "char_crowd", "char_narrator", None}
SPECIAL = UNPLACED | {"char_narrator_self"}
WING = {"left": "SL", "right": "SR", "top": None, "bottom": None}


def _visible(stage):
    return {
        cid: (actor.position, actor.facing, actor.x, actor.depth)
        for cid, actor in stage.on_stage.items()
        if actor.visible
    }


def _beats(seg, row, scene):
    """Commands before a sentence and the exact boundary immediately after it."""
    sid = seg.id
    size = max(1, len(performance_sentences(seg, row)))
    lines = scene.commands_by_sentence.get(sid, {})
    events = defaultdict(list)
    for event in row.staging_events:
        line = event.at_sentence
        if line is None:
            line = size - 1 if event.kind == "exit" else 0
        events[line].append(event)
    if any(not 0 <= i < size for i in lines.keys() | events.keys()):
        raise ValueError(f"Invalid sentence anchor: {sid}")
    for i in range(size):
        before = list(scene.commands_by_segment.get(sid, ())) if i == 0 else []
        before.extend(lines.get(i, ()))
        after = lines.get(i + 1, ()) if i + 1 < size else scene.commands_after_segment.get(sid, ())
        yield i, events[i], before, after


def _check_portal(event, cmd, portals, anchor, errors):
    entering = event.kind == "enter"
    route = cmd.extensions.get("n2s.entrance" if entering else "n2s.exit") or {}
    side = route.get("origin" if entering else "destination") if isinstance(route, dict) else None
    wing = cmd.from_position if entering else cmd.to_position
    authored = event.origin if entering else event.departure and event.departure.destination
    expected = portals.get(event.portal) or authored or side
    if expected:
        portals[event.portal] = expected
    if (
        side not in WING
        or side != expected
        or (authored and side != authored)
        or WING[side] != wing
    ):
        errors.append(
            dict(
                **anchor,
                character=cmd.character,
                portal=event.portal,
                kind=event.kind,
                expected=expected,
                actual=side,
                wing=wing,
            )
        )


def _check_cut(plan, scene, previous, prior, initial, expected, fresh, issues):
    marked = {
        cmd.character: cmd.extensions["n2s.continues_from"]
        for cmd in scene.initial_commands
        if cmd.command == "show" and "n2s.continues_from" in cmd.extensions and not cmd.backstage
    }
    if plan.continuity == "time_jump":
        for cid in sorted((initial.keys() & prior.keys()) - fresh - marked.keys()):
            issues["time_jump_leaks"].append(
                dict(scene=plan.scene_key, character=cid, reason="unanchored_actor")
            )
    for cid in sorted(expected | marked.keys()):
        if cid not in expected:
            reason = "unexpected_carry"
        elif cid not in initial:
            reason = "missing_actor"
        elif marked.get(cid) != previous.start_paragraph:
            reason = "wrong_source"
        elif initial[cid] != prior[cid]:
            reason = "changed_pose"
        else:
            continue
        key = "time_jump_leaks" if plan.continuity == "time_jump" else "continuity_breaks"
        issues[key].append(dict(scene=plan.scene_key, character=cid, reason=reason))


def _opening_cast(row, events):
    people = {
        cid
        for e in events
        if e.kind in ("place", "enter", "move", "swap", "exit")
        for cid in (*e.subjects, *e.anchors)
    }
    if not row.stage_from_events and not any(e.at_sentence is not None for e in row.staging_events):
        if row.presence != "offscreen":
            people.update((row.actor, row.speaker))
    return people - UNPLACED


def _replay(segments, scene, rows, stage, allowed, redirects, portals, issues, counts):
    opening = True
    for seg in segments:
        sid = seg.id
        row = rows[sid]
        after = scene.commands_after_segment.get(sid, ())
        beats = list(_beats(seg, row, scene))
        pending = {
            redirects.get(cid, cid)
            for line, events, _, _ in beats
            if line > 0
            for event in events
            if event.kind == "enter"
            for cid in event.subjects
        } - SPECIAL
        if pending:
            pending.difference_update(allowed if opening else _visible(stage))
        hidden = {c.character for c in after if c.command == "hide"}
        hidden.update(c.character for _, _, cmds, _ in beats for c in cmds if c.command == "hide")
        for line, events, before, boundary in beats:
            for cmd in before:
                stage.apply_command(cmd, set())
            visible = _visible(stage)
            anchor = dict(scene=scene.scene_key, segment=sid, sentence=line)
            here = _opening_cast(row, events)
            pending.difference_update(redirects.get(cid, cid) for cid in here)
            premature = pending & visible.keys()
            if opening:
                if here:
                    opening = False
                    actor = redirects.get(row.actor, row.actor)
                    if (
                        row.block_type == "narration"
                        and row.presence == "on_stage"
                        and not (row.staging_events or row.condition or row.needs_review)
                        and actor not in SPECIAL
                        and actor not in visible
                    ):
                        issues["missed_entrances"].append(
                            dict(**anchor, character=actor, kind="actor")
                        )
                else:
                    counts["opening_beats"] += 1
                    premature.update(visible.keys() - allowed)
            for cid in sorted(premature):
                issues["premature_shows"].append(dict(**anchor, character=cid))
                allowed.add(cid)
                pending.discard(cid)
            if line == 0 and row.block_type == "dialogue" and row.speaker not in SPECIAL:
                counts[row.presence] += 1
                speaker = redirects.get(row.speaker, row.speaker)
                if row.presence == "on_stage" and speaker not in visible:
                    issues["invisible_lines"].append(sid)
                if row.presence == "offscreen" and speaker in visible:
                    issues["visible_offscreen"].append(sid)
            for event in events:
                if event.kind not in ("enter", "exit", "place"):
                    continue
                subjects = {redirects.get(cid, cid) for cid in event.subjects}
                leaving = event.kind == "exit"
                commands = {
                    c.character: c
                    for c in (boundary if leaving else before)
                    if c.command == ("hide" if leaving else "show")
                }
                if leaving:
                    counts["exits"] += 1
                    if not subjects <= hidden:
                        issues["exits_without_hide"].append(row.segment_id)
                    elif not subjects <= commands.keys():
                        issues["mistimed_exits"].append(row.segment_id)
                elif row.presence == "on_stage" and not row.condition:
                    counts["entrances" if event.kind == "enter" else "placements"] += 1
                    for cid in sorted(subjects - SPECIAL):
                        if cid not in visible or (event.kind == "enter" and cid not in commands):
                            issues["missed_entrances"].append(
                                dict(**anchor, character=cid, kind=event.kind)
                            )
                if event.portal and event.kind != "place":
                    for cid in sorted(subjects & commands.keys()):
                        counts["portal_routes"] += 1
                        _check_portal(
                            event, commands[cid], portals, anchor, issues["portal_mismatches"]
                        )
        for cmd in after:
            stage.apply_command(cmd, set())


def _ledger_refs(ledger):
    """Yield only persisted evidence pointers. Suppression lists are exclusions, not claims."""
    for chapter, entry in ledger["chapters"].items():
        for kind in ("facts", "relations"):
            for i, row in enumerate(entry.get(kind, [])):
                yield f"{chapter}.{kind}[{i}]", "segment", row.get("segment")
        for cid, row in entry.get("emotions", {}).items():
            yield f"{chapter}.emotions.{cid}", "segment", row.get("segment")
        for key, source in entry.get("prior_dialogue", {}).items():
            yield f"{chapter}.prior_dialogue.{key}", "scene", key
            yield f"{chapter}.prior_dialogue.{key}", "segment", source
        for key, callbacks in entry.get("callbacks", {}).items():
            yield f"{chapter}.callbacks.{key}", "scene", key
            for i, row in enumerate(callbacks):
                path = f"{chapter}.callbacks.{key}[{i}]"
                yield path, "scene", row.get("scene")
                yield path, "paragraph", row.get("paragraph")
                yield f"{path}.target", "paragraph", row.get("target")
    for cid, versions in ledger.get("profiles", {}).items():
        for i, version in enumerate(versions):
            # An empty progress marker denotes a manually pinned profile.
            if version.get("through") != "":
                yield f"profiles.{cid}[{i}].through", "segment", version.get("through")


def reconcile(doc, cast, plans, annotations, staging, ledger=None):
    primary = {c.display_name for c in cast.characters}
    episodic = {c.id for c in cast.characters if c.is_episodic}
    issues = dict(
        primary_alias_conflicts=sorted(
            {a for c in cast.characters for a in c.aliases if a in primary and a != c.display_name}
        ),
        false_shifts=[
            b.scene_key
            for a, b in pairwise(plans.scenes)
            if b.continuity == "timeline_shift" and a.timeline == b.timeline
        ],
        invisible_lines=[],
        visible_offscreen=[],
        exits_without_hide=[],
        mistimed_exits=[],
        premature_shows=[],
        missed_entrances=[],
        portal_mismatches=[],
        continuity_breaks=[],
        time_jump_leaks=[],
        ledger_leaks=[],
        unmapped_ledger_refs=[],
    )
    counts = Counter()
    rows = {a.segment_id: a for a in annotations.annotations}
    if len(rows) != len(annotations.annotations):
        raise ValueError("Duplicate annotation")
    by_paragraph = defaultdict(list)
    order = {p.id: idx for idx, p in enumerate(doc.paragraphs)}
    for seg in doc.segments:
        by_paragraph[seg.paragraph_id].append(seg)
        row = rows.get(seg.id)
        if (
            row
            and seg.kind == "quote"
            and row.block_type == "dialogue"
            and row.speaker_basis in REPORTED
            and row.evidence != "override"
        ):
            rows[seg.id] = row.model_copy(update={"presence": "offscreen"})
    owners = {"scene": {}, "paragraph": {}, "segment": {}}
    previous = None
    prior, portals = {}, {}
    saved = None
    for plan, scene in zip(plans.scenes, staging.scenes, strict=True):
        if scene.scene_key != plan.scene_key:
            raise ValueError(f"Scene mismatch: {plan.scene_key} / {scene.scene_key}")
        start, end = order[plan.start_paragraph], order[plan.end_paragraph]
        paragraphs = doc.paragraphs[start : end + 1]
        segments = [s for p in paragraphs for s in by_paragraph[p.id]]
        if plan.scene_key in owners["scene"] or any(
            p.id in owners["paragraph"] for p in paragraphs
        ):
            raise ValueError(f"Ambiguous scene ownership: {plan.scene_key}")
        owners["scene"][plan.scene_key] = plan
        owners["paragraph"].update((p.id, plan) for p in paragraphs)
        owners["segment"].update((s.id, plan) for s in segments)
        if plan.timeline != "present":
            counts["non_present_scenes"] += 1
        if not segments:
            raise ValueError(f"Empty scene: {plan.scene_key}")
        for seg in segments:
            if seg.id not in rows:
                raise ValueError(f"Missing annotation: {seg.id}")
        if previous and order[previous.end_paragraph] + 1 != start:
            previous, saved, prior = None, None, {}
        continuous = (
            previous
            and plan.continuity == "continuous"
            and plan.location_id
            and plan.location_id == previous.location_id
            and plan.timeline == previous.timeline
        )
        expected = set()
        allowed = set()
        if continuous:
            counts["continuous_cuts"] += 1
            expected = prior.keys() & scene_cast(plan, segments, rows, cast.id_redirects)
            if previous.chapter_id != plan.chapter_id:
                expected -= episodic
            allowed = expected.copy()
        else:
            if previous and previous.timeline == "present" and plan.timeline != "present":
                saved = (previous.location_id, prior, portals)
            portals = {}
            if saved and plan.timeline == "present":
                location, actors, routes = saved
                saved = None
                if plan.continuity == "time_jump":
                    # Returning to the present must also clear the suspended real frame.
                    prior = actors
                elif not location or not plan.location_id or location == plan.location_id:
                    allowed, portals = set(actors), routes
        stage = StageSnapshot()
        for cmd in scene.initial_commands:
            stage.apply_command(cmd, set())
        initial = _visible(stage)
        first = rows[segments[0].id]
        fresh = _opening_cast(first, [e for e in first.staging_events if not e.at_sentence])
        if len(segments) > 1 and is_attribution_lead(segments[0], segments[1], first):
            line = rows[segments[1].id]
            if line.block_type == "dialogue" and line.presence == "on_stage":
                fresh.add(line.speaker)
        fresh = {cast.id_redirects.get(cid, cid) for cid in fresh}
        _check_cut(plan, scene, previous, prior, initial, expected, fresh, issues)
        allowed.update(fresh)
        if plan.continuity == "time_jump":
            counts["time_jumps"] += 1
        _replay(segments, scene, rows, stage, allowed, cast.id_redirects, portals, issues, counts)
        previous, prior = plan, _visible(stage)
    if ledger is not None:
        counts["ledger_refs"] = 0
        for field, kind, ref in _ledger_refs(ledger):
            counts["ledger_refs"] += 1
            owner = owners[kind].get(ref)
            if owner is None:
                issues["unmapped_ledger_refs"].append(dict(field=field, kind=kind, ref=ref))
            elif owner.timeline != "present":
                issues["ledger_leaks"].append(
                    dict(
                        field=field,
                        kind=kind,
                        ref=ref,
                        scene=owner.scene_key,
                        timeline=owner.timeline,
                    )
                )
    return dict(
        ledger_checked=ledger is not None,
        characters=len(cast.characters),
        scenes=len(plans.scenes),
        counts=counts,
        **issues,
        ok=not any(issues.values()),
    )


class _VisibilityRunner(PlayerRunner):
    def _execute_block(self, scene_id, blk):
        super()._execute_block(scene_id, blk)
        # Observe the chosen path after execution, including any conditional commands.
        if (
            self.trace
            and self.trace[-1]["event"] == "text"
            and self.trace[-1]["block_id"] == blk.id
        ):
            self.trace[-1]["visible_characters"] = sorted(_visible(self.stage))


def compare_trace(pack, path):
    """Find the first divergence on default autoplay without exposing manuscript text."""
    reference = _VisibilityRunner(pack).autoplay()
    expected = [r for r in reference if r["event"] == "text"]
    actual = []
    end = {}
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            end = json.loads(line)
            if end.get("event") == "block" and end.get("type") in (
                "dialogue",
                "narration",
                "thought",
            ):
                actual.append(end)
    fields = (
        "scene_id",
        "block_id",
        "type",
        "speaker",
        "focus",
        "scenic_breath",
        "os_mask",
        "visible_characters",
    )
    mismatch = None
    for i, (a, b) in enumerate(zip_longest(expected, actual, fillvalue={})):
        for key in ("speaker", "focus"):
            if a and a[key] is None:
                a[key] = ""
        if isinstance(b.get("visible_characters"), list):
            b["visible_characters"] = sorted(b["visible_characters"])
        different = [k for k in fields if k not in a or k not in b or a[k] != b[k]]
        if different:
            mismatch = dict(
                index=i,
                scene=a.get("scene_id"),
                block=a.get("block_id"),
                expected={k: a.get(k) for k in different},
                actual={k: b.get(k) for k in different},
            )
            break
    completed = all(
        end.get(k) == reference[-1][k] for k in ("event", "scenes_played", "backlog_entries")
    )
    return dict(
        expected_blocks=len(expected),
        trace_blocks=len(actual),
        completed=completed,
        first_mismatch=mismatch,
        ok=completed and mismatch is None,
    )


def read_artifacts(root):
    artifacts = [
        model.model_validate_json((root / "artifacts" / f"{name}.json").read_bytes())
        for model, name in [
            (SourceDocument, "00_source"),
            (EntityTable, "20_entities"),
            (ScenePlanDocument, "30_scenes"),
            (SceneAnnotationsDocument, "40_annotations"),
            (StagedScenesDocument, "50_staging"),
        ]
    ]
    path = root / "artifacts" / "story_ledger.json"
    if path.is_file():
        ledger = json.loads(path.read_bytes())
        if not isinstance(ledger, dict) or not isinstance(ledger.get("chapters"), dict):
            raise ValueError("Invalid story_ledger.json")
        artifacts.append(ledger)
    return artifacts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument(
        "--trace", type=Path, help="Compare a Godot default autoplay JSONL with the built storypack"
    )
    parser.add_argument(
        "--strict", action="store_true", help="Require a ledger and return 1 on any finding"
    )
    args = parser.parse_args()
    artifacts = read_artifacts(args.workspace)
    result = reconcile(*artifacts)
    if args.trace:
        packs = list((args.workspace / "build").glob("*.storypack"))
        if len(packs) != 1:
            parser.error("--trace requires exactly one build/*.storypack")
        pack = load_package(packs[0])
        if [s.normalized_sha256 for s in pack.sources.sources] != [artifacts[0].normalized_sha256]:
            parser.error("Storypack source does not match 00_source")
        result["playback"] = compare_trace(pack, args.trace)
        result["ok"] = result["ok"] and result["playback"]["ok"]
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.strict and not (result["ok"] and result["ledger_checked"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
