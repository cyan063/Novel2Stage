"""Extract and merge the cast, then refresh source attribution cues."""

import json
from bisect import bisect_left, bisect_right
from collections import defaultdict
from operator import attrgetter

from n2s.core.ids import character_id, sha256_text
from n2s.core.io import atomic_write_json, dump_canonical_json
from n2s.core.models_internal import (
    EntitiesRawDocument,
    EntityCharacter,
    EntityTable,
    Issue,
    Segment,
    SourceDocument,
)
from n2s.ingest.cues import EPISODIC_TITLES, extract_attribution_cues, extract_open_speech_subjects
from n2s.pipeline.cache import (
    MERGE_REVISION,
    _file_sha256,
    _overrides_hash,
)
from n2s.pipeline.context import BuildContext
from n2s.pipeline.metrics import _StageMetricsTracker
from n2s.pipeline.overrides import (
    ENTITY_OPS,
    apply_entity_overrides,
)
from n2s.pipeline.source import SourceScope
from n2s.stages.ai.cast_locations import _separate_local_roles
from n2s.stages.ai.cast_names import introduced_names, unsupported_labels
from n2s.stages.ai.cast_profiles import _find_first_mention, unknown_speaker
from n2s.stages.ai.cast_review import refresh_pending_links
from n2s.stages.ai.s1_entities import S1Config, _reported_quotes, add_speaking_subjects
from n2s.stages.ai.s2_merge import S2Config


def _cue_segments(source: SourceScope) -> list[Segment]:
    segments = source.doc.segments
    visible = source.stage_doc.segments
    if not visible or visible is segments:
        return segments
    # Preserve real adjacency across gaps and include only a left neighbour that can sign a quote.
    offset = attrgetter("char_start")
    start = bisect_left(segments, visible[0].char_start, key=offset)
    stop = bisect_right(segments, visible[-1].char_start, key=offset)
    if start and segments[start - 1].kind == "narration":
        start -= 1
    return segments[start:stop]


def _cue_snapshot(segments: list[Segment]) -> dict[str, list[str]]:
    # Only attribution cues can change in S0 after ingest. Freeze them before S1 resets them.
    return {
        s.id: [c.model_dump_json() for c in s.attribution_cues]
        for s in segments
        if s.attribution_cues
    }


def extract_cast(build: BuildContext, source: SourceScope, extract_entities) -> EntitiesRawDocument:
    s1_raw_cfg = {
        "chunk_chars": build.settings.tier_defaults["s1_chunk"],
        **build.settings.st_cfg.get("s1_entities", {}),
    }
    s1_path = build.art / "10_entities_raw.json"
    s1_version = str(s1_raw_cfg.get("prompt_version", "v3"))
    s1_raw_key = sha256_text(f"s1:v29:{s1_version}:{build.llm_fp}:{source.scope_key}:{s1_raw_cfg}")
    s1_trk = _StageMetricsTracker(
        "s1_entities", build.llm, prompt_version=s1_version, on_progress=build.on_progress
    )
    need_s1, _ = build.cache.decide(1, "s1_entities", s1_raw_key, s1_raw_key, s1_path)
    if build.options.replay_semantics and not source.pending_chapters and s1_path.is_file():
        need_s1 = False
    if not need_s1:
        raw_entities = EntitiesRawDocument.model_validate_json(s1_path.read_text(encoding="utf-8"))
        build.stage_records.append(
            s1_trk.finish(
                stage_cached=True,
                detail=(
                    f"角色候选 {len(raw_entities.characters)} 项 · "
                    f"地点候选 {len(raw_entities.locations)} 项"
                ),
            )
        )
    else:
        s1_cfg = S1Config(
            chunk_chars=int(s1_raw_cfg.get("chunk_chars", 4000)),
            overlap_paragraphs=int(s1_raw_cfg.get("overlap_paragraphs", 1)),
            prompt_version=s1_version,
        )
        # A cached S0 may contain a previous build's cast-enriched hints.
        # Re-extraction must start with only the author's configured names.
        if not source.need_s0:
            segments = _cue_segments(source)
            if source.previous_cast_key and source.pending_chapters:
                source.previous_cues = _cue_snapshot(segments)
            source.artifact.invalidate()
            extract_attribution_cues(segments, source.ing_cfg.cues)
        appending = bool(source.reuse.kept and source.pending_chapters)
        raw_entities = extract_entities(
            source.pending_doc,
            llm=build.general_llm,
            cfg=s1_cfg,
            work_title=build.ws.title,
            issues=build.all_issues,
            on_progress=lambda done, total: s1_trk.progress("识别人物与地点", done, total, "段"),
            **({"signature_source": source.stage_doc} if appending else {}),
        )
        offline = build.general_llm is None
        if appending and s1_path.is_file():
            previous = EntitiesRawDocument.model_validate_json(s1_path.read_text(encoding="utf-8"))
            source.stage_reuse.get("s1_entities", source.reuse).candidates(previous, raw_entities)
            offline = offline and _offline_cast(build)
            add_speaking_subjects(
                source.stage_doc,
                raw_entities.characters,
                fallback={p.id for p in source.stage_doc.paragraphs} if offline else None,
            )
        atomic_write_json(s1_path, raw_entities)
        build.cache.state["s1_entities"] = {
            "raw_key": s1_raw_key,
            "effective_key": s1_raw_key,
            "offline": offline,
        }
        build.stage_records.append(
            s1_trk.finish(
                stage_cached=False,
                detail=(
                    f"角色候选 {len(raw_entities.characters)} 项 · "
                    f"地点候选 {len(raw_entities.locations)} 项"
                ),
            )
        )
    source.checkpoint(build, "s1_entities", need_s1)
    return raw_entities


def _offline_cast(build: BuildContext) -> bool:
    # Older workspaces recorded the offline flag only for annotations.
    state = build.cache.state
    return state.get("s1_entities", {}).get(
        "offline", state.get("s4_annotate", {}).get("offline", False)
    )


def _limit_single_source_cues(
    document: SourceDocument, raw: EntitiesRawDocument, trusted: set[str]
) -> None:
    """A cast entry inferred from this very signature is not independent evidence."""
    # An overlap between S1 windows counts once. Names in headings, unrelated
    # aliases and chapters outside the selected view cannot corroborate a tag.
    paragraphs = {p.id: p.text for p in document.paragraphs if not p.is_heading}
    sources: dict[str, set[str]] = defaultdict(set)
    for candidate in raw.characters:
        for name in (candidate.name, *candidate.aliases):
            sources[name].update(
                pid for pid in candidate.mention_paragraphs if name in paragraphs.get(pid, "")
            )
    # A later S1 chunk can list the name without its earlier self-introduction.
    introductions = introduced_names(document)
    for seg in document.segments:
        if seg.id in introductions and seg.paragraph_id in paragraphs:
            sources[introductions[seg.id]].add(seg.paragraph_id)
    tags = {s.id: s.paragraph_id for s in document.segments if s.kind == "narration"}
    unsupported = unsupported_labels(set(sources), paragraphs)
    for seg in document.segments:
        for cue in seg.attribution_cues:
            name = cue.mention_text
            if (
                cue.strength != "strong"
                or cue.mention_source != "known_name"
                or not name
                or name in trusted
            ):
                continue
            pid = tags.get(cue.narration_segment_id or "", seg.paragraph_id)
            if name in unsupported or not sources[name] or sources[name] == {pid}:
                cue.strength = "medium"


def _edited_cast(build: BuildContext) -> set[str]:
    ids = {
        cid
        for entry in build.overrides.entries
        if entry.op in ENTITY_OPS
        for cid in (entry.target, *(entry.sources or []))
        if cid
    }
    for entry in build.overrides.entries:
        if entry.op == "set_speaker" or (
            entry.op == "set_block_field" and entry.field in {"actor", "target", "with_character"}
        ):
            if isinstance(entry.value, str):
                ids.add(entry.value)
        if entry.op in {"set_scene_field", "set_block_field"} and isinstance(entry.value, list):
            if entry.field in {"characters_present", "speaker_members"}:
                ids.update(cid for cid in entry.value if isinstance(cid, str))
            elif entry.field == "staging_events":
                for event in entry.value:
                    if isinstance(event, dict):
                        for key in ("subjects", "anchors"):
                            if isinstance(event.get(key), list):
                                ids.update(c for c in event[key] if isinstance(c, str))
    return ids


def _refresh_cast(
    table: EntityTable,
    source: SourceScope,
    raw: EntitiesRawDocument,
    edited: set[str],
    issues: list[Issue],
    *,
    offline: bool,
) -> None:
    """Recheck legacy automatic names on the effective copy only."""
    doc = source.stage_doc
    legacy = [
        c
        for c in table.characters
        if c.display_name in EPISODIC_TITLES
        and not c.is_episodic
        and not c.aliases
        and c.id not in edited
        and c.display_name not in source.ing_cfg.cues.known_names
    ]
    if legacy:
        signed = extract_open_speech_subjects(doc, excluded=_reported_quotes(doc))
        for c in legacy:
            c.mention_paragraphs = sorted(
                set(c.mention_paragraphs).union(signed.get(c.display_name, ()))
            )
        taken = set(table.id_registry.values()) | {c.id for c in table.characters}
        count = len(legacy)
        _separate_local_roles(legacy, {}, doc, table.id_registry, taken)
        table.characters.extend(legacy[count:])
    names = {n for c in table.characters for n in (c.display_name, *c.aliases)}
    paragraphs = {p.id: p.text for p in doc.paragraphs if not p.is_heading}
    rejected = unsupported_labels(names, paragraphs)
    if not rejected:
        return
    removed = set()
    for ch in table.characters:
        labels = rejected.intersection((ch.display_name, *ch.aliases))
        if not labels:
            continue
        if ch.id in edited or ch.display_name in source.ing_cfg.cues.known_names:
            issues.append(
                Issue(
                    level="warning",
                    code="S2_EDITED_LABEL",
                    location=ch.id,
                    message=f"已保留人工指定的人物称谓「{'、'.join(sorted(labels))}」，请核对原文。",
                )
            )
            continue
        if ch.display_name in labels:
            removed.add(ch.id)
        ch.aliases = [name for name in ch.aliases if name not in labels]
        for name in labels:
            table.id_registry.pop(name, None)
    table.characters = [c for c in table.characters if c.id not in removed]
    table.id_redirects = {k: v for k, v in table.id_redirects.items() if v not in removed}
    table.id_registry = {k: v for k, v in table.id_registry.items() if v not in removed}
    table.merge_decisions = [
        d
        for d in table.merge_decisions
        if d.canonical_id not in removed and d.candidate_id not in removed
    ]
    if not removed:
        return
    # Repeat S1's signature pass without the old cast's own feedback.
    source.artifact.invalidate()
    extract_attribution_cues(doc.segments, source.ing_cfg.cues)
    candidates = raw.model_copy(deep=True).characters
    count = len(candidates)
    add_speaking_subjects(doc, candidates, fallback=set(paragraphs) if offline else None)
    added = candidates[count:]
    rejected |= unsupported_labels(names | {c.name for c in added}, paragraphs)
    for candidate in added:
        name = candidate.name
        if name in names or name in rejected or name in table.id_registry:
            continue
        cid = character_id(name, set(table.id_registry.values()) | {c.id for c in table.characters})
        pid, sid = _find_first_mention(name, doc)
        table.characters.append(
            EntityCharacter(
                id=cid,
                display_name=name,
                first_named_paragraph=pid,
                first_named_segment_id=sid,
                mention_count=candidate.mention_count,
                mention_paragraphs=candidate.mention_paragraphs,
            )
        )
        table.id_registry[name] = cid


def merge_input_key(build: BuildContext, source: SourceScope) -> str:
    s1_path = build.art / "10_entities_raw.json"
    cfg = build.settings.st_cfg.get("s2_merge")
    return sha256_text(
        f"{MERGE_REVISION}:{_file_sha256(s1_path)}:{source.scope_key}:"
        f"{build.llm_fp}:{sorted(build.ws_vocab.expressions)}"
        + (f":{dump_canonical_json(cfg)}" if cfg is not None else "")
    )


def merge_cast(
    build: BuildContext, source: SourceScope, raw_entities: EntitiesRawDocument, merge_entities
) -> tuple[EntityTable, list[str]]:
    s2_raw_cfg = build.settings.st_cfg.get("s2_merge", {})
    reg_path = build.art / "id_registry.json"
    read_reg_path = (
        build.ws.artifacts_dir / "id_registry.json"
        if build.preview and not reg_path.is_file()
        else reg_path
    )
    existing_reg: dict[str, str] = (
        json.loads(read_reg_path.read_text(encoding="utf-8")) if read_reg_path.is_file() else {}
    )
    s2_raw_path = build.art / "20_entities.raw.json"
    s2_path = build.art / "20_entities.json"
    prior_locations = (
        EntityTable.model_validate_json(s2_path.read_text(encoding="utf-8")).locations
        if (
            build.options.replay_semantics
            or build.cache.reuse_identity_edits
            or source.previous_chapters
        )
        and s2_path.is_file()
        else []
    )
    s2_raw_key = merge_input_key(build, source)
    s2_eff_key = sha256_text(f"{s2_raw_key}:{_overrides_hash(build.overrides, ENTITY_OPS)}")
    s2_trk = _StageMetricsTracker(
        "s2_merge", build.llm, prompt_version="v1", on_progress=build.on_progress
    )
    need_s2_raw, need_s2_eff = build.cache.decide(
        2, "s2_merge", s2_raw_key, s2_eff_key, s2_path, s2_raw_path
    )
    if not need_s2_raw and not need_s2_eff:
        entities = EntityTable.model_validate_json(s2_path.read_text(encoding="utf-8"))
        # Hand-authored casts may omit the fallback used when dialogue is re-annotated.
        if not any(c.id == "char_unknown" for c in entities.characters):
            entities.characters.append(unknown_speaker())
        build.stage_records.append(s2_trk.finish(stage_cached=True))
    else:
        edited = _edited_cast(build)
        if need_s2_raw or not s2_raw_path.is_file():
            prior = (
                EntityTable.model_validate_json(s2_raw_path.read_bytes())
                if (source.incremental or edited) and s2_raw_path.is_file()
                else None
            )
            s2_cfg = S2Config(
                first_person_threshold=int(s2_raw_cfg.get("first_person_threshold", 1)),
                merge_review_threshold=float(s2_raw_cfg.get("merge_review_threshold", 0.7)),
                prompt_version=str(s2_raw_cfg.get("prompt_version", "v1")),
            )
            raw_table = merge_entities(
                raw_entities,
                source.stage_doc,
                existing_registry=existing_reg,
                offline_extraction=_offline_cast(build),
                prior_locations=prior_locations if source.incremental else (),
                prior_decisions=prior.merge_decisions if source.incremental and prior else (),
                review_paragraphs={p.id for p in source.pending_doc.paragraphs}
                if source.pending_chapters
                else None,
                vocab=build.ws_vocab,
                llm=build.llm if build.options.identity_review else build.general_llm,
                cfg=s2_cfg,
                work_title=build.ws.title,
                issues=build.all_issues,
            )
            if prior and edited:
                missing = (
                    edited - {c.id for c in raw_table.characters} - raw_table.id_redirects.keys()
                )
                for ch in prior.characters:
                    if ch.id in missing and any(
                        ch.display_name in p.text for p in source.stage_doc.paragraphs
                    ):
                        raw_table.characters.append(ch)
                        raw_table.id_registry[ch.display_name] = ch.id
            atomic_write_json(s2_raw_path, raw_table)
        else:
            raw_table = EntityTable.model_validate_json(s2_raw_path.read_text(encoding="utf-8"))
        entities = apply_entity_overrides(raw_table, build.overrides, source.doc, build.all_issues)
        edited.update({c.id for c in entities.characters} - {c.id for c in raw_table.characters})
        offline = _offline_cast(build)
        _refresh_cast(entities, source, raw_entities, edited, build.all_issues, offline=offline)
        if (
            build.options.replay_semantics
            and not need_s2_raw
            and offline
            and not build.cache.state["s2_merge"].get("identity_review")
        ):
            refresh_pending_links(entities, source.stage_doc, edited)
        known_location_ids = {location.id for location in entities.locations}
        entities.locations.extend(
            location for location in prior_locations if location.id not in known_location_ids
        )
        atomic_write_json(s2_path, entities)
        atomic_write_json(reg_path, entities.id_registry)
        build.cache.state["s2_merge"] = {
            "raw_key": s2_raw_key if need_s2_raw else build.cache.state["s2_merge"]["raw_key"],
            "effective_key": s2_eff_key,
            "identity_review": (
                bool(build.llm and build.options.identity_review)
                if need_s2_raw
                else bool(build.cache.state["s2_merge"].get("identity_review"))
            ),
        }
        named_chars = [
            c.display_name
            for c in entities.characters
            if c.id not in ("char_unknown", "char_crowd")
        ]
        build.stage_records.append(
            s2_trk.finish(
                stage_cached=not need_s2_raw,
                detail=f"共 {len(named_chars)} 位登场人物"
                + (f"（{'、'.join(named_chars[:6])}）" if named_chars else ""),
            )
        )

    source.checkpoint(build, "s2_merge", need_s2_raw)
    known_names = refresh_cast_cues(
        build,
        source,
        entities,
        raw_entities,
        save=source.incremental or source.need_s0 or need_s2_raw or need_s2_eff,
    )

    if build.prepare_story_brief is not None:
        build.settings.story_brief = build.prepare_story_brief(source.doc, entities) or ""
    return entities, known_names


def refresh_cast_cues(
    build: BuildContext,
    source: SourceScope,
    entities: EntityTable,
    raw_entities: EntitiesRawDocument,
    *,
    save: bool = True,
) -> list[str]:
    known_names = [
        name
        for c in entities.characters
        if c.id not in ("char_unknown", "char_crowd")
        for name in [c.display_name, *c.aliases]
    ]
    state = build.cache.state["s0_ingest"]
    # The effective cast and the selected evidence can change independently of the manuscript.
    cast_key = sha256_text(
        dump_canonical_json(
            [
                state["cue_revision"],
                source.s0_raw_key,
                source.ing_cfg.cues.model_dump(mode="json"),
                known_names,
            ]
        )
    )
    key = sha256_text(
        dump_canonical_json([cast_key, source.scope_key, raw_entities.model_dump(mode="json")])
    )
    stamp = {
        "cast": cast_key,
        "key": key,
        "chapters": sorted(c.id for c in source.stage_doc.chapters),
    }
    if (
        not build.preview
        and source.artifact.sha256
        and state.get("cast_cues") == {**stamp, "sha256": source.artifact.sha256}
    ):
        return known_names
    # A cumulative selection includes every chapter whose cue strength was previously limited.
    same_cast = source.previous_cast_key == cast_key
    segments = _cue_segments(source) if same_cast else source.doc.segments
    source.previous_cast_key = None
    source.artifact.invalidate()
    extract_attribution_cues(segments, source.ing_cfg.cues, known_names=known_names)
    _limit_single_source_cues(
        source.stage_doc, raw_entities, {"我", *source.ing_cfg.cues.known_names}
    )
    if save and not build.preview:
        unchanged = None
        if (
            same_cast
            and source.previous_cues is not None
            and source.previous_cues == _cue_snapshot(segments)
        ):
            unchanged = state["cast_cues"]["sha256"]
        source.artifact.save(source.s0_path, source.doc, unchanged=unchanged)
        state["cast_cues"] = {**stamp, "sha256": source.artifact.sha256}
    source.previous_cues = None
    return known_names
