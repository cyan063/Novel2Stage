"""规则基线：把 ingest 阶段的说话线索转成预测（E1 的对照基线）。

这条基线不使用 LLM，用于回答两个问题：规则本身能到多少准确率，以及 LLM 相对规则
提升了多少。代词线索（“他”“他们”）不生成角色，只说明这里存在说话标记。
"""

from n2s.core.ids import character_id
from n2s.core.models_internal import SourceDocument
from n2s.eval.models import Character, PredictedSegment, PredictionDocument

# 线索来源 → 置信度。数值只是先验，等金标上校准后再调整（ECE 属于 P1）。
SOURCE_CONFIDENCE: dict[str, float] = {
    "known_name": 0.90,
    "lexicon": 0.80,
    "pronoun": 0.45,
    "phrase": 0.40,
}
PRONOUN_CONFIDENCE = 0.35
NO_CUE_CONFIDENCE = 0.20


def _character_for(name: str, characters: dict[str, Character]) -> Character:
    for character in characters.values():
        if name in character.names:
            return character
    character = Character(id=character_id(name, set(characters)), names=[name])
    characters[character.id] = character
    return character


def predict(document: SourceDocument) -> PredictionDocument:
    """为整篇文档生成规则预测。"""
    characters: dict[str, Character] = {}
    segments: list[PredictedSegment] = []

    for segment in document.segments:
        if segment.kind == "narration":
            segments.append(PredictedSegment(segment_id=segment.id, block_type="narration"))
            continue

        named = next(
            (
                cue
                for cue in segment.attribution_cues
                if cue.mention_text and cue.mention_source != "pronoun"
            ),
            None,
        )
        if named is not None and named.mention_text is not None:
            speaker = _character_for(named.mention_text, characters).id
            confidence = SOURCE_CONFIDENCE.get(named.mention_source or "", 0.3)
        elif segment.attribution_cues:
            speaker = None
            confidence = PRONOUN_CONFIDENCE
        else:
            speaker = None
            confidence = NO_CUE_CONFIDENCE

        segments.append(
            PredictedSegment(
                segment_id=segment.id,
                block_type="dialogue",
                speaker=speaker,
                explicitness="explicit" if segment.attribution_cues else "implicit",
                confidence=confidence,
            )
        )

    return PredictionDocument(
        endpoint="rules",
        normalized_sha256=document.normalized_sha256,
        characters=list(characters.values()),
        segments=segments,
    )
