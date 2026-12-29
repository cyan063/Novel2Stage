"""评测（设计文档 6.12 节）。

金标放在 ``eval/gold/<work_id>/``，包含原文、元信息和 ``gold.json``。预测是另一个
同结构的 JSON 文件。两者只通过片段 ID 对齐，因此切分规则一变，金标就要重新生成。
"""

from n2s.eval.align import AlignmentError, AlignmentReport, check_alignment, match_characters
from n2s.eval.models import (
    Character,
    Cost,
    GoldDocument,
    GoldSegment,
    PredictedSegment,
    PredictionDocument,
)

__all__ = [
    "AlignmentError",
    "AlignmentReport",
    "Character",
    "Cost",
    "GoldDocument",
    "GoldSegment",
    "PredictedSegment",
    "PredictionDocument",
    "check_alignment",
    "match_characters",
]
