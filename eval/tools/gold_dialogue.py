"""Score private, single-chapter GoldDocument excerpts after the story is built."""

import hashlib
import json
from collections import Counter

from n2s.eval.models import GoldDocument
from n2s.ingest import ingest

if __package__:
    from .speaker_benchmark import align_blocks
else:
    from speaker_benchmark import align_blocks


def fingerprints(folder):
    return {
        name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
        for name in ("source.txt", "gold.json", "meta.json")
    }


def prepare(folder):
    """Keep both builds on the same two chapters. The builder gets only this text."""
    hashes = fingerprints(folder)
    doc = ingest(folder / "source.txt")
    meta = json.loads((folder / "meta.json").read_bytes())
    if meta["normalized_sha256"] != doc.normalized_sha256 or (
        meta.get("gold_sha256", hashes["gold.json"]) != hashes["gold.json"]
    ):
        raise ValueError("原文或金标与 meta.json 的指纹不一致")
    middle = len(doc.paragraphs) // 2
    if not middle or any(p.is_heading for p in doc.paragraphs):
        raise ValueError("人工选段需为无章节标题的连续正文，至少两段")
    cut = doc.paragraphs[middle].char_start
    text = "第一章\n" + doc.text[:cut] + "第二章\n" + doc.text[cut:]
    return text, dict(files=hashes, split_after=middle, normalized_sha256=doc.normalized_sha256)


def score(folder, ws, pack, doc):
    original = ingest(folder / "source.txt")
    gold = GoldDocument.model_validate_json((folder / "gold.json").read_bytes())
    meta = json.loads((folder / "meta.json").read_bytes())
    if gold.normalized_sha256 != original.normalized_sha256 or [
        g.segment_id for g in gold.segments
    ] != [s.id for s in original.segments]:
        raise ValueError("金标和原文指纹、片段 ID 或顺序不一致")
    ids, blocks, types, _ = align_blocks(doc, pack, original)
    new_ids = {old: new for new, old in ids.items()}
    annotations = json.loads((ws.artifacts_dir / "40_annotations.json").read_bytes())["annotations"]
    if Counter(a["segment_id"] for a in annotations) != Counter(s.id for s in doc.segments):
        raise ValueError("有效标注与构建片段不一致")
    effective = {a["segment_id"]: a for a in annotations}
    cast = {c.id: {c.display_name, *c.aliases} for c in pack.characters}
    displays = {c.id: c.display_name for c in pack.characters}
    # Use the manuscript, independent of the builder's computed reveal time.
    appearances = {
        name: original.text.find(name)
        for c in gold.characters
        if c.id != "char_crowd"
        for name in c.names
    }
    segments = {s.id: s for s in original.segments}
    owners = {
        c.id: {cid for cid, names in cast.items() if names.intersection(c.names)}
        for c in gold.characters
    }
    uses = Counter(cid for matches in owners.values() for cid in matches)
    unique = {
        cid: gid
        for gid, matches in owners.items()
        for cid in matches
        if len(matches) == uses[cid] == 1
    }
    rows = []
    for segment, label in zip(original.segments, gold.segments, strict=True):
        if segment.kind != "quote":
            continue
        sid, expected = segment.id, label.speaker
        ann = effective[new_ids[sid]]
        block = blocks.get(sid)
        kind = types.get(sid, "missing")
        actual = block.speaker if block else None
        plate = (block.display_name_override or displays.get(actual)) if block else None
        early = plate in appearances and not 0 <= appearances[plate] < segment.char_end
        if early:
            # The reporting clause immediately closing this line identifies its speaker.
            early = not any(
                cue.type == "post"
                and (tag := segments.get(cue.narration_segment_id))
                and (cue.mention_text == plate or tag.text.startswith(plate))
                for cue in segment.attribution_cues
            )
        conflict = False
        if expected is None:
            if label.block_type == "dialogue":
                raise ValueError(f"金标对白缺少人物 {sid}")
            outcome = "correct" if kind == label.block_type else "type_error"
        elif expected not in owners:
            raise ValueError(f"金标引用了不存在的角色 {expected}")
        elif kind != label.block_type or actual in (None, "char_unknown"):
            outcome = "unknown"
        elif unique.get(actual) == expected:
            outcome = "correct"
        else:
            conflict = actual in owners[expected]
            outcome = "wrong"
        row = dict(
            quote=len(rows) + 1,
            segment=sid,
            build_segment=new_ids[sid],
            expected_type=label.block_type,
            actual_type=kind,
            explicitness=label.explicitness,
            expected=expected,
            actual=actual,
            outcome=outcome,
            alias_conflict=conflict,
            early_nameplate=early,
            needs_review=ann["needs_review"],
        )
        if expected == "char_crowd":
            members = meta.get("crowd_scope", {}).get(sid, {}).get("members")
            group = block.extensions.get("n2s.speaker_members", []) if block else []
            row.update(expected_members=members, actual_members=group)
            if members:
                if not set(members) <= owners.keys():
                    raise ValueError(f"金标群体成员不存在 {sid}")
                row["members_match"] = outcome == "correct" and {
                    unique.get(cid) for cid in group
                } == set(members)
        rows.append(row)

    dialogue = [r for r in rows if r["expected_type"] == "dialogue"]
    thoughts = [r for r in rows if r["expected_type"] == "thought"]
    wrong = [r for r in dialogue if r["outcome"] == "wrong"]
    reviewed = [r for r in dialogue if r["needs_review"]]
    groups = [r["members_match"] for r in dialogue if "members_match" in r]

    def tally(group):
        return [sum(r["outcome"] == "correct" for r in group), len(group)]

    return dict(
        reviewed=meta.get("reviewed", False),
        dialogue=tally(dialogue),
        implicit=tally([r for r in dialogue if r["explicitness"] == "implicit"]),
        thought_type=[sum(r["actual_type"] == "thought" for r in thoughts), len(thoughts)],
        thought=tally(thoughts),
        narration=tally([r for r in rows if r["expected_type"] == "narration"]),
        crowd=tally([r for r in dialogue if r["expected"] == "char_crowd"]),
        crowd_members=[sum(groups), len(groups)],
        wrong=len(wrong),
        alias_conflicts=sum(r["alias_conflict"] for r in wrong),
        unknown=sum(r["outcome"] == "unknown" for r in dialogue),
        missing_dialogue=sum(r["actual_type"] != "dialogue" for r in dialogue),
        false_dialogue=sum(
            r["actual_type"] == "dialogue" and r["expected_type"] != "dialogue" for r in rows
        ),
        needs_review=len(reviewed),
        review_correct=tally(reviewed)[0],
        silent_wrong=sum(not r["needs_review"] for r in wrong),
        early_nameplates=sum(r["early_nameplate"] for r in rows),
        diagnostics=rows,
    )
