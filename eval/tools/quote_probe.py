"""Run only entity extraction, merge and quote assignment on pinned public texts."""

import argparse
import hashlib
import os
import re
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

from n2s.core.io import atomic_write_json
from n2s.env import load_env
from n2s.ingest import ingest_text
from n2s.ingest.config import IngestConfig
from n2s.ingest.cues import extract_attribution_cues
from n2s.llm import CacheMode, LLMClient, LLMEndpoint, RequestCache
from n2s.pipeline.steps.entities import _limit_single_source_cues
from n2s.stages.ai.s1_entities import S1Config, extract_entities
from n2s.stages.ai.s2_merge import merge_entities
from n2s.stages.ai.s4_context import S4Config, annotation_scope
from n2s.stages.ai.s4_speakers import lock_quotes

if __package__:
    from .cast_quality import compare, read
    from .dialogue_cases import ROOT, fingerprint
else:
    from cast_quality import compare, read
    from dialogue_cases import ROOT, fingerprint

DATA = ROOT / "eval/quote_probe"


def manuscript(data, meta):
    """Accept either the exact Gutenberg edition or the pinned prepared text."""
    if hashlib.sha256(data).hexdigest() == meta["source_sha256"]:
        from zhconv import convert

        text = data.decode("utf-8-sig").replace("\r", "")
        starts = [text.index("第" + n + "回") for n in "一二三四五六七八"]
        parts = []
        for a, b in pairwise(starts):
            heading, body = text[a:b].strip().split("\n", 1)
            paragraphs = re.split(r"\n(?:[ \t　]*\n)+|\n(?=　　|    )", body)
            lines = [" ".join(heading.split())]
            for p in paragraphs:
                joined = "".join(line.strip() for line in p.splitlines()).replace("/p", "")
                if joined.strip():
                    lines.append(joined)
            parts.append(convert("\n".join(lines), "zh-hans"))
        data = ("\n".join(parts) + "\n").encode()
    if hashlib.sha256(data).hexdigest() != meta["sha256"]:
        raise ValueError("原文版本与评测语料不符")
    doc = ingest_text(data.decode(), IngestConfig(allow_long=True))
    if doc.normalized_sha256 != meta["normalized_sha256"] or len(doc.chapters) != meta["chapters"]:
        raise ValueError("规范化结果或章节数有变化")
    return doc


def references(path, meta):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != meta["labels_sha256"]:
        raise ValueError("对照标注指纹不符")
    header, *lines = data.decode().splitlines()
    _, first, second = header.split("\t")
    readers = [
        dict(model=m, normalized_sha256=meta["normalized_sha256"], rows={}) for m in (first, second)
    ]
    for line in lines:
        sid, a, b = line.split("\t")
        if not a or not b or sid in readers[0]["rows"]:
            raise ValueError(f"缺失或重复标注 {sid}")
        readers[0]["rows"][sid] = a
        readers[1]["rows"][sid] = b
    if len(lines) != sum(meta["counts"]):
        raise ValueError("对照标注条数有变化")
    return readers


def predict(doc, title, out, cfg, client):
    issues = []
    raw = extract_entities(doc, client, cfg=cfg, work_title=title, issues=issues)
    atomic_write_json(out / "s1.json", raw)
    table = merge_entities(raw, doc, llm=client, work_title=title, issues=issues)
    atomic_write_json(out / "s2.json", table)
    names = [
        n
        for c in table.characters
        if c.id not in {"char_unknown", "char_crowd"}
        for n in [c.display_name, *c.aliases]
    ]
    extract_attribution_cues(doc.segments, known_names=names)
    _limit_single_source_cues(doc, raw, {"我"})
    scope = annotation_scope(doc, None, None, None, None, None)
    locked, _ = lock_quotes(scope, table, S4Config(known_names=names), client, None, issues)
    atomic_write_json(out / "final.json", table)
    result = dict(
        model=client.endpoint.model if client else "offline",
        normalized_sha256=doc.normalized_sha256,
        chunk_chars=cfg.chunk_chars,
        rows={sid: a.model_dump(mode="json") for sid, a in locked.items()},
        issues=dict(Counter(i.code for i in issues)),
    )
    atomic_write_json(out / "result.json", result)
    return result


def score(out, doc, result, readers):
    def names(filename):
        return {
            c["id"]: {c["display_name"], *c["aliases"]} for c in read(out / filename)["characters"]
        }

    initial = names("s2.json")
    rows = list(compare(doc, result, names("final.json"), *readers))
    speakers = defaultdict(Counter)
    for row in rows:
        if row["outcome"] in ("unique", "multiple") and len(row["common"]) == 1:
            speakers[row["common"][0]][row["actual"]] += 1
        if row["outcome"] == "multiple":
            row["multiple_before_s4"] = (
                sum(
                    bool(variants.intersection(row["common"]))
                    for cid, variants in initial.items()
                    if cid != "char_unknown"
                )
                > 1
            )
    counts = Counter(t["outcome"] for t in rows)
    counts["named"] = sum(
        counts[key] for key in ("unique", "multiple", "different", "type_error", "unknown")
    )
    counts["multiple_before_s4"] = sum(t.get("multiple_before_s4", False) for t in rows)
    repeated = {n: dict(ids) for n, ids in speakers.items() if ids.total() > 1}
    return dict(counts=dict(counts), repeated_names=repeated, diagnostics=rows)


def main():
    works = read(DATA / "manifest.json")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", choices=works)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chunk-chars", type=int, default=S1Config().chunk_chars)
    parser.add_argument("--model")
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--max-requests", type=int, default=0)
    args = parser.parse_args()
    if args.chunk_chars <= 0:
        parser.error("--chunk-chars 必须大于 0")
    if bool(args.model) != bool(args.cache):
        parser.error("--model 和 --cache 必须同时提供")
    if args.allow_remote:
        if not args.model or args.max_requests <= 0:
            parser.error("联网需指定模型、缓存和正数请求上限")
    elif args.max_requests or (args.cache and not args.cache.is_dir()):
        parser.error("回放需要已有缓存目录且不能设置请求额度")
    meta = works[args.work]
    doc = manuscript(args.source.read_bytes(), meta)
    readers = references(DATA / (args.work + ".tsv"), meta)
    if args.model in {r["model"] for r in readers}:
        parser.error("预测和对照标注不能使用同一模型")
    if {s.id for s in doc.segments if s.kind == "quote"} != readers[0]["rows"].keys():
        parser.error("引语切分有变化")
    revision = fingerprint()
    args.out.mkdir(parents=True, exist_ok=False)
    client = None
    if args.model:
        load_env(ROOT / ".env")
        base = os.environ["BASE_URL"].rstrip("/")
        client = LLMClient(
            LLMEndpoint(
                name=args.model,
                model=args.model,
                api_key_env="API_KEY",
                base_url=base if base.endswith("/v1") else base + "/v1",
                concurrency=4,
            ),
            allow_remote=args.allow_remote,
            mode="live" if args.allow_remote else "replay",
            max_requests=args.max_requests,
            max_retries=1,
            timeout_s=100,
            cache=RequestCache(
                args.cache, CacheMode.READ_WRITE if args.allow_remote else CacheMode.READ_ONLY
            ),
        )
    try:
        result = predict(
            doc, meta["title"], args.out, S1Config(chunk_chars=args.chunk_chars), client
        )
    finally:
        if client:
            client.close()
            atomic_write_json(
                args.out / "http.json", dict(**client.metrics(), request_log=client.request_log())
            )
    if fingerprint() != revision or any(
        k.endswith(("_FALLBACK", "_REQUEST")) for k in result["issues"]
    ):
        raise SystemExit("版本变动、请求缺失或回退，请检查输出。该批不计分。")
    report = score(args.out, doc, result, readers)
    report.update(
        work=args.work,
        model=result["model"],
        pipeline_hash=revision,
        labels_sha256=meta["labels_sha256"],
        replay=bool(client and not args.allow_remote),
    )
    atomic_write_json(args.out / "scores.json", report)
    print(args.work, report["counts"])


if __name__ == "__main__":
    main()
