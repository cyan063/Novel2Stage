"""Reports and reference indexes shared by package checks."""

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from n2s.core.models import (
    CharacterSpec,
    Scene,
)
from n2s.core.vocab import Vocab


class ValidationIssue(BaseModel):
    """验证器产出的单条结构化问题。"""

    level: Literal["error", "warning", "info"]
    code: str
    file: str
    pointer: str
    message: str
    hint: str | None = None


class EffectFallback(BaseModel):
    """目标运行时的特效降级记录。"""

    scene_id: str
    block_id: str
    requested: str
    resolved: str | None
    reason: str


class ValidationReport(BaseModel):
    """故事包验证报告。无 error 时 ``ok == True``。"""

    ok: bool
    issues: list[ValidationIssue] = Field(default_factory=list)
    fallbacks: list[EffectFallback] = Field(default_factory=list)

    def add_issue(
        self,
        level: Literal["error", "warning", "info"],
        code: str,
        file: str,
        pointer: str,
        message: str,
        hint: str | None = None,
    ) -> None:
        self.issues.append(
            ValidationIssue(
                level=level,
                code=code,
                file=file,
                pointer=pointer,
                message=message,
                hint=hint,
            )
        )


@dataclass
class PackageIndex:
    characters: dict[str, CharacterSpec]
    locations: set[str]
    chapters: set[str]
    assets: set[str]
    scenes: set[str]
    blocks: set[str] = field(default_factory=set)


@dataclass
class ValidationContext:
    report: ValidationReport
    refs: PackageIndex
    vocab: Vocab
    embedded_text: str | None
    source_length: int | None
    runtime_effects: set[str]
    target_runtime: str
    condition_vars: set[str]


@dataclass
class SceneChecks:
    context: ValidationContext
    scene: Scene
    scene_id: str
    file: str
    instant_effect_indices: list[int] = field(default_factory=list)
    last_effect_index: dict[str, int] = field(default_factory=dict)
    persistent_counts: dict[str, int] = field(default_factory=dict)
    active_persistent: set[str] = field(default_factory=set)
