"""S4 片段标注入口和演出请求。独立评测仍通过 S4Annotator.annotate 输出预测。"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from pydantic import BaseModel

from n2s.core.ids import character_id
from n2s.core.models_internal import (
    EntityTable,
    Issue,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    Segment,
    SegmentAnnotation,
    SourceDocument,
)
from n2s.core.vocab import Vocab, load_vocab
from n2s.eval.models import Character, PredictedSegment, PredictionDocument
from n2s.eval.rules import predict as predict_rules
from n2s.llm import (
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    Sampling,
)
from n2s.llm.prompts import load_prompt
from n2s.stages.ai.quote_roles import quote_contexts
from n2s.stages.ai.s4_context import (
    CharacterRefs,
    S4Config,
    Window,
    _scenes_by_paragraph,
    annotation_scope,
    group_segments,
    performance_batches,
)
from n2s.stages.ai.s4_context import (
    build_windows as build_windows,
)
from n2s.stages.ai.s4_performance import (
    AnnotationItem,
    PerformanceSuggestion,
    _narration_actor,
    assemble_annotations,
)
from n2s.stages.ai.s4_speakers import (
    ANONYMOUS_LABEL,
    CONF_EXPLICIT_TAG,
    _quoted_alias,
    lock_quotes,
)
from n2s.stages.ai.s4_speakers import (
    rebind_confirmed_speakers as rebind_confirmed_speakers,
)

CONF_EXPLICIT_CONFLICT = 0.4
CONF_TURN_TAKING_CAP = 0.8
CONF_IMPLICIT_CAP = 0.6


class AnnotateResponse(BaseModel):
    segments: list[AnnotationItem]


def annotate_segments(
    document: SourceDocument,
    entities: EntityTable,
    llm: LLMClient | None = None,
    cfg: S4Config | None = None,
    *,
    work_title: str = "",
    vocab: Vocab | None = None,
    issues: list[Issue] | None = None,
    scene_plans: ScenePlanDocument | None = None,
    only_segment_ids: set[str] | None = None,
    output_segment_ids: set[str] | None = None,
    previous: SceneAnnotationsDocument | None = None,
    readable_paragraph_ids: set[str] | None = None,
    confirmed_speakers: dict[str, str | None] | None = None,
) -> SceneAnnotationsDocument:
    """锁定引语归属后再标演出。可读范围、重跑目标和输出范围由同一份 scope 决定。"""
    config = cfg or S4Config(
        known_names=[
            name
            for c in entities.characters
            if c.id not in ("char_unknown", "char_crowd")
            for name in [c.display_name, *c.aliases]
        ],
    )
    voc = vocab or load_vocab()
    sink = issues if issues is not None else []
    scope = annotation_scope(
        document,
        scene_plans,
        readable_paragraph_ids,
        only_segment_ids,
        output_segment_ids,
        previous,
    )
    locked, refs = lock_quotes(scope, entities, config, llm, confirmed_speakers, sink)
    suggestions = {}
    if llm is not None and not config.speakers_only:
        annotator = S4Annotator(llm, config)
        annotator.work_title = work_title or document.source_name
        annotator.locked = {
            sid: _speaker_hint(ann, refs) for sid, ann in locked.items() if scope.requested(sid)
        }
        suggestions = annotator.collect_performance(
            scope.document,
            scope.grouped,
            scope.scenes if scope.scoped else None,
            refs if scope.scoped else None,
            scope.targets,
        )
        sink.extend(annotator.issues)
    return assemble_annotations(scope, refs, locked, suggestions, voc)


def refresh_reused_annotations(
    document: SourceDocument,
    entities: EntityTable,
    plans: ScenePlanDocument,
    previous: SceneAnnotationsDocument,
    fresh: set[str],
    offline: bool,
    vocab: Vocab,
) -> None:
    """Replay changed scenes in memory, before projecting manual edits onto the result."""
    scenes = _scenes_by_paragraph(document, plans)
    refs = CharacterRefs(entities.characters, document.paragraphs, document.segments)
    redirects = entities.id_redirects
    valid = {
        None,
        *refs.characters,
        *(old for old, new in redirects.items() if new in refs.characters),
    }
    segments = {s.id: s for s in document.segments if s.paragraph_id in scenes}
    contexts = quote_contexts(document, scenes)
    changed = set()
    lost_speaker = set()
    for a in previous.annotations:
        sid = a.segment_id
        if sid in fresh or sid not in segments:
            continue
        seg = segments[sid]
        speaker = redirects.get(a.speaker, a.speaker)
        # Expire only the generated mask, before replaying explicit nameplates.
        if a.display_name_override == ANONYMOUS_LABEL and a.presence != "silhouette":
            person = refs.characters.get(speaker or "")
            reveal = person.first_named_segment_id if person else None
            if (
                reveal in refs.segment_order
                and refs.segment_order[reveal] < refs.segment_order[sid]
            ):
                a.display_name_override = None
        if (
            offline
            and a.target
            and redirects.get(a.target, a.target) == (speaker or redirects.get(a.actor, a.actor))
        ):
            # Merged aliases no longer count as two participants in the scene.
            changed.add(sid)
        if a.speaker not in valid or (a.speaker_anchor and a.speaker_anchor not in segments):
            lost_speaker.add(sid)
        if (
            a.block_type == "dialogue"
            and sid in contexts
            and contexts[sid].kind == "private_thought"
        ):
            lost_speaker.add(sid)
        if {a.actor, a.target, a.with_character, *a.speaker_members} - valid or any(
            {*event.subjects, *event.anchors} - valid for event in a.staging_events
        ):
            changed.add(sid)
        if offline and seg.kind == "narration" and a.block_type == "narration":
            if _narration_actor(seg, refs) != redirects.get(a.actor, a.actor):
                changed.add(sid)
        if offline and a.block_type == "dialogue":
            if a.speaker == "char_unknown" and _quoted_alias(seg, refs):
                changed.add(sid)
            tags = refs.tagged(seg)
            direct = refs.tagged(seg, strong_only=True) == {speaker}
            if direct != (a.evidence == "explicit_tag") or (len(tags) == 1 and speaker not in tags):
                changed.add(sid)
    for a in previous.annotations:
        if a.speaker_anchor in lost_speaker:
            lost_speaker.add(a.segment_id)
    affected = {
        scenes[segments[sid].paragraph_id].scene_key
        for sid in changed | lost_speaker
        if sid in segments
    }
    if not affected:
        return
    targets = {
        sid
        for sid, seg in segments.items()
        if sid not in fresh and scenes[seg.paragraph_id].scene_key in affected
    }
    replay = annotate_segments(
        document,
        entities,
        vocab=vocab,
        scene_plans=plans,
        previous=previous,
        only_segment_ids=targets,
        output_segment_ids=targets,
        readable_paragraph_ids={p.id for p in document.paragraphs},
    )
    by_id = {a.segment_id: a for a in replay.annotations}
    for i, old in enumerate(previous.annotations):
        new = by_id.get(old.segment_id)
        if new is None:
            continue
        if offline or (old.segment_id in lost_speaker and old.block_type != new.block_type):
            previous.annotations[i] = new
            continue
        # A model may have supplied independent acting cues even on the affected turn.
        if old.segment_id in lost_speaker or old.target not in valid:
            old.bond_change = None
        if old.segment_id in lost_speaker:
            for field in (
                "speaker",
                "speaker_members",
                "speaker_basis",
                "speaker_anchor",
                "speaker_reviewed",
                "speaker_can_anchor",
                "evidence",
                "confidence",
                "needs_review",
                "referred_as",
                "display_name_override",
            ):
                setattr(old, field, getattr(new, field))
        for field in ("actor", "target", "with_character"):
            if getattr(old, field) not in valid:
                setattr(old, field, getattr(new, field))
        old.speaker_members = [cid for cid in old.speaker_members if cid in valid]
        for event in old.staging_events:
            event.subjects = [cid for cid in event.subjects if cid in valid]
            event.anchors = [cid for cid in event.anchors if cid in valid]
        old.staging_events = [event for event in old.staging_events if event.subjects]


def _speaker_hint(ann: SegmentAnnotation, refs: CharacterRefs) -> str:
    if ann.block_type == "narration":
        return "narration 引词"
    character = refs.characters.get(ann.speaker or "")
    label = f"{character.id} {character.display_name}" if character else "char_unknown"
    role = "inner" if ann.block_type == "thought" else "spoken"
    return f"{label} ({role})"


def _cue_hint(segment: Segment) -> str:
    """把规则线索压成一行提示，代词线索也保留（提示这里有人说话）。"""
    parts = []
    for cue in segment.attribution_cues:
        mention = cue.mention_text or "?"
        parts.append(f"{cue.type}:{mention}/{cue.verb}")
    return "；".join(parts)


def _render_unit(
    grouped: dict[str, list[Segment]],
    ids: list[str],
    limit: int,
    *,
    target_ids: frozenset[str] | None = None,
    locked: dict[str, str] | None = None,
) -> str:
    """把段落渲染成给模型看的文本：段落号 + 片段号 + 类型 + 线索 + 原文。"""
    lines: list[str] = []
    for paragraph_id in ids:
        lines.append(f"[{paragraph_id}]")
        parts = grouped.get(paragraph_id, [])
        if len(parts) > 1 and any(part.kind == "quote" for part in parts):
            lines.append("连读原文：" + "".join(part.text for part in parts)[: limit * 2])
        for segment in grouped.get(paragraph_id, []):
            text = segment.text if len(segment.text) <= limit else segment.text[:limit] + "…"
            if len(segment.sentences) > 1:
                stop = segment.char_start + limit
                text = "\n".join(
                    f"  at_sentence={i} {sentence.text[: stop - sentence.char_start]}"
                    for i, sentence in enumerate(segment.sentences)
                    if sentence.char_start < stop
                )
                if segment.char_end > stop:
                    text += "…"
            kind = "引号" if segment.kind == "quote" else "叙述"
            hint = _cue_hint(segment)
            suffix = f"  〈线索 {hint}〉" if hint else ""
            if locked and segment.id in locked:
                suffix += f"  〈已锁定发言: {locked[segment.id]}〉"
            read_only = (
                "（只读）" if target_ids is not None and segment.id not in target_ids else ""
            )
            lines.append(f"{segment.id} [{kind}]{read_only} {text}{suffix}")
    return "\n".join(lines)


def _render_context(grouped: dict[str, list[Segment]], ids: list[str], limit: int) -> str:
    return _render_unit(grouped, ids, limit) if ids else ""


class S4Annotator:
    """把 ``LLMClient`` 包成“整篇文档 → 预测”的阶段。"""

    def __init__(self, client: LLMClient, cfg: S4Config | None = None) -> None:
        self.client = client
        self.cfg = cfg or S4Config()
        self.issues: list[Issue] = []
        self.work_title = ""
        self.suggestions: dict[str, PerformanceSuggestion] = {}
        self.locked: dict[str, str] = {}

    @property
    def raw_items_by_id(self) -> dict[str, AnnotationItem]:
        return {sid: suggestion.item for sid, suggestion in self.suggestions.items()}

    def _annotate_window(
        self,
        document: SourceDocument,
        grouped: dict[str, list[Segment]],
        window: Window,
        local_candidates: tuple[list[dict[str, str]], list[str]] | None,
        *,
        repair: bool = False,
    ) -> list[AnnotationItem]:
        candidate_rows, ambiguous_names = local_candidates or ([], [])
        target_ids = [
            seg.id
            for pid in window.paragraph_ids
            for seg in grouped.get(pid, [])
            if window.target_ids is None or seg.id in window.target_ids
        ]
        context = _render_context(grouped, window.context_ids, self.cfg.max_segment_chars)
        if window.resume_context:
            context = (window.resume_context + "\n" + context).rstrip()
        following = _render_context(grouped, window.following_ids, self.cfg.max_segment_chars)
        # Older prompt versions still get the same local context as a single read-only block.
        if self.cfg.prompt_version != "v5" and following:
            context = f"{context}\n下文（只读）：\n{following}".strip()
        prompt = load_prompt(
            "s4_annotate",
            self.cfg.prompt_version,
            work_title=self.work_title or document.source_name,
            known_names=(
                [row["name"] for row in candidate_rows]
                if local_candidates is not None
                else self.cfg.known_names
            ),
            candidate_rows=candidate_rows,
            ambiguous_names=ambiguous_names,
            scoped_targets=window.target_ids is not None,
            required_segment_ids=target_ids,
            repair=repair,
            unit_text=_render_unit(
                grouped,
                window.paragraph_ids,
                self.cfg.max_segment_chars,
                target_ids=window.target_ids,
                locked=self.locked,
            ),
            context_text=context,
            following_text=following,
        )
        if repair and prompt.json_schema:
            # Each render owns its schema. The gateway also receives the exact IDs when
            # it falls back to JSON-object mode and supplies the schema as instructions.
            segments = prompt.json_schema.get("properties", {}).get("segments", {})
            segment_id = segments.get("items", {}).get("properties", {}).get("segment_id")
            if isinstance(segment_id, dict):
                segments["minItems"] = segments["maxItems"] = len(target_ids)
                segment_id["enum"] = target_ids
        try:
            return self._request_performance(prompt, repair)
        except ContextOverflow:
            if len(window.paragraph_ids) <= 1:
                raise
            # Reduce output and source together. Never retry an intact oversized
            # window. A successful half remains usable if its sibling is truncated.
            mid = len(window.paragraph_ids) // 2
            rows = []
            for pids in (window.paragraph_ids[:mid], window.paragraph_ids[mid:]):
                if window.target_ids is not None and not any(
                    s.id in window.target_ids for pid in pids for s in grouped.get(pid, [])
                ):
                    continue
                half = replace(window, paragraph_ids=pids, context_ids=[], following_ids=[])
                try:
                    rows.extend(
                        self._annotate_window(
                            document, grouped, half, local_candidates, repair=repair
                        )
                    )
                except ContextOverflow:
                    continue
            return rows

    def _request_performance(self, prompt, repair: bool) -> list[AnnotationItem]:
        result = self.client.complete_structured(
            stage="s4_annotate",
            prompt=prompt,
            output_model=AnnotateResponse,
            sampling=Sampling(temperature=0.0, purpose="missing_segments" if repair else "initial"),
        )
        return result.value.segments

    def annotate(
        self,
        document: SourceDocument,
        *,
        scenes: dict[str, ScenePlan] | None = None,
        refs: CharacterRefs | None = None,
        only_segment_ids: set[str] | None = None,
    ) -> PredictionDocument:
        """并发标注请求的窗口，失败窗口退回规则预测。"""
        grouped = group_segments(document.segments)
        self.collect_performance(document, grouped, scenes, refs, only_segment_ids)
        fallback = predict_rules(document)
        return self._assemble(
            document,
            self.raw_items_by_id,
            {s.segment_id: s for s in fallback.segments},
            {c.id: c for c in fallback.characters},
            scenes,
            only_segment_ids,
        )

    def collect_performance(
        self,
        document: SourceDocument,
        grouped: dict[str, list[Segment]],
        scenes: dict[str, ScenePlan] | None,
        refs: CharacterRefs | None,
        only_segment_ids: set[str] | None,
    ) -> dict[str, PerformanceSuggestion]:
        windows, evidence = performance_batches(
            document, self.cfg, grouped, scenes, refs, only_segment_ids
        )
        by_id: dict[str, PerformanceSuggestion] = {}
        if self.cfg.on_performance and windows:
            self.cfg.on_performance(0, len(windows))
        jobs = []
        self.issues = []
        with ThreadPoolExecutor(max_workers=max(1, self.cfg.concurrency)) as pool:
            for window, candidates in windows:
                targets = {
                    segment.id: segment.id
                    for pid in window.paragraph_ids
                    for segment in grouped.get(pid, [])
                    if window.target_ids is None or segment.id in window.target_ids
                }
                for pid in window.paragraph_ids:
                    segments = grouped.get(pid, [])
                    if len(segments) == 1 and segments[0].id in targets:
                        targets[pid] = segments[0].id
                future = pool.submit(self._annotate_window, document, grouped, window, candidates)
                jobs.append((window, targets, candidates, future))
            for done, (window, targets, candidates, future) in enumerate(jobs, 1):
                missing = frozenset(targets.values())
                for repair in (False, True):
                    try:
                        rows = (
                            self._annotate_window(
                                document,
                                grouped,
                                replace(window, target_ids=missing),
                                candidates,
                                repair=True,
                            )
                            if repair
                            else future.result()
                        )
                        for item in rows:
                            segment_id = targets.get(item.segment_id)
                            if segment_id in missing:
                                by_id.setdefault(
                                    segment_id,
                                    PerformanceSuggestion(
                                        item.model_copy(update={"segment_id": segment_id}),
                                        *evidence.get(segment_id, (None, None)),
                                    ),
                                )
                    except (LLMTransportError, LLMOutputInvalid, ContextOverflow) as error:
                        if repair:
                            start, end = window.paragraph_ids[0], window.paragraph_ids[-1]
                            self.issues.append(
                                Issue(
                                    level="warning",
                                    code="S4_WINDOW_FAILED",
                                    location=min(missing, default=start),
                                    message=f"{start}..{end}: {error}",
                                )
                            )
                    missing = missing.difference(by_id)
                    if not missing:
                        break
                self.issues.extend(
                    Issue(
                        level="warning",
                        code="S4_SEGMENT_MISSING",
                        location=sid,
                        message="舞台补标后仍缺少此片段，采用规则演出。",
                    )
                    for sid in sorted(missing)
                )
                if self.cfg.on_performance:
                    self.cfg.on_performance(done, len(jobs))
        self.suggestions = by_id
        return by_id

    def _assemble(
        self,
        document: SourceDocument,
        by_id: dict[str, AnnotationItem],
        fallback: dict[str, PredictedSegment],
        fallback_chars: dict[str, Character],
        scenes: dict[str, ScenePlan] | None,
        only_segment_ids: set[str] | None,
    ) -> PredictionDocument:
        characters: dict[str, Character] = {}
        name_index: dict[str, str] = {}
        predicted: list[PredictedSegment] = []
        speaker_of: dict[str, str | None] = {}
        recent: list[str | None] = []
        chapters = {paragraph.id: paragraph.chapter_id for paragraph in document.paragraphs}
        previous_scope: tuple[str | None, str | None] | None = None

        def character_for(name: str) -> str:
            if name in name_index:
                return name_index[name]
            for known in characters.values():
                if name in known.names:
                    name_index[name] = known.id
                    return known.id
            created = Character(id=character_id(name, set(characters)), names=[name])
            characters[created.id] = created
            name_index[name] = created.id
            return created.id

        for segment in document.segments:
            if only_segment_ids is not None and segment.id not in only_segment_ids:
                recent.clear()
                continue
            if scenes is not None:
                scene = scenes.get(segment.paragraph_id)
                scope = (chapters.get(segment.paragraph_id), scene.scene_key if scene else None)
                if scope != previous_scope:
                    recent.clear()
                    previous_scope = scope
            item = by_id.get(segment.id)
            if item is None:
                # 模型漏掉的片段：退回规则结果，但把置信度压低，让它进审核队列。
                replaced = fallback.get(segment.id)
                predicted.append(
                    (
                        replaced or PredictedSegment(segment_id=segment.id, block_type="narration")
                    ).model_copy(update={"confidence": 0.2})
                )
                speaker_of[segment.id] = replaced.speaker if replaced else None
                if replaced and replaced.speaker and replaced.speaker in fallback_chars:
                    characters.setdefault(replaced.speaker, fallback_chars[replaced.speaker])
                recent.append(speaker_of[segment.id])

                continue

            speaker = self._resolve_speaker(item, character_for)

            # 纯叙述片段不参与说话人审核：没有可标的说话人，也没有证据可言。
            if item.block_type == "narration":
                predicted.append(PredictedSegment(segment_id=segment.id, block_type="narration"))
                speaker_of[segment.id] = None
                recent.append(None)
                continue

            confidence, evidence = self._confidence(
                segment, item, speaker, speaker_of, name_index, recent
            )
            speaker_of[segment.id] = speaker
            recent.append(speaker)

            if confidence < self.cfg.review_threshold:
                self.issues.append(
                    Issue(
                        level="info",
                        code=f"S4_REVIEW_{evidence.upper()}",
                        message=f"confidence {confidence:.2f} below review threshold",
                        location=segment.id,
                    )
                )

            predicted.append(
                PredictedSegment(
                    segment_id=segment.id,
                    block_type=item.block_type,
                    speaker=speaker,
                    explicitness="explicit" if segment.attribution_cues else "implicit",
                    confidence=confidence,
                )
            )

        return PredictionDocument(
            endpoint=f"s4:{self.client.endpoint.model}",
            normalized_sha256=document.normalized_sha256,
            characters=list(characters.values()),
            segments=predicted,
        )

    def _resolve_speaker(
        self, item: AnnotationItem, character_for: "Callable[[str], str]"
    ) -> str | None:
        """把模型给的名字解析成角色 ID，并做一致性修正。"""
        if item.block_type == "narration":
            return None
        name = (item.speaker or "").strip()
        if not name:
            return self._unknown_or_narrator(item)
        return character_for(name)

    @staticmethod
    def _unknown_or_narrator(item: AnnotationItem) -> str | None:
        """内心活动缺说话人时归给叙述者；其余给 None（不臆造角色）。"""
        return "char_narrator" if item.block_type == "thought" else None

    def _confidence(
        self,
        segment: Segment,
        item: AnnotationItem,
        speaker: str | None,
        speaker_of: dict[str, str | None],
        name_index: dict[str, str],
        recent: list[str | None],
    ) -> tuple[float, str]:
        """按设计文档 6.5.4 节计算证据类型和置信度。"""
        if segment.continues_from and segment.continues_from in speaker_of:
            previous = speaker_of[segment.continues_from]
            return (0.9 if previous == speaker else 0.5), "continuation"

        named = [
            name_index.get(cue.mention_text) or character_id(cue.mention_text, set())
            for cue in segment.attribution_cues
            if cue.mention_text and cue.mention_source != "pronoun"
        ]
        if named:
            if speaker is not None and speaker in named:
                return CONF_EXPLICIT_TAG, "explicit_tag"
            return CONF_EXPLICIT_CONFLICT, "explicit_conflict"

        if self._is_turn_taking(speaker, recent):
            return min(CONF_TURN_TAKING_CAP, item.self_confidence), "turn_taking"
        return min(CONF_IMPLICIT_CAP, item.self_confidence), "implicit"

    @staticmethod
    def _is_turn_taking(speaker: str | None, recent: list[str | None]) -> bool:
        """A→B→A 的交替模式：和上一句不同，却和上上句相同。"""
        if speaker is None or len(recent) < 2:
            return False
        previous, before = recent[-1], recent[-2]
        return speaker != previous and speaker == before
