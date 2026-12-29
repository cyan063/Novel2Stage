"""Run isolated dialogue cases. No prompt or workspace receives expected labels."""

import argparse
import hashlib
import json
import math
import os
import time
from collections import Counter, defaultdict
from contextlib import nullcontext
from pathlib import Path

from n2s.core.io import atomic_write_json
from n2s.core.models import CommandBlock, DialogueBlock, NarrationBlock, ThoughtBlock
from n2s.core.stage_state import StageSnapshot
from n2s.core.validate import validate_package
from n2s.env import load_env
from n2s.ingest import ingest
from n2s.llm import BudgetExceeded, CacheMode, LLMClient, LLMEndpoint, RequestCache
from n2s.pipeline.runner import build_workspace, init_workspace

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "eval/dialogue_cases"


def fingerprint():
    files = list((ROOT / "python/n2s").rglob("*.py"))
    files.extend(p for p in (ROOT / "python/prompts").rglob("*") if p.is_file())
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def case_folders(split):
    """Keep the original cohort separate on disk and output slugs unique per split."""
    root = CASES / split
    folders = [p for p in root.iterdir() if p.is_dir()]
    hard = root / "hard"
    if hard in folders:
        folders.remove(hard)
        folders.extend(p for p in hard.iterdir() if p.is_dir())
    by_name = {p.name: p for p in sorted(folders)}
    if len(by_name) != len(folders):
        raise ValueError(f"样本分仓内出现重名：{split}")
    return by_name


def corpus_state(split="dev"):
    """Pin the exact texts and labels, including the independent review status."""
    digest = hashlib.sha256()
    pending = []
    groups = ("dev", "holdout") if split in ("dev", "holdout") else (split,)
    for group in groups:
        for folder in case_folders(group).values():
            for name in ("source.txt", "expected.json"):
                data = (folder / name).read_bytes()
                digest.update((folder / name).relative_to(CASES).as_posix().encode() + b"\0")
                digest.update(hashlib.sha256(data).digest())
                if name == "expected.json" and json.loads(data).get("reviewed") is not True:
                    pending.append(folder.relative_to(CASES).as_posix())
    return digest.hexdigest(), pending


def case_workspace(source, dest, case):
    """Only the manuscript and the case slug are available to the builder."""
    if case is None:
        return init_workspace(source, dest, encoding="utf-8")
    options = {"license_spdx": "LicenseRef-Private"} if case.parent.name == "webnovel" else {}
    return init_workspace(source, dest, title=case.name, encoding="utf-8", **options)


def request_stats(log, seconds):
    """Nearest-rank latency of completed, non-truncated responses. Include all attempts in RPM."""
    elapsed = sorted(r["elapsed_ms"] for r in log if r["status"] == 200 and not r["truncated"])
    return {
        "completed_http": len(elapsed),
        "p50_ms": elapsed[math.ceil(len(elapsed) * 0.50) - 1] if elapsed else None,
        "p95_ms": elapsed[math.ceil(len(elapsed) * 0.95) - 1] if elapsed else None,
        "attempts_per_minute": round(60 * len(log) / seconds, 2) if seconds and log else None,
        "by_stage": dict(Counter(r["stage"] for r in log)),
        "by_reason": dict(Counter(r["reason"] for r in log)),
    }


def _alias_overlaps(pack, split_roles):
    """Record simultaneous visibility of distinct cards for one labelled identity."""
    if not split_roles:
        return []
    overlaps = []
    for scene_id, scene in pack.scenes.items():
        stage = StageSnapshot()
        for block in scene.blocks:
            if block.condition:
                continue
            if isinstance(block, CommandBlock):
                stage.apply_command(block, set())
            elif isinstance(block, (DialogueBlock, NarrationBlock, ThoughtBlock)):
                visible = {cid for cid, actor in stage.on_stage.items() if actor.visible}
                for role, cards in split_roles.items():
                    if len(shared := cards & visible) > 1:
                        overlaps.append(
                            dict(
                                scene=scene_id, block=block.id, expected=role, cards=sorted(shared)
                            )
                        )
    return overlaps


def score(folder, ws, pack, *, prior_issues=()):
    labels = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
    doc = ingest(ws.source_file)
    if labels.get("normalized_sha256", doc.normalized_sha256) != doc.normalized_sha256:
        raise ValueError(f"原文与标注指纹不匹配：{folder.name}")
    turns = [s for s in doc.segments if s.kind == "quote"]
    paragraphs = {s.id: s.paragraph_id for s in doc.segments}
    quotes_by_paragraph = defaultdict(list)
    for turn in turns:
        quotes_by_paragraph[turn.paragraph_id].append(turn)
    # Check the name visible to the reader separately from the underlying identity.
    reveals = {}
    for group in labels.get("hidden_until_named", []):
        first = min(doc.text.index(name) for name in group)
        reveals.update(dict.fromkeys(group, first))
    displays = {c.id: c.display_name for c in pack.characters}
    blocks = {}
    types = {}
    early = set()
    for scene in pack.scenes.values():
        for block in scene.blocks:
            if isinstance(block, NarrationBlock):
                for ref in block.source_refs:
                    # Merged narration retains the first segment ID and a wider source span.
                    for turn in quotes_by_paragraph.get(paragraphs.get(ref.segment), ()):
                        if ref.char_start <= turn.char_start and turn.char_end <= ref.char_end:
                            types.setdefault(turn.id, block.type)
            if not isinstance(block, (DialogueBlock, ThoughtBlock)):
                continue
            plate = block.display_name_override or displays.get(block.speaker, "")
            for ref in block.source_refs:
                blocks[ref.segment] = block
                types[ref.segment] = block.type
                if any(ref.char_start < start and name in plate for name, start in reveals.items()):
                    early.add(ref.segment)
    names = {c.id: {c.display_name, *c.aliases} for c in pack.characters}
    split_roles = {}
    total = dict(
        correct=0,
        wrong=0,
        unknown=0,
        false_dialogue=0,
        missing_dialogue=0,
        thoughts=0,
        thought_type_correct=0,
        thought_correct=0,
        alias_conflicts=0,
        early_nameplates=0,
    )
    rows = []
    for seg, (kind, expected, text) in zip(turns, labels["quotes"], strict=True):
        if (
            kind not in ("dialogue", "thought", "narration")
            or (expected is not None and (not isinstance(expected, str) or not expected.strip()))
            or (kind == "dialogue" and expected is None)
            or (kind == "narration" and expected is not None)
        ):
            raise ValueError(f"引语类型或署名无效 {folder.name} {seg.id}")
        if seg.text != f"“{text}”":
            raise ValueError(f"样本与标注不匹配 {folder.name} {seg.id}")
        block = blocks.get(seg.id)
        actual = block.speaker if block else None
        spoken = isinstance(block, DialogueBlock)
        conflict = False
        variants = {expected, *labels.get("aliases", {}).get(expected, [])}
        owners = {cid for cid, aliases in names.items() if aliases & variants}
        if len(owners) > 1 and expected in labels.get("aliases", {}):
            split_roles[expected] = owners
        if kind == "dialogue":
            total["missing_dialogue"] += int(not spoken)
            if not spoken or actual in (None, "char_unknown"):
                outcome = "unknown"
            else:
                outcome = "correct" if owners == {actual} else "wrong"
                # This remains a strict failure. Distinguish a split identity from
                # a completely unrelated speaker without relaxing historical scores.
                conflict = actual in owners and len(owners) > 1
                total["alias_conflicts"] += int(conflict)
            total[outcome] += 1
        else:
            total["false_dialogue"] += int(spoken)
            outcome = kind if types.get(seg.id) == kind else "type_error"
            # Unattributed documents are type probes only, never failed speaker predictions.
            if kind == "thought" and expected is not None:
                total["thoughts"] += 1
                total["thought_type_correct"] += int(outcome == "thought")
                total["thought_correct"] += int(
                    outcome == "thought" and actual != "char_unknown" and owners == {actual}
                )
        total["early_nameplates"] += int(seg.id in early)
        rows.append(
            dict(
                segment=seg.id,
                expected_type=kind,
                actual_type=types.get(seg.id, "missing"),
                expected=expected,
                actual=actual,
                names=sorted(names.get(actual, [])),
                nameplate=(block.display_name_override or displays.get(actual)) if block else None,
                early_nameplate=seg.id in early,
                alias_conflict=conflict,
                outcome=outcome,
            )
        )
    issues = json.loads((ws.artifacts_dir / "issues.json").read_text(encoding="utf-8"))["issues"]
    recorded = {(i["code"], i.get("location")) for i in issues}
    issues.extend(i for i in prior_issues if (i["code"], i.get("location")) not in recorded)
    return dict(
        **total,
        reviewed=labels["reviewed"],
        diagnostics=rows,
        alias_overlaps=_alias_overlaps(pack, split_roles),
        rule_fallbacks=sum(
            "FALLBACK" in i["code"] or i["code"] == "S4_SEGMENT_MISSING" for i in issues
        ),
        request_issues=sum(
            i["code"].endswith("_REQUEST") or i["code"] in {"S4_QUOTE_ROLE", "S4_WINDOW_FAILED"}
            for i in issues
        ),
        continuity_issues=sum(i["code"] in {"S3_CONTINUITY", "S3_CONTINUITY_GAP"} for i in issues),
        issue_counts=dict(Counter(i["code"] for i in issues)),
        missing_segments=sum(i["code"] == "S4_SEGMENT_MISSING" for i in issues),
    )


def run_case(folder, dest, args, revision, remaining=None):
    ws = case_workspace(folder / "source.txt", dest / "work.n2s", folder)
    client = None
    if args.model:
        load_env(ROOT / ".env")
        base = os.environ["BASE_URL"].rstrip("/")
        endpoint = LLMEndpoint(
            name=args.model,
            model=args.model,
            base_url=base if base.endswith("/v1") else base + "/v1",
            api_key_env="API_KEY",
            reasoning_effort=args.effort,
        )
        replay = args.replay_cache is not None
        if args.llm_through_s4:
            endpoint.concurrency = 1
        client = LLMClient(
            endpoint,
            allow_remote=args.allow_remote,
            max_requests=remaining,
            max_retries=1,
            mode="replay" if replay else "live",
            cache=RequestCache(args.replay_cache, CacheMode.READ_ONLY)
            if replay
            else RequestCache(args.request_cache or ws.cache_dir),
        )
        if args.llm_through_s4 and not replay:
            client.stop_on_refusal = True
            client.before_request = args.throttle
    started = time.monotonic()
    result = dict(
        pipeline_hash=revision,
        corpus_hash=args.corpus_hash,
        formal=args.formal,
        reasoning_profile=client.endpoint.reasoning_profile if client else None,
        model=args.model or "offline",
        replay=args.replay_cache is not None,
        model_scope="s1_s4" if args.llm_through_s4 else "all" if client else "none",
        case=folder.name,
        split=args.split,
        valid=False,
    )
    try:
        prior = []
        with client or nullcontext():
            if args.llm_through_s4:
                build_workspace(ws, llm=client, to_stage="s4")
                prior = json.loads((ws.artifacts_dir / "issues.json").read_bytes())["issues"]
                atomic_write_json(dest / "s4_issues.json", {"issues": prior})
                pack, report = build_workspace(ws, from_stage="s5")
            else:
                pack, report = build_workspace(ws, llm=client)
        result.update(score(folder, ws, pack, prior_issues=prior))
        result["valid"] = report.ok and validate_package(pack.root, strict=True).ok
    except BudgetExceeded:
        result["stopped"] = "request_limit"
        raise
    finally:
        result.update(client.metrics() if client else dict(requests=0, failed_requests=0))
        result["request_log"] = client.request_log() if client else []
        elapsed = time.monotonic() - started
        result["seconds"] = round(elapsed, 2)
        result["http"] = request_stats(result["request_log"], elapsed)
        atomic_write_json(dest / "result.json", result)
        print(
            json.dumps(
                {
                    k: v
                    for k, v in result.items()
                    if k not in ("diagnostics", "request_log", "alias_overlaps")
                },
                ensure_ascii=False,
            )
        )
    if args.formal and not (
        result.get("requests")
        and result.get("reviewed")
        and not result.get("request_issues")
        and not result.get("continuity_issues")
        and not result.get("missing_segments")
        and not result.get("rule_fallbacks")
    ):
        return False, result["requests"]
    return result["valid"], result["requests"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--split", choices=("dev", "holdout", "classics", "webnovel"), default="dev"
    )
    parser.add_argument("--case")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model")
    parser.add_argument("--effort", choices=("disabled", "low", "medium", "high"))
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--max-requests", type=int, help="本轮所有样本共用的 HTTP 请求上限，含重试")
    parser.add_argument("--replay-cache", type=Path)
    parser.add_argument("--request-cache", type=Path, help="在线测量共享的读写缓存")
    parser.add_argument(
        "--llm-through-s4", action="store_true", help="模型只参与 S1–S4，串行限速，后续离线构建"
    )
    parser.add_argument("--frozen-hash")
    parser.add_argument("--frozen-corpus", help="已核对的正文与标注指纹")
    parser.add_argument(
        "--formal", action="store_true", help="核验整组在线测量与对白完整性，归属质量按逐句结果复核"
    )
    args = parser.parse_args()
    revision = fingerprint()
    args.corpus_hash, pending = corpus_state(args.split)
    if args.max_requests is not None and args.max_requests < 1:
        parser.error("--max-requests 必须为正数")
    if args.frozen_corpus and args.frozen_corpus != args.corpus_hash:
        parser.error("样本正文或标注已变化，请重新核对并冻结")
    if args.formal:
        if pending:
            parser.error("尚未完成人工复核：" + "、".join(pending))
        if args.frozen_hash != revision or not args.frozen_corpus:
            parser.error("正式验收需要同时冻结代码、提示词和样本指纹")
        if not args.model or not args.allow_remote or args.case or args.replay_cache:
            parser.error("正式验收仅接受整组在线测量")
    if args.frozen_hash and args.frozen_hash != revision:
        parser.error("代码或提示词已变化，请重新冻结")
    if args.split == "holdout" and args.frozen_hash != revision:
        parser.error("验收集要求 --frozen-hash 与已验证的开发集代码及提示词一致")
    if args.replay_cache and (
        not args.model or args.allow_remote or not args.replay_cache.is_dir()
    ):
        parser.error("回放需提供模型名和已有缓存目录，且不能同时启用 --allow-remote")
    if args.model and not args.allow_remote and not args.replay_cache:
        parser.error("在线测量需要 --allow-remote")
    if args.request_cache and (not args.model or not args.allow_remote or args.replay_cache):
        parser.error("读写缓存仅用于已授权的在线测量")
    if args.llm_through_s4:
        if not args.model or (not args.replay_cache and args.max_requests is None):
            parser.error("S1–S4 测量需指定模型，在线时必须指定请求上限")
        next_send = 0.0

        def throttle():
            nonlocal next_send
            time.sleep(max(0, next_send - time.monotonic()))
            next_send = time.monotonic() + 2

        args.throttle = throttle
    folders = [p for p in case_folders(args.split).values() if not args.case or p.name == args.case]
    if not folders:
        parser.error("没有对应样本")
    ok = True
    remaining = args.max_requests
    for folder in folders:
        if args.formal and (
            fingerprint() != revision or corpus_state(args.split)[0] != args.corpus_hash
        ):
            parser.error("运行中指纹发生变化，不能继续正式验收")
        dest = args.out / args.split / folder.name
        dest.mkdir(parents=True, exist_ok=False)
        try:
            valid, used = run_case(folder, dest, args, revision, remaining)
        except BudgetExceeded as exc:
            raise SystemExit(f"{exc} 已保存部分测量，不计入验收。") from exc
        ok = valid and ok
        if remaining is not None:
            remaining -= used
    if args.formal:
        if fingerprint() != revision or corpus_state(args.split)[0] != args.corpus_hash:
            parser.error("运行期间指纹发生变化，本次验收无效")
        results = [
            json.loads((args.out / args.split / p.name / "result.json").read_bytes())
            for p in folders
        ]
        totals = {
            key: sum(row[key] for row in results)
            for key in (
                "correct",
                "wrong",
                "unknown",
                "false_dialogue",
                "missing_dialogue",
                "thoughts",
                "thought_type_correct",
                "thought_correct",
                "alias_conflicts",
                "early_nameplates",
                "missing_segments",
                "continuity_issues",
                "requests",
                "failed_requests",
                "prompt_tokens",
                "completion_tokens",
                "reasoning_tokens",
            )
        }
        count = totals["correct"] + totals["wrong"] + totals["unknown"]
        accuracy = totals["correct"] / count if count else 0
        # A complete measurement still needs a review of wrong and unresolved turns.
        ok = (
            ok
            and count > 0
            and not totals["false_dialogue"]
            and not totals["missing_dialogue"]
            and not totals["early_nameplates"]
        )
        atomic_write_json(
            args.out / args.split / "summary.json",
            {
                **totals,
                "model": args.model,
                "pipeline_hash": revision,
                "corpus_hash": args.corpus_hash,
                "speaker_accuracy": accuracy,
                "dialogue_gate_passed": ok,
            },
        )
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
