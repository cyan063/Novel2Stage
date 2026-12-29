"""本地 BGE 中文文本向量。模型仅从磁盘加载，匹配过程不下载文件。"""

import logging
from collections.abc import Iterable
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

_MODEL = Path(__file__).resolve().parents[3] / ".tools" / "bge-small-zh-v1.5"
_LOG = logging.getLogger(__name__)


def caption(tags: list[str]) -> str:
    for tag in tags:
        if tag.startswith(("名称:", "名称：")):
            return tag[3:].strip()
    return " ".join(t for t in tags if ":" not in t and "：" not in t and not t.isdecimal())


@lru_cache(maxsize=1)
def _encoder():
    if not _MODEL.is_dir():
        return None
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model = (_MODEL / "onnx/model_quantized.onnx").read_bytes()
        vocab = (_MODEL / "tokenizer.json").read_bytes()
        if (
            sha256(model).hexdigest()
            != "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc"
            or sha256(vocab).hexdigest()
            != "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"
        ):
            raise ValueError("向量模型或分词器校验失败")
        tokenizer = Tokenizer.from_str(vocab.decode("utf-8"))
        if hasattr(tokenizer, "compile"):
            tokenizer = tokenizer.compile()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        session = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])
    except Exception as exc:
        _LOG.warning("本地向量模型不可用，继续按规则匹配：%s", exc)
        return None

    def encode(text: str):
        tokens = tokenizer.encode(text[:128])
        inputs = {
            "input_ids": np.asarray([tokens.ids], dtype=np.int64),
            "attention_mask": np.asarray([tokens.attention_mask], dtype=np.int64),
            "token_type_ids": np.asarray([tokens.type_ids], dtype=np.int64),
        }
        vector = session.run(None, inputs)[0][0, 0]
        return vector / np.linalg.norm(vector)

    # 只跨任务复用素材标签的向量，不缓存作品原文。
    return encode, lru_cache(maxsize=4096)(encode)


def similarities(queries: tuple[str, ...], labels: Iterable[str]) -> dict[str, float]:
    """按素材描述去重，取与人物或场景线索最相似的一项。"""
    if not queries or not (encoder := _encoder()):
        return {}
    encode, indexed = encoder
    try:
        vectors = [encode(text) for text in queries]
        return {
            label: max(float(v @ indexed(label)) for v in vectors)
            for label in dict.fromkeys(labels)
            if label
        }
    except Exception as exc:
        _LOG.warning("本地向量计算失败，继续按规则匹配：%s", exc)
        return {}


def best_label(
    queries: tuple[str, ...], labels: Iterable[str], *, margin: float
) -> tuple[str, float]:
    scores = similarities(queries, labels)
    if not scores:
        return "", 0.0
    best = max(scores, key=scores.__getitem__)
    similarity = scores.pop(best)
    # 接近并列时仍按原规则分配，避免一个角色换脸引起其他角色连锁换脸。
    if similarity - max(scores.values(), default=0.0) < margin:
        return "", 0.0
    return best, similarity
