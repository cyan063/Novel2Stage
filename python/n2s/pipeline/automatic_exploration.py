"""Plan optional encounters at verified source boundaries after S4."""

from collections import defaultdict
from collections.abc import Callable
from itertools import groupby
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from n2s.core.exploration_map import (
    AUTOMATIC_EXPLORATION_FILE,
    AutomaticExploration,
    AutomaticExplorationEntry,
    ExplorationPlan,
    ExplorationVisit,
    ExplorationWindow,
    VisitDialogue,
    load_automatic_exploration,
)
from n2s.core.ids import sha256_text
from n2s.core.io import atomic_write_json, dump_canonical_json
from n2s.core.models_internal import (
    EntityTable,
    Issue,
    SceneAnnotationsDocument,
    ScenePlanDocument,
    Segment,
    SourceDocument,
)
from n2s.llm import LLMClient, LLMOutputInvalid, LLMTransportError, Sampling
from n2s.llm.client import ContextOverflow
from n2s.llm.prompts import load_prompt
from n2s.pipeline.exploration import exploration_candidates
from n2s.stages.ai.s3_scenes import forward_time_gap


class ProposedVisit(VisitDialogue):
    label: str = Field(max_length=80)
    dialogue: list[str] = Field(min_length=1, max_length=4)


class ProposedWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    anchor: str
    visits: list[ProposedVisit] = Field(max_length=2)


class ExplorationProposals(BaseModel):
    model_config = ConfigDict(extra="forbid")

    windows: list[ProposedWindow] = Field(max_length=4)


class LinkedWindow(ProposedWindow):
    followup_character_id: str | None = None


class LinkedExplorationProposals(ExplorationProposals):
    windows: list[LinkedWindow] = Field(max_length=4)


class ReturningWindow(LinkedWindow):
    returning_character_id: str | None = None


class ReturningProposals(ExplorationProposals):
    windows: list[ReturningWindow] = Field(max_length=4)


def _candidate_contexts(
    source: SourceDocument,
    scenes: ScenePlanDocument,
    annotations: SceneAnnotationsDocument,
    entities: EntityTable,
    included: set[str] | None,
) -> list[dict[str, Any]]:
    scene_by_key = {scene.scene_key: scene for scene in scenes.scenes}
    paragraph_order = {p.id: i for i, p in enumerate(source.paragraphs)}
    segment_order = {s.id: i for i, s in enumerate(source.segments)}
    segments_by_paragraph: dict[str, list[Segment]] = defaultdict(list)
    for segment in source.segments:
        segments_by_paragraph[segment.paragraph_id].append(segment)
    by_segment = {ann.segment_id: ann for ann in annotations.annotations}
    locations = {loc.id: loc.display_name for loc in entities.locations}
    characters = {
        char.id: char
        for char in entities.characters
        if not char.is_narrator and char.id not in {"char_unknown", "char_crowd"}
    }
    contexts = []
    for candidate in exploration_candidates(scenes, source):
        before = scene_by_key[candidate["before_scene_key"]]
        after = scene_by_key[candidate["after_scene_key"]]
        location = before.location_id
        if (
            not candidate["can_insert"]
            or location not in locations
            or (included is not None and not {before.chapter_id, after.chapter_id} <= included)
        ):
            continue
        anchor = candidate["after_segment_id"]
        previous = source.paragraphs[
            paragraph_order[before.start_paragraph] : paragraph_order[before.end_paragraph] + 1
        ]
        following = source.paragraphs[
            paragraph_order[after.start_paragraph] : paragraph_order[after.end_paragraph] + 1
        ]
        evidence: dict[str, str] = {}
        for paragraph in previous:
            for segment in segments_by_paragraph[paragraph.id]:
                ann = by_segment.get(segment.id)
                if ann is None:
                    continue
                for cid in {ann.speaker, ann.actor} - {None}:
                    if ann.presence == "on_stage" and cid in before.characters_present:
                        evidence[cid] = segment.text[:180]
                    elif ann.presence in {"exit", "offscreen"}:
                        evidence.pop(cid, None)
                for event in ann.staging_events:
                    if event.kind in {"exit", "offscreen"}:
                        for cid in event.subjects:
                            evidence.pop(cid, None)
        cast = []
        for cid in sorted(evidence):
            char = characters.get(cid)
            if char is None:
                continue
            reveal = char.first_named_segment_id
            if reveal and segment_order.get(reveal, len(segment_order)) > segment_order[anchor]:
                continue
            cast.append({"id": cid, "name": char.display_name, "evidence": evidence[cid]})
        if cast:
            contexts.append(
                {
                    "anchor": anchor,
                    "anchor_sha256": candidate["anchor_sha256"],
                    "next_paragraph_id": candidate["next_paragraph_id"],
                    "chapter": before.chapter_id,
                    "resume_chapter": after.chapter_id,
                    "reason": candidate["reason"],
                    "before_time": before.time_of_day,
                    "after_time": after.time_of_day,
                    "before": "\n".join(p.text for p in previous[-8:])[-2400:],
                    "after": "\n".join(p.text for p in following[:8])[:2400],
                    "location_id": location,
                    "location_name": locations[location],
                    "characters": cast,
                }
            )
    return contexts


def _visit_requests(context, memory):
    # One private conversation per prompt. Other candidates never receive its dialogue.
    past = context.get("previous_visits", {})
    recurring = next(iter(past), None)
    common = {k: v for k, v in context.items() if k not in ("after", "memory", "previous_visits")}
    if marker := forward_time_gap(context.get("after", "")):
        common["after"] = marker.group()
    for private in (False, True):
        cast = [
            {**c, **memory.get("profiles", {}).get(c["id"], {})}
            for c in context["characters"]
            if (c["id"] == recurring) == private
        ]
        if not cast:
            continue
        row = {**common, "characters": cast, "limit": 1 if recurring else 2}
        lines = list(memory.get("world", []))
        if len(cast) == 1:
            lines.extend(memory.get("goals", {}).get(cast[0]["id"], []))
        if lines:
            row["memory"] = lines
        if private:
            row["previous_visits"] = {recurring: past[recurring]}
        yield row


def _validated_window(
    context: dict[str, Any],
    visits: list[ProposedVisit],
    followup: str | None = None,
    returning: str | None = None,
) -> ExplorationWindow | None:
    ids = {char["id"] for char in context["characters"]}
    if (
        not visits
        or len(visits) > context.get("limit", 2)
        or len({visit.character_id for visit in visits}) != len(visits)
        or any(
            visit.character_id not in ids
            or visit.location_id != context["location_id"]
            or any(not line.strip() or len(line) > 200 for line in visit.dialogue)
            for visit in visits
        )
    ):
        return None
    events = [ExplorationVisit.model_validate(visit.model_dump()) for visit in visits]
    by_character = {visit.character_id: visit for visit in events}
    if past := context.get("previous_visits"):
        if len(past) != 1 or past.keys() != by_character.keys():
            return None
        returning = returning or next(iter(past))
    if returning is not None:
        earlier = context.get("previous_visits", {}).get(returning)
        if followup is not None or not earlier or returning not in by_character:
            return None
        by_character[returning].after_visit = earlier["id"]
    if followup is not None:
        if len(events) != 2 or followup not in by_character:
            return None
        lead = next(visit for visit in events if visit.character_id != followup)
        by_character[followup].after_visit = lead.option_id(context["anchor"], {})
    return ExplorationWindow(
        after_segment_id=context["anchor"],
        anchor_sha256=context["anchor_sha256"],
        next_paragraph_id=context["next_paragraph_id"],
        visits=events,
    )


def plan_automatic_exploration(
    artifacts: Path,
    source: SourceDocument,
    scenes: ScenePlanDocument,
    annotations: SceneAnnotationsDocument,
    entities: EntityTable,
    authored: ExplorationPlan,
    *,
    included: set[str] | None,
    requested: set[str],
    llm: LLMClient | None,
    issues: list[Issue],
    story_context: dict[str, list[str]] | None = None,
    visit_memory: dict[str, dict] | None = None,
    story_brief: str = "",
    on_progress: Callable[[], None] | None = None,
) -> AutomaticExploration:
    previous = load_automatic_exploration(artifacts)
    if llm is None and not previous.entries:
        return previous
    template = load_prompt("exploration", "v4")
    schema = ReturningProposals.model_json_schema()
    sampling = Sampling(temperature=0.65)
    prompt_fingerprint = sha256_text(
        template.system + template.user + dump_canonical_json(schema) + str(sampling.temperature)
    )
    # Keep verified earlier versions playable offline or during a failed upgrade.
    legacy = []
    v3 = ""
    if previous.entries:
        old = load_prompt("exploration", "v3")
        v3 = sha256_text(
            old.system + old.user + dump_canonical_json(schema) + str(sampling.temperature)
        )
        for version, model in (("v1", ExplorationProposals), ("v2", LinkedExplorationProposals)):
            old = load_prompt("exploration", version)
            legacy.append(
                sha256_text(old.system + old.user + dump_canonical_json(model.model_json_schema()))
            )
    blocked = set(authored.disabled_anchors) | {w.after_segment_id for w in authored.windows}
    result = AutomaticExploration()
    earlier = {}
    contexts = _candidate_contexts(source, scenes, annotations, entities, included)
    completed = {scene.chapter_id for scene in scenes.scenes}
    order = {chapter.id: i for i, chapter in enumerate(source.chapters)}
    last = -1
    for chapter_id, group in groupby(contexts, key=lambda row: row.get("chapter")):
        current = order.get(chapter_id, 0)
        if any(ch.id not in completed for ch in source.chapters[last + 1 : current]):
            earlier.clear()
        last = current
        chapter = list(group)
        rows = []
        private_rows = []
        pending = {}
        for source_context in chapter:
            context = source_context.copy()
            anchor = context["anchor"]
            if anchor in blocked:
                continue
            if story_brief:
                context["background"] = story_brief
            if recalled := (story_context or {}).get(anchor):
                context["memory"] = recalled
            previous_visits = {
                c["id"]: earlier[c["id"]] for c in context["characters"] if c["id"] in earlier
            }
            if previous_visits:
                context["previous_visits"] = previous_visits
            requests = list(_visit_requests(context, (visit_memory or {}).get(anchor, {})))
            fingerprint = sha256_text(prompt_fingerprint + dump_canonical_json(requests))
            saved = previous.entries.get(anchor)
            if saved and saved.fingerprint == fingerprint:
                result.entries[anchor] = saved
                continue
            if saved and (
                saved.fingerprint == sha256_text(v3 + dump_canonical_json(context))
                or any(
                    saved.fingerprint == sha256_text(key + dump_canonical_json(source_context))
                    for key in legacy
                )
            ):
                result.entries[anchor] = saved
            if llm is not None and (
                not requested or {context["chapter"], context["resume_chapter"]} & requested
            ):
                pending[anchor] = len(requests)
                for row in requests:
                    (private_rows if "previous_visits" in row else rows).append((row, fingerprint))
        if llm is not None and pending:
            if on_progress is not None:
                on_progress()
                on_progress = None
            batches = [rows[i : i + 4] for i in range(0, len(rows), 4)]
            batches.extend([row] for row in private_rows)
            windows = {}
            for batch in batches:
                prompt = template.render(
                    candidates=dump_canonical_json([row for row, _ in batch])
                ).model_copy(update={"json_schema": schema, "schema_name": "ExplorationProposals"})
                try:
                    response = llm.complete(
                        prompt, ReturningProposals, stage="exploration", sampling=sampling
                    ).parsed
                except (ContextOverflow, LLMOutputInvalid, LLMTransportError) as error:
                    issues.append(
                        Issue(
                            level="warning",
                            code="EXPLORATION_GENERATION_FAILED",
                            message=f"自动探索编排暂未完成（{type(error).__name__}）。",
                            location=batch[0][0]["anchor"],
                        )
                    )
                    continue
                by_anchor = {proposal.anchor: proposal for proposal in response.windows}
                for context, fingerprint in batch:
                    anchor = context["anchor"]
                    proposal = by_anchor.get(anchor)
                    visits = proposal.visits if proposal else []
                    followup = proposal.followup_character_id if proposal else None
                    returning = proposal.returning_character_id if proposal else None
                    window = _validated_window(context, visits, followup, returning)
                    if visits and window is None:
                        continue
                    if window:
                        if anchor in windows:
                            windows[anchor].visits.extend(window.visits)
                        else:
                            windows[anchor] = window
                    pending[anchor] -= 1
                    if not pending[anchor]:
                        result.entries[anchor] = AutomaticExplorationEntry(
                            fingerprint=fingerprint, window=windows.get(anchor)
                        )
        # Only earlier, validated, automatically generated visits may be quoted by a new chapter.
        for row in chapter:
            entry = result.entries.get(row["anchor"])
            if entry and entry.window:
                for visit in entry.window.visits:
                    earlier[visit.character_id] = {
                        "id": visit.option_id(row["anchor"], entities.id_redirects),
                        "label": visit.label,
                        "dialogue": visit.dialogue,
                    }
    if result != previous:
        atomic_write_json(artifacts / AUTOMATIC_EXPLORATION_FILE, result)
    return result
