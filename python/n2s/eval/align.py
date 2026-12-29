"""金标与预测的对齐（设计文档 6.12 节）。

两层对齐：

1. **片段**：先比 ``normalized_sha256``，再比片段 ID 集合。不一致说明原文或切分规则
   变了，金标必须迁移，继续比较没有意义。
2. **角色**：金标用 ``char_runtu`` 这样的 ID，预测可能只有名字。按名字集合的重叠数
   做最大权二分匹配（匈牙利算法），得到“预测角色 → 金标角色”的映射。
"""

from collections.abc import Iterable

from pydantic import BaseModel, Field

from n2s.eval.models import Character, GoldDocument

_INF = 10**9


class AlignmentError(Exception):
    """金标与预测基于不同的原文或切分，无法比较。"""


class AlignmentReport(BaseModel):
    source_sha256_matches: bool
    gold_segments: int
    predicted_segments: int
    missing_segments: list[str] = Field(default_factory=list, description="金标有、预测没有")
    unexpected_segments: list[str] = Field(default_factory=list, description="预测有、金标没有")


def check_alignment(
    gold: GoldDocument, sha256: str, predicted_ids: Iterable[str]
) -> AlignmentReport:
    """比较原文哈希和片段 ID 集合。返回报告，不修改任何输入。"""
    predicted = list(dict.fromkeys(predicted_ids))
    predicted_set = set(predicted)
    gold_ids = [segment.segment_id for segment in gold.segments]
    return AlignmentReport(
        source_sha256_matches=(not gold.normalized_sha256 or gold.normalized_sha256 == sha256),
        gold_segments=len(gold_ids),
        predicted_segments=len(predicted),
        missing_segments=[segment_id for segment_id in gold_ids if segment_id not in predicted_set],
        unexpected_segments=[
            segment_id for segment_id in predicted if segment_id not in set(gold_ids)
        ],
    )


def _hungarian_max(weights: list[list[int]]) -> list[int | None]:
    """最大权二分匹配。返回每行匹配的列号，未匹配或权重为 0 时为 ``None``。

    使用 O(n³) 匈牙利算法（e-maxx 版本），把最大化转成最小化处理。
    """
    rows = len(weights)
    cols = len(weights[0]) if rows else 0
    if rows == 0 or cols == 0:
        return [None] * rows

    size = max(rows, cols)
    cost = [[0] * size for _ in range(size)]
    for row in range(size):
        for col in range(size):
            if row < rows and col < cols:
                cost[row][col] = -weights[row][col]

    u = [0] * (size + 1)
    v = [0] * (size + 1)
    match = [0] * (size + 1)
    way = [0] * (size + 1)
    for row in range(1, size + 1):
        match[0] = row
        current = 0
        minv = [_INF] * (size + 1)
        used = [False] * (size + 1)
        while True:
            used[current] = True
            source = match[current]
            delta = _INF
            target = 0
            for col in range(1, size + 1):
                if used[col]:
                    continue
                reduced = cost[source - 1][col - 1] - u[source] - v[col]
                if reduced < minv[col]:
                    minv[col] = reduced
                    way[col] = current
                if minv[col] < delta:
                    delta = minv[col]
                    target = col
            for col in range(size + 1):
                if used[col]:
                    u[match[col]] += delta
                    v[col] -= delta
                else:
                    minv[col] -= delta
            current = target
            if match[current] == 0:
                break
        while current:
            previous = way[current]
            match[current] = match[previous]
            current = previous

    assignment: list[int | None] = [None] * rows
    for col in range(1, size + 1):
        row = match[col]
        if 1 <= row <= rows and col <= cols and weights[row - 1][col - 1] > 0:
            assignment[row - 1] = col - 1
    return assignment


def match_characters(gold: list[Character], predicted: list[Character]) -> dict[str, str | None]:
    """返回“预测角色 ID → 金标角色 ID”的映射；匹配不上的值为 ``None``。

    权重为两个角色名称集合的交集大小；ID 相同但没有共同名字时给 1 分，
    以便复用同一份 ID 注册表的情况（例如重跑 S2 之后）。

    匈牙利算法是一对一的，但同一个人的不同称呼会被模型拆成多个角色
    （“四婶 / 四嫂 / 四婢”）。所以匹配后再补一轮**多对一**归并：预测角色的名字
    只要出现在某个金标角色的名字集合里，就并入那个角色。
    """
    if not gold or not predicted:
        return {}
    weights = [
        [
            len(set(pred.names) & set(gold_char.names)) or (1 if pred.id == gold_char.id else 0)
            for gold_char in gold
        ]
        for pred in predicted
    ]
    assignment = _hungarian_max(weights)
    mapping: dict[str, str | None] = {
        pred.id: (gold[col].id if col is not None else None)
        for pred, col in zip(predicted, assignment, strict=True)
    }

    by_name: dict[str, list[str]] = {}
    for character in gold:
        for name in character.names:
            by_name.setdefault(name, []).append(character.id)
    for character in predicted:
        if mapping.get(character.id):
            continue
        counts: dict[str, int] = {}
        for name in character.names:
            for gold_id in by_name.get(name, []):
                counts[gold_id] = counts.get(gold_id, 0) + 1
        if counts:
            mapping[character.id] = max(counts, key=lambda key: counts[key])
    return mapping
