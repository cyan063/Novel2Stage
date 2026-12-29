"""文本接入与结构化（设计文档 6.3 节）。

本包中的所有步骤都是确定性的：相同的输入字节和配置，必然得到相同的
`SourceDocument`。片段 ID 是金标与预测对齐的依据，任何改变切分结果的修改
都必须提升对应的版本号（`NORMALIZER_VERSION` / `SEGMENTER_VERSION`）。
"""

from n2s.ingest.pipeline import IngestError, ingest, ingest_text

__all__ = ["IngestError", "ingest", "ingest_text"]
