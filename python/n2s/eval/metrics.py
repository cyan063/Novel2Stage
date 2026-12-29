"""评测指标（设计文档 6.12 节“指标”）。

说话人准确率只统计金标类型为 ``dialogue`` / ``thought`` 的片段，并按金标的
``explicitness`` 分成 all / explicit / implicit 三档。类型准确率覆盖全部片段。
"""

from pydantic import BaseModel, Field

from n2s.eval.models import Character, GoldDocument, PredictionDocument


class SpeakerScore(BaseModel):
    correct: int = 0
    total: int = 0
    accuracy: float = 0.0


class SpeakerResult(BaseModel):
    all: SpeakerScore
    explicit: SpeakerScore
    implicit: SpeakerScore


class BlockTypeResult(BaseModel):
    correct: int = 0
    total: int = 0
    accuracy: float = 0.0
    missing: int = Field(default=0, description="预测里没有出现的片段数")
    confusion: dict[str, int] = Field(default_factory=dict, description="键为“金标->预测”")


class BoundaryScore(BaseModel):
    evaluated: bool = Field(default=True, description="金标和预测都没有场景起始段落时为 False")
    precision: float = 0.0
    recall: float = 0.0
    f1: float = 0.0
    matched_gold: int = 0
    matched_predicted: int = 0
    gold: int = 0
    predicted: int = 0


class SpeakerResolver:
    """把预测里的说话人统一解析为金标角色 ID。

    预测可能直接给金标 ID（复用注册表），也可能给名字（规则基线和 LLM 的输出）。
    名字按 predictions.characters 的映射解析，其次按金标角色的名字解析。
    """

    def __init__(self, gold: GoldDocument, mapping: dict[str, str | None]) -> None:
        self._gold_ids = {character.id for character in gold.characters}
        self._by_name: dict[str, str] = {}
        for character in gold.characters:
            for name in character.names:
                self._by_name.setdefault(name, character.id)
        self._mapping = mapping

    def resolve(self, speaker: str | None) -> str | None:
        if speaker is None:
            return None
        if speaker in self._gold_ids:
            return speaker
        if speaker in self._mapping:
            mapped = self._mapping[speaker]
            return mapped if mapped is not None else speaker
        return self._by_name.get(speaker, speaker)


def _speaker_score(correct: int, total: int) -> SpeakerScore:
    return SpeakerScore(
        correct=correct,
        total=total,
        accuracy=(correct / total) if total else 0.0,
    )


def score_speakers(
    gold: GoldDocument, prediction: PredictionDocument, resolver: SpeakerResolver
) -> SpeakerResult:
    """统计说话人准确率。预测缺失的片段一律算错。"""
    predicted = {segment.segment_id: segment for segment in prediction.segments}
    counts = {name: [0, 0] for name in ("all", "explicit", "implicit")}

    for segment in gold.segments:
        if segment.block_type not in ("dialogue", "thought"):
            continue
        guess = predicted.get(segment.segment_id)
        correct = guess is not None and resolver.resolve(guess.speaker) == segment.speaker
        for key in ("all", segment.explicitness):
            if key is None:
                continue
            counts[key][1] += 1
            counts[key][0] += int(correct)

    return SpeakerResult(
        all=_speaker_score(*counts["all"]),
        explicit=_speaker_score(*counts["explicit"]),
        implicit=_speaker_score(*counts["implicit"]),
    )


def score_block_types(gold: GoldDocument, prediction: PredictionDocument) -> BlockTypeResult:
    """统计片段类型准确率和混淆矩阵。"""
    predicted = {segment.segment_id: segment for segment in prediction.segments}
    confusion: dict[str, int] = {}
    correct = 0
    missing = 0

    for segment in gold.segments:
        guess = predicted.get(segment.segment_id)
        label = guess.block_type if guess is not None else "missing"
        if guess is None:
            missing += 1
        elif guess.block_type == segment.block_type:
            correct += 1
        key = f"{segment.block_type}->{label}"
        confusion[key] = confusion.get(key, 0) + 1

    total = len(gold.segments)
    return BlockTypeResult(
        correct=correct,
        total=total,
        accuracy=(correct / total) if total else 0.0,
        missing=missing,
        confusion=dict(sorted(confusion.items())),
    )


def score_boundaries(
    order: list[str], gold_starts: list[str], predicted_starts: list[str], tolerance: int
) -> BoundaryScore:
    """场景边界的 P/R/F1。``tolerance`` 是允许的段落序号误差（0 或 1）。"""
    position = {paragraph: index for index, paragraph in enumerate(order)}
    gold = sorted(position[item] for item in gold_starts if item in position)
    predicted = sorted(position[item] for item in predicted_starts if item in position)
    if not gold and not predicted:
        # S3 还没跑时两边都为空，P/R/F1 没有意义，报告里显示为“未评测”。
        return BoundaryScore(evaluated=False)

    matched_gold = len(
        {index for index, g in enumerate(gold) if any(abs(g - p) <= tolerance for p in predicted)}
    )
    matched_predicted = len(
        {index for index, p in enumerate(predicted) if any(abs(g - p) <= tolerance for g in gold)}
    )
    precision = matched_predicted / len(predicted) if predicted else 0.0
    recall = matched_gold / len(gold) if gold else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
    return BoundaryScore(
        evaluated=True,
        precision=precision,
        recall=recall,
        f1=f1,
        matched_gold=matched_gold,
        matched_predicted=matched_predicted,
        gold=len(gold),
        predicted=len(predicted),
    )


class B3ClusteringScore(BaseModel):
    """实体别名聚类的 B³ Precision / Recall / F1（设计文档 6.12 节）。"""

    evaluated: bool = Field(default=True, description="金标和预测角色表均为空时为 False")
    precision: float = 0.0
    recall: float = 0.0
    f1: float = 0.0
    gold_clusters: int = 0
    predicted_clusters: int = 0
    mentions_count: int = 0


def score_b3_clustering(
    gold_characters: list[Character],
    predicted_characters: list[Character],
) -> B3ClusteringScore:
    """按角色称谓集合计算 B³ 聚类 P/R/F1。"""
    gold_by_name: dict[str, set[str]] = {}
    for ch in gold_characters:
        cluster = {n.strip() for n in ch.names if n and n.strip()}
        if not cluster:
            cluster = {ch.id}
        for name in cluster:
            gold_by_name[name] = cluster

    pred_by_name: dict[str, set[str]] = {}
    for ch in predicted_characters:
        cluster = {n.strip() for n in ch.names if n and n.strip()}
        if not cluster:
            cluster = {ch.id}
        for name in cluster:
            pred_by_name[name] = cluster

    if not gold_by_name and not pred_by_name:
        return B3ClusteringScore(evaluated=False)

    # 在金标与预测共有的实体称谓（或金标全域称谓，未识别称谓按单元素簇处理）上计算 B³
    universe = sorted(set(gold_by_name.keys()) | set(pred_by_name.keys()))
    if not universe:
        return B3ClusteringScore(evaluated=False)

    prec_sum = 0.0
    rec_sum = 0.0
    for name in universe:
        g_cluster = gold_by_name.get(name, {name})
        p_cluster = pred_by_name.get(name, {name})
        overlap = len(g_cluster & p_cluster)
        prec_sum += overlap / len(p_cluster)
        rec_sum += overlap / len(g_cluster)

    precision = prec_sum / len(universe)
    recall = rec_sum / len(universe)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return B3ClusteringScore(
        evaluated=True,
        precision=precision,
        recall=recall,
        f1=f1,
        gold_clusters=len(gold_characters),
        predicted_clusters=len(predicted_characters),
        mentions_count=len(universe),
    )
