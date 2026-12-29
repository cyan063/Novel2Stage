"""补丁层（overrides.json）应用与原文变更锚点重定位引擎（设计文档 5.5.4、6.4.4 节）。

职责：
1. 按阶段分类并按 ``created_at`` 顺序应用全部 18 种 ``OverrideOp`` 人工修改：
   - S2 实体表（``20_entities``）：``rename_character``、``merge_characters``、
     ``split_character``、``set_alias``、``set_character_field``、``add_character``
   - S3 场景切分（``30_scenes``）：``split_scene``、``merge_scene_with_next``、
     ``set_scene_field``
   - S4 片段标注（``40_annotations``）：``set_speaker``、``set_block_type``、
     ``set_block_field``、``set_presentation``、``edit_text``
   - S6 演出与资产（``60_direction``）：``add_effect``、``remove_effect``、
     ``set_effect_param``、``set_asset``
2. 原文变更锚点重定位：
   - 先用片段/段落 ID 定位并比对 ``text_sha1``；
   - 若 ID 不存在或 ``text_sha1`` 不匹配（说明原文被修改），在同一章节内先查找
     唯一匹配的 ``text_sha1``，再用 ``difflib.SequenceMatcher`` 查找相似度 >= 0.9
     且唯一的候选片段/段落；
   - 重定位成功时自动更新 ``anchor``、清除 ``orphaned`` 并记录 ``info`` 级别
     ``OVR_ANCHOR_RELOCATED``；
   - 重定位失败时将条目标记为 ``orphaned = True`` 并记录 ``warning`` 级别
     ``OVR_ORPHANED``，绝不静默丢弃。
"""

from difflib import SequenceMatcher
from typing import Any

from pydantic import TypeAdapter, ValidationError

from n2s.core.ids import character_id, sha1_text
from n2s.core.models import ChoiceOption, OverrideAnchor, OverrideEntry, OverridesFile
from n2s.core.models_internal import (
    BondChange,
    DirectedBeat,
    DirectedCgIntent,
    DirectedChoiceIntent,
    DirectedEffectIntent,
    DirectedMusicCue,
    EntityCharacter,
    EntityTable,
    Issue,
    Paragraph,
    SceneAnnotationsDocument,
    SceneDirection,
    SceneDirectionDocument,
    ScenePlan,
    ScenePlanDocument,
    Segment,
    SegmentAnnotation,
    SourceDocument,
    StageEvent,
    performance_sentences,
)
from n2s.core.vocab import load_vocab
from n2s.stages.ai.cast_review import disclosure_segment

_BLOCK_FIELDS = {
    "time_changes": (TypeAdapter(dict[int, str]), "OVR_INVALID_TIME", "时段变化需要按句序标注。"),
    "staging_events": (
        TypeAdapter(list[StageEvent]),
        "OVR_INVALID_STAGE_EVENTS",
        "站位事件补丁需要有效的事件数组。",
    ),
    "bond_change": (TypeAdapter(BondChange | None), "OVR_INVALID_BOND", "关系变化标注无效。"),
}

ENTITY_OPS: frozenset[str] = frozenset(
    {
        "rename_character",
        "merge_characters",
        "split_character",
        "set_alias",
        "set_character_field",
        "add_character",
    }
)

SCENE_OPS: frozenset[str] = frozenset(
    {
        "split_scene",
        "merge_scene_with_next",
        "set_scene_field",
    }
)

ANNOTATION_OPS: frozenset[str] = frozenset(
    {
        "set_speaker",
        "set_block_type",
        "set_block_field",
        "set_presentation",
        "edit_text",
    }
)

DIRECTION_OPS: frozenset[str] = frozenset(
    {
        "add_effect",
        "remove_effect",
        "set_effect_param",
        "set_asset",
        "set_music_cue",
        "set_event_cg",
        "set_scene_beat",
        "insert_choice",
        "update_choice",
        "remove_choice",
    }
)

LOCAL_EDITS = frozenset({"set_speaker", "set_block_type", "set_block_field", "set_scene_beat"})

RELOCATION_THRESHOLD = 0.9


def _sorted_entries(entries: list[OverrideEntry], ops: frozenset[str]) -> list[OverrideEntry]:
    """筛选属于指定操作集合的条目，按 ``created_at`` 与原始出现顺序稳定排序。"""
    indexed = [(idx, entry) for idx, entry in enumerate(entries) if entry.op in ops]
    indexed.sort(key=lambda item: (item[1].created_at or "", item[0]))
    return [entry for _, entry in indexed]


def _paragraph_id_from_segment(seg_id: str) -> str:
    return seg_id.split(".", 1)[0]


def _find_first_mention(
    canonical_name: str, document: SourceDocument
) -> tuple[str | None, str | None, int]:
    if not canonical_name:
        return None, None, 0
    first_para: str | None = None
    count = 0
    for p in document.paragraphs:
        occurrences = p.text.count(canonical_name)
        if occurrences > 0:
            count += occurrences
            if first_para is None:
                first_para = p.id
    first_seg: str | None = None
    for seg in document.segments:
        if canonical_name in seg.text:
            first_seg = seg.id
            break
    return first_para, first_seg, count


def relocate_segment_anchor(
    entry: OverrideEntry,
    document: SourceDocument,
    issues: list[Issue] | None = None,
) -> str | None:
    """校验或重定位片段级锚点（``anchor.segment``），成功返回片段 ID，失败标记 ``orphaned``。"""
    anchor = entry.anchor
    if anchor is None or not anchor.segment:
        entry.orphaned = True
        if issues is not None:
            issues.append(
                Issue(
                    level="warning",
                    code="OVR_ORPHANED",
                    message=f"补丁 {entry.id} ({entry.op}) 缺少 segment 锚点，已标记为 orphaned",
                    location=entry.id,
                )
            )
        return None

    seg_by_id: dict[str, Segment] = {s.id: s for s in document.segments}
    para_by_id: dict[str, Paragraph] = {p.id: p for p in document.paragraphs}

    target_seg = seg_by_id.get(anchor.segment)
    if target_seg is not None:
        current_sha1 = sha1_text(target_seg.text)
        if anchor.text_sha1 is None or anchor.text_sha1 == current_sha1:
            anchor.text_sha1 = current_sha1
            if anchor.text is None:
                anchor.text = target_seg.text
            entry.orphaned = False
            return target_seg.id

    # 需要重定位：确定所属章节候选池
    orig_pid = anchor.paragraph or _paragraph_id_from_segment(anchor.segment)
    orig_para = para_by_id.get(orig_pid)
    target_chap = orig_para.chapter_id if orig_para is not None else None
    if target_chap is not None:
        chap_pids = {p.id for p in document.paragraphs if p.chapter_id == target_chap}
        candidates = [s for s in document.segments if s.paragraph_id in chap_pids]
    else:
        candidates = list(document.segments)

    if target_seg is not None:
        candidates = [s for s in candidates if s.kind == target_seg.kind] or candidates

    # 1. 先检查同章节内是否有唯一匹配的 text_sha1（如前方插入段落导致编号顺延）
    if anchor.text_sha1:
        sha_matches = [s for s in candidates if sha1_text(s.text) == anchor.text_sha1]
        if len(sha_matches) == 1:
            matched = sha_matches[0]
            old_id = anchor.segment
            anchor.segment = matched.id
            anchor.text = matched.text
            entry.orphaned = False
            if issues is not None:
                issues.append(
                    Issue(
                        level="info",
                        code="OVR_ANCHOR_RELOCATED",
                        message=f"补丁 {entry.id} 锚点通过哈希精确重定位：{old_id} -> {matched.id}",
                        location=entry.id,
                    )
                )
            return matched.id

    # 2. 使用 SequenceMatcher 在同章节内查找相似度 >= 0.9 的唯一候选
    ref_text = anchor.text
    if ref_text:
        fuzzy_matches = [
            s
            for s in candidates
            if SequenceMatcher(None, ref_text, s.text).ratio() >= RELOCATION_THRESHOLD
        ]
        if len(fuzzy_matches) == 1:
            matched = fuzzy_matches[0]
            old_id = anchor.segment
            anchor.segment = matched.id
            anchor.text = matched.text
            anchor.text_sha1 = sha1_text(matched.text)
            entry.orphaned = False
            if issues is not None:
                issues.append(
                    Issue(
                        level="info",
                        code="OVR_ANCHOR_RELOCATED",
                        message=(
                            f"补丁 {entry.id} 锚点通过文本相似度自动重定位："
                            f"{old_id} -> {matched.id}"
                        ),
                        location=entry.id,
                    )
                )
            return matched.id

    entry.orphaned = True
    if issues is not None:
        issues.append(
            Issue(
                level="warning",
                code="OVR_ORPHANED",
                message=(
                    f"补丁 {entry.id} ({entry.op}) 锚点 {anchor.segment} 已变更，"
                    "无法唯一重定位，已标记为 orphaned"
                ),
                location=entry.id,
            )
        )
    return None


def relocate_paragraph_anchor(
    entry: OverrideEntry,
    document: SourceDocument,
    issues: list[Issue] | None = None,
    *,
    use_scene_start: bool = False,
) -> str | None:
    """校验或重定位段落级锚点（``anchor.paragraph`` 或 ``anchor.scene_start``）。"""
    anchor = entry.anchor
    if anchor is None:
        entry.orphaned = True
        if issues is not None:
            issues.append(
                Issue(
                    level="warning",
                    code="OVR_ORPHANED",
                    message=f"补丁 {entry.id} ({entry.op}) 缺少锚点，已标记为 orphaned",
                    location=entry.id,
                )
            )
        return None

    raw_pid = (
        (anchor.scene_start or anchor.paragraph)
        if use_scene_start
        else (anchor.paragraph or anchor.scene_start)
    )
    if not raw_pid and anchor.segment:
        raw_pid = _paragraph_id_from_segment(anchor.segment)
    if not raw_pid:
        entry.orphaned = True
        if issues is not None:
            issues.append(
                Issue(
                    level="warning",
                    code="OVR_ORPHANED",
                    message=f"补丁 {entry.id} ({entry.op}) 缺少段落锚点，已标记为 orphaned",
                    location=entry.id,
                )
            )
        return None

    para_by_id: dict[str, Paragraph] = {p.id: p for p in document.paragraphs}
    target_para = para_by_id.get(raw_pid)
    if target_para is not None:
        current_sha1 = sha1_text(target_para.text)
        if anchor.text_sha1 is None or anchor.text_sha1 == current_sha1:
            anchor.text_sha1 = current_sha1
            if anchor.text is None:
                anchor.text = target_para.text
            entry.orphaned = False
            return target_para.id

    target_chap = target_para.chapter_id if target_para is not None else None
    candidates = (
        [p for p in document.paragraphs if p.chapter_id == target_chap]
        if target_chap is not None
        else list(document.paragraphs)
    )

    if anchor.text_sha1:
        sha_matches = [p for p in candidates if sha1_text(p.text) == anchor.text_sha1]
        if len(sha_matches) == 1:
            matched = sha_matches[0]
            if anchor.paragraph:
                anchor.paragraph = matched.id
            if anchor.scene_start:
                anchor.scene_start = matched.id
            anchor.text = matched.text
            entry.orphaned = False
            if issues is not None:
                issues.append(
                    Issue(
                        level="info",
                        code="OVR_ANCHOR_RELOCATED",
                        message=(
                            f"补丁 {entry.id} 段落锚点通过哈希重定位：{raw_pid} -> {matched.id}"
                        ),
                        location=entry.id,
                    )
                )
            return matched.id

    if anchor.text:
        fuzzy_matches = [
            p
            for p in candidates
            if SequenceMatcher(None, anchor.text, p.text).ratio() >= RELOCATION_THRESHOLD
        ]
        if len(fuzzy_matches) == 1:
            matched = fuzzy_matches[0]
            if anchor.paragraph:
                anchor.paragraph = matched.id
            if anchor.scene_start:
                anchor.scene_start = matched.id
            anchor.text = matched.text
            anchor.text_sha1 = sha1_text(matched.text)
            entry.orphaned = False
            if issues is not None:
                issues.append(
                    Issue(
                        level="info",
                        code="OVR_ANCHOR_RELOCATED",
                        message=(
                            f"补丁 {entry.id} 段落锚点通过文本相似度重定位："
                            f"{raw_pid} -> {matched.id}"
                        ),
                        location=entry.id,
                    )
                )
            return matched.id

    entry.orphaned = True
    if issues is not None:
        issues.append(
            Issue(
                level="warning",
                code="OVR_ORPHANED",
                message=(
                    f"补丁 {entry.id} ({entry.op}) 段落锚点 {raw_pid} 已变更且无法唯一重定位，"
                    "已标记为 orphaned"
                ),
                location=entry.id,
            )
        )
    return None


def merge_reveal_segment(
    document: SourceDocument, entities: EntityTable, target: str, sources: list[str]
) -> Segment | None:
    """Recover the disclosed name's source position for a single reviewed pair."""
    if len(sources) != 1:
        return None
    names = {c.id: c.display_name for c in entities.characters}
    source = sources[0]
    if target not in names or source not in names or source == target:
        return None
    matching = [
        d
        for d in entities.merge_decisions
        if d.canonical_id == target
        and d.candidate_id == source
        and d.canonical_name == names[target]
        and set(d.merged_names) == {names[target], names[source]}
    ]
    return disclosure_segment(document, matching[0]) if len(matching) == 1 else None


def apply_entity_overrides(
    entities: EntityTable,
    overrides: OverridesFile,
    document: SourceDocument,
    issues: list[Issue] | None = None,
) -> EntityTable:
    """在 S2 产物 ``EntityTable`` 上应用全部实体类补丁（6 种操作）。"""
    out = entities.model_copy(deep=True)
    entries = _sorted_entries(overrides.entries, ENTITY_OPS)
    if not entries:
        return out

    para_order = {p.id: idx for idx, p in enumerate(document.paragraphs)}
    segment_by_id = {s.id: s for s in document.segments}

    def named_before(earlier_sid, earlier_pid, later_sid, later_pid) -> bool:
        earlier = segment_by_id.get(earlier_sid)
        later = segment_by_id.get(later_sid)
        if earlier and later:
            return earlier.char_start < later.char_start
        # Legacy cards may only carry paragraph anchors. A tie proves no ordering.
        return para_order.get(earlier_pid, len(para_order)) < para_order.get(
            later_pid, len(para_order)
        )

    for entry in entries:
        op = entry.op
        char_by_id = {c.id: c for c in out.characters}

        if op == "rename_character":
            target_id = entry.target
            new_name = str(entry.value or "").strip()
            if not target_id or target_id not in char_by_id or not new_name:
                continue
            char = char_by_id[target_id]
            old_name = char.display_name
            if old_name and old_name != new_name and old_name not in char.aliases:
                char.aliases.append(old_name)
            char.display_name = new_name
            out.id_registry[new_name] = target_id
            first_p, first_s, _ = _find_first_mention(new_name, document)
            if first_p is not None:
                char.first_named_paragraph = first_p
                char.first_named_segment_id = first_s

        elif op == "merge_characters":
            target_id = entry.target
            sources = list(entry.sources or [])
            if not target_id or not sources:
                continue
            reveal = None
            if entry.anchor and entry.anchor.segment:
                reveal_id = relocate_segment_anchor(entry, document, issues)
                if reveal_id is None:
                    continue
                reveal = segment_by_id[reveal_id]
            elif entry.anchor is None:
                reveal = merge_reveal_segment(document, out, target_id, sources)
            target_char = char_by_id.get(target_id)
            earlier_label = None
            if target_char is None:
                # A later automatic merge can choose the opposite ID from the author's saved edit.
                owner_id = out.id_redirects.get(target_id)
                owner = char_by_id.get(owner_id) if owner_id in sources else None
                if owner is None:
                    continue
                labels = [name for name in owner.aliases if out.id_registry.get(name) == target_id]
                if len(labels) != 1:
                    if issues is not None:
                        issues.append(
                            Issue(
                                level="warning",
                                code="OVR_ORPHANED",
                                location=entry.id,
                                message="人工合并目标对应多个或缺失的称呼，请重新确认。",
                            )
                        )
                    continue
                old_name = owner.display_name
                old_sid, old_pid = owner.first_named_segment_id, owner.first_named_paragraph
                target_char = owner
                del char_by_id[owner.id]
                del out.id_redirects[target_id]
                target_char.id = target_id
                target_char.display_name = labels[0]
                target_char.aliases.remove(labels[0])
                target_char.aliases.append(old_name)
                first_p, first_s, _ = _find_first_mention(labels[0], document)
                target_char.first_named_paragraph = first_p
                target_char.first_named_segment_id = first_s
                if reveal is None and entry.anchor is None:
                    decision = next(
                        (
                            d
                            for d in out.merge_decisions
                            if not d.needs_review
                            and d.canonical_id == owner_id
                            and d.candidate_id == target_id
                        ),
                        None,
                    )
                    if decision:
                        reveal = disclosure_segment(
                            document, decision.model_copy(update={"canonical_name": labels[0]})
                        )
                if named_before(
                    old_sid,
                    old_pid,
                    reveal.id if reveal else first_s,
                    reveal.paragraph_id if reveal else first_p,
                ):
                    earlier_label = old_name
            if target_char.default_anonymous_label in (None, "", target_char.display_name):
                target_char.default_anonymous_label = earlier_label
            if reveal is not None:
                target_char.first_named_segment_id = reveal.id
                target_char.first_named_paragraph = reveal.paragraph_id
            mention_paragraphs = set(target_char.mention_paragraphs)
            for src_id in sources:
                if src_id == target_id:
                    continue
                src_char = char_by_id.get(src_id)
                if src_char is not None:
                    for name in [src_char.display_name, *src_char.aliases]:
                        if (
                            name
                            and name != target_char.display_name
                            and name not in target_char.aliases
                        ):
                            target_char.aliases.append(name)
                        if name:
                            out.id_registry.setdefault(name, src_id)
                    for expr in src_char.expressions:
                        if expr not in target_char.expressions:
                            target_char.expressions.append(expr)
                    target_char.merge_looks(src_char)
                    target_char.mention_count += src_char.mention_count
                    mention_paragraphs.update(src_char.mention_paragraphs)
                    if (
                        not target_char.default_anonymous_label
                        and src_char.display_name != target_char.display_name
                        and named_before(
                            src_char.first_named_segment_id,
                            src_char.first_named_paragraph,
                            target_char.first_named_segment_id,
                            target_char.first_named_paragraph,
                        )
                    ):
                        target_char.default_anonymous_label = src_char.display_name
                    out.characters = [c for c in out.characters if c.id != src_id]
                out.id_redirects[src_id] = target_id
                for k, v in list(out.id_redirects.items()):
                    if v == src_id:
                        out.id_redirects[k] = target_id
            target_char.mention_paragraphs = sorted(mention_paragraphs)

        elif op == "split_character":
            target_id = entry.target
            if not target_id or target_id not in char_by_id or not entry.value:
                continue
            target_char = char_by_id[target_id]
            val = entry.value
            if isinstance(val, str):
                new_name = val.strip()
                new_aliases: list[str] = []
                explicit_id: str | None = None
                desc = ""
                spec_dict = {}
            elif isinstance(val, dict):
                spec_dict = val
                new_name = str(val.get("display_name") or val.get("name") or "").strip()
                new_aliases = [str(a) for a in val.get("aliases", [])]
                explicit_id = val.get("id")
                desc = str(val.get("description") or "")
            else:
                continue
            if not new_name:
                continue
            taken = {c.id for c in out.characters}
            old_id = out.id_registry.get(new_name)
            restored_id = old_id if out.id_redirects.get(old_id) == target_id else None
            new_id = str(explicit_id or restored_id or character_id(new_name, taken))
            if new_id in taken:
                continue
            remove_names = {new_name, *new_aliases}
            target_char.aliases = [a for a in target_char.aliases if a not in remove_names]
            if target_char.default_anonymous_label in remove_names:
                target_char.default_anonymous_label = None
            first_p, first_s, m_count = _find_first_mention(new_name, document)
            new_char = EntityCharacter(
                id=new_id,
                display_name=new_name,
                aliases=new_aliases,
                description=desc,
                appearance_anchors=spec_dict.get("appearance_anchors") or {},
                variants=spec_dict.get("variants") or ["default"],
                variant_prompts=spec_dict.get("variant_prompts") or {},
                first_named_paragraph=first_p,
                first_named_segment_id=first_s,
                mention_count=max(1, m_count),
            )
            out.characters.append(new_char)
            out.id_registry[new_name] = new_id
            for a in new_aliases:
                out.id_registry[a] = new_id
            out.id_redirects.pop(new_id, None)

        elif op == "set_alias":
            target_id = entry.target
            if not target_id or target_id not in char_by_id:
                continue
            char = char_by_id[target_id]
            if isinstance(entry.value, list):
                char.aliases = [str(a) for a in entry.value if str(a).strip()]
            elif isinstance(entry.value, str) and entry.value.strip():
                alias_str = entry.value.strip()
                if alias_str not in char.aliases:
                    char.aliases.append(alias_str)
            for a in char.aliases:
                out.id_registry[a] = target_id

        elif op == "set_character_field":
            target_id = entry.target
            field_name = entry.field
            if not target_id or target_id not in char_by_id or not field_name:
                continue
            char = char_by_id[target_id]
            if hasattr(char, field_name) and field_name != "id":
                setattr(char, field_name, entry.value)
                if field_name == "display_name" and isinstance(entry.value, str):
                    out.id_registry[entry.value] = target_id

        elif op == "add_character":
            val = entry.value
            if isinstance(val, str):
                new_name = val.strip()
                spec_dict: dict[str, Any] = {"display_name": new_name}
            elif isinstance(val, dict):
                new_name = str(val.get("display_name") or val.get("name") or "").strip()
                spec_dict = dict(val)
            else:
                continue
            if not new_name:
                continue
            taken = {c.id for c in out.characters}
            new_id = str(spec_dict.get("id") or entry.target or character_id(new_name, taken))
            if new_id in char_by_id:
                continue
            first_p, first_s, m_count = _find_first_mention(new_name, document)
            aliases = [str(a) for a in spec_dict.get("aliases", [])]
            new_char = EntityCharacter(
                id=new_id,
                display_name=new_name,
                aliases=aliases,
                description=str(spec_dict.get("description") or ""),
                persona=str(spec_dict.get("persona") or ""),
                catchphrases=[str(x) for x in spec_dict.get("catchphrases", [])],
                habits=[str(x) for x in spec_dict.get("habits", [])],
                style_tags=[str(x) for x in spec_dict.get("style_tags", [])],
                appearance_anchors=spec_dict.get("appearance_anchors") or {},
                variant_prompts={
                    str(k): str(v) for k, v in (spec_dict.get("variant_prompts") or {}).items()
                },
                default_expression=str(spec_dict.get("default_expression") or "neutral"),
                expressions=list(spec_dict.get("expressions") or ["neutral"]),
                variants=list(spec_dict.get("variants") or ["default"]),
                first_named_paragraph=spec_dict.get("first_named_paragraph") or first_p,
                first_named_segment_id=spec_dict.get("first_named_segment_id") or first_s,
                default_anonymous_label=spec_dict.get("default_anonymous_label"),
                group=spec_dict.get("group"),
                name_color=str(spec_dict.get("name_color") or "#C0803A"),
                is_narrator=bool(spec_dict.get("is_narrator", False)),
                mention_count=int(spec_dict.get("mention_count", max(1, m_count))),
            )
            out.characters.append(new_char)
            out.id_registry[new_name] = new_id
            for a in aliases:
                out.id_registry[a] = new_id

    return out


def apply_scene_overrides(
    scenes_doc: ScenePlanDocument,
    overrides: OverridesFile,
    document: SourceDocument,
    issues: list[Issue] | None = None,
    *,
    within_chapters: bool = False,
) -> ScenePlanDocument:
    """在 S3 产物 ``ScenePlanDocument`` 上应用全部场景类补丁（3 种操作）。"""
    out = scenes_doc.model_copy(deep=True)
    entries = _sorted_entries(overrides.entries, SCENE_OPS)
    if not entries:
        return out

    para_index = {p.id: idx for idx, p in enumerate(document.paragraphs)}

    def _find_scene_idx_for_para(pid: str) -> int | None:
        if pid not in para_index:
            return None
        p_idx = para_index[pid]
        for idx, sc in enumerate(out.scenes):
            s_idx = para_index.get(sc.start_paragraph, 0)
            e_idx = para_index.get(sc.end_paragraph, len(document.paragraphs) - 1)
            if s_idx <= p_idx <= e_idx:
                return idx
        return None

    for entry in entries:
        op = entry.op
        pid = relocate_paragraph_anchor(
            entry,
            document,
            issues,
            use_scene_start=(op != "split_scene"),
        )
        if pid is None:
            continue

        if op == "split_scene":
            sc_idx = _find_scene_idx_for_para(pid)
            if sc_idx is None:
                continue
            sc = out.scenes[sc_idx]
            split_p_idx = para_index[pid]
            start_p_idx = para_index.get(sc.start_paragraph, 0)
            end_p_idx = para_index.get(sc.end_paragraph, len(document.paragraphs) - 1)
            if split_p_idx <= start_p_idx or split_p_idx > end_p_idx:
                continue

            prev_end_pid = document.paragraphs[split_p_idx - 1].id
            orig_end_pid = sc.end_paragraph
            sc.end_paragraph = prev_end_pid

            val = entry.value if isinstance(entry.value, dict) else {}
            new_title = (
                entry.value.strip()
                if isinstance(entry.value, str) and entry.value.strip()
                else str(val.get("title") or f"{sc.title}（续）")
            )
            new_scene = ScenePlan(
                scene_key=pid,
                chapter_id=document.paragraphs[split_p_idx].chapter_id,
                start_paragraph=pid,
                end_paragraph=orig_end_pid,
                title=new_title[:16],
                location_id=val.get("location_id", sc.location_id),
                timeline=str(val.get("timeline") or sc.timeline),
                time_of_day=str(val.get("time_of_day") or sc.time_of_day),
                weather=str(val.get("weather") or sc.weather),
                mood=list(val.get("mood") or sc.mood),
                characters_present=list(val.get("characters_present") or sc.characters_present),
                character_variants=dict(val.get("character_variants") or sc.character_variants),
                needs_review=False,
            )
            out.scenes.insert(sc_idx + 1, new_scene)

        elif op == "merge_scene_with_next":
            sc_idx = _find_scene_idx_for_para(pid)
            if sc_idx is None or sc_idx + 1 >= len(out.scenes):
                continue
            cur_sc = out.scenes[sc_idx]
            nxt_sc = out.scenes[sc_idx + 1]
            if within_chapters and cur_sc.chapter_id != nxt_sc.chapter_id:
                if issues is not None:
                    issues.append(
                        Issue(
                            level="warning",
                            code="SCENE_MERGE_CROSSES_CHAPTER",
                            message="选章作品中的合并场景需位于同一章",
                            location=cur_sc.start_paragraph,
                        )
                    )
                continue
            cur_sc.end_paragraph = nxt_sc.end_paragraph
            for cid in nxt_sc.characters_present:
                if cid not in cur_sc.characters_present:
                    cur_sc.characters_present.append(cid)
            for cid, var in nxt_sc.character_variants.items():
                cur_sc.character_variants.setdefault(cid, var)
            cur_sc.needs_review = False
            out.scenes.pop(sc_idx + 1)

        elif op == "set_scene_field":
            sc_idx = _find_scene_idx_for_para(pid)
            if sc_idx is None or not entry.field:
                continue
            sc = out.scenes[sc_idx]
            if hasattr(sc, entry.field) and entry.field not in (
                "scene_key",
                "start_paragraph",
                "end_paragraph",
            ):
                setattr(sc, entry.field, entry.value)
                if entry.field == "characters_present":
                    sc.cast_from_mentions = False
                sc.needs_review = False

    return out


def apply_annotation_overrides(
    annotations_doc: SceneAnnotationsDocument,
    overrides: OverridesFile,
    document: SourceDocument,
    issues: list[Issue] | None = None,
) -> SceneAnnotationsDocument:
    """在 S4 产物 ``SceneAnnotationsDocument`` 上应用全部片段级补丁（5 种操作）。"""
    out = annotations_doc.model_copy(deep=True)
    entries = _sorted_entries(overrides.entries, ANNOTATION_OPS)
    if not entries:
        return out

    ann_by_seg: dict[str, SegmentAnnotation] = {a.segment_id: a for a in out.annotations}
    periods = set()

    for entry in entries:
        seg_id = relocate_segment_anchor(entry, document, issues)
        if seg_id is None:
            continue
        ann = ann_by_seg.get(seg_id)
        if ann is None:
            ann = SegmentAnnotation(segment_id=seg_id)
            out.annotations.append(ann)
            ann_by_seg[seg_id] = ann

        op = entry.op
        prior = ann.block_type, ann.speaker, ann.target, ann.speaker_members
        changes_speaker = op in ("set_speaker", "set_block_type")
        if op == "set_speaker":
            speaker = str(entry.value) if entry.value is not None else None
            if speaker != ann.speaker:
                ann.display_name_override = ann.referred_as = None
                ann.speaker_members = []
            ann.speaker = speaker
            ann.speaker_basis = "override"
            ann.speaker_anchor = None
            ann.speaker_reviewed = False
            if ann.target == ann.speaker:
                ann.target = None
            if ann.with_character == ann.speaker:
                ann.with_character = None
            if ann.block_type == "narration":
                ann.block_type = "dialogue"
            ann.speaker_can_anchor = ann.block_type == "dialogue" and ann.speaker not in (
                None,
                "char_unknown",
                "char_crowd",
            )
        elif op == "set_block_type":
            if entry.value not in ("dialogue", "thought", "narration", "title"):
                continue
            ann.block_type = entry.value
            if entry.value == "thought":
                ann.speaker_can_anchor = False
                ann.speaker_anchor = None
                ann.actor = ann.target = ann.with_character = None
                ann.speaker_members = []
                ann.staging_events = []
                ann.stage_from_events = False
                ann.action = "none"
                ann.action_evidence = ann.stillness_evidence = ann.event_summary = None
                ann.delivery = "normal"
                if ann.presence == "exit":
                    ann.presence = "on_stage"
            if entry.value in ("narration", "title"):
                ann.speaker = None
                ann.speaker_basis = None
                ann.speaker_anchor = None
                ann.speaker_reviewed = False
                ann.speaker_can_anchor = False
        elif op == "set_block_field":
            field_name = entry.field
            if field_name not in SegmentAnnotation.model_fields or field_name == "segment_id":
                continue
            value = entry.value
            if field_name == "action" and value is None:
                value = "none"
            if check := _BLOCK_FIELDS.get(field_name):
                adapter, code, message = check
                try:
                    value = adapter.validate_python(value)
                except ValidationError:
                    invalid = True
                else:
                    invalid = False
                    if field_name == "time_changes" and value:
                        seg = next(s for s in document.segments if s.id == seg_id)
                        lines = performance_sentences(seg, ann)
                        periods = periods or load_vocab().time_of_day - {"unknown"}
                        invalid = (
                            ann.block_type != "narration"
                            or any(not 0 <= i < len(lines) for i in value)
                            or not set(value.values()).issubset(periods)
                        )
                if invalid:
                    if issues is not None:
                        issues.append(
                            Issue(level="warning", code=code, message=message, location=seg_id)
                        )
                    continue
            setattr(ann, field_name, value)
            changes_speaker = field_name in ("speaker", "speaker_members", "block_type")
        elif op == "set_presentation" and entry.value in ("verbatim", "excerpt", "condensed"):
            ann.presentation = entry.value
        elif op == "edit_text" and entry.value is not None:
            ann.edited_text = str(entry.value)
        else:
            continue

        if prior != (ann.block_type, ann.speaker, ann.target, ann.speaker_members):
            ann.bond_change = None
        if changes_speaker or ann.block_type != "dialogue":
            ann.confidence = 1.0
            ann.evidence = "override"
            ann.needs_review = False

    # A later presentation override cannot make a manual rewrite an exact source slice.
    for ann in out.annotations:
        if ann.edited_text is not None:
            ann.presentation = "condensed"
    return out


def apply_direction_overrides(
    direction_doc: SceneDirectionDocument,
    scene_plans: ScenePlanDocument,
    overrides: OverridesFile,
    document: SourceDocument,
    issues: list[Issue] | None = None,
    *,
    gallery: dict[str, str] | None = None,
) -> SceneDirectionDocument:
    """在 S6 产物 ``SceneDirectionDocument`` 上应用演出与资产类补丁。"""
    out = direction_doc.model_copy(deep=True)
    entries = _sorted_entries(overrides.entries, DIRECTION_OPS)
    if not entries:
        return out

    para_index = {p.id: idx for idx, p in enumerate(document.paragraphs)}
    dir_by_key: dict[str, SceneDirection] = {d.scene_key: d for d in out.scenes}

    def _find_scene_direction(
        anchor: OverrideAnchor | None,
    ) -> tuple[SceneDirection | None, str | None]:
        if anchor is None:
            return (out.scenes[0] if out.scenes else None), None
        seg_id: str | None = None
        pid: str | None = anchor.scene_start or anchor.paragraph
        if anchor.segment:
            seg_id = anchor.segment
            pid = pid or _paragraph_id_from_segment(anchor.segment)
        if pid and pid in dir_by_key:
            return dir_by_key[pid], seg_id
        if pid and pid in para_index:
            p_idx = para_index[pid]
            for plan in scene_plans.scenes:
                s_idx = para_index.get(plan.start_paragraph, 0)
                e_idx = para_index.get(plan.end_paragraph, len(document.paragraphs) - 1)
                if s_idx <= p_idx <= e_idx:
                    if plan.scene_key not in dir_by_key:
                        new_dir = SceneDirection(scene_key=plan.scene_key)
                        out.scenes.append(new_dir)
                        dir_by_key[plan.scene_key] = new_dir
                    return dir_by_key[plan.scene_key], seg_id
        return None, seg_id

    for entry in entries:
        op = entry.op
        anchor = entry.anchor
        # 若 anchor 带 segment 或 paragraph + text_sha1，先执行重定位校验
        if anchor is not None:
            if anchor.segment and anchor.text_sha1 is not None:
                relocated_seg = relocate_segment_anchor(entry, document, issues)
                if relocated_seg is None:
                    continue
            elif (anchor.paragraph or anchor.scene_start) and anchor.text_sha1 is not None:
                relocated_pid = relocate_paragraph_anchor(
                    entry, document, issues, use_scene_start=bool(anchor.scene_start)
                )
                if relocated_pid is None:
                    continue

        if op == "add_effect":
            sc_dir, seg_id = _find_scene_direction(anchor)
            if sc_dir is None:
                continue
            val = entry.value if isinstance(entry.value, dict) else {}
            eff_name = str(
                val.get("effect")
                or (anchor.effect if anchor else "")
                or (entry.value if isinstance(entry.value, str) else "")
            )
            if not eff_name:
                continue
            action = val.get("action", "trigger")
            at_seg = val.get("at_segment") or seg_id
            params = dict(val.get("params") or {})
            sc_dir.effects.append(
                DirectedEffectIntent(
                    effect=eff_name,
                    action=action,
                    at_segment=at_seg,
                    params=params,
                    confidence=1.0,
                )
            )

        elif op == "remove_effect":
            sc_dir, seg_id = _find_scene_direction(anchor)
            if sc_dir is None:
                continue
            eff_name = (anchor.effect if anchor else None) or (
                str(entry.value) if isinstance(entry.value, str) else None
            )
            nth = anchor.nth if (anchor and anchor.nth is not None) else 0
            matched_indices = [
                idx
                for idx, eff in enumerate(sc_dir.effects)
                if (eff_name is None or eff.effect == eff_name)
                and (seg_id is None or eff.at_segment == seg_id)
            ]
            if 0 <= nth < len(matched_indices):
                sc_dir.effects.pop(matched_indices[nth])

        elif op == "set_effect_param":
            sc_dir, seg_id = _find_scene_direction(anchor)
            if sc_dir is None:
                continue
            eff_name = anchor.effect if anchor else None
            nth = anchor.nth if (anchor and anchor.nth is not None) else 0
            matched = [
                eff
                for eff in sc_dir.effects
                if (eff_name is None or eff.effect == eff_name)
                and (seg_id is None or eff.at_segment == seg_id)
            ]
            if 0 <= nth < len(matched):
                target_eff = matched[nth]
                if entry.field:
                    target_eff.params[entry.field] = entry.value
                elif isinstance(entry.value, dict):
                    target_eff.params.update(entry.value)

        elif op == "set_asset":
            if entry.target and entry.value is not None:
                out.asset_overrides[entry.target] = str(entry.value)
            sc_dir, _ = _find_scene_direction(anchor)
            if sc_dir is not None and entry.field in ("background", "background_asset"):
                sc_dir.background_asset = str(entry.value)
            elif sc_dir is not None and entry.field in ("music", "music_asset"):
                sc_dir.music_asset = str(entry.value)

        elif op == "set_event_cg":
            sc_dir, seg_id = _find_scene_direction(anchor)
            if not sc_dir or not seg_id or not isinstance(entry.value, dict):
                continue
            turns = entry.value.get("turns")
            if type(turns) is not int or not 0 <= turns <= 6:
                continue
            prior = next((c for c in sc_dir.event_cgs if c.at_segment == seg_id), None)
            sc_dir.event_cgs = [c for c in sc_dir.event_cgs if c.at_segment != seg_id]
            if turns:
                plan = next(p for p in scene_plans.scenes if p.scene_key == sc_dir.scene_key)
                text = next((s.text for s in document.segments if s.id == seg_id), "")
                cg = prior or DirectedCgIntent(
                    at_segment=seg_id,
                    cg_id="manual_" + seg_id.replace(".", "_"),
                    title=plan.title,
                    prompt_hint=f"{plan.time_of_day}/{plan.weather}，{text.strip()[:80]}",
                    characters=plan.characters_present,
                )
                cg.turns = turns
                if gallery and seg_id in gallery:
                    cg.cg_id = gallery[seg_id]
                sc_dir.event_cgs.append(cg)
        elif op == "set_scene_beat":
            sc_dir, seg_id = _find_scene_direction(anchor)
            if sc_dir is None or seg_id is None or not isinstance(entry.value, dict):
                continue
            kind = entry.value.get("kind")
            sentence = entry.value.get("at_sentence", 0)
            if (
                type(sentence) is not int
                or sentence < 0
                or kind not in ("auto", "normal", "accent", "listener", "center")
            ):
                continue
            sc_dir.beats = [
                beat
                for beat in sc_dir.beats
                if (beat.at_segment, beat.at_sentence) != (seg_id, sentence)
            ]
            if kind == "auto":
                raw = next(
                    (s for s in direction_doc.scenes if s.scene_key == sc_dir.scene_key), None
                )
                if raw is not None:
                    sc_dir.beats.extend(
                        beat
                        for beat in raw.beats
                        if (beat.at_segment, beat.at_sentence) == (seg_id, sentence)
                    )
            elif kind != "normal":
                pause = entry.value.get("pause_sec")
                if kind != "accent" or type(pause) not in (int, float) or not 0.4 <= pause <= 1.0:
                    pause = None
                sc_dir.beats.append(
                    DirectedBeat(
                        at_segment=seg_id, at_sentence=sentence, kind=kind, pause_sec=pause
                    )
                )

        elif op == "set_music_cue":
            sc_dir, seg_id = _find_scene_direction(anchor)
            if sc_dir is None or seg_id is None or not isinstance(entry.value, dict):
                continue
            value = entry.value
            sentence = value.get("at_sentence", 0)
            action = value.get("action")
            tag = value.get("tag")
            if type(sentence) is not int or sentence < 0:
                continue
            if action not in ("play", "stop", "keep"):
                continue
            if action == "play" and not isinstance(tag, str):
                continue
            sc_dir.music_cues = [
                cue
                for cue in sc_dir.music_cues
                if (cue.at_segment, cue.at_sentence) != (seg_id, sentence)
            ]
            if action != "keep":
                sc_dir.music_cues.append(
                    DirectedMusicCue(
                        at_segment=seg_id,
                        at_sentence=sentence,
                        action=action,
                        tag=tag if action == "play" else None,
                    )
                )

        elif op == "insert_choice":
            sc_dir, seg_id = _find_scene_direction(anchor)
            if sc_dir is None:
                continue
            val = entry.value if isinstance(entry.value, dict) else {}
            at_seg = str(val.get("at_segment") or seg_id or "")
            if not at_seg:
                continue
            choice_id = str(val.get("id") or entry.target or f"b_choice_{entry.id}")
            pos = "before" if val.get("position") == "before" else "after"
            replace_seg = bool(val.get("replace_segment", False))
            prompt = str(val["prompt"]) if val.get("prompt") is not None else None
            canon_text = (
                str(val["canon_option_text"]) if val.get("canon_option_text") is not None else None
            )
            raw_opts = val.get("options") if isinstance(val.get("options"), list) else []
            parsed_opts: list[ChoiceOption] = []
            for o_idx, raw_opt in enumerate(raw_opts):
                if isinstance(raw_opt, ChoiceOption):
                    parsed_opts.append(raw_opt)
                elif isinstance(raw_opt, dict):
                    opt_data = dict(raw_opt)
                    opt_data.setdefault("id", f"opt_{o_idx + 1:02d}")
                    parsed_opts.append(ChoiceOption.model_validate(opt_data))
            intent = DirectedChoiceIntent(
                id=choice_id,
                at_segment=at_seg,
                position=pos,
                replace_segment=replace_seg,
                prompt=prompt,
                canon_option_text=canon_text,
                options=parsed_opts,
                extensions=val["extensions"] if isinstance(val.get("extensions"), dict) else {},
            )
            replaced = False
            for c_idx, existing in enumerate(sc_dir.choices):
                if existing.id == choice_id:
                    sc_dir.choices[c_idx] = intent
                    replaced = True
                    break
            if not replaced:
                sc_dir.choices.append(intent)

        elif op == "update_choice":
            target_id = entry.target
            _, seg_id = _find_scene_direction(anchor)
            val = entry.value if isinstance(entry.value, dict) else {}
            for sc_dir_item in out.scenes:
                for c_intent in sc_dir_item.choices:
                    if (target_id and c_intent.id == target_id) or (
                        not target_id and seg_id and c_intent.at_segment == seg_id
                    ):
                        if entry.field == "prompt":
                            c_intent.prompt = str(entry.value) if entry.value is not None else None
                        elif entry.field == "canon_option_text":
                            c_intent.canon_option_text = (
                                str(entry.value) if entry.value is not None else None
                            )
                        elif entry.field == "replace_segment":
                            c_intent.replace_segment = bool(entry.value)
                        elif entry.field == "extensions" and isinstance(entry.value, dict):
                            c_intent.extensions = entry.value
                        else:
                            if "prompt" in val:
                                c_intent.prompt = (
                                    str(val["prompt"]) if val["prompt"] is not None else None
                                )
                            if "position" in val:
                                c_intent.position = (
                                    "before" if val["position"] == "before" else "after"
                                )
                            if "replace_segment" in val:
                                c_intent.replace_segment = bool(val["replace_segment"])
                            if "canon_option_text" in val:
                                c_intent.canon_option_text = (
                                    str(val["canon_option_text"])
                                    if val["canon_option_text"] is not None
                                    else None
                                )
                            if isinstance(val.get("extensions"), dict):
                                c_intent.extensions = val["extensions"]
                            if isinstance(val.get("options"), list):
                                new_opts: list[ChoiceOption] = []
                                for o_idx, raw_opt in enumerate(val["options"]):
                                    if isinstance(raw_opt, ChoiceOption):
                                        new_opts.append(raw_opt)
                                    elif isinstance(raw_opt, dict):
                                        opt_data = dict(raw_opt)
                                        opt_data.setdefault("id", f"opt_{o_idx + 1:02d}")
                                        new_opts.append(ChoiceOption.model_validate(opt_data))
                                c_intent.options = new_opts

        elif op == "remove_choice":
            target_id = entry.target or (str(entry.value) if isinstance(entry.value, str) else None)
            _, seg_id = _find_scene_direction(anchor)
            for sc_dir_item in out.scenes:
                sc_dir_item.choices = [
                    c_intent
                    for c_intent in sc_dir_item.choices
                    if not (
                        (target_id and c_intent.id == target_id)
                        or (not target_id and seg_id and c_intent.at_segment == seg_id)
                    )
                ]

    return out
