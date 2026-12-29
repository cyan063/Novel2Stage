"""评测报告的组装与输出（设计文档 6.12 节）。

报告同时写 JSON（机器可读、可与基线做差）和 Markdown（评审时看）。
"""

from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from n2s.eval.align import AlignmentReport, check_alignment, match_characters
from n2s.eval.metrics import (
    B3ClusteringScore,
    BlockTypeResult,
    BoundaryScore,
    SpeakerResolver,
    SpeakerResult,
    score_b3_clustering,
    score_block_types,
    score_boundaries,
    score_speakers,
)
from n2s.eval.models import Cost, GoldDocument, PredictionDocument


class CharacterMatch(BaseModel):
    predicted: str
    gold: str | None
    names: list[str] = Field(default_factory=list)


class EvalResult(BaseModel):
    work_id: str
    endpoint: str
    generated_at: str
    alignment: AlignmentReport
    speaker: SpeakerResult
    block_type: BlockTypeResult
    boundaries: dict[str, BoundaryScore]
    entity_clustering: B3ClusteringScore = Field(default_factory=B3ClusteringScore)
    character_matches: list[CharacterMatch] = Field(default_factory=list)
    cost: Cost | None = None


def paragraph_order(gold: GoldDocument) -> list[str]:
    """从片段 ID 推出段落顺序（``p_000123.s02`` → ``p_000123``）。"""
    return sorted({segment.segment_id.split(".")[0] for segment in gold.segments})


def evaluate(gold: GoldDocument, prediction: PredictionDocument, work_id: str) -> EvalResult:
    """计算全部指标。原文哈希不一致会抛 ``AlignmentError``。"""
    alignment = check_alignment(
        gold,
        sha256=prediction.normalized_sha256,
        predicted_ids=(segment.segment_id for segment in prediction.segments),
    )
    if not alignment.source_sha256_matches:
        raise ValueError(
            "gold and predictions come from different source text; regenerate the gold file"
        )

    mapping = match_characters(gold.characters, prediction.characters)
    resolver = SpeakerResolver(gold, mapping)
    order = paragraph_order(gold)

    return EvalResult(
        work_id=work_id,
        endpoint=prediction.endpoint,
        generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        alignment=alignment,
        speaker=score_speakers(gold, prediction, resolver),
        block_type=score_block_types(gold, prediction),
        boundaries={
            f"k={k}": score_boundaries(order, gold.scene_starts, prediction.scene_starts, k)
            for k in (0, 1)
        },
        entity_clustering=score_b3_clustering(gold.characters, prediction.characters),
        character_matches=[
            CharacterMatch(
                predicted=character.id,
                gold=mapping.get(character.id),
                names=character.names,
            )
            for character in prediction.characters
        ],
        cost=prediction.cost,
    )


def _percent(value: float) -> str:
    return f"{value * 100:.1f}%"


def render_markdown(result: EvalResult) -> str:
    """把结果渲染成便于评审的 Markdown。"""
    lines = [
        f"# 评测报告：{result.work_id} / {result.endpoint}",
        "",
        f"生成时间：{result.generated_at}",
        "",
        "## 对齐",
        "",
        f"- 金标片段 {result.alignment.gold_segments}，"
        f"预测片段 {result.alignment.predicted_segments}",
        f"- 原文哈希一致：{'是' if result.alignment.source_sha256_matches else '否'}",
        f"- 金标有、预测缺：{len(result.alignment.missing_segments)}",
        f"- 预测有、金标无：{len(result.alignment.unexpected_segments)}",
        "",
        "## 说话人准确率",
        "",
        "| 分组 | 正确 | 总数 | 准确率 |",
        "|---|---|---|---|",
    ]
    for name, label in (("all", "全部"), ("explicit", "显式"), ("implicit", "隐式")):
        score = getattr(result.speaker, name)
        lines.append(f"| {label} | {score.correct} | {score.total} | {_percent(score.accuracy)} |")
    lines.extend(
        [
            "",
            "## 类型准确率",
            "",
            f"- 准确率：{_percent(result.block_type.accuracy)}"
            f"（{result.block_type.correct}/{result.block_type.total}）",
            f"- 预测缺失：{result.block_type.missing}",
            "",
            "| 金标->预测 | 数量 |",
            "|---|---|",
        ]
    )
    for key, count in result.block_type.confusion.items():
        lines.append(f"| {key} | {count} |")

    lines.extend(["", "## 场景边界", "", "| 容差 | P | R | F1 |", "|---|---|---|---|"])
    for name, boundary in result.boundaries.items():
        if not boundary.evaluated:
            lines.append(f"| {name} | — | — | — |")
            continue
        lines.append(
            f"| {name} | {_percent(boundary.precision)} | {_percent(boundary.recall)} "
            f"| {_percent(boundary.f1)} |"
        )

    if result.character_matches:
        lines.extend(["", "## 角色匹配", "", "| 预测 | 金标 | 名称 |", "|---|---|---|"])
        for match in result.character_matches:
            lines.append(
                f"| {match.predicted} | {match.gold or '未匹配'} | {'、'.join(match.names)} |"
            )

    if result.cost is not None:
        cost = result.cost
        lines.extend(
            [
                "",
                "## 开销",
                "",
                f"- 调用 {cost.calls} 次，输入 {cost.prompt_tokens} token，"
                f"输出 {cost.completion_tokens} token",
                f"- 费用 {cost.money_cny:.4f} 元，耗时 {cost.elapsed_s:.1f} 秒",
            ]
        )
    return "\n".join(lines) + "\n"


def write_report(result: EvalResult, json_path: Path, md_path: Path | None = None) -> None:
    """写 JSON 报告；``md_path`` 为空时写同名 ``.md``。"""
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
    markdown_path = md_path or json_path.with_suffix(".md")
    markdown_path.write_text(render_markdown(result), encoding="utf-8")
