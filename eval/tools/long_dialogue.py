"""Whole-book and append benchmarks with offline, model and read-only replay modes."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from collections import Counter, defaultdict, deque
from contextlib import nullcontext
from pathlib import Path

from n2s.core.io import atomic_write_json
from n2s.core.models import DialogueBlock
from n2s.core.stage_adaptation import reconstruct_verbatim_text
from n2s.core.validate import validate_package
from n2s.env import load_env
from n2s.ingest import ingest
from n2s.ingest.config import IngestConfig
from n2s.llm import CacheMode, LLMEndpoint, RequestCache
from n2s.pipeline.runner import build_chapter_selection, build_workspace, init_workspace
from n2s.stages.ai.speaker_memory import SpeakerMemory

if __package__:
    from . import gold_dialogue
    from .dialogue_cases import CASES, case_workspace, corpus_state, fingerprint, score
    from .speaker_benchmark import AuditClient
else:
    import gold_dialogue
    from dialogue_cases import CASES, case_workspace, corpus_state, fingerprint, score
    from speaker_benchmark import AuditClient

TEXT_HASH = "30b6d5e36b8678a721dfe010b444f61f58d51e545bfc643a1dffe174ae808706"


def prepare(text):
    from zhconv import convert

    headings = list(re.finditer(r"(?m)^第[一二三四五六七八九十〇]+回[ \u3000]+.+$", text))
    if len(headings) < 19:
        raise ValueError("未找到完整的前 18 回，请使用 Project Gutenberg 23962 的纯文本版")
    excerpt = text[headings[0].start() : headings[18].start()]
    # Gutenberg wraps CJK prose at a fixed width. Blank lines mark paragraphs.
    paragraphs = [
        "".join(line.strip() for line in part.splitlines())
        for part in re.split(r"\n\s*\n", excerpt.strip())
    ]
    source = convert("\n".join(paragraphs), "zh-hans") + "\n"
    if hashlib.sha256(source.encode()).hexdigest() != TEXT_HASH:
        raise ValueError("正文与固定版本不符，不能沿用抽检样本")
    return source


def sample(doc, turns):
    """Score a small, separate diagnostic set only after the story has been built."""
    labels = json.loads((Path(__file__).parents[1] / "dialogue_cases/xiyouji_18.json").read_bytes())
    if labels["source_sha256"] != TEXT_HASH:
        raise ValueError("抽检标注与测试原文版本不匹配")
    rows = []
    for pid, expected in labels["paragraphs"].items():
        quotes = [s for s in doc.segments if s.paragraph_id == pid and s.kind == "quote"]
        for quote, names in zip(quotes, expected, strict=True):
            actual = turns.get(quote.id)
            outcome = (
                "unknown" if not actual else "correct" if actual in names.split("/") else "wrong"
            )
            rows.append(dict(segment=quote.id, expected=names, actual=actual, outcome=outcome))
    return {
        "reviewed": labels["reviewed"],
        "counts": Counter(r["outcome"] for r in rows),
        "diagnostics": rows,
    }


def inspect_build(ws, pack, report, started, doc, chapter_count, *, case=None, gold_dir=None):
    valid = bool(report.ok and validate_package(pack.root, strict=True).ok)
    seconds = time.monotonic() - started
    expected = {c.id for c in doc.chapters[:chapter_count]}
    if [c.id for c in pack.chapters] != [c.id for c in doc.chapters[:chapter_count]]:
        raise ValueError("故事包章节遗漏或顺序不一致")
    paragraphs = [p for p in doc.paragraphs if p.chapter_id in expected]
    body = doc.text[paragraphs[0].char_start : paragraphs[-1].char_end] if paragraphs else ""
    han = len(re.findall(r"[一-鿿]", "".join(p.text for p in paragraphs if not p.is_heading)))
    blocks = [
        b
        for chapter in pack.chapters
        for sid in chapter.scene_ids
        for b in pack.scenes[sid].blocks
        if hasattr(b, "text")
    ]
    restored = "".join(reconstruct_verbatim_text(b) for b in blocks)
    quotes = {s.id for s in doc.segments if s.kind == "quote"}
    names = {c.id: c.display_name for c in pack.characters if c.id != "char_unknown"}
    turns, identities, nameplates = {}, {}, {}
    for block in blocks:
        if not isinstance(block, DialogueBlock):
            continue
        for ref in block.source_refs:
            if ref.segment in quotes:
                name = names.get(block.speaker)
                if identities.setdefault(ref.segment, block.speaker) != block.speaker:
                    raise ValueError(f"{ref.segment} 分块后的发言角色不一致")
                plate = block.display_name_override or name
                if nameplates.setdefault(ref.segment, plate) != plate:
                    raise ValueError(f"{ref.segment} 分块后的可见称呼不一致")
                turns[ref.segment] = name
    issues = json.loads((ws.artifacts_dir / "issues.json").read_bytes())["issues"]
    metrics = json.loads(max(ws.runs_dir.glob("metrics_run_*.json")).read_bytes())
    raw = json.loads((ws.artifacts_dir / "40_annotations.raw.json").read_bytes())
    annotations = {a["segment_id"]: a for a in raw["annotations"]}
    memory = SpeakerMemory.read(ws.artifacts_dir / "41_speaker_memory.json")
    if memory is None:
        raise ValueError("缺少当前版本的说话人证据记录")
    pids = {p.id for p in paragraphs}
    segments = {s.id for s in doc.segments if s.paragraph_id in pids}
    evidence = set(memory.reviews) | set(memory.changes)
    for change in memory.changes.values():
        evidence.add(change.source)
        if change.support:
            evidence.add(change.support)
    for character in memory.characters.values():
        evidence.update(character.signed_turns)
        if character.revealed_at:
            evidence.add(character.revealed_at)
    if not evidence <= segments:
        raise ValueError("说话人记录使用了选章范围以外的片段")
    row = dict(
        valid=valid,
        chapters=chapter_count,
        body_han=han,
        scenes=len(pack.scenes),
        segments=len(segments),
        aligned_annotations=annotations.keys() == segments
        and len(raw["annotations"]) == len(segments),
        quotes=len(quotes & segments),
        dialogue=len(turns),
        speaker_ids=identities,
        nameplates=nameplates,
        unknown=sum(not v for v in turns.values()),
        verbatim_match=restored == body,
        text_blocks=len(blocks),
        seconds=round(seconds, 3),
        issues=Counter(i["code"] for i in issues),
        http_requests=len(metrics["request_log"]),
        speaker_memory=dict(
            changes=Counter(change.basis for change in memory.changes.values()),
            checked=len(memory.reviews),
            abstained=sum(r.proof.subject is None for r in memory.reviews.values()),
            audits=Counter(r.reading.role for r in memory.audits.values()),
            conflicts=Counter(memory.flags.values()),
            audit_http_attempts=sum(
                r["stage"] == "s4_context_audit" for r in metrics["request_log"]
            ),
            http_attempts=sum(r["stage"] == "s4_speaker_evidence" for r in metrics["request_log"]),
        ),
    )
    if chapter_count == len(doc.chapters):
        if gold_dir:
            row["sample"] = gold_dialogue.score(gold_dir, ws, pack, doc)
        else:
            row["sample"] = score(case, ws, pack) if case else sample(doc, turns)
    return row, turns, annotations


def verify_playback(godot, out, mode, package, metrics):
    profile = (out / f"{mode}-profile").resolve()
    profile.mkdir(exist_ok=True)
    trace = (out / f"{mode}.trace.jsonl").resolve()
    result = subprocess.run(
        [
            str(godot.resolve()),
            "--headless",
            "--path",
            str(Path(__file__).resolve().parents[2] / "runtimes/godot-player"),
            "--",
            "--package",
            str(package.resolve()),
            "--autoplay",
            "--trace",
            str(trace),
        ],
        env={**os.environ, "APPDATA": str(profile), "XDG_DATA_HOME": str(profile)},
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    output = result.stdout + result.stderr
    (out / f"{mode}.log").write_text(output, encoding="utf-8")
    if result.returncode or "ERROR:" in output or not trace.is_file():
        raise RuntimeError(f"Godot 播放失败，请检查 {out / (mode + '.log')}")
    with trace.open(encoding="utf-8") as lines:
        last = next(iter(deque(lines, maxlen=1)), "")
    end = json.loads(last)
    if (
        end.get("event") != "playback_ended"
        or end.get("scenes_played") != metrics["scenes"]
        or end.get("backlog_entries") != metrics["text_blocks"]
    ):
        raise ValueError(f"播放记录与故事包不符：{end}")
    metrics["playback"] = end


def stage_snapshot(art, pack):
    """Index by source or character ID so an insertion cannot shift every later result."""

    def read(name):
        return json.loads((art / f"{name}.json").read_bytes())

    def fields(rows, key, *names):
        return {r[key]: {name: r.get(name) for name in names} for r in rows}

    table = read("20_entities")
    stages = {
        "s0": fields(
            read("00_source")["segments"], "id", "kind", "quote_style", "attribution_cues"
        ),
        "s2": fields(
            table["characters"], "id", "display_name", "aliases", "first_named_segment_id"
        ),
        "s2_redirects": {cid: {"to": dest} for cid, dest in table["id_redirects"].items()},
        "s3": fields(
            read("30_scenes")["scenes"], "scene_key", "characters_present", "character_variants"
        ),
        "s5": defaultdict(dict),
        "s8": {
            c.id: {
                "first_named_segment_id": c.first_named_segment_id,
                "default_anonymous_label": c.default_anonymous_label,
            }
            for c in pack.characters
        },
    }
    for decision in table["merge_decisions"]:
        row = stages["s2"].setdefault(decision["canonical_id"], {})
        row.setdefault("merges", []).append((decision["merged_names"], decision["needs_review"]))
    for suffix in ("", ".raw"):
        rows = read(f"40_annotations{suffix}")["annotations"]
        stages[f"s4{suffix}"] = {a["segment_id"]: a for a in rows}
    for scene in read("50_staging")["scenes"]:
        stages["s5"][scene["scene_key"]]["initial_commands"] = scene["initial_commands"]
        for key in ("commands_by_segment", "commands_after_segment", "commands_by_sentence"):
            for sid, commands in scene[key].items():
                if commands:
                    stages["s5"][sid][key] = commands
    return stages


def compare_stages(first, last):
    """Report changes for inspection, independently of gold correctness and build validity."""
    changed = defaultdict(list)
    for stage, before in first.items():
        after = last[stage]
        for key in sorted(before.keys() | after.keys()):
            if key not in before or key not in after:
                changed[f"{stage}.{'added' if key in after else 'removed'}"].append(key)
                continue
            a, b = before[key], after[key]
            for field in a.keys() | b.keys():
                if a.get(field) != b.get(field):
                    changed[f"{stage}.{field}"].append(key)
    return dict(sorted(changed.items()))


def compare_identities(first, last):
    """Only equal, known IDs count. Missing dialogue is still in the denominator."""
    union = first.keys() | last.keys()
    unknown = {None, "char_unknown"}
    changed = sorted(
        sid
        for sid in union
        if sid not in first
        or sid not in last
        or (first[sid] != last[sid] and not {first[sid], last[sid]} <= unknown)
    )
    both_unknown = sum(
        first[sid] in unknown and last[sid] in unknown for sid in first.keys() & last.keys()
    )
    known = sum(first.get(sid) not in unknown and first[sid] == last.get(sid) for sid in union)
    return dict(
        known_id_agreement=[known, len(union)],
        both_unknown=both_unknown,
        changed_ids=changed,
        dialogue_set_difference=sorted(first.keys() ^ last.keys()),
    )


def compare_samples(full, appended):
    """Separate matching mistakes from agreement on unlabelled dialogue."""
    result = {"both_wrong": [], "same_wrong_id": [], "both_unknown": []}
    for a, b in zip(full["sample"]["diagnostics"], appended["sample"]["diagnostics"], strict=True):
        sid = a["segment"]
        if any(a.get(key) != b.get(key) for key in ("segment", "expected_type", "expected")):
            raise ValueError("两次构建的抽检标注不一致")
        if a.get("expected_type", "dialogue") != "dialogue":
            continue
        if a["outcome"] == b["outcome"] == "wrong":
            result["both_wrong"].append(sid)
            first = full["speaker_ids"].get(a.get("build_segment", sid))
            last = appended["speaker_ids"].get(b.get("build_segment", sid))
            if first == last and first not in (None, "char_unknown"):
                result["same_wrong_id"].append(sid)
        elif a["outcome"] == b["outcome"] == "unknown":
            result["both_unknown"].append(sid)
    return result


def complete_build(row, *, model):
    """A usable story package can still be an incomplete model experiment."""
    incomplete = {
        "S3_CONTINUITY",
        "S3_CONTINUITY_GAP",
        "S4_QUOTE_ROLE",
        "S4_WINDOW_FAILED",
        "S4_SEGMENT_MISSING",
    }
    return (
        row["valid"]
        and row["verbatim_match"]
        and row["aligned_annotations"]
        and (model or not row["http_requests"])
        and not any(
            code in incomplete or code.endswith(("_REQUEST", "_FALLBACK")) for code in row["issues"]
        )
    )


def benchmark(
    source,
    out,
    godot=None,
    *,
    case=None,
    gold_dir=None,
    llm=None,
    speakers_only=False,
    identity_review=False,
):
    revision = fingerprint()
    if gold_dir:
        text, frozen = gold_dialogue.prepare(gold_dir)
        source = out / "source.txt"
        with source.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        atomic_write_json(out / "freeze.json", dict(pipeline_hash=revision, **frozen))
    doc = ingest(source, IngestConfig(allow_long=True, encoding="utf-8"))
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    count = len(doc.chapters)
    if not case and not gold_dir and (count != 18 or digest != TEXT_HASH):
        raise ValueError("长篇基线必须使用指定的 18 回原文")
    if gold_dir and count != 2:
        raise ValueError("人工选段分章失败")
    if count < 2:
        raise ValueError("连载追加测试至少需要两章")
    split = count // 2

    def workspace(dest):
        if gold_dir:
            return init_workspace(source, dest, encoding="utf-8", license_spdx="LicenseRef-Private")
        return case_workspace(source, dest, case)

    options = {"llm": llm, "speakers_only": speakers_only, "identity_review": identity_review}
    if llm is not None:
        guard = threading.Lock()

        def progress(event):
            if event.get("status") == "usage":
                with guard:
                    atomic_write_json(out / "usage.json", llm.metrics())

        options["on_progress"] = progress
    started = time.monotonic()
    ws = workspace(out / "full.n2s")
    built = build_workspace(ws, **options)
    full, whole, _ = inspect_build(ws, *built, started, doc, count, case=case, gold_dir=gold_dir)
    baseline = stage_snapshot(ws.artifacts_dir, built[0])
    full_package = ws.default_pack_dir
    if not case and not gold_dir and full["body_han"] <= 100_000:
        raise ValueError("正文未超过 10 万汉字")
    full["han_per_second"] = round(full["body_han"] / full["seconds"])
    print("整书", full["seconds"], flush=True)

    ids = [c.id for c in doc.chapters]
    ws = workspace(out / "batch.n2s")
    cutoff = next(p.char_start for p in doc.paragraphs if p.chapter_id == ids[split])
    ws.source_file.write_text(doc.text[:cutoff], encoding="utf-8", newline="\n")
    prefix = ingest(ws.source_file, IngestConfig(allow_long=True, encoding="utf-8"))
    started = time.monotonic()
    first = build_chapter_selection(
        ws, ids[:split], expected_source_sha256=prefix.normalized_sha256, **options
    )
    half, _, prior = inspect_build(ws, *first, started, doc, split)
    if isinstance(llm, AuditClient):
        llm.old_ids = {p.id for p in prefix.paragraphs}
        new_text = {s.text for s in doc.segments if s.paragraph_id not in llm.old_ids}
        llm.old_text = {s.text for s in prefix.segments} - new_text
    with ws.source_file.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(doc.text[cutoff:] + "\n")
    started = time.monotonic()
    final = build_chapter_selection(
        ws, ids[split:], expected_source_sha256=doc.normalized_sha256, **options
    )
    appended, batch, current = inspect_build(
        ws, *final, started, doc, count, case=case, gold_dir=gold_dir
    )
    if godot:
        verify_playback(godot, out, "full", full_package, full)
        verify_playback(godot, out, "batch", ws.default_pack_dir, appended)
    retained = sum(current.get(sid) == ann for sid, ann in prior.items())
    union = whole.keys() | batch.keys()
    matches = sum(bool(whole.get(sid)) and whole.get(sid) == batch.get(sid) for sid in union)
    result = dict(
        pipeline_hash=revision,
        model=llm.endpoint.model if llm else "offline",
        model_scope=(
            "identity_and_speakers" if identity_review else "speakers" if speakers_only else "all"
        )
        if llm
        else "none",
        replay=bool(llm and llm.mode == "replay"),
        **compare_identities(full["speaker_ids"], appended["speaker_ids"]),
        stage_differences=compare_stages(baseline, stage_snapshot(ws.artifacts_dir, final[0])),
        sample_comparison=compare_samples(full, appended),
        changed_nameplates=[
            sid
            for sid in sorted(union)
            if full["nameplates"].get(sid) != appended["nameplates"].get(sid)
        ],
        source_sha256=digest,
        full=full,
        after_append=appended,
        retained=[retained, len(prior)],
        known_name_agreement=[matches, len(union)],
        changed_names=[sid for sid in sorted(union) if whole.get(sid) != batch.get(sid)],
    )
    if gold_dir:
        if frozen["files"] != gold_dialogue.fingerprints(gold_dir):
            raise ValueError("评测期间原文、金标或元数据发生变化")
        result.update(case=gold_dir.name, frozen=frozen, prefix=half)

        def gold_turns(row):
            return {
                r["segment"]: r["actual"] if r["actual_type"] == "dialogue" else None
                for r in row["sample"]["diagnostics"]
                if r["expected_type"] == "dialogue"
            }

        result["gold_id_agreement"] = compare_identities(gold_turns(full), gold_turns(appended))[
            "known_id_agreement"
        ]
    elif case:
        group = case.relative_to(CASES).parts[0]
        result.update(case=case.name, split=group, corpus_hash=corpus_state(group)[0], prefix=half)
    else:
        result["first_nine"] = half
    if isinstance(llm, AuditClient):
        result["old_requests"] = llm.old_requests
    if revision != fingerprint():
        raise ValueError("运行中代码或提示词发生变化")
    atomic_write_json(out / "result.json", result)
    print(
        json.dumps(
            {
                k: v
                for k, v in result.items()
                if k not in ("full", "after_append", "first_nine", "prefix")
            },
            ensure_ascii=False,
        )
    )
    return (
        retained == len(prior)
        and not result.get("old_requests")
        and all(complete_build(row, model=llm is not None) for row in (full, half, appended))
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--gold-dir", type=Path, help="本地人工金标目录，仅限无章标题的选段")
    sources.add_argument("--gutenberg", type=Path, help="本地 pg23962.txt")
    sources.add_argument(
        "--webnovel",
        choices=sorted(p.name for p in (CASES / "webnovel").iterdir() if p.is_dir()),
        help="内置网文样本，先构建前半部，再追加剩余章节",
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--godot", type=Path, help="用本地 Godot 无头验证两个完整包")
    parser.add_argument("--model")
    parser.add_argument("--speakers-only", action="store_true", help="仅引语和说话人调用模型")
    parser.add_argument(
        "--identity-review",
        action="store_true",
        help="在 --speakers-only 模式下同时启用 S2 身份复核",
    )
    parser.add_argument("--cache", type=Path, help="跨批次共享请求缓存，默认只读回放")
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--max-requests", type=int, help="整书、首批和追加共用的 HTTP 请求上限")
    args = parser.parse_args()
    if args.identity_review and not args.speakers_only:
        parser.error("--identity-review 需要同时选择 --speakers-only")
    if args.allow_remote and not (args.max_requests and args.max_requests > 0):
        parser.error("联网请设置正数 --max-requests")
    if not args.model and (
        args.cache or args.allow_remote or args.speakers_only or args.max_requests
    ):
        parser.error("模型测试需要 --model")
    if args.model and not args.cache:
        parser.error("模型测试需要 --cache")
    if args.model and not args.allow_remote and not args.cache.is_dir():
        parser.error("回放缓存目录不存在")
    case = CASES / "webnovel" / args.webnovel if args.webnovel else None
    args.out.mkdir(parents=True, exist_ok=False)
    source = None
    if not args.gold_dir:
        source = args.out / (f"{case.name}.txt" if case else "xiyouji-18.txt")
        text = (
            (case / "source.txt").read_text(encoding="utf-8")
            if case
            else prepare(args.gutenberg.read_text(encoding="utf-8-sig"))
        )
        source.write_text(text, encoding="utf-8", newline="\n")
    client = None
    if args.model:
        load_env(Path(__file__).resolve().parents[2] / ".env")
        base = os.environ["BASE_URL"].rstrip("/")
        client = AuditClient(
            LLMEndpoint(
                name=args.model,
                model=args.model,
                base_url=base if base.endswith("/v1") else base + "/v1",
                api_key_env="API_KEY",
            ),
            allow_remote=args.allow_remote,
            mode="live" if args.allow_remote else "replay",
            max_requests=args.max_requests if args.allow_remote else 0,
            max_retries=2,
            cache=RequestCache(
                args.cache, CacheMode.READ_WRITE if args.allow_remote else CacheMode.READ_ONLY
            ),
        )
    with client or nullcontext():
        try:
            if not benchmark(
                source,
                args.out,
                args.godot,
                case=case,
                gold_dir=args.gold_dir,
                llm=client,
                speakers_only=args.speakers_only,
                identity_review=args.identity_review,
            ):
                raise SystemExit(1)
        finally:
            if client:
                atomic_write_json(
                    args.out / "http.json",
                    dict(**client.metrics(), request_log=client.request_log()),
                )
