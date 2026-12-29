"""生成金标草稿（`n2s eval draft`）。

草稿 = 规则预测 + 全部片段。标注者在草稿上只需要确认和修正，不用从零开始。
``normalized_sha256`` 取自 ingest 结果，`n2s eval run` 会用它检查金标是否过期。
"""

from n2s.core.models_internal import SourceDocument
from n2s.eval.models import GoldDocument, GoldSegment
from n2s.eval.rules import predict


def build_gold(document: SourceDocument, annotator: str = "") -> GoldDocument:
    """把规则预测转换成金标草稿。"""
    prediction = predict(document)
    return GoldDocument(
        normalized_sha256=document.normalized_sha256,
        characters=prediction.characters,
        scene_starts=[],
        segments=[
            GoldSegment(
                segment_id=segment.segment_id,
                block_type=segment.block_type,
                speaker=segment.speaker,
                explicitness=segment.explicitness,
            )
            for segment in prediction.segments
        ],
        annotator=annotator,
        guideline_version="1",
    )
