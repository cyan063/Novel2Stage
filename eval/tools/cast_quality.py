"""Read-only checks on scored story packages and on independently labelled quote probes."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from n2s.ingest import ingest

if __package__:
    from . import dialogue_cases, gold_dialogue
    from .long_dialogue import complete_build
else:
    import dialogue_cases
    import gold_dialogue
    from long_dialogue import complete_build


def read(path):
    return json.loads(path.read_bytes())


def identities(expected, cast):
    """Map speaking roles only. A character without lines is not a false positive."""
    owners = {
        role: sorted(k for k, names in cast.items() if names & variants)
        for role, variants in expected.items()
    }
    used = Counter(k for ids in owners.values() for k in ids)
    return {
        "owners": owners,
        "missing": [role for role, ids in owners.items() if not ids],
        "multiple": [role for role, ids in owners.items() if len(ids) > 1],
        "shared": {
            k: [role for role, ids in owners.items() if k in ids]
            for k, count in used.items()
            if count > 1
        },
        "unique": [role for role, ids in owners.items() if len(ids) == 1 and used[ids[0]] == 1],
    }


def package(run, *, append=False):
    """Join the original package scores to the effective cast and per-line review flags."""
    result = read(run / "result.json")
    case = result["case"]
    if append and "after_append" not in result:
        raise ValueError("该成绩没有追加版")
    if "full" in result:
        row = result["after_append" if append else "full"]
        if not complete_build(row, model=result["model"] != "offline"):
            raise ValueError(f"工程校验失败 {case}")
        scored = row["sample"]
        project = "batch.n2s" if append else "full.n2s"
    else:
        if not result["valid"] or any(
            result[k]
            for k in ("request_issues", "rule_fallbacks", "continuity_issues", "missing_segments")
        ):
            raise ValueError(f"工程校验失败 {case}")
        scored = result
        project = "work.n2s"
    art = run / project / "artifacts"
    doc = read(art / "00_source.json")
    if "frozen" in result:
        split = "gold"
        folder = dialogue_cases.ROOT / "eval/gold" / case
        if result["frozen"]["files"] != gold_dialogue.fingerprints(folder):
            raise ValueError(f"标注已更改 {case}")
        if doc["text"] != gold_dialogue.prepare(folder)[0]:
            raise ValueError(f"原文已更改 {case}")
        variants = {c["id"]: c["names"] for c in read(folder / "gold.json")["characters"]}
        reveal_check = True
    else:
        split = result.get("split", "webnovel")
        if result["corpus_hash"] != dialogue_cases.corpus_state(split)[0]:
            raise ValueError(f"样本已更改 {case}")
        folder = dialogue_cases.case_folders(split)[case]
        if doc["text"] != ingest(folder / "source.txt").text:
            raise ValueError(f"原文已更改 {case}")
        labels = read(folder / "expected.json")
        variants = {
            name: [name, *labels.get("aliases", {}).get(name, [])]
            for kind, name, _ in labels["quotes"]
            if kind == "dialogue"
        }
        reveal_check = bool(labels.get("hidden_until_named"))
    flags = read(art / "40_annotations.json")["annotations"]
    annotations = {a["segment_id"]: a for a in flags}
    texts = {s["id"]: s["text"] for s in doc["segments"] if s["kind"] == "quote"}
    diagnostics = scored["diagnostics"]
    ids = [r.get("build_segment", r["segment"]) for r in diagnostics]
    if (
        len(flags) != len(annotations)
        or ids != list(texts)
        or not texts.keys() <= annotations.keys()
    ):
        raise ValueError(f"复核标记未对齐 {case}")
    table = read(art / "20_entities.json")["characters"]
    cast = {c["id"]: {c["display_name"], *c["aliases"]} for c in table}
    displays = {c["id"]: c["display_name"] for c in table}
    roles = {}
    for line in diagnostics:
        sid = line.get("build_segment", line["segment"])
        role = line["expected"]
        if line["expected_type"] == "dialogue":
            roles[role] = set(variants[role])
        ann = annotations[sid]
        if ann["speaker"] != line["actual"] or ann["block_type"] != line["actual_type"]:
            raise ValueError(f"标注与成品不一致 {case} {sid}")
        if line["actual"] is not None and line["actual"] not in cast:
            raise ValueError(f"发言人不在人物表 {case} {sid}")
        line.update(
            text=texts[sid],
            needs_review=ann["needs_review"],
            reference=variants[role][0] if role in variants else role,
            display=displays.get(line["actual"]),
        )
    dialogue = [line for line in diagnostics if line["expected_type"] == "dialogue"]
    conflicts = [line for line in dialogue if line["outcome"] == "wrong"]
    return dict(
        case=case,
        split=split,
        model=result["model"],
        model_scope=result.get("model_scope", "all" if result["model"] != "offline" else "none"),
        replay=result["replay"],
        pipeline_hash=result["pipeline_hash"],
        reviewed=scored["reviewed"],
        reveal_check=reveal_check,
        dialogue=len(dialogue),
        correct=sum(line["outcome"] == "correct" for line in dialogue),
        wrong=len(conflicts),
        alias_conflicts=sum(line["alias_conflict"] for line in conflicts),
        silent_wrong=sum(not line["needs_review"] for line in conflicts),
        unknown=sum(line["outcome"] == "unknown" for line in dialogue),
        needs_review=sum(line["needs_review"] for line in dialogue),
        early_nameplates=scored["early_nameplates"] if reveal_check else None,
        identities=identities(roles, cast),
        diagnostics=diagnostics,
    )


def common_names(left, right, text):
    """Both readers must supply the same manuscript name. '-' means non-speech."""
    if left == right == "-":
        return {"-"}
    names = set(left.split("/")) & set(right.split("/"))
    names -= {"", "?", "？", "-", "他", "她", "它", "你", "他们", "她们", "未知", "不明"}
    return {n for n in names if n in {"我", "众人"} or n in text}


def compare(doc, prediction, cast, first, second):
    """Keep unscored quotes visible. Count shared-name hits separately from unique IDs."""
    readers = [first, second]
    if len({r["model"] for r in [prediction, *readers]}) != 3:
        raise ValueError("需要不同的预测模型和两套独立标注")
    turns = {s.id: s.text for s in doc.segments if s.kind == "quote"}
    for run in [prediction, *readers]:
        if (
            run["normalized_sha256"] != doc.normalized_sha256
            or run["rows"].keys() != turns.keys()
            or not turns
        ):
            raise ValueError("原文指纹或引语集合不一致")
    by_name = defaultdict(set)
    for cid, names in cast.items():
        if cid != "char_unknown":
            for name in names:
                by_name[name].add(cid)
    for sid, text in turns.items():
        a, b = (r["rows"][sid] for r in readers)
        shared = common_names(a, b, doc.text)
        row = prediction["rows"][sid]
        actual = row["speaker"]
        if row["segment_id"] != sid or (actual is not None and actual not in cast):
            raise ValueError(f"预测片段或人物不存在 {sid}")
        spoken = row["block_type"] == "dialogue"
        matches = sorted(set().union(*(by_name[n] for n in shared)))
        if not shared:
            outcome = "excluded"
        elif shared == {"-"}:
            outcome = "false_dialogue" if spoken else "non_dialogue"
        elif not spoken:
            outcome = "type_error"
        elif actual in (None, "char_unknown"):
            outcome = "unknown"
        elif actual not in matches:
            outcome = "different"
        else:
            outcome = "multiple" if len(matches) > 1 else "unique"
        yield dict(
            segment=sid,
            text=text,
            readers=[a, b],
            common=sorted(shared),
            actual=actual,
            actual_type=row["block_type"],
            owners=matches,
            needs_review=row["needs_review"],
            outcome=outcome,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="directory with result.json and its workspace")
    parser.add_argument("--append", action="store_true")
    args = parser.parse_args()
    print(json.dumps(package(args.run, append=args.append), ensure_ascii=False, indent=2))
