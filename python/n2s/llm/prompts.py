"""Prompt 加载与渲染（设计文档 8 节目录约定）。

每个阶段一个目录：``prompts/<stage>/v<N>/``，包含 ``system.md``、``user.md.j2``、
``schema.json``。版本号进缓存键（通过渲染后的文本间接体现），改 Prompt 就会产生新缓存。
"""

import json
from pathlib import Path

from jinja2 import Environment, StrictUndefined

from n2s.core.style_guide import STYLE_STAGES, StyleGuide, render_style_block
from n2s.llm.models import RenderedPrompt

PROMPTS_ROOT = Path(__file__).resolve().parents[1] / "prompts"
if not PROMPTS_ROOT.is_dir():
    PROMPTS_ROOT = PROMPTS_ROOT.parent.parent / "prompts"
_ACTIVE_PROMPTS_OVERLAY: Path | None = None
_ACTIVE_STYLE_GUIDE: StyleGuide | None = None


class PromptNotFound(FileNotFoundError):
    """指定的阶段或版本不存在。"""


def set_prompts_overlay_dir(overlay_dir: Path | None) -> None:
    """设置工程级本地 Prompt 覆盖目录（优先于内置 ``python/prompts``）。"""
    global _ACTIVE_PROMPTS_OVERLAY
    _ACTIVE_PROMPTS_OVERLAY = overlay_dir


def set_active_style_guide(guide: StyleGuide | None) -> None:
    """设置当前作品的改编风格指引；仅注入 S3/S4/S6，``None`` 表示不使用风格（提示词字节不变）。"""
    global _ACTIVE_STYLE_GUIDE
    _ACTIVE_STYLE_GUIDE = guide


def get_active_style_guide() -> StyleGuide | None:
    return _ACTIVE_STYLE_GUIDE


def load_prompt(
    stage: str,
    version: str = "v1",
    *,
    prompts_dir: Path | None = None,
    **variables: object,
) -> RenderedPrompt:
    """加载并可选渲染 ``system.md`` 与 ``user.md.j2``，优先查找工程级覆盖目录。"""
    candidate_roots = [
        r for r in (prompts_dir, _ACTIVE_PROMPTS_OVERLAY, PROMPTS_ROOT) if r is not None
    ]
    directory = PROMPTS_ROOT / stage / version
    for root in candidate_roots:
        cand = root / stage / version
        if (cand / "system.md").is_file() and (cand / "user.md.j2").is_file():
            directory = cand
            break
    if not directory.is_dir():
        raise PromptNotFound(f"prompt directory not found: {directory}")

    system_path = directory / "system.md"
    user_path = directory / "user.md.j2"
    if not system_path.exists() or not user_path.exists():
        raise PromptNotFound(f"{directory} must contain system.md and user.md.j2")

    raw_user = user_path.read_text(encoding="utf-8")
    schema_path = directory / "schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8")) if schema_path.exists() else None

    if variables:
        environment = Environment(
            undefined=StrictUndefined, autoescape=False, keep_trailing_newline=True
        )
        rendered_user = environment.from_string(raw_user).render(**variables).strip()
    else:
        rendered_user = raw_user.strip()

    style_block = render_style_block(_ACTIVE_STYLE_GUIDE, stage) if stage in STYLE_STAGES else ""
    if style_block:
        raw_user = raw_user.rstrip("\n") + style_block + "\n"
        rendered_user = rendered_user + style_block

    prompt = RenderedPrompt(
        system=system_path.read_text(encoding="utf-8").strip(),
        user=rendered_user,
        schema_name=schema.get("title") if schema else None,
        json_schema=schema,
    )
    prompt._stage = stage
    prompt._user_template = raw_user
    return prompt
