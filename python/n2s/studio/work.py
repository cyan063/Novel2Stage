"""作品配置 ``work.json``（设计文档 6.16.8）。

记录作品级状态，包括用于改编与素材生成的作品简介。``n2s.core`` 与 ``n2s.stages``
不得依赖本模块（由 AST 边界测试约束）。

前向兼容：缺失字段取默认值；未知字段读入后原样写回，不丢失；
文件损坏或版本更高时降级为默认值且不覆盖原文件，直到调用方显式保存。
"""

import tempfile
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from n2s.core.io import atomic_write_json
from n2s.core.stage_adaptation import AdaptationMode
from n2s.core.story_brief import STORY_BRIEF_MAX_CHARS

WORK_FILE_NAME = "work.json"
WORK_SCHEMA_VERSION = 1

Importance = Literal["lead", "key", "support", "extra"]
ChapterState = Literal["none", "queued", "running", "done", "warn", "failed"]
QualityTier = Literal["fast", "balanced", "fine"]


class WorkPrivacy(BaseModel):
    model_config = ConfigDict(extra="allow")

    local_only: bool = False


class WorkBudget(BaseModel):
    model_config = ConfigDict(extra="allow")

    limit: float | None = Field(default=None, ge=0)
    currency: str = "CNY"


class WorkCharacter(BaseModel):
    model_config = ConfigDict(extra="allow")

    importance: Importance = "support"
    height_cm: int | None = Field(default=None, ge=100, le=230)
    voice: str | None = None


class WorkChapter(BaseModel):
    model_config = ConfigDict(extra="allow")

    state: ChapterState = "none"
    cost: float = Field(default=0.0, ge=0)
    cost_incomplete: bool = False
    last_error: str | None = None


class WorkConfig(BaseModel):
    """作品级界面状态。未知字段保留（``extra="allow"``）。"""

    model_config = ConfigDict(extra="allow")

    schema_version: int = WORK_SCHEMA_VERSION
    genre_preset: str | None = None
    story_brief: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=STORY_BRIEF_MAX_CHARS)]
        | None
    ) = None
    quality_tier: QualityTier | None = None
    adaptation_mode: AdaptationMode = "stage_condensed"
    auto_exploration: bool = False
    privacy: WorkPrivacy = Field(default_factory=WorkPrivacy)
    budget: WorkBudget = Field(default_factory=WorkBudget)
    asset_plan: dict[str, Any] = Field(default_factory=dict)
    characters: dict[str, WorkCharacter] = Field(default_factory=dict)
    chapters: dict[str, WorkChapter] = Field(default_factory=dict)
    inbox_dismissed: list[str] = Field(default_factory=list)

    def chapter(self, chapter_id: str) -> WorkChapter:
        return self.chapters.get(chapter_id) or WorkChapter()

    def set_chapter_state(
        self,
        chapter_id: str,
        state: ChapterState,
        *,
        cost: float | None = None,
        error: str | None = None,
    ) -> None:
        cur = self.chapters.get(chapter_id) or WorkChapter()
        cur.state = state
        if cost is not None:
            cur.cost = round(max(0.0, cost), 6)
        cur.last_error = error
        self.chapters[chapter_id] = cur

    def dismiss(self, item_id: str) -> None:
        if item_id and item_id not in self.inbox_dismissed:
            self.inbox_dismissed.append(item_id)

    def restore(self, item_id: str) -> None:
        if item_id in self.inbox_dismissed:
            self.inbox_dismissed.remove(item_id)


def work_path(workspace_dir: Path) -> Path:
    return Path(workspace_dir) / WORK_FILE_NAME


def load_work(workspace_dir: Path) -> WorkConfig:
    """损坏时优先恢复上一次配置，在重新确认前只允许本地处理。"""
    path = work_path(workspace_dir)
    try:
        return WorkConfig.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        if not path.with_suffix(".json.bak").exists():
            return WorkConfig()
    except (OSError, ValueError):
        pass
    try:
        work = WorkConfig.model_validate_json(path.with_suffix(".json.bak").read_bytes())
    except (OSError, ValueError):
        work = WorkConfig()
    work.privacy.local_only = True
    return work


def save_work(workspace_dir: Path, work: WorkConfig) -> None:
    work.schema_version = max(WORK_SCHEMA_VERSION, int(work.schema_version or 0))
    path = work_path(workspace_dir)
    if path.is_file():
        raw = path.read_bytes()
        try:
            previous = WorkConfig.model_validate_json(raw)
        except ValueError:
            with tempfile.NamedTemporaryFile(
                prefix="work.damaged-", suffix=".json", dir=workspace_dir, delete=False
            ) as damaged:
                damaged.write(raw)
        else:
            if previous != work:
                atomic_write_json(path.with_suffix(".json.bak"), previous)
    atomic_write_json(path, work)


def patch_work(workspace_dir: Path, patch: dict[str, Any]) -> WorkConfig:
    """合并更新：对象字段逐键深合并，列表与标量整体替换，``schema_version`` 不可降级。"""
    current = load_work(workspace_dir).model_dump(mode="json")
    merged = _deep_merge(current, {k: v for k, v in patch.items() if k != "schema_version"})
    work = WorkConfig.model_validate(merged)
    save_work(workspace_dir, work)
    return work


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out
