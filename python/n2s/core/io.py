"""确定性 JSON 序列化与原子文件写入工具（设计文档 6.1 节）。

所有持久化 JSON 统一为：键排序、UTF-8（``ensure_ascii=False``）、缩进 2、末尾 ``\n`` 换行，
保证构建产物字节级可复现且易于 Git diff。
"""

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from n2s.core.ids import sha256_text


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def compact_path_name(name: str, max_length: int) -> str:
    """保留较短的文件名；截短时用原名的哈希区分相同前缀。"""
    if len(name) <= max_length:
        return name
    digest = sha256_text(name)[:10]
    return f"{name[: max_length - len(digest) - 1]}-{digest}"


def to_jsonable(obj: BaseModel | dict[str, Any] | list[Any]) -> Any:
    """将 Pydantic 模型或容器转为可 JSON 序列化的基础结构。"""
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json", by_alias=True)
    return obj


def dump_canonical_json(obj: BaseModel | dict[str, Any] | list[Any]) -> str:
    """生成键排序、缩进 2、末尾带 ``\n`` 的规范化 JSON 文本。"""
    data = to_jsonable(obj)
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def atomic_write_json(path: Path, obj: BaseModel | dict[str, Any] | list[Any]) -> None:
    """原子写入 JSON 文件：先写同目录临时文件并刷盘，再通过 ``os.replace`` 替换目标。"""
    atomic_write_text(path, dump_canonical_json(obj))


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".n2s-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        rename_with_retry(tmp_path, path, replace=True)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def rename_with_retry(source: Path, target: Path, *, replace: bool = False) -> None:
    # A Windows reader may briefly retain a handle to a file inside the directory.
    move = os.replace if replace else os.rename
    for attempt in range(5):
        try:
            move(source, target)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 4:
                raise
            time.sleep(0.02 * 2**attempt)
