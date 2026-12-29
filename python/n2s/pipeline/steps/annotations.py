"""Annotate selected segments, preserve earlier reviews, and register discovered speakers."""

import json

from n2s.core.ids import sha256_text
from n2s.core.io import atomic_write_json, dump_canonical_json
from n2s.core.models import OverridesFile
from n2s.core.models_internal import (
    EntitiesRawDocument,
    EntityTable,
    Issue,
    RawCharacterCandidate,
    SceneAnnotationsDocument,
)
from n2s.pipeline.cache import (
    ANNOTATION_REVISION,
    MERGE_REVISION,
    _file_sha256,
    _overrides_hash,
)
from n2s.pipeline.context import BuildContext
from n2s.pipeline.metrics import _StageMetricsTracker
from n2s.pipeline.overrides import (
    ANNOTATION_OPS,
    ENTITY_OPS,
    apply_annotation_overrides,
    apply_entity_overrides,
    relocate_segment_anchor,
)
from n2s.pipeline.source import SourceScope
from n2s.pipeline.steps.entities import refresh_cast_cues
from n2s.pipeline.steps.scenes import SceneSelection, scene_effective_key, scene_input_key
from n2s.stages.ai.s4_annotate import (
    S4Config,
    rebind_confirmed_speakers,
    refresh_reused_annotations,
)
from n2s.stages.ai.speaker_audit import audit_speakers, prepare_audit
from n2s.stages.ai.speaker_memory import SPEAKER_MEMORY_REVISION, SpeakerMemory, reconcile_speakers
from n2s.stages.det.story_ledger import project_story


def build_annotations(
    build: BuildContext,
    source: SourceScope,
    selection: SceneSelection,
    raw_entities: EntitiesRawDocument,
    known_names: list[str],
    annotate_segments,
) -> SceneAnnotationsDocument:
    s4_raw_cfg = build.settings.st_cfg.get("s4_annotate", {})
    s1_path = build.art / "10_entities_raw.json"
    reg_path = build.art / "id_registry.json"
    s2_raw_path = build.art / "20_entities.raw.json"
    s2_path = build.art / "20_entities.json"
    s3_path = build.art / "30_scenes.json"
    build.build_counts.update(
        characters=sum(
            c.id not in ("char_unknown", "char_crowd") for c in selection.entities.characters
        ),
        pending_merges=sum(d.needs_review for d in selection.entities.merge_decisions),
    )
    s4_raw_path = build.art / "40_annotations.raw.json"
    s4_path = build.art / "40_annotations.json"
    memory_path = build.art / "41_speaker_memory.json"
    s4_prompt_version = str(s4_raw_cfg.get("prompt_version", "v5"))
    suppressed = {
        sid
        for entry in build.overrides.entries
        if entry.op == "suppress_memory"
        and (sid := relocate_segment_anchor(entry, source.doc, build.all_issues))
    }

    def annotation_input_key() -> str:
        return sha256_text(
            f"{ANNOTATION_REVISION}:{s4_prompt_version}:{source.scope_key}"
            f":{build.settings.tier_defaults['s4_win']}:{dump_canonical_json(s4_raw_cfg)}"
            f":{_file_sha256(s2_path)}:{_file_sha256(s3_path)}:{build.llm_fp}"
            + (f":style={build.settings.style_s4}" if build.settings.style_s4 else "")
        )

    def effective_key(raw_key: str) -> str:
        edits = _overrides_hash(build.overrides, ANNOTATION_OPS)
        notes = [n.model_dump() for n in raw_entities.memories]
        ledger = sha256_text(dump_canonical_json(["story5", notes, sorted(suppressed)]))
        return sha256_text(f"{raw_key}:{edits}:{SPEAKER_MEMORY_REVISION}:{ledger}")

    s4_raw_key = annotation_input_key()
    s4_eff_key = effective_key(s4_raw_key)
    previous_memory = SpeakerMemory.read(memory_path, reuse_receipts=True)
    s4_trk = _StageMetricsTracker(
        "s4_annotate", build.llm, prompt_version=s4_prompt_version, on_progress=build.on_progress
    )
    need_s4_raw, need_s4_eff = build.cache.decide(
        4, "s4_annotate", s4_raw_key, s4_eff_key, s4_path, s4_raw_path
    )
    cached = not need_s4_raw and not need_s4_eff and previous_memory is not None
    if cached:
        annotations_doc = SceneAnnotationsDocument.model_validate_json(
            s4_path.read_text(encoding="utf-8")
        )
        build.stage_records.append(s4_trk.finish(stage_cached=True))
    else:
        prev_raw_anns = (
            SceneAnnotationsDocument.model_validate_json(s4_raw_path.read_text(encoding="utf-8"))
            if s4_raw_path.is_file()
            else None
        )
        if need_s4_raw or prev_raw_anns is None:
            if prev_raw_anns and source.pending_chapters:
                relocate = source.stage_reuse.get("s4_annotate", source.reuse).segment
                if previous_memory is not None:
                    previous_memory.audits = {
                        new_id: proof.model_copy(
                            update={
                                "reading": proof.reading.model_copy(update={"segment_id": new_id})
                            }
                        )
                        for old_id, proof in previous_memory.audits.items()
                        if proof.reading.segment_id == old_id and (new_id := relocate(old_id))
                    }
                    previous_memory.reviews = {
                        new_id: proof
                        for old_id, proof in previous_memory.reviews.items()
                        if (new_id := relocate(old_id))
                    }
                prev_raw_anns.annotations = [
                    a.model_copy(
                        update={
                            "segment_id": sid,
                            "speaker_anchor": relocate(a.speaker_anchor)
                            if a.speaker_anchor
                            else None,
                        }
                    )
                    for a in prev_raw_anns.annotations
                    if (sid := relocate(a.segment_id))
                ]
            confirmed = {}
            if prev_raw_anns and selection.only_seg_ids is not None:
                prior = apply_annotation_overrides(
                    prev_raw_anns,
                    OverridesFile(
                        entries=[
                            e.model_copy(deep=True)
                            for e in build.overrides.entries
                            if e.op in ("set_speaker", "set_block_type")
                        ]
                    ),
                    source.doc,
                )
                confirmed = {
                    a.segment_id: selection.entities.id_redirects.get(a.speaker, a.speaker)
                    if a.block_type == "dialogue" and a.speaker and a.speaker != "char_unknown"
                    else None
                    for a in prior.annotations
                    if a.evidence == "override" and a.segment_id not in selection.only_seg_ids
                }
            before_ids = {c.id for c in selection.entities.characters}
            s4_cfg = S4Config(
                speakers_only=build.options.speakers_only,
                on_speakers=lambda done, total: s4_trk.progress(
                    "判定说话人",
                    done,
                    total,
                    "批",
                    stage_progress=None if build.options.speakers_only else 0.5 * done / total,
                ),
                on_performance=lambda done, total: s4_trk.progress(
                    "标注情绪与动作",
                    done,
                    total,
                    "批",
                    stage_progress=0.5 + 0.5 * done / total,
                ),
                window_paragraphs=int(
                    s4_raw_cfg.get("window_paragraphs", build.settings.tier_defaults["s4_win"])
                ),
                context_paragraphs=int(s4_raw_cfg.get("context_paragraphs", 2)),
                max_segment_chars=int(s4_raw_cfg.get("max_segment_chars", 400)),
                concurrency=int(s4_raw_cfg.get("concurrency", 4)),
                review_threshold=float(s4_raw_cfg.get("review_threshold", 0.7)),
                prompt_version=s4_prompt_version,
                known_names=known_names,
            )
            raw_anns = annotate_segments(
                source.doc,
                selection.entities,
                llm=build.llm,
                cfg=s4_cfg,
                work_title=build.ws.title,
                vocab=build.ws_vocab,
                issues=build.all_issues,
                scene_plans=selection.scene_plans,
                only_segment_ids=selection.only_seg_ids,
                output_segment_ids=selection.preview_segments,
                previous=prev_raw_anns,
                readable_paragraph_ids={p.id for p in source.stage_doc.paragraphs},
                confirmed_speakers=confirmed,
            )
            recovered = [c for c in selection.entities.characters if c.id not in before_ids]
            if recovered:
                raw_table = EntityTable.model_validate_json(s2_raw_path.read_text(encoding="utf-8"))
                for ch in recovered:
                    raw_entities.characters.append(
                        RawCharacterCandidate(
                            name=ch.display_name,
                            mention_count=ch.mention_count,
                            mention_paragraphs=ch.mention_paragraphs,
                        )
                    )
                    raw_table.characters.append(ch)
                recovered_ids = {ch.id for ch in recovered}
                raw_table.id_registry.update(
                    (key, cid)
                    for key, cid in selection.entities.id_registry.items()
                    if cid in recovered_ids
                )
                atomic_write_json(s1_path, raw_entities)
                atomic_write_json(s2_raw_path, raw_table)
                updated = apply_entity_overrides(
                    raw_table, build.overrides, source.doc, build.all_issues
                )
                known = {loc.id for loc in updated.locations}
                updated.locations.extend(
                    loc for loc in selection.entities.locations if loc.id not in known
                )
                selection.entities = updated
                refresh_cast_cues(build, source, updated, raw_entities)
                atomic_write_json(s2_path, selection.entities)
                atomic_write_json(reg_path, selection.entities.id_registry)
                s2_raw_key = sha256_text(
                    f"{MERGE_REVISION}:{_file_sha256(s1_path)}:{source.scope_key}:"
                    f"{build.llm_fp}:{sorted(build.ws_vocab.expressions)}"
                )
                build.cache.state["s2_merge"] = {
                    "raw_key": s2_raw_key,
                    "identity_review": bool(build.llm and build.options.identity_review),
                    "effective_key": sha256_text(
                        f"{s2_raw_key}:{_overrides_hash(build.overrides, ENTITY_OPS)}"
                    ),
                }
                s3_raw_key = scene_input_key(build, source)
                build.cache.state["s3_scenes"] = {
                    "raw_key": s3_raw_key,
                    "effective_key": scene_effective_key(build, s3_raw_key),
                }
                s4_raw_key = annotation_input_key()
                s4_eff_key = effective_key(s4_raw_key)
            atomic_write_json(s4_raw_path, raw_anns)
        else:
            raw_anns = prev_raw_anns
        saved = build.cache.state.get("s0_ingest", {}).get("built_chapters", {})
        offline = build.cache.state.get("s4_annotate", {}).get(
            "offline", saved.get("llm") == "offline"
        )
        if prev_raw_anns is not None and (not need_s4_raw or selection.only_seg_ids is not None):
            refresh_reused_annotations(
                source.stage_doc,
                selection.entities,
                selection.scene_plans,
                raw_anns,
                selection.only_seg_ids if need_s4_raw else set(),
                offline,
                build.ws_vocab,
            )
            if need_s4_raw:
                offline = offline and build.llm is None
        else:
            offline = build.llm is None
        annotations_doc = apply_annotation_overrides(
            raw_anns, build.overrides, source.doc, build.all_issues
        )
        challenges = prepare_audit(
            annotations_doc, source.stage_doc, selection.entities, selection.scene_plans
        )
        memory = reconcile_speakers(
            annotations_doc,
            source.stage_doc,
            selection.entities,
            llm=build.llm if need_s4_raw else None,
            targets=selection.only_seg_ids,
            issues=build.all_issues,
            previous=previous_memory,
            disputed={case.segment_id for case in challenges},
            model_key=build.llm_fp,
        )
        audit_speakers(
            annotations_doc,
            source.stage_doc,
            selection.entities,
            memory,
            llm=build.llm if need_s4_raw else None,
            previous=previous_memory,
            targets=selection.only_seg_ids,
            model_key=build.llm_fp,
            issues=build.all_issues,
            plans=selection.scene_plans,
            prepared=challenges,
        )
        rebind_confirmed_speakers(annotations_doc, source.stage_doc, selection.entities)
        if selection.preview_segments is not None:
            annotations_doc.annotations = [
                ann
                for ann in annotations_doc.annotations
                if ann.segment_id in selection.preview_segments
            ]
    protected = {
        entry.anchor.segment
        for entry in build.overrides.entries
        if entry.op in ANNOTATION_OPS and entry.anchor and not entry.orphaned
    }
    pinned = {}
    characters = {c.id: c for c in selection.entities.characters}
    profile_fields = {
        "persona",
        "habits",
        "default_expression",
        "description",
        "group",
        "aliases",
        "catchphrases",
    }
    for edit in build.overrides.entries:
        cid = edit.target
        if edit.op == "add_character" and isinstance(edit.value, dict):
            cid = edit.value.get("id") or cid
        if edit.orphaned or not isinstance(cid, str) or cid not in characters:
            continue
        if edit.op == "add_character":
            fields = profile_fields
        elif edit.op == "set_alias":
            fields = {"aliases"}
        elif edit.op == "set_character_field" and edit.field in profile_fields:
            fields = {edit.field}
        else:
            continue
        pinned.setdefault(cid, {}).update({k: getattr(characters[cid], k) for k in fields})
    selection.ledger = project_story(
        source.doc,
        selection.scene_plans,
        selection.entities,
        annotations_doc,
        raw_entities.memories,
        suppressed,
        protected,
        raw_entities.characters,
        pinned,
    )
    atomic_write_json(
        build.art / "story_ledger.json", selection.ledger.snapshot(build.settings.visual_style)
    )
    if not cached:
        atomic_write_json(s4_path, annotations_doc)
        atomic_write_json(memory_path, memory)
        build.cache.state["s4_annotate"] = {
            "offline": offline,
            "revision": ANNOTATION_REVISION
            if need_s4_raw
            else build.cache.state["s4_annotate"].get("revision", ""),
            "raw_key": s4_raw_key
            if need_s4_raw or build.cache.reuse_identity_edits
            else build.cache.state["s4_annotate"]["raw_key"],
            "effective_key": s4_eff_key,
        }
        build.stage_records.append(
            s4_trk.finish(
                stage_cached=not need_s4_raw,
                detail=f"已标注 {len(annotations_doc.annotations)} 个片段，"
                f"待确认 {sum(a.needs_review for a in annotations_doc.annotations)} 处",
            )
        )
    source.checkpoint(build, "s4_annotate", need_s4_raw, selection.only_seg_ids)

    # Keep the original omission on the queue until this segment has evidence.
    # A cached build or a later batch cannot silently clear a missing segment.
    prior_issues_file = build.art / "issues.json"
    if prior_issues_file.is_file() and (not need_s4_raw or selection.only_seg_ids is not None):
        output_ids = {a.segment_id for a in annotations_doc.annotations}
        recorded = {(issue.code, issue.location) for issue in build.all_issues}
        for item in json.loads(prior_issues_file.read_bytes()).get("issues", []):
            if item.get("code") not in ("S4_SEGMENT_MISSING", "S4_SPEAKER_MISSING") and not (
                item.get("code") == "S4_SPEAKER_CONFLICT"
                and not need_s4_raw
                and not need_s4_eff
                and previous_memory
            ):
                continue
            sid = item.get("location")
            if source.pending_chapters and sid and need_s4_raw:
                sid = source.stage_reuse.get("s4_annotate", source.reuse).segment(sid)
            if (
                sid in output_ids
                and (not need_s4_raw or sid not in (selection.only_seg_ids or ()))
                and (item["code"], sid) not in recorded
            ):
                build.all_issues.append(Issue.model_validate({**item, "location": sid}))
                recorded.add((item["code"], sid))
    for a in annotations_doc.annotations:
        if not a.needs_review:
            continue
        if a.speaker_basis == "uncertain_quote_role":
            code = "S4_QUOTE_ROLE_UNCERTAIN"
            message = "相邻旁白有心理描写，缺少明确发言提示，请核对这句是对白还是心声。"
        elif a.block_type == "thought" and a.speaker in (None, "char_unknown"):
            code = "S4_THINKER_UNRESOLVED"
            message = "这句已标为心声，尚无法确认是谁在想，请核对附近的人物和称呼。"
        else:
            continue
        build.all_issues.append(
            Issue(level="warning", code=code, location=a.segment_id, message=message)
        )
    resolved = {
        a.segment_id
        for a in annotations_doc.annotations
        if not a.needs_review
        and (a.block_type == "narration" or a.speaker not in (None, "char_unknown"))
    }
    build.all_issues[:] = [
        item
        for item in build.all_issues
        if item.code != "S4_SPEAKER_MISSING" or item.location not in resolved
    ]
    return annotations_doc
