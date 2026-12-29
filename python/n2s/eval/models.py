"""金标与预测的数据模型（设计文档 6.12 节）。

金标里 ``segments`` 覆盖**全部**片段：叙述片段标 ``narration``，引号片段标
``dialogue`` 或 ``thought``。这样类型准确率才有意义，也能检查切分是否一致。
"""

from typing import Literal

from pydantic import BaseModel, Field

BlockType = Literal["narration", "dialogue", "thought", "command"]
Explicitness = Literal["explicit", "implicit"]


class Character(BaseModel):
    """角色及其名称集合。名称用于金标与预测之间的匹配。"""

    id: str
    names: list[str] = Field(default_factory=list)


class GoldSegment(BaseModel):
    segment_id: str
    block_type: BlockType
    speaker: str | None = Field(default=None, description="角色 ID；叙述片段为空")
    explicitness: Explicitness | None = Field(
        default=None, description="同句或相邻句有说话标记为 explicit"
    )


class GoldDocument(BaseModel):
    """``eval/gold/<work_id>/gold.json``。"""

    normalized_sha256: str
    characters: list[Character] = Field(default_factory=list)
    scene_starts: list[str] = Field(default_factory=list)
    segments: list[GoldSegment] = Field(default_factory=list)
    annotator: str = ""
    guideline_version: str = "1"


class Cost(BaseModel):
    """一次评测调用的开销，用于 G8 的预算约束。"""

    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    money_cny: float = 0.0
    elapsed_s: float = 0.0


class PredictedSegment(BaseModel):
    segment_id: str
    block_type: BlockType
    speaker: str | None = Field(default=None, description="角色 ID 或名称，比较前统一匹配")
    explicitness: Explicitness | None = None
    confidence: float | None = None


class PredictionDocument(BaseModel):
    """预测结果。``endpoint`` 用于在报告里标识模型或规则基线。"""

    endpoint: str = "rules"
    normalized_sha256: str = Field(
        default="", description="预测所依据的规范化文本哈希，用于和金标对齐"
    )
    characters: list[Character] = Field(default_factory=list)
    scene_starts: list[str] = Field(default_factory=list)
    segments: list[PredictedSegment] = Field(default_factory=list)
    cost: Cost | None = None
