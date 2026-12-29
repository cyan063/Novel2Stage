"""JSON Schema 导出与一致性校验（设计文档 6.1、6.11、8 节）。

通过 ``export_schemas()`` 将核心模型导出到 ``spec/schema/``，并通过 ``check_schemas()``
校验仓库中的 Schema 文件与代码模型是否逐字节一致（供 ``n2s schema check`` 与 CI 使用）。
"""

from pathlib import Path
from typing import Any

from pydantic import BaseModel

from n2s.core.io import dump_canonical_json
from n2s.core.models import (
    AssetsFile,
    ChaptersFile,
    CharactersFile,
    GenerationRunsFile,
    LicensesFile,
    LocationsFile,
    Manifest,
    OverridesFile,
    Scene,
    SourcesFile,
)
from n2s.core.models_internal import (
    SceneAnnotationsDocument,
    SceneDirectionDocument,
    SourceDocument,
)
from n2s.core.theme import ThemeSpec

SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"
SCHEMA_ID_BASE = "https://novel2stage.org/spec/0.1.0/schema"

PUBLIC_SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "manifest.schema.json": Manifest,
    "characters.schema.json": CharactersFile,
    "locations.schema.json": LocationsFile,
    "chapters.schema.json": ChaptersFile,
    "scene.schema.json": Scene,
    "assets.schema.json": AssetsFile,
    "sources.schema.json": SourcesFile,
    "generation-runs.schema.json": GenerationRunsFile,
    "licenses.schema.json": LicensesFile,
    "overrides.schema.json": OverridesFile,
    "theme.schema.json": ThemeSpec,
}

INTERNAL_SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "internal/scene-direction.schema.json": SceneDirectionDocument,
    "internal/scene-annotations.schema.json": SceneAnnotationsDocument,
    "internal/source-document.schema.json": SourceDocument,
}


def default_schema_dir() -> Path:
    """定位仓库根目录下的 ``spec/schema``。"""
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "spec" / "schema"
        if candidate.is_dir() or (parent / "spec").is_dir():
            return candidate
    raise FileNotFoundError("Cannot locate spec/schema directory")


def build_model_schema(rel_path: str, model: type[BaseModel]) -> dict[str, Any]:
    """为指定 Pydantic 模型生成带 ``$schema`` 与 ``$id`` 的 JSON Schema 字典。"""
    raw = model.model_json_schema(by_alias=True)
    return {
        "$schema": SCHEMA_DRAFT,
        "$id": f"{SCHEMA_ID_BASE}/{rel_path}",
        **raw,
    }


def all_schema_targets() -> dict[str, type[BaseModel]]:
    return {**PUBLIC_SCHEMA_MODELS, **INTERNAL_SCHEMA_MODELS}


def export_schemas(schema_dir: Path | None = None) -> list[Path]:
    """将所有公共与内部 JSON Schema 写入 ``spec/schema/``。"""
    target_dir = schema_dir or default_schema_dir()
    written: list[Path] = []
    for rel_path, model in sorted(all_schema_targets().items()):
        out_path = target_dir / rel_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        schema_dict = build_model_schema(rel_path, model)
        out_path.write_text(dump_canonical_json(schema_dict), encoding="utf-8", newline="\n")
        written.append(out_path)
    return written


def check_schemas(schema_dir: Path | None = None) -> list[str]:
    """检查 ``spec/schema/`` 下的文件是否与当前模型定义完全一致。返回差异说明列表。"""
    target_dir = schema_dir or default_schema_dir()
    diffs: list[str] = []
    for rel_path, model in sorted(all_schema_targets().items()):
        file_path = target_dir / rel_path
        if not file_path.is_file():
            diffs.append(f"missing schema file: {rel_path}")
            continue
        expected = dump_canonical_json(build_model_schema(rel_path, model))
        actual = file_path.read_text(encoding="utf-8")
        if actual != expected:
            diffs.append(f"schema out of sync: {rel_path}")
    return diffs
