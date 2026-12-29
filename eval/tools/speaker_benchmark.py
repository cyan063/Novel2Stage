"""Phase 0 live benchmark. Builds fresh workspaces from the public gold texts only."""

import argparse
import hashlib
import json
import os
import re
import time
from bisect import bisect_right
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package
from n2s.core.models import (
    DialogueBlock,
    NarrationBlock,
    OverrideAnchor,
    OverrideEntry,
    OverridesFile,
    ThoughtBlock,
)
from n2s.core.models_internal import SceneAnnotationsDocument
from n2s.core.validate import validate_package
from n2s.env import load_env
from n2s.eval.align import match_characters
from n2s.eval.metrics import score_b3_clustering
from n2s.eval.models import Character, GoldDocument
from n2s.ingest import ingest
from n2s.llm import LLMClient, LLMEndpoint, LLMTransportError
from n2s.pipeline.runner import (
    build_chapter_selection,
    build_workspace,
    init_workspace,
    load_workspace,
)

ROOT = Path(__file__).resolve().parents[2]
TITLES = {"zhufu": "祝福", "guxiang": "故乡", "kongyiji": "孔乙己"}
MODELS = ("gpt-4.1-mini", "gpt-4.1", "deepseek-v3-1", "deepseek-v4.1-flash")
CASES = [
    ("zhufu", "cold"),
    ("kongyiji", "cold"),
    ("guxiang", "batch"),
    ("guxiang", "split"),
    ("guxiang", "cold"),
]


def endpoint_blocked(message):
    return bool(
        re.search(
            r"HTTP (401|402|403)\b|insufficient_quota|user quota is not enough", message, re.I
        )
    )


def blocked_stages(issues):
    return sorted({i["code"].split("_")[0] for i in issues if endpoint_blocked(i["message"])})


def latest_result(directory):
    paths = [directory / "result.json", *directory.glob("attempt-*/result.json")]
    return max((p for p in paths if p.is_file()), key=lambda p: p.stat().st_mtime, default=None)


def successful_run(directory, frozen_hash=None):
    result = latest_result(directory)
    if result is None:
        return False
    row = json.loads(result.read_bytes())
    if frozen_hash and row.get("pipeline_hash") != frozen_hash:
        raise ValueError(f"已有结果指纹与指定版本不符，请使用新的输出目录：{directory}")
    issue_file = result.parent / "work.n2s/artifacts/issues.json"
    if not issue_file.is_file():
        return False
    issues = json.loads(issue_file.read_bytes())["issues"]
    return row["valid"] and row["calls"] > 0 and not blocked_stages(issues)


class AuditClient(LLMClient):
    """Block live reprocessing of first-batch targets, allowing read-only prompt context."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.old_ids: set[str] = set()
        self.old_text: set[str] = set()
        self.old_requests = 0

    def complete_structured(self, *, stage, prompt, **kwargs):
        if self.old_ids:
            body = prompt.user
            if stage in ("s4_speakers", "s4_speaker_check"):
                body = body.partition("待判片段")[-1].partition("上一份结果")[0]
            elif stage == "s4_annotate":
                body = "\n".join(
                    line
                    for line in body.partition("需要标注的片段")[-1].splitlines()
                    if re.match(r"^p_\d+\.s\d+ \[", line) and "（只读）" not in line
                )
            elif stage == "s4_speaker_evidence":
                body = body.rsplit("\n对白\n", 1)[-1]
            elif stage == "s4_turn_identity":
                body = body.split("只回答第")[-1].partition("：")[2]
            elif stage == "s4_quote_role":
                body = "\n".join(re.findall(r"⟦([^⟧]+)⟧", body.partition("<source>")[2]))
            elif "<source>" in body:
                body = body.rsplit("<source>", 1)[1].partition("</source>")[0]
            elif "<opening>" in body:
                body = body.partition("<opening>")[2].partition("</opening>")[0]
            ids = set(re.findall(r"\bp_\d{6}\b", body))
            # S2 tests links across a source window. An old-only window is still forbidden.
            if stage in ("s2_identity", "s2_identity_check") and ids - self.old_ids:
                ids -= self.old_ids
            if self.old_ids & ids or (
                not ids and any(line.strip() in self.old_text for line in body.splitlines())
            ):
                self.old_requests += 1
                if self.mode == "live":
                    raise RuntimeError(f"{stage}: 追加请求包含首批目标，已在发送前停止。")
        try:
            return super().complete_structured(stage=stage, prompt=prompt, **kwargs)
        except LLMTransportError as error:
            if endpoint_blocked(str(error)):
                # Pipeline fallbacks can produce a playable pack without a model.
                # Stop a live measurement rather than attributing that output to the model.
                raise RuntimeError(f"{stage}: 网关拒绝鉴权或额度不足，本次实测中止。") from error
            raise


def align_blocks(doc, pack, original):
    """Map a build with synthetic chapter headings back to the original segments."""
    headings = {p.id for p in doc.paragraphs if p.is_heading}
    content = [s for s in doc.segments if s.paragraph_id not in headings]
    if [(s.kind, s.text) for s in content] != [(s.kind, s.text) for s in original.segments]:
        raise ValueError("分章后的正文或片段切分与金标原文不一致")
    ids = {s.id: old.id for s, old in zip(content, original.segments, strict=True)}
    blocks, types = {}, {}
    ends = [s.char_end for s in content]
    spans = {s.id: [] for s in content}
    for scene in pack.scenes.values():
        for block in scene.blocks:
            if not isinstance(block, (DialogueBlock, ThoughtBlock, NarrationBlock)):
                continue
            for ref in block.source_refs:
                # A narration block may cover several adjacent source segments.
                # Its segment ID names the first one; the offsets cover the whole span.
                for index in range(bisect_right(ends, ref.char_start), len(content)):
                    seg = content[index]
                    if seg.char_start >= ref.char_end:
                        break
                    start, end = (
                        max(seg.char_start, ref.char_start),
                        min(seg.char_end, ref.char_end),
                    )
                    kind = block.type
                    if (
                        ref.segment != seg.id
                        and seg.kind == "narration"
                        and not doc.text[start:end].strip("，,；;、。！？：:")
                    ):
                        # repair_quote_seams displays punctuation after a closing quote
                        # on the same page. It does not create a speaking turn.
                        kind = "narration"
                    spans[seg.id].append((start, end, kind))
                    if isinstance(block, (DialogueBlock, ThoughtBlock)) and ref.segment == seg.id:
                        blocks[ids[seg.id]] = block
            for ref in block.extensions.get("n2s.absorbed_refs", []):
                if ref.get("segment") in ids:
                    spans[ref["segment"]].append((ref["char_start"], ref["char_end"], "narration"))
    for seg in content:
        edge = seg.char_start
        kinds = set()
        for start, end, kind in sorted(spans[seg.id]):
            if start > edge:
                break
            edge = max(edge, end)
            kinds.add(kind)
        if len(kinds) == 1 and edge >= seg.char_end:
            types[ids[seg.id]] = kinds.pop()
    return ids, blocks, types, spans


def score(ws, pack, original, gold):
    ids, blocks, types, spans = align_blocks(ingest(ws.source_file), pack, original)
    labels = {s.segment_id: s for s in gold.segments}
    narration = {s.id: s.text for s in original.segments if s.kind == "narration"}
    cast = [Character(id=c.id, names=[c.display_name, *c.aliases]) for c in pack.characters]
    mapping = match_characters(gold.characters, cast)
    names = {c.id: c.names for c in gold.characters}
    displays = {c.id: c.display_name for c in pack.characters}
    turns, plates = {}, {}
    outcomes = {"correct": 0, "wrong": 0, "unknown": 0}
    diagnostics = []
    errors = []
    for s in original.segments:
        g = labels[s.id]
        block = blocks.get(s.id)
        actual = mapping.get(block.speaker) if block else None
        types.setdefault(s.id, "missing")
        if g.block_type == "dialogue":
            turns[s.id] = actual if types[s.id] == "dialogue" else None
            outcome = (
                "correct"
                if turns[s.id] == g.speaker
                else (
                    "unknown"
                    if not block
                    or types[s.id] != "dialogue"
                    or block.speaker in (None, "char_unknown")
                    else "wrong"
                )
            )
            outcomes[outcome] += 1
            diagnostics.append(
                dict(
                    segment=s.id,
                    expected=g.speaker,
                    actual=block.speaker if block else None,
                    outcome=outcome,
                )
            )
            label = (block.display_name_override or displays.get(block.speaker)) if block else None
            # The two anonymous introductions in 故乡 precede the mother's reveal.
            if g.speaker == "char_yang" and s.char_start < original.text.find("杨二嫂"):
                plates[s.id] = bool(
                    label
                    and label not in ("杨二嫂", "豆腐西施")
                    and (
                        label == "？？？"
                        or original.text.find(label, 0, s.char_end) >= 0
                        or any(
                            label in narration.get(c.narration_segment_id, "")
                            for c in s.attribution_cues
                        )
                    )
                )
            else:
                plates[s.id] = label in names[g.speaker]
            plates[s.id] = plates[s.id] and turns[s.id] == g.speaker
            if turns[s.id] != g.speaker or not plates[s.id]:
                errors.append([s.id, g.speaker, actual, label])
    scores = {}
    for kind in ("all", "explicit", "implicit"):
        selected = [sid for sid in turns if kind == "all" or labels[sid].explicitness == kind]
        scores[kind] = [sum(turns[sid] == labels[sid].speaker for sid in selected), len(selected)]
    issues = json.loads((ws.artifacts_dir / "issues.json").read_text(encoding="utf-8"))["issues"]
    speaking = {g.speaker for g in gold.segments if g.block_type == "dialogue"}
    mixed = [
        c.id
        for c in cast
        if len({g.id for g in gold.characters if set(c.names) & set(g.names)}) > 1
    ]
    return dict(
        **outcomes,
        rule_fallbacks=sum(
            "FALLBACK" in i["code"] or i["code"] == "S4_SEGMENT_MISSING" for i in issues
        ),
        diagnostics=diagnostics,
        speaker=scores,
        plates=[sum(plates.values()), len(plates)],
        types=[sum(kind == labels[sid].block_type for sid, kind in types.items()), len(types)],
        type_errors=[
            [sid, labels[sid].block_type, kind]
            for sid, kind in types.items()
            if kind != labels[sid].block_type
        ],
        false_dialogue=sum(
            labels[ids[sid]].block_type != "dialogue" and any(k == "dialogue" for _, _, k in parts)
            for sid, parts in spans.items()
        ),
        b3=score_b3_clustering(gold.characters, cast).f1,
        missing_cast=sorted(speaking - set(mapping.values())),
        mixed_cast=mixed,
        omissions=sum(i["code"] == "S4_SEGMENT_MISSING" for i in issues),
        blocked_stages=blocked_stages(issues),
        quota_limited=any(
            "quota" in i["message"].lower() and endpoint_blocked(i["message"]) for i in issues
        ),
        missing_segments=[
            ids.get(i.get("location"), i.get("location"))
            for i in issues
            if i["code"] == "S4_SEGMENT_MISSING"
        ],
        errors=errors,
        turns=turns,
        issues=[i["code"] for i in issues if i["level"] == "warning"],
    )


def run(args):
    data = ROOT / "eval" / "gold" / args.work
    source = data / "source.txt"
    original = ingest(source)
    gold = GoldDocument.model_validate_json((data / "gold.json").read_text(encoding="utf-8"))
    if original.normalized_sha256 != gold.normalized_sha256:
        raise ValueError("金标与原文不匹配")
    dest = args.out / args.model / f"{args.work}-{args.mode}"
    if dest.exists():
        if successful_run(dest, args.frozen_hash):
            raise FileExistsError(f"该工作区已完成实测，请选用新的 --out 路径：{dest}")
        dest = dest / f"attempt-{time.time_ns()}"
    dest.mkdir(parents=True, exist_ok=False)
    digest = hashlib.sha256()
    sources = list((ROOT / "python/n2s").rglob("*.py"))
    sources.extend(p for p in (ROOT / "python/prompts").rglob("*") if p.is_file())
    for path in sorted(sources):
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    if args.frozen_hash and args.frozen_hash != digest.hexdigest():
        raise ValueError("生产代码或提示词指纹不匹配，已停止实测")
    if args.mode != "cold":
        middle = len(original.paragraphs) // 2
        halves = [
            "\n".join(p.text for p in part)
            for part in (original.paragraphs[:middle], original.paragraphs[middle:])
        ]
        first = "第一章\n" + halves[0] + "\n"
        rest = "第二章\n" + halves[1] + "\n"
        source = dest / "source.txt"
        source.write_text(
            first if args.mode in ("append", "batch") else first + rest, encoding="utf-8"
        )
    started = time.monotonic()
    ws = init_workspace(source, dest / "work.n2s", title=TITLES[args.work], encoding="utf-8")
    load_env(ROOT / ".env")
    base = os.environ["BASE_URL"].rstrip("/")
    endpoint = LLMEndpoint(
        name=args.model,
        model=args.model,
        base_url=base if base.endswith("/v1") else base + "/v1",
        api_key_env="API_KEY",
        reasoning_effort=args.effort,
        price_per_mtok_in=args.price_in,
        price_per_mtok_out=args.price_out,
    )
    with AuditClient(endpoint, allow_remote=args.allow_remote, max_retries=2) as client:

        def progress(event):
            if event.get("status") in ("running", "completed", "cached"):
                print(args.model, args.work, args.mode, event["stage"], event["status"], flush=True)

        def select(chapter):
            return build_chapter_selection(
                ws,
                [chapter],
                expected_source_sha256=ingest(ws.source_file).normalized_sha256,
                llm=client,
                on_progress=progress,
            )

        retained = None
        if args.mode in ("append", "batch"):
            pack, report = (
                select("ch_0001")
                if args.mode == "batch"
                else build_workspace(ws, llm=client, on_progress=progress)
            )
            if not report.ok:
                raise ValueError(report)
            before = SceneAnnotationsDocument.model_validate_json(
                (ws.artifacts_dir / "40_annotations.raw.json").read_bytes()
            )
            anchor = next(
                a
                for a in before.annotations
                if a.block_type == "dialogue" and a.speaker not in (None, "char_unknown")
            )
            atomic_write_json(
                ws.overrides_path,
                OverridesFile(
                    entries=[
                        OverrideEntry(
                            id="confirmed_first_turn",
                            op="set_speaker",
                            value=anchor.speaker,
                            anchor=OverrideAnchor(segment=anchor.segment_id),
                        )
                    ]
                ),
            )
            old_doc = ingest(ws.source_file)
            client.old_ids = {p.id for p in old_doc.paragraphs}
            with ws.source_file.open("a", encoding="utf-8") as stream:
                stream.write(rest)
            new_text = {
                s.text
                for s in ingest(ws.source_file).segments
                if s.paragraph_id not in client.old_ids
            }
            client.old_text = {s.text for s in old_doc.segments} - new_text
            pack, report = (
                select("ch_0002")
                if args.mode == "batch"
                else build_workspace(ws, llm=client, on_progress=progress)
            )
            after = SceneAnnotationsDocument.model_validate_json(
                (ws.artifacts_dir / "40_annotations.raw.json").read_bytes()
            )
            by_id = {a.segment_id: a for a in after.annotations}
            retained = [
                sum(a == by_id.get(a.segment_id) for a in before.annotations),
                len(before.annotations),
            ]
        else:
            pack, report = build_workspace(ws, llm=client, on_progress=progress)
        elapsed_seconds = time.monotonic() - started
        result = score(ws, pack, original, gold)
        runs = pack.runs.runs
        stages = [stage for record in runs for stage in record.stages]
        result.update(
            model=args.model,
            reasoning_profile=endpoint.reasoning_profile,
            request_log=client.request_log(),
            pipeline_hash=digest.hexdigest(),
            work=args.work,
            mode=args.mode,
            valid=report.ok,
            strict_valid=validate_package(pack, strict=True).ok,
            failed_requests=client.failed_requests,
            requests=client.requests,
            reasoning_tokens=client.usage.reasoning_tokens,
            calls=client.calls,
            retained=retained,
            old_requests=client.old_requests if retained else None,
            prompt_tokens=client.usage.prompt_tokens,
            completion_tokens=client.usage.completion_tokens,
            seconds=sum(s.duration_ms for s in stages) / 1000,
            elapsed_seconds=elapsed_seconds,
            cost_cny=sum(s.cost_cny for s in stages)
            if None not in (args.price_in, args.price_out)
            else None,
        )
        atomic_write_json(dest / "result.json", result)
        if not client.calls or not report.ok:
            raise RuntimeError("模型未成功应答或故事包严格校验失败，见 result.json")


def write_report(
    folder: Path,
    path: Path,
    rechecks: list[Path],
    usage_dirs: list[Path],
    frozen_hash: str | None = None,
) -> None:
    def load_result(result_file):
        row = json.loads(result_file.read_bytes())
        ws = load_workspace(result_file.parent / "work.n2s")
        gold_dir = ROOT / "eval" / "gold" / row["work"]
        gold = GoldDocument.model_validate_json((gold_dir / "gold.json").read_bytes())
        pack = load_package(ws.default_pack_dir)
        row.update(score(ws, pack, ingest(gold_dir / "source.txt"), gold))
        report = validate_package(ws.default_pack_dir, strict=True)
        row.update(
            valid=report.ok,
            fallbacks=len(report.fallbacks),
            run_date=pack.runs.runs[-1].started_at[:10],
        )
        if "elapsed_seconds" not in row:
            # Earlier raw runs contain UTC timestamps but no monotonic measurement.
            runs = pack.runs.runs
            row["elapsed_seconds"] = sum(
                (
                    datetime.fromisoformat(r.finished_at) - datetime.fromisoformat(r.started_at)
                ).total_seconds()
                for r in runs
                if r.finished_at
            )
        return row

    files = {
        (model, work, mode): latest_result(folder / model / f"{work}-{mode}")
        for model in MODELS
        for work, mode in CASES
    }
    missing = ["/".join(key) for key, file in files.items() if file is None]
    if missing:
        raise ValueError("基础矩阵尚缺以下构建结果：" + "、".join(missing))
    results = {key: load_result(file) for key, file in files.items()}
    replacements = []
    interrupted = []
    latest_covered = set()
    for recheck in rechecks:
        latest_covered.clear()
        for key, previous in list(results.items()):
            model, work, mode = key
            directory = recheck / model / f"{work}-{mode}"
            rerun = latest_result(directory)
            if rerun is not None:
                current = load_result(rerun)
                if (current["model"], current["work"], current["mode"]) != key:
                    raise ValueError(f"复测记录与目录不匹配: {rerun}")
                if current["blocked_stages"] or not current["calls"]:
                    reason = "额度不足" if current["quota_limited"] else "网关未提供完整应答"
                    interrupted.append((key, [reason, *current["blocked_stages"]]))
                else:
                    results[key] = current
                    replacements.append((previous, current))
                    latest_covered.add(key)
            elif directory.is_dir():
                interrupted.append((key, ["未完成构建"]))

    def fraction(pair):
        return f"{pair[0]}/{pair[1]}"

    def sum_fields(rows, key):
        return [sum(row[key][i] for row in rows) for i in range(2)]

    def table(headers, rows):
        return [
            "| " + " | ".join(map(str, row)) + " |"
            for row in [headers, ["---"] * len(headers), *rows]
        ]

    def identity_row(r):
        return [
            r["model"],
            TITLES[r["work"]],
            *(fraction(r["speaker"][k]) for k in ("all", "explicit", "implicit")),
            r["wrong"],
            r["unknown"],
            fraction(r["plates"]),
            fraction(r["types"]),
            r["false_dialogue"],
            f"{r['b3']:.3f}",
            len(r["missing_cast"]),
            len(r["mixed_cast"]),
            r["omissions"],
            "通过" if r["valid"] else "失败",
            "、".join(r["blocked_stages"]) or "—",
        ]

    quality, split_quality, continuity, workloads, totals, ranks = [], [], [], [], {}, {}
    for model in MODELS:
        cold = [results[model, work, "cold"] for work in TITLES]
        quality.extend(identity_row(r) for r in cold)
        batch, split = (results[model, "guxiang", mode] for mode in ("batch", "split"))
        for r, label in ((split, "分章整书"), (batch, "两批选章")):
            row = identity_row(r)
            row[1] = label
            split_quality.append(row)
        turns = split["turns"]
        matches = sum(
            who is not None and who == batch["turns"].get(sid) for sid, who in turns.items()
        )
        continuity.append(
            [
                model,
                fraction(split["speaker"]["all"]),
                fraction(batch["speaker"]["all"]),
                fraction(batch["plates"]),
                f"{matches}/{len(turns)} ({matches / len(turns):.1%})",
                fraction(batch["retained"]),
                batch["old_requests"],
                batch["omissions"],
                "通过" if split["valid"] and batch["valid"] else "失败",
            ]
        )
        totals[model] = (
            sum(r["speaker"]["all"][0] for r in cold),
            sum_fields(cold, "plates")[0],
            matches,
        )
        ranks[model] = (
            not any("S4" in r["blocked_stages"] for r in [*cold, split, batch]),
            *totals[model][:2],
            batch["speaker"]["all"][0],
            batch["plates"][0],
            matches,
            -sum(r["false_dialogue"] for r in [*cold, split, batch]),
            -sum(r["omissions"] for r in [*cold, split, batch]),
            -sum(r["elapsed_seconds"] for r in cold),
        )
        for name, rows in (
            ("三篇冷启动合计", cold),
            ("分章《故乡》整书", [split]),
            ("分章《故乡》两批合计", [batch]),
        ):
            input_tokens = sum(r["prompt_tokens"] for r in rows)
            output_tokens = sum(r["completion_tokens"] for r in rows)
            cost = (
                f"{input_tokens / 1_000_000:.6f} × 入价 + {output_tokens / 1_000_000:.6f} × 出价"
                if any(r["cost_cny"] is None for r in rows)
                else f"{sum(r['cost_cny'] for r in rows):.4f}"
            )
            workloads.append(
                [
                    model,
                    name,
                    sum(r["calls"] for r in rows),
                    f"{input_tokens:,}",
                    f"{output_tokens:,}",
                    f"{sum(r['elapsed_seconds'] for r in rows):,.1f}",
                    f"{sum(r['seconds'] for r in rows):,.1f}",
                    cost,
                ]
            )
    columns = [
        "模型",
        "作品",
        "全部",
        "显式",
        "隐式",
        "错绑",
        "未知",
        "名牌",
        "片段类型",
        "误编对白",
        "实体 B³ F1",
        "漏召",
        "错合",
        "S4 漏段",
        "严格校验",
        "网关拒绝的阶段",
    ]
    usage_files = {
        p.resolve()
        for directory in [folder, *rechecks, *usage_dirs]
        for pattern in ("*/*/result.json", "*/*/attempt-*/result.json")
        for p in directory.glob(pattern)
    }
    all_usage = [json.loads(file.read_bytes()) for file in usage_files]
    parts = [
        "# Phase 0 多模型说话人实测",
        "",
        "四款模型分别从三篇公版原文构建故事包，再用分章节的《故乡》比较整书构建与两批续跑。"
        "每个模型共五个独立工作区，温度为 0。金标在构建完成后用于评分。"
        f"生成日志日期为 {', '.join(sorted({r['run_date'] for r in results.values()}))}（UTC）。",
        "",
        *(
            [
                "首轮工作区在同一批任务中启动。发现问题并修正后，涉及的案例另开空目录复测。"
                "主表按案例取最后一次完整结果，文末保留各轮分数。复测之间包含代码和提示词改动。",
                "",
            ]
            if replacements
            else []
        ),
        *(
            [
                f"最终同版本复测中，{len(latest_covered)}/{len(results)} 个工作区取得完整应答。"
                "其余案例的最终分数尚待验证。下表对已保存的故事包重新打分，网关拒绝请求的阶段单独标出。",
                "",
            ]
            if interrupted and len(latest_covered) < len(results)
            else []
        ),
        "## 冷启动结果",
        "",
        "分数写作正确数/总数。《祝福》有 69 句对白、1 句自语，"
        "《故乡》有 40 句对白，《孔乙己》节选有 6 句对白。"
        "显式和隐式沿用原本金标分类。严格校验针对成品格式。若某阶段收到鉴权或额度拒绝，单列标出。",
        "",
        *table(columns, quality),
        "",
        "受限行的分数衡量最后生成的故事包，包含规则回退。"
        "评估模型身份能力时优先看 S1 至 S4 均获得应答的工作区。",
        "",
        f"原文冷启动、分章整书和两批续跑合计 {sum(r['valid'] for r in results.values())}"
        f"/{len(results)} 个故事包通过严格校验。校验器共记录 "
        f"{sum(r['fallbacks'] for r in results.values())} 次演出效果回退。",
        "",
        "## 分批续接",
        "",
        "以相同位置加章标题，分别用全新工程跑完整两章和两批选章。"
        "第一批只含前半篇，在首句已识别对白写入一条 "
        "`set_speaker` 确认，随后向 TXT 追加后半篇并续选第二章。"
        "一致率按 40 句的金标身份映射逐句比较，未知身份计入分母。"
        "保留数逐条比较第一批的原始 S4 标注。"
        "老章请求只统计需要模型输出的目标，已确认原文可以作为第二批的只读上下文。",
        "",
        *table(
            [
                "模型",
                "整书身份",
                "分批身份",
                "分批名牌",
                "身份一致率",
                "老章原标注保留",
                "老章请求",
                "分批 S4 漏段",
                "严格校验",
            ],
            continuity,
        ),
        "",
        *table([columns[0], "工作流", *columns[2:]], split_quality),
        "",
        "## 用量、耗时与成本",
        "",
        "输入与输出 Token、各阶段累计运行秒数来自生成日志。两批合计包含首次生成。"
        "端到端列从建工程到严格校验结束计时，早期记录用每次生成的起止时间估算。"
        "费用采用网关的人民币单价。未配置单价的行给出按实测用量计算的算式，"
        "入价、出价分别为每百万输入、输出 Token 的价格。",
        "",
        *table(
            [
                "模型",
                "工作流",
                "请求",
                "输入 Token",
                "输出 Token",
                "端到端秒",
                "阶段累计秒",
                "费用（元）",
            ],
            workloads,
        ),
        "",
        f"上表对应主表采用的工作区。连同开发试跑和复测，{len(all_usage)} 份已落盘结果"
        f"共记账 {sum(r['prompt_tokens'] for r in all_usage):,} 个输入 Token、"
        f"{sum(r['completion_tokens'] for r in all_usage):,} 个输出 Token。"
        "该合计是可从结果文件追溯的用量下限，逐句诊断和中断时尚未落盘的请求另计。",
        "",
        "## 归属错误与选型",
        "",
        "分别核对错绑、未知、名牌错误、误编和漏段。整书与分批可能在同一句上犯相同的错，"
        "需对照下方逐句差异。分批续跑还要检查旧章标注是否保留、旧章是否被重复请求。",
        "",
    ]
    versions = {r.get("pipeline_hash") for r in results.values()}
    if frozen_hash and versions != {frozen_hash}:
        raise ValueError("主表结果来自不同版本，无法按指定指纹生成报告")
    if len(versions) == 1 and None not in versions:
        revision = versions.pop()
        parts[3:3] = [
            "",
            f"主表全部 {len(results)} 个工作区的程序与提示词指纹相同，为 `{revision}`。",
        ]
    best = max(MODELS, key=ranks.get)
    light = max((m for m in ("gpt-4.1-mini", "deepseek-v4.1-flash") if m != best), key=ranks.get)
    for model in MODELS:
        identity, plates, matches = totals[model]
        eligible = [
            results[model, work, "cold"]
            for work in TITLES
            if not results[model, work, "cold"]["blocked_stages"]
            and results[model, work, "cold"]["calls"]
        ]
        usable = [r["speaker"]["all"] for r in eligible]
        detail = ""
        if len(eligible) < len(TITLES):
            verified = (
                f"{sum(p[0] for p in usable)}/{sum(p[1] for p in usable)}" if usable else "无"
            )
            detail = f"其中无鉴权或额度拒绝的 {len(eligible)} 篇身份合计 {verified}。"
        parts.append(
            f"- `{model}` 三篇成品身份 {identity}/115，名牌 {plates}/115，"
            f"分批一致 {matches}/40。{detail}"
        )
    parts += [
        "",
        "选型先看冷启动与分批的身份和名牌、分批一致率，再比较误编数、漏段数与端到端耗时。",
        "",
        *table(
            ["桌面使用场景", "模型", "冷启动身份", "冷启动名牌", "分批一致"],
            [
                [
                    role,
                    model,
                    f"{totals[model][0]}/115",
                    f"{totals[model][1]}/115",
                    f"{totals[model][2]}/40",
                ]
                for role, model in (("主力", best), ("轻量备选", light))
            ],
        ),
        "",
        "## 可复核的差异",
        "",
    ]
    differences = []
    phrases = {
        work: {s.id: s.text for s in ingest(ROOT / "eval/gold" / work / "source.txt").segments}
        for work in TITLES
    }
    for r in results.values():
        for sid, expected, actual, label in r["errors"]:
            differences.append(
                [
                    r["model"],
                    TITLES[r["work"]],
                    r["mode"],
                    sid,
                    phrases[r["work"]][sid][:36].replace("|", "｜"),
                    expected,
                    actual or "未知或缺失",
                    label or "空",
                ]
            )
    if differences:
        parts.extend(
            table(
                ["模型", "作品", "模式", "片段", "原文开头", "金标身份", "成品身份", "成品名牌"],
                differences,
            )
        )
    else:
        parts.append("各工作流的对白身份与名牌均与金标一致。")
    other_errors = []
    for r in results.values():
        if r["type_errors"] or r["omissions"] or r["missing_cast"] or r["mixed_cast"]:
            other_errors.append(
                [
                    r["model"],
                    TITLES[r["work"]],
                    r["mode"],
                    "、".join(row[0] for row in r["type_errors"][:4]) or "—",
                    "、".join(s for s in r["missing_segments"][:4] if s) or "—",
                    "、".join(r["missing_cast"]) or "—",
                    "、".join(r["mixed_cast"]) or "—",
                ]
            )
    if other_errors:
        parts.extend(
            [
                "",
                "以下为引语类型、舞台输出或实体的差异。片段列每项最多列四个原文编号，上表列出总数。",
                "",
                *table(
                    ["模型", "作品", "模式", "类型有异", "舞台漏标", "漏召角色", "疑似错合角色"],
                    other_errors,
                ),
            ]
        )
    if replacements:
        parts.extend(
            [
                "",
                "## 修正后重新冷启动的工作区",
                "",
                "下表按复测顺序排列。同一案例出现多行时，前一次复测作为下一行的初测。",
                "",
                *table(
                    [
                        "模型",
                        "作品",
                        "模式",
                        "初测身份",
                        "复测身份",
                        "初测名牌",
                        "复测名牌",
                        "初测漏段",
                        "复测漏段",
                    ],
                    [
                        [
                            a["model"],
                            TITLES[a["work"]],
                            a["mode"],
                            fraction(a["speaker"]["all"]),
                            fraction(b["speaker"]["all"]),
                            fraction(a["plates"]),
                            fraction(b["plates"]),
                            a["omissions"],
                            b["omissions"],
                        ]
                        for a, b in replacements
                    ],
                ),
            ]
        )
    if interrupted:
        parts.extend(
            [
                "",
                "## 未完成的复测",
                "",
                (
                    "网关在复测时提示调用额度不足。"
                    if any("额度不足" in why for _, why in interrupted)
                    else ""
                )
                + "下表记录遇到拒绝或中止的工作区。主表保留此前独立构建的实测结果。"
                f"最后一组复测取得 {len(latest_covered)}/{len(results)} 个有效结果。",
                "",
                *table(
                    ["模型", "作品", "模式", "中断情况"],
                    [
                        [model, TITLES[work], mode, "、".join(stages)]
                        for (model, work, mode), stages in interrupted
                    ],
                ),
            ]
        )
    parts += [
        "",
        "## 评分与复现",
        "",
        "片段编号通过原文逐字对齐。类型覆盖小说全部片段。"
        "对白上附带的引语提示，以及排版时附在对白尾部的引号外标点，均按原文出处计为旁白。"
        "名牌读取成品的显示覆写或角色名，并校验所属角色。"
        "《故乡》揭晓杨二嫂前另验当时已出现的代称或「？？？」。"
        "实体使用项目的名字对齐与 B³ F1。漏召统计没有成品角色对应的金标发言者，"
        "错合统计同时携带两位金标人物称谓的成品角色。"
        "S4 漏段数取最终问题清单中的 `S4_SEGMENT_MISSING`。",
        "",
        "```text",
        "python eval/tools/speaker_benchmark.py --matrix "
        "--out build/speaker-benchmark --allow-remote",
        "python eval/tools/speaker_benchmark.py --out build/speaker-benchmark "
        "--report eval/reports/multi_model_speaker_benchmark.md",
        "```",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS)
    parser.add_argument("--frozen-hash", help="要求生产代码和提示词与开发集指纹一致")
    parser.add_argument("--effort", choices=("disabled", "low", "medium", "high"))
    parser.add_argument("--work", choices=TITLES)
    parser.add_argument(
        "--matrix", action="store_true", help="Run all four models and both workflows"
    )
    parser.add_argument(
        "--jobs", type=int, default=4, help="Concurrent independent matrix workspaces"
    )
    parser.add_argument("--mode", choices=("cold", "split", "batch", "append"), default="cold")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, help="Summarize an existing complete matrix offline")
    parser.add_argument(
        "--recheck",
        type=Path,
        action="append",
        default=[],
        help="Include all fresh follow-up runs in this directory (oldest directory first)",
    )
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument(
        "--usage-dir",
        type=Path,
        action="append",
        default=[],
        help="Include additional pilot results only in the recorded token total",
    )
    parser.add_argument("--price-in", type=float, help="CNY per million input tokens")
    parser.add_argument("--price-out", type=float, help="CNY per million output tokens")
    args = parser.parse_args()
    if args.report:
        write_report(args.out, args.report, args.recheck, args.usage_dir, args.frozen_hash)
    elif args.matrix:
        jobs = [
            argparse.Namespace(**{**vars(args), "model": model, "work": work, "mode": mode})
            for work, mode in CASES
            for model in MODELS
            if not successful_run(args.out / model / f"{work}-{mode}", args.frozen_hash)
        ]
        if args.jobs < 1:
            parser.error("--jobs must be positive")
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            futures = [pool.submit(run, job) for job in jobs]
            try:
                for future in as_completed(futures):
                    future.result()
            except BaseException:
                for future in futures:
                    future.cancel()
                raise
    else:
        if not args.model or not args.work:
            parser.error("specify --model and --work, or --matrix")
        run(args)
