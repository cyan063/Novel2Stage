"""`n2s` 命令行。

返回码约定：0 成功；1 结果中有 error；2 用法错误或输入无法处理。
"""

import json
import os
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Annotated
from urllib.parse import urlparse

import typer

from n2s.core.io import dump_canonical_json
from n2s.core.loader import PackageLoadError, SchemaVersionError
from n2s.core.models_internal import ScenePlanDocument, SourceDocument
from n2s.core.schema import check_schemas, export_schemas
from n2s.core.stage_adaptation import ADAPTATION_MODES, normalize_adaptation_mode
from n2s.env import load_env
from n2s.eval.annotate import serve
from n2s.eval.draft import build_gold
from n2s.eval.metrics import BlockTypeResult, SpeakerScore
from n2s.eval.models import GoldDocument, PredictionDocument
from n2s.eval.report import EvalResult, evaluate, write_report
from n2s.ingest import IngestError, ingest
from n2s.ingest.config import IngestConfig
from n2s.player import PlayerRunner, pack_storypack, serve_web_player

if TYPE_CHECKING:
    from n2s.llm.models import LLMEndpoint
    from n2s.stages.ai.s4_annotate import S4Config

app = typer.Typer(
    help="Novel2Stage: turn novels into playable story packages.", no_args_is_help=True
)
eval_app = typer.Typer(help="金标标注与评测。", no_args_is_help=True)
app.add_typer(eval_app, name="eval")
schema_app = typer.Typer(help="导出或校验 JSON Schema 规范文件。", no_args_is_help=True)
app.add_typer(schema_app, name="schema")
_SOURCE_HELP = "原文 TXT、Markdown、EPUB、DOCX 或 HTML"
_ADAPTATION_HELP = (
    "stage_condensed（舞台凝练，默认）/ faithful（逐字原著）/ stage_brief（舞台精简）"
)


def _check_mode(value: str | None) -> str | None:
    if value is not None and value not in ADAPTATION_MODES:
        raise typer.BadParameter(_ADAPTATION_HELP)
    return value


@app.callback()
def main() -> None:
    """Novel2Stage 命令行工具。"""


@app.command("exploration-candidates")
def exploration_candidates_command(
    project: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="已分场的工程目录")],
) -> None:
    """列出可审阅的地图入口候选、原文锚点和前后文。"""
    from n2s.pipeline import load_workspace
    from n2s.pipeline.exploration import exploration_candidates

    try:
        artifacts = load_workspace(project).artifacts_dir
        source = SourceDocument.model_validate_json(
            (artifacts / "00_source.json").read_text(encoding="utf-8")
        )
        scenes = ScenePlanDocument.model_validate_json(
            (artifacts / "30_scenes.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as error:
        typer.echo(f"无法读取原文或分场结果。请先构建工程。{error}", err=True)
        raise typer.Exit(2) from error
    typer.echo(json.dumps(exploration_candidates(scenes, source), ensure_ascii=False, indent=2))


@app.command("ingest")
def ingest_command(
    source: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help=_SOURCE_HELP)],
    output: Annotated[
        Path | None, typer.Option("-o", "--output", help="输出 JSON；默认打印到标准输出")
    ] = None,
    encoding: Annotated[str, typer.Option(help="文本编码，auto 表示自动识别")] = "auto",
    allow_long: Annotated[bool, typer.Option(help="允许超过字数上限的文本")] = False,
    sentence_max_chars: Annotated[int, typer.Option(min=2, help="分句长度上限")] = 120,
) -> None:
    """把原文结构化为 SourceDocument JSON（对应 artifacts/00_source.json）。"""
    cfg = IngestConfig(
        encoding=encoding, allow_long=allow_long, sentence_max_chars=sentence_max_chars
    )
    try:
        document = ingest(source, cfg)
    except IngestError as error:
        typer.echo(f"error[{error.code}]: {error}", err=True)
        raise typer.Exit(2) from error

    payload = document.model_dump_json(indent=2)
    if output is None:
        typer.echo(payload)
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload + "\n", encoding="utf-8")

    quotes = sum(1 for segment in document.segments if segment.kind == "quote")
    cued = sum(1 for segment in document.segments if segment.attribution_cues)
    typer.echo(
        f"{document.source_name}: {document.char_count} chars, "
        f"{len(document.chapters)} chapters, {len(document.paragraphs)} paragraphs, "
        f"{len(document.segments)} segments ({quotes} quotes, {cued} with cues), "
        f"{len(document.issues)} issues",
        err=True,
    )
    for issue in document.issues:
        typer.echo(
            f"  {issue.level}[{issue.code}] {issue.location or ''}: {issue.message}", err=True
        )
    if any(issue.level == "error" for issue in document.issues):
        raise typer.Exit(1)


def _load_gold(work_dir: Path) -> GoldDocument:
    """优先读已确认的 gold.json，没有就用草稿。"""
    for name in ("gold.json", "gold.draft.json"):
        path = work_dir / name
        if path.exists():
            return GoldDocument.model_validate_json(path.read_text(encoding="utf-8"))
    raise typer.BadParameter(f"no gold.json or gold.draft.json in {work_dir}")


@eval_app.command("draft")
def eval_draft(
    source: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help=_SOURCE_HELP)],
    output: Annotated[
        Path | None, typer.Option("-o", "--output", help="金标目录，默认 eval/gold/<work_id>")
    ] = None,
    work_id: Annotated[str, typer.Option("--work-id", help="作品 id，默认取文件名")] = "",
    annotator: Annotated[str, typer.Option("--annotator")] = "",
    encoding: Annotated[str, typer.Option(help="文本编码，auto 表示自动识别")] = "auto",
    force: Annotated[bool, typer.Option("--force", help="覆盖已确认的 gold.json")] = False,
) -> None:
    """生成金标目录：原文副本、ingest 结果、规则预标注的草稿。"""
    work_dir = output or Path("eval") / "gold" / (work_id or source.stem)
    if (work_dir / "gold.json").exists() and not force:
        typer.echo(f"{work_dir / 'gold.json'} exists; pass --force to overwrite", err=True)
        raise typer.Exit(2)

    try:
        document = ingest(source, IngestConfig(encoding=encoding))
    except IngestError as error:
        typer.echo(f"error[{error.code}]: {error}", err=True)
        raise typer.Exit(2) from error

    gold = build_gold(document, annotator)
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "source.txt").write_text(document.text, encoding="utf-8")
    (work_dir / "00_source.json").write_text(
        document.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    (work_dir / "gold.draft.json").write_text(
        gold.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    meta = {
        "work_id": work_dir.name,
        "source_name": document.source_name,
        "encoding": document.encoding,
        "normalizer_version": document.normalizer_version,
        "segmenter_version": document.segmenter_version,
        "normalized_sha256": document.normalized_sha256,
        "char_count": document.char_count,
        "quotes": sum(1 for segment in document.segments if segment.kind == "quote"),
        "candidates": [character.id for character in gold.characters],
    }
    (work_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    typer.echo(
        f"{work_dir}: {meta['quotes']} quotes, {len(gold.characters)} candidate characters. "
        f"Next: n2s eval annotate {work_dir}",
        err=True,
    )


def _accuracy_line(
    name: str,
    current: SpeakerScore | BlockTypeResult,
    baseline: SpeakerScore | BlockTypeResult | None,
) -> str:
    """格式化一行指标，给了基线时附上差值。"""
    line = f"  {name:<6} {current.accuracy * 100:6.1f}%  ({current.correct}/{current.total})"
    if baseline is not None:
        line += f"  Δ{(current.accuracy - baseline.accuracy) * 100:+.1f}"
    return line


@eval_app.command("run")
def eval_run(
    gold_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="金标目录")],
    predictions: Annotated[Path, typer.Option("--predictions", exists=True, dir_okay=False)],
    output: Annotated[Path | None, typer.Option("-o", "--output", help="报告 JSON 路径")] = None,
    baseline: Annotated[
        Path | None, typer.Option("--baseline", exists=True, dir_okay=False)
    ] = None,
) -> None:
    """对比预测与金标，输出 JSON 和 Markdown 报告。"""
    gold = _load_gold(gold_dir)
    prediction = PredictionDocument.model_validate_json(predictions.read_text(encoding="utf-8"))
    try:
        result = evaluate(gold, prediction, work_id=gold_dir.name)
    except ValueError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(2) from error

    report_path = output or (
        Path("eval") / "reports" / f"{date.today().isoformat()}_{prediction.endpoint}.json"
    )
    write_report(result, report_path)

    previous = (
        EvalResult.model_validate_json(baseline.read_text(encoding="utf-8")) if baseline else None
    )
    typer.echo(f"report: {report_path.with_suffix('.md')}")
    typer.echo("speaker accuracy:")
    for name, label in (("all", "全部"), ("explicit", "显式"), ("implicit", "隐式")):
        previous_score = getattr(previous.speaker, name) if previous else None
        typer.echo(_accuracy_line(label, getattr(result.speaker, name), previous_score))
    typer.echo("block type accuracy:")
    typer.echo(_accuracy_line("全部", result.block_type, previous.block_type if previous else None))
    if result.alignment.missing_segments or result.alignment.unexpected_segments:
        typer.echo(
            f"  alignment: {len(result.alignment.missing_segments)} missing, "
            f"{len(result.alignment.unexpected_segments)} unexpected",
            err=True,
        )


@eval_app.command("annotate")
def eval_annotate(
    gold_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="金标目录")],
    port: Annotated[int, typer.Option(help="本地端口")] = 8765,
    no_browser: Annotated[bool, typer.Option("--no-browser", help="不自动打开浏览器")] = False,
) -> None:
    """启动本地标注页面，修改即时写入 gold.json。"""
    try:
        serve(gold_dir, port=port, open_browser=not no_browser)
    except FileNotFoundError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(2) from error


def _endpoint_from_options(
    name: str | None,
    base_url: str | None,
    model: str | None,
    api_key_env: str | None,
    config_path: Path | None,
    allow_remote: bool,
    locality: str,
) -> tuple["LLMEndpoint", bool]:
    """解析端点：命令行参数 > n2s.toml > .env 里的 BASE_URL。"""
    from n2s.config import ProjectConfig, load_config
    from n2s.llm.models import LLMEndpoint

    load_env()
    config = (
        load_config(config_path) if config_path or Path("n2s.toml").exists() else ProjectConfig()
    )
    env_remote = os.environ.get("N2S_ALLOW_REMOTE", "").strip().lower() in {"1", "true", "yes"}
    allowed = config.allow_remote or allow_remote or env_remote
    env_base = os.environ.get("BASE_URL")
    env_model = os.environ.get("N2S_MODEL") or os.environ.get("MODEL")
    if base_url or model:
        resolved_base = base_url
        resolved_key_env = api_key_env
        if not resolved_base and name and name in config.endpoints:
            ep_cfg = config.endpoint(name)
            resolved_base = ep_cfg.base_url
            resolved_key_env = resolved_key_env or ep_cfg.api_key_env
        if not resolved_base and env_base:
            resolved_base = env_base
            resolved_key_env = resolved_key_env or "API_KEY"
        resolved_model = model or env_model
        if not (resolved_base and resolved_model):
            raise typer.BadParameter("--base-url and --model must be given together")
        host = urlparse(resolved_base).hostname or ""
        local = host in {"127.0.0.1", "localhost", "::1"} or host.startswith("192.168.")
        endpoint = LLMEndpoint(
            name=name or "adhoc",
            base_url=_with_v1(resolved_base),
            model=resolved_model,
            api_key_env=resolved_key_env,
            locality="local" if local else locality,  # type: ignore[arg-type]
        )
        return endpoint, allowed

    if name:
        try:
            return config.endpoint(name), allowed
        except KeyError as error:
            raise typer.BadParameter(str(error)) from error

    # 没给端点时退回 .env：BASE_URL + API_KEY（+ N2S_MODEL / MODEL）
    env_base = os.environ.get("BASE_URL")
    env_model = os.environ.get("N2S_MODEL") or os.environ.get("MODEL")
    if env_base:
        if not env_model:
            raise typer.BadParameter(
                "BASE_URL is set but no model; pass --model or set N2S_MODEL / MODEL"
            )
        return (
            LLMEndpoint(
                name="env",
                base_url=_with_v1(env_base),
                model=env_model,
                api_key_env=api_key_env or "API_KEY",
                locality=locality,  # type: ignore[arg-type]
            ),
            allowed,
        )

    raise typer.BadParameter(
        "give --endpoint NAME (from n2s.toml), --base-url/--model, or put BASE_URL in .env"
    )


def _with_v1(base_url: str) -> str:
    """网关地址常常只写到域名，这里补上 /v1。"""
    trimmed = base_url.rstrip("/")
    return trimmed if trimmed.endswith("/v1") else trimmed + "/v1"


@eval_app.command("predict")
def eval_predict(
    source: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="00_source.json")],
    output: Annotated[Path | None, typer.Option("-o", "--output")] = None,
    endpoint_name: Annotated[
        str | None, typer.Option("--endpoint", help="n2s.toml 里的端点名")
    ] = None,
    base_url: Annotated[
        str | None, typer.Option("--base-url", help="OpenAI 兼容的 /v1 地址")
    ] = None,
    model: Annotated[str | None, typer.Option("--model")] = None,
    api_key_env: Annotated[
        str | None, typer.Option("--api-key-env", help="存放 Key 的环境变量名")
    ] = None,
    config_path: Annotated[Path | None, typer.Option("--config", help="n2s.toml 路径")] = None,
    allow_remote: Annotated[
        bool, typer.Option("--allow-remote", help="允许把原文发给远程服务")
    ] = False,
    offline: Annotated[bool, typer.Option("--offline", help="只用缓存回放，不发请求")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="只打印窗口和 token 估算")] = False,
    limit_windows: Annotated[
        int | None, typer.Option("--limit-windows", help="只跑前 N 个窗口")
    ] = None,
    window_paragraphs: Annotated[int, typer.Option("--window-paragraphs", min=1)] = 6,
    concurrency: Annotated[int, typer.Option("--concurrency", min=1)] = 4,
    max_cost: Annotated[float | None, typer.Option("--max-cost", help="费用上限（元）")] = None,
    work_title: Annotated[
        str | None, typer.Option("--work-title", help="作品名，默认读 meta.json")
    ] = None,
) -> None:
    """用 S4（LLM）为整篇文档生成预测，供 `n2s eval run` 对比金标。"""
    from n2s.llm import CacheMode, LLMClient, LLMTransportError, PrivacyBlocked, RequestCache
    from n2s.stages.ai.s4_annotate import S4Annotator, S4Config, build_windows

    document = SourceDocument.model_validate_json(source.read_text(encoding="utf-8"))
    cfg = S4Config(window_paragraphs=window_paragraphs, concurrency=concurrency)
    title = work_title or _title_from_meta(source)

    if dry_run:
        windows = build_windows(document, cfg)
        for index, window in enumerate(windows, start=1):
            chars = sum(
                len(segment.text)
                for segment in document.segments
                if segment.paragraph_id in set(window.paragraph_ids)
            )
            quotes = sum(
                1
                for segment in document.segments
                if segment.paragraph_id in set(window.paragraph_ids) and segment.kind == "quote"
            )
            typer.echo(
                f"window {index}: {window.paragraph_ids[0]}..{window.paragraph_ids[-1]} "
                f"{chars} chars, {quotes} quotes, ~{int(chars * 1.5)} tokens"
            )
        total = sum(len(segment.text) for segment in document.segments)
        typer.echo(f"{len(windows)} windows, {total} chars total, ~{int(total * 1.5)} input tokens")
        return

    try:
        endpoint, remote_ok = _endpoint_from_options(
            endpoint_name, base_url, model, api_key_env, config_path, allow_remote, "remote"
        )
    except typer.BadParameter as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(2) from error

    if endpoint.locality == "remote":
        if not endpoint.api_key_env:
            typer.echo(
                "error: remote endpoint has no api_key_env; pass --api-key-env NAME",
                err=True,
            )
            raise typer.Exit(3)
        if not os.environ.get(endpoint.api_key_env):
            typer.echo(
                f"error: {endpoint.api_key_env} is not set; export the key first, "
                "or use --offline to replay the cache",
                err=True,
            )
            raise typer.Exit(3)

    cache = RequestCache(
        Path(".n2s/cache"), CacheMode.READ_ONLY if offline else CacheMode.READ_WRITE
    )
    mode = "replay" if offline else "live"
    with LLMClient(
        endpoint,
        allow_remote=remote_ok,
        cache=cache,
        mode=mode,
        max_cost_cny=max_cost,
    ) as client:
        if limit_windows is not None:
            document = _truncate_windows(document, cfg, limit_windows)
        annotator = S4Annotator(client, cfg)
        annotator.work_title = title
        try:
            prediction = annotator.annotate(document)
        except (PrivacyBlocked, LLMTransportError) as error:
            typer.echo(f"error: {error}", err=True)
            raise typer.Exit(4) from error
        spent = client.spent_cny

    target = output or Path("eval") / "reports" / f"s4_{endpoint.model.replace('/', '_')}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(prediction.model_dump_json(indent=2) + "\n", encoding="utf-8")
    named = sum(1 for segment in prediction.segments if segment.speaker)
    typer.echo(
        f"{target}: {len(prediction.segments)} segments, {named} with a speaker, "
        f"{len(prediction.characters)} characters, {spent:.4f} CNY",
        err=True,
    )
    for issue in annotator.issues[:10]:
        suffix = f": {issue.message[:140]}" if issue.level == "warning" else ""
        typer.echo(f"  {issue.level}[{issue.code}] {issue.location or ''}{suffix}", err=True)
    if len(annotator.issues) > 10:
        typer.echo(f"  ... {len(annotator.issues) - 10} more issues", err=True)


def _truncate_windows(document: SourceDocument, cfg: "S4Config", limit: int) -> SourceDocument:
    """只保留前 ``limit`` 个窗口涉及的段落，用于便宜的冒烟测试。"""
    from n2s.stages.ai.s4_annotate import build_windows

    windows = build_windows(document, cfg)[:limit]
    keep = {paragraph_id for window in windows for paragraph_id in window.paragraph_ids}
    segments = [segment for segment in document.segments if segment.paragraph_id in keep]
    return document.model_copy(
        update={
            "paragraphs": [p for p in document.paragraphs if p.id in keep],
            "segments": segments,
            "chapters": [],
        }
    )


def _title_from_meta(source: Path) -> str:
    """从同目录的 meta.json 读作品名；读不到就用文件名。"""
    meta = source.parent / "meta.json"
    if meta.exists():
        try:
            return str(json.loads(meta.read_text(encoding="utf-8")).get("title") or source.stem)
        except json.JSONDecodeError:
            pass
    return source.stem


@app.command("init")
def init_command(
    source: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help=_SOURCE_HELP)],
    output: Annotated[
        Path | None, typer.Option("-o", "--output", help="工程目录路径，默认为 <name>.n2s")
    ] = None,
    title: Annotated[str | None, typer.Option("--title", help="作品名称")] = None,
    license_spdx: Annotated[
        str, typer.Option("--license", help="原文 SPDX 许可证标识")
    ] = "LicenseRef-Private",
    encoding: Annotated[str, typer.Option("--encoding", help="原文字符编码")] = "auto",
    library_dir: Annotated[
        list[Path] | None,
        typer.Option("--library-dir", help="本地素材库目录（可多次传入）"),
    ] = None,
    adaptation_mode: Annotated[
        str,
        typer.Option("--adaptation-mode", help=_ADAPTATION_HELP, callback=_check_mode),
    ] = "stage_condensed",
) -> None:
    """初始化工程目录 <name>.n2s/，复制原文并生成 n2s.toml。"""
    from n2s.pipeline import init_workspace

    try:
        ws = init_workspace(
            source,
            output,
            title=title,
            license_spdx=license_spdx,
            encoding=encoding,
            library_dirs=library_dir,
            adaptation_mode=normalize_adaptation_mode(adaptation_mode),
        )
    except IngestError as error:
        typer.echo(f"error[{error.code}]: {error}", err=True)
        raise typer.Exit(2) from error
    typer.echo(f"initialized workspace at {ws.root}")


def _build_progress():
    last_step = None

    def display(event):
        nonlocal last_step
        info = event.get("generation", {})
        step = info.get("step")
        if step and step != last_step and event.get("status") == "running":
            last_step = step
            typer.echo(f"[{step}/{info['step_count']}] 正在{info['step_label']}…", err=True)
        if event.get("status") == "progress" and event.get("log"):
            typer.echo(event["log"], err=True)
        if event.get("stage") == "s9_validate" and "dialogues" in info:
            usage = ""
            if "requests" in info:
                usage = (
                    f"，模型请求 {info['requests']} 次，失败 {info['failed_requests']} 次，"
                    f"输入 / 输出 Token {info['prompt_tokens']} / {info['completion_tokens']}"
                )
                if info.get("estimated_cost_cny") is not None:
                    usage += f"，估算费用 ¥{info['estimated_cost_cny']:.4f}"
                if info.get("unsupported_controls") or info.get("output_limit_overruns"):
                    usage += "。网关未完全执行输出限制，请核对推理用量"
            typer.echo(
                f"{info['chapters']} 章，{info['characters']} 名角色，"
                f"{info['dialogues']} 句对白，待确认 {info['pending_speakers']} 句，"
                f"疑似重复人物 {info['pending_merges']} 组{usage}",
                err=True,
            )

    return display


@app.command("build")
def build_command(
    project: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, help="工程目录路径")
    ] = Path("."),
    output: Annotated[Path | None, typer.Option("-o", "--output", help="故事包输出目录")] = None,
    quick_trial: Annotated[
        int | None,
        typer.Option(
            "--quick-trial",
            min=1,
            help="从第几章开篇快速试玩（从 1 起，独立临时工程，最多 3000 字）",
        ),
    ] = None,
    from_stage: Annotated[
        str | None,
        typer.Option("--from", "--from-stage", help="起始阶段（如 s0..s9、s4_annotate）"),
    ] = None,
    to_stage: Annotated[
        str | None,
        typer.Option("--to", "--to-stage", help="终止阶段（如 s0..s9、s6_direction）"),
    ] = None,
    scene: Annotated[
        list[str] | None,
        typer.Option("--scene", help="仅重跑指定场景（如 sc_0001 或 p_000001，可多次传入）"),
    ] = None,
    library_dir: Annotated[
        list[Path] | None,
        typer.Option("--library-dir", help="本地素材库目录（可多次传入，覆盖 n2s.toml 配置）"),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="忽略已有中间产物并全量重跑")] = False,
    adaptation_mode: Annotated[
        str | None,
        typer.Option(
            "--adaptation-mode", help="仅本次构建使用 " + _ADAPTATION_HELP, callback=_check_mode
        ),
    ] = None,
    offline: Annotated[bool, typer.Option("--offline", help="仅使用本地缓存或确定性规则")] = False,
    allow_remote: Annotated[
        bool, typer.Option("--allow-remote", help="允许调用远程 LLM 端点")
    ] = False,
    endpoint_name: Annotated[
        str | None, typer.Option("--endpoint", help="n2s.toml 中的端点名")
    ] = None,
    base_url: Annotated[
        str | None, typer.Option("--base-url", help="OpenAI 兼容的 /v1 地址")
    ] = None,
    model: Annotated[
        str | None, typer.Option("--model", help="模型名称（支持 provider/model）")
    ] = None,
    api_key_env: Annotated[
        str | None, typer.Option("--api-key-env", help="存放 API Key 的环境变量名")
    ] = None,
    max_cost: Annotated[
        float | None, typer.Option("--max-cost", help="单次运行费用上限（元）")
    ] = None,
    config_path: Annotated[Path | None, typer.Option("--config", help="工程配置文件路径")] = None,
) -> None:
    """运行工程目录 S0–S9 构建流水线并生成故事包（支持 --from/--to/--scene 增量重跑）。"""
    from n2s.ingest import IngestError
    from n2s.llm import BudgetExceeded, CacheMode, LLMClient, RequestCache
    from n2s.llm.client import GenerationBlocked
    from n2s.pipeline import build_workspace, init_quick_trial, load_workspace

    ws = load_workspace(project)
    if quick_trial is not None:
        if output or scene or from_stage or to_stage or library_dir:
            raise typer.BadParameter("快速试玩使用独立工程，不能指定输出、场景、阶段或素材库")
        config_path = config_path or (ws.root / "n2s.toml")
        try:
            ws = init_quick_trial(ws, quick_trial - 1)
        except (IngestError, ValueError) as error:
            raise typer.BadParameter(str(error)) from error
        typer.echo(f"快速试玩临时工程（用完可删除） {ws.root}")
    if adaptation_mode is not None:
        ws.adaptation_mode = normalize_adaptation_mode(adaptation_mode)
    llm_client: LLMClient | None = None
    wants_llm = bool(allow_remote or endpoint_name or base_url or model)
    if wants_llm:
        try:
            endpoint, remote_ok = _endpoint_from_options(
                endpoint_name,
                base_url,
                model,
                api_key_env,
                config_path or (ws.root / "n2s.toml"),
                allow_remote,
                "remote",
            )
            if quick_trial is not None and endpoint.locality == "remote" and not offline:
                from n2s.studio.work import load_work

                if load_work(project).privacy.local_only:
                    raise typer.BadParameter("当前作品仅允许本地处理，请使用本地模型或 --offline")
            cache = RequestCache(
                ws.cache_dir, CacheMode.READ_ONLY if offline else CacheMode.READ_WRITE
            )
            llm_client = LLMClient(
                endpoint,
                allow_remote=remote_ok,
                cache=cache,
                mode="replay" if offline else "live",
                max_cost_cny=max_cost,
            )
        except typer.BadParameter as error:
            typer.echo(f"error: {error}", err=True)
            raise typer.Exit(2) from error

    try:
        pkg, report = build_workspace(
            ws,
            llm=llm_client,
            pack_out_dir=output,
            force=force,
            from_stage=from_stage,
            to_stage=to_stage,
            scenes=scene,
            library_dirs=library_dir,
            on_progress=_build_progress(),
        )
    except (GenerationBlocked, BudgetExceeded) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    except ValueError as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(2) from error
    finally:
        if llm_client is not None:
            llm_client.close()

    if pkg is None:
        typer.echo(f"built artifacts in {ws.artifacts_dir} (stopped at {to_stage})")
        return

    pack_path = pkg.root or output or ws.default_pack_dir
    if report is None:
        typer.echo(
            f"built {pack_path}: {len(pkg.scenes)} scenes, {len(pkg.characters)} characters, "
            f"{len(pkg.assets)} assets (validation skipped)"
        )
        return

    status = "OK" if report.ok else "FAILED"
    typer.echo(
        f"built {pack_path}: {len(pkg.scenes)} scenes, {len(pkg.characters)} characters, "
        f"{len(pkg.assets)} assets, validation={status} ({len(report.issues)} issues)"
    )
    if not report.ok:
        raise typer.Exit(1)


@app.command("import")
def import_command(
    source: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help=_SOURCE_HELP)],
    output: Annotated[
        Path | None, typer.Option("-o", "--output", help="输出目录（工程目录或故事包目录）")
    ] = None,
    title: Annotated[str | None, typer.Option("--title", help="作品名称")] = None,
    license_spdx: Annotated[
        str, typer.Option("--license", help="原文 SPDX 许可证标识")
    ] = "LicenseRef-Private",
    encoding: Annotated[str, typer.Option("--encoding", help="原文字符编码")] = "auto",
    library_dir: Annotated[
        list[Path] | None,
        typer.Option("--library-dir", help="本地素材库目录（可多次传入）"),
    ] = None,
    adaptation_mode: Annotated[
        str,
        typer.Option("--adaptation-mode", help=_ADAPTATION_HELP, callback=_check_mode),
    ] = "stage_condensed",
    offline: Annotated[bool, typer.Option("--offline", help="仅使用本地缓存或确定性规则")] = False,
    allow_remote: Annotated[
        bool, typer.Option("--allow-remote", help="允许调用远程 LLM 端点")
    ] = False,
    endpoint_name: Annotated[
        str | None, typer.Option("--endpoint", help="n2s.toml 中的端点名")
    ] = None,
    base_url: Annotated[
        str | None, typer.Option("--base-url", help="OpenAI 兼容的 /v1 地址")
    ] = None,
    model: Annotated[
        str | None, typer.Option("--model", help="模型名称（支持 provider/model）")
    ] = None,
    api_key_env: Annotated[
        str | None, typer.Option("--api-key-env", help="存放 API Key 的环境变量名")
    ] = None,
    max_cost: Annotated[
        float | None, typer.Option("--max-cost", help="单次运行费用上限（元）")
    ] = None,
    config_path: Annotated[Path | None, typer.Option("--config", help="工程配置文件路径")] = None,
) -> None:
    """一键将小说导入为可播放、可通过验证的故事包。"""
    from n2s.llm import BudgetExceeded, CacheMode, LLMClient, RequestCache
    from n2s.llm.client import GenerationBlocked
    from n2s.pipeline import import_novel

    llm_client: LLMClient | None = None
    if allow_remote or endpoint_name or base_url or model:
        try:
            endpoint, remote_ok = _endpoint_from_options(
                endpoint_name, base_url, model, api_key_env, config_path, allow_remote, "remote"
            )
            cache = RequestCache(
                Path(".n2s/cache"), CacheMode.READ_ONLY if offline else CacheMode.READ_WRITE
            )
            llm_client = LLMClient(
                endpoint,
                allow_remote=remote_ok,
                cache=cache,
                mode="replay" if offline else "live",
                max_cost_cny=max_cost,
            )
        except typer.BadParameter as error:
            typer.echo(f"error: {error}", err=True)
            raise typer.Exit(2) from error

    try:
        pack_dir, pkg, report = import_novel(
            source,
            output,
            llm=llm_client,
            title=title or _title_from_meta(source),
            license_spdx=license_spdx,
            encoding=encoding,
            library_dirs=library_dir,
            adaptation_mode=normalize_adaptation_mode(adaptation_mode),
            on_progress=_build_progress(),
        )
    except IngestError as error:
        typer.echo(f"error[{error.code}]: {error}", err=True)
        raise typer.Exit(2) from error
    except (GenerationBlocked, BudgetExceeded) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    finally:
        if llm_client is not None:
            llm_client.close()

    status = "OK" if report.ok else "FAILED"
    typer.echo(
        f"imported {pack_dir}: {len(pkg.scenes)} scenes, {len(pkg.characters)} characters, "
        f"{len(pkg.assets)} assets, validation={status} ({len(report.issues)} issues)"
    )
    for issue in report.issues:
        typer.echo(f"  {issue.level}[{issue.code}] {issue.file}:{issue.pointer} - {issue.message}")
    if not report.ok:
        raise typer.Exit(1)


@app.command("review")
def review_command(
    project: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, help="工程目录路径")
    ] = Path("."),
    port: Annotated[int, typer.Option("--port", help="本地审核服务端口")] = 8765,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="启动时不自动打开浏览器")
    ] = False,
) -> None:
    """启动 M4 本地可视化审核工作台服务并打开浏览器。"""
    from n2s.pipeline import load_workspace
    from n2s.review import serve_review

    ws = load_workspace(project)
    typer.echo(f"serving review workbench for {ws.root} on http://127.0.0.1:{port}/")
    serve_review(ws, port=port, open_browser=not no_browser)


@app.command("studio")
def studio_command(
    workspace_root: Annotated[
        Path, typer.Option("--workspace-root", "-w", help="工程书架根目录")
    ] = Path("workspaces"),
    port: Annotated[int, typer.Option("--port", help="本地监听端口（0 为自动分配空闲端口）")] = 0,
    plugins_dir: Annotated[
        Path | None, typer.Option("--plugins-dir", help="客户端主题与插件目录")
    ] = Path("plugins"),
    handshake_file: Annotated[
        Path | None, typer.Option("--handshake-file", help="写出启动握手 JSON 的文件路径")
    ] = None,
    owner_pid: Annotated[int | None, typer.Option("--owner-pid", min=1, hidden=True)] = None,
) -> None:
    """启动桌面创作工坊本地守护服务（输出 JSON 握手信息供原生客户端连接）。"""
    from n2s.studio import serve_studio

    serve_studio(
        workspace_root,
        port=port,
        plugins_dir=plugins_dir,
        handshake_file=handshake_file,
        owner_pid=owner_pid,
    )


def _resolve_godot_bin(explicit: Path | None = None, *, console: bool = False) -> Path | None:
    if explicit is not None and explicit.is_file():
        return explicit.resolve()
    env_bin = os.environ.get("N2S_GODOT_BIN")
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin).resolve()
    repo_root = Path(__file__).resolve().parents[3]
    tools_dir = repo_root / ".tools" / "godot"
    if tools_dir.is_dir():
        pattern = "*_console.exe" if console else "Godot_*.exe"
        cands = [
            f
            for f in sorted(tools_dir.glob(pattern))
            if console or not f.name.endswith("_console.exe")
        ]
        if cands:
            return cands[-1].resolve()
    which_bin = shutil.which("godot4") or shutil.which("godot")
    return Path(which_bin).resolve() if which_bin else None


def _studio_window_args(settings_path: Path) -> list[str]:
    """Apply the saved window preference before Godot draws its splash."""
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    resolution = settings.get("window_resolution") if isinstance(settings, dict) else None
    if resolution in ("fullscreen", "maximized"):
        return [f"--{resolution}"]
    if isinstance(resolution, str) and re.fullmatch(r"[1-9][0-9]{0,8}x[1-9][0-9]{0,8}", resolution):
        return ["--resolution", resolution]
    return []


def _run_godot(cmd: list[str]) -> int:
    if os.name != "nt":
        return subprocess.run(cmd, check=False).returncode

    # Let the main scene handle Ctrl+C by closing this instance's lifetime file.
    # The separate process group keeps the console event from terminating Godot.
    with NamedTemporaryFile(prefix="n2s-godot-") as lifetime:
        args = cmd if "--" in cmd else [*cmd, "--"]
        with subprocess.Popen(
            [*args, "--launcher-file", lifetime.name],
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        ) as godot:
            while True:
                try:
                    # A blocking WaitForSingleObject delays Python's SIGINT handler.
                    code = godot.wait(timeout=30 if lifetime.closed else 0.25)
                    return 130 if lifetime.closed and code == 0 else code
                except subprocess.TimeoutExpired:
                    if lifetime.closed and godot.poll() is None:
                        # A frozen or unparseable scene cannot service the quit request.
                        # Include the Studio daemon when ending this launch.
                        try:
                            subprocess.run(
                                ["taskkill", "/f", "/t", "/pid", str(godot.pid)],
                                check=True,
                                timeout=5,
                            )
                        except (OSError, subprocess.SubprocessError):
                            godot.kill()
                        return 130
                except KeyboardInterrupt:
                    lifetime.close()


@app.command("app")
def app_command(
    godot_bin: Annotated[
        Path | None, typer.Option("--godot-bin", help="指定 Godot 4 可执行文件路径")
    ] = None,
) -> None:
    """启动 Novel2Stage 原生桌面客户端（Godot 4 创作工坊 + 舞台播放器）。"""
    binary = _resolve_godot_bin(godot_bin, console=False)
    if binary is None:
        typer.echo(
            "error: Godot 4 executable not found; set N2S_GODOT_BIN or --godot-bin", err=True
        )
        raise typer.Exit(2)
    repo_root = Path(__file__).resolve().parents[3]
    project_dir = repo_root / "runtimes" / "godot-player"
    window_args = _studio_window_args(repo_root / "workspaces" / ".studio_settings.json")
    raise typer.Exit(_run_godot([str(binary), "--path", str(project_dir), *window_args]))


@app.command("play")
def play_command(
    pack: Annotated[Path, typer.Argument(exists=True, help="故事包目录、.storypack 或工程目录")],
    scene: Annotated[str | None, typer.Option("--scene", help="指定起始场景 ID")] = None,
    autoplay: Annotated[bool, typer.Option("--autoplay", help="无头自动播放完整故事包")] = False,
    trace: Annotated[
        Path | None, typer.Option("--trace", help="将播放过程写出为 JSONL trace 文件")
    ] = None,
    web: Annotated[bool, typer.Option("--web", help="启动内置 Web 播放器")] = False,
    godot: Annotated[bool, typer.Option("--godot", help="使用 Godot 桌面客户端打开故事包")] = False,
    port: Annotated[int, typer.Option("--port", help="Web 播放器监听端口")] = 8766,
    target: Annotated[
        str, typer.Option("--target", help="目标运行时名称（用于特效降级模拟）")
    ] = "reference_player",
) -> None:
    """播放故事包：支持无头 --autoplay --trace 回归测试与本地 --web 视觉小说演播。"""
    target_pack = pack
    if pack.is_dir():
        manifest = pack / "manifest.json"
        try:
            manifest.stat()
        except PermissionError as error:
            raise typer.BadParameter(
                f"当前账户无法读取 {manifest}。请选择该账户可读的故事包目录或 .storypack 文件。",
                param_hint="PACK",
            ) from error
        except FileNotFoundError:
            from n2s.pipeline import load_workspace

            try:
                target_pack = load_workspace(pack).default_pack_dir
            except (FileNotFoundError, StopIteration) as error:
                raise typer.BadParameter(
                    f"{pack} 缺少 manifest.json，也找不到工程源文件。"
                    "请选择包含 manifest.json 的故事包子目录、.storypack 文件或工程根目录。",
                    param_hint="PACK",
                ) from error

    if autoplay or trace is not None:
        runner = PlayerRunner(target_pack, target_runtime=target)
        events = runner.autoplay(start_scene=scene, trace_path=trace)
        end_ev = events[-1] if events else {}
        errors = int(end_ev.get("errors", 0))
        typer.echo(
            f"autoplay {target_pack}: {end_ev.get('scenes_played', 0)} scenes, "
            f"{len(events)} trace events, {errors} errors"
        )
        if errors > 0:
            raise typer.Exit(1)
        return

    if godot and not web:
        binary = _resolve_godot_bin(console=False)
        if binary is None:
            typer.echo("error: Godot 4 executable not found", err=True)
            raise typer.Exit(2)
        project_dir = Path(__file__).resolve().parents[3] / "runtimes" / "godot-player"
        cmd = [
            str(binary),
            "--path",
            str(project_dir),
            "--",
            "--package",
            str(target_pack.resolve()),
        ]
        if scene:
            cmd.extend(["--scene", scene])
        raise typer.Exit(_run_godot(cmd))

    typer.echo(f"serving web player for {target_pack} on http://127.0.0.1:{port}/")
    serve_web_player(target_pack, port=port)


@app.command("pack")
def pack_command(
    pack_dir: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="故事包目录")],
    output: Annotated[
        Path | None, typer.Option("-o", "--output", help="输出 .storypack 文件路径")
    ] = None,
    public: Annotated[
        bool, typer.Option("--public", help="按公开发布标准强制检查许可证确认状态")
    ] = False,
    confirm_rights: Annotated[
        bool, typer.Option("--confirm-rights", help="确认有权分发已选正文、原文回看及所有附带素材")
    ] = False,
) -> None:
    """将故事包目录校验并打包为包含哈希清单的 .storypack 压缩包。"""
    try:
        if public and not confirm_rights:
            raise ValueError("请核实原著与素材授权，确认后加 --confirm-rights")
        out_path = pack_storypack(pack_dir, output, public=public)
    except (ValueError, PackageLoadError, SchemaVersionError, OSError) as error:
        typer.echo(f"error: {error}", err=True)
        raise typer.Exit(1) from error
    typer.echo(f"packed {out_path}")


@app.command("validate")
def validate_command(
    pack: Annotated[
        Path, typer.Argument(help="故事包、Windows 交付包、静态网页、插件目录或素材库")
    ],
    strict: Annotated[
        bool, typer.Option("--strict", help="启用资产 SHA-256 与全量严格检查")
    ] = False,
    public: Annotated[
        bool, typer.Option("--public", help="按公开发布标准强制检查许可证与 confirmed_by_user")
    ] = False,
    json_out: Annotated[bool, typer.Option("--json", help="以 JSON 格式输出完整验证报告")] = False,
    target: Annotated[
        str, typer.Option("--target", help="目标运行时名称（决定特效降级链）")
    ] = "reference_player",
) -> None:
    """校验交付内容，发现错误时返回码为 1。"""
    from n2s.cli.validation import validate_delivery

    report = validate_delivery(pack, target_runtime=target, strict=strict, public=public)
    if json_out:
        typer.echo(dump_canonical_json(report), nl=False)
    else:
        status = "OK" if report.ok else "FAILED"
        typer.echo(
            f"{pack}: {status} ({len(report.issues)} issues, {len(report.fallbacks)} fallbacks)"
        )
        for issue in report.issues:
            typer.echo(
                f"  {issue.level}[{issue.code}] {issue.file}:{issue.pointer} - {issue.message}"
            )
    if not report.ok:
        raise typer.Exit(1)


@schema_app.command("export")
def schema_export_command(
    schema_dir: Annotated[
        Path | None, typer.Option("--dir", help="Schema 输出目录，默认为 spec/schema")
    ] = None,
) -> None:
    """从核心 Pydantic 模型导出 JSON Schema 到 spec/schema/。"""
    written = export_schemas(schema_dir)
    typer.echo(f"exported {len(written)} schema files")


@schema_app.command("check")
def schema_check_command(
    schema_dir: Annotated[
        Path | None, typer.Option("--dir", help="Schema 目录，默认为 spec/schema")
    ] = None,
) -> None:
    """检查 spec/schema/ 与当前代码模型是否一致；不一致时返回码为 1。"""
    diffs = check_schemas(schema_dir)
    if diffs:
        for item in diffs:
            typer.echo(f"error: {item}", err=True)
        raise typer.Exit(1)
    typer.echo("all schemas are up to date")


if __name__ == "__main__":  # python -m n2s.cli.main
    app()
