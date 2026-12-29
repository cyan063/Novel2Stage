"""客户端 UI 主题协议 v2：清单模型、校验与 ``extends`` 继承解析（设计文档 6.9.11）。

设计要点：

- **前向兼容**：模型允许未知字段，枚举取值不在模型层强制（仅写入 JSON Schema 供编辑器补全），
  未知取值在 :func:`validate_theme` 中降级为警告，客户端回退默认值。
- **安全项硬拒绝**：路径越界、扩展名不在白名单属于错误，主题不会被加载。
- **纯数据**：本模块不读取网络，仅做文件系统存在性检查，保持 ``n2s.core`` 的零依赖边界。
"""

import re
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from n2s.core.loader import is_safe_relative_posix_path

THEME_SCHEMA_VERSION = 2
UI_API_VERSION = 1
MAX_EXTENDS_DEPTH = 4

THEME_ID_PATTERN = r"^[a-z0-9_]+$"
_THEME_ID_RE = re.compile(THEME_ID_PATTERN)
_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")

SAFE_THEME_ASSET_EXTS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".ttf", ".otf", ".ogg", ".wav", ".mp3"}
)
FONT_EXTS: frozenset[str] = frozenset({".ttf", ".otf"})
ICON_EXTS: frozenset[str] = frozenset({".png"})

COLOR_KEYS: tuple[str, ...] = (
    "bg_primary",
    "bg_panel",
    "bg_elevated",
    "text_primary",
    "text_muted",
    "accent",
    "accent_hover",
    "border",
    "dialogue_bg",
    "success",
    "warning",
    "danger",
    "info",
    "seal",
    "overlay",
    "shadow",
)

DEFAULT_COLORS: dict[str, str] = {
    "bg_primary": "#0D121B",
    "bg_panel": "#151B27",
    "bg_elevated": "#1E2636",
    "text_primary": "#F1F5F9",
    "text_muted": "#94A3B8",
    "accent": "#E6B46A",
    "accent_hover": "#F2CB8E",
    "border": "#34405A",
    "dialogue_bg": "#0B0F17E8",
}

METRIC_RANGES: dict[str, tuple[float, float]] = {
    "corner_radius": (0, 32),
    "ui_scale": (0.8, 1.5),
    "dialogue_opacity": (0.3, 1.0),
    "spacing_unit": (2, 8),
    "border_width": (0, 6),
    "shadow_size": (0, 48),
    "icon_size": (12, 48),
}

LAYOUT_ENUMS: dict[str, tuple[str, ...]] = {
    "name_plate_style": ("side", "attached", "inline", "floating", "none"),
    "dialogue_align": ("left", "center"),
    "choice_layout": ("list", "cards", "bookmarks"),
    "continue_indicator": ("none", "arrow", "dot", "seal"),
    "hud_style": ("dock", "text", "icons"),
    "button_shape": ("rounded", "square", "pill"),
    "border_style": ("none", "thin", "double", "ornate"),
    "panel_texture": ("none", "paper", "glass"),
}
LAYOUT_RANGES: dict[str, tuple[float, float]] = {
    "dialogue_max_width": (640, 2400),
    "typewriter_cps": (0, 240),
    "vignette": (0, 1),
    "grain": (0, 1),
}

MOTION_ENUMS: dict[str, tuple[str, ...]] = {"easing": ("out", "in_out", "linear")}
MOTION_RANGES: dict[str, tuple[float, float]] = {
    "duration_fast": (0, 2),
    "duration_normal": (0, 2),
    "duration_slow": (0, 4),
}

FONT_ROLES: tuple[str, ...] = ("body", "title", "name", "mono")
BUILTIN_FONT_PREFIX = "builtin:"
BUILTIN_FONT_NAMES: frozenset[str] = frozenset({"sans", "serif"})

COMPONENT_PROPS: frozenset[str] = frozenset(
    {
        "bg",
        "border",
        "border_width",
        "radius",
        "shadow",
        "shadow_size",
        "pad_h",
        "pad_v",
        "texture",
        "texture_margin",
        "text",
        "font_size",
        "opacity",
    }
)
COMPONENT_COLOR_PROPS: frozenset[str] = frozenset({"bg", "border", "shadow", "text"})

_PATH_SECTIONS: tuple[str, ...] = ("assets", "icons", "fonts")


def _enum(values: tuple[str, ...]) -> dict[str, Any]:
    return {"enum": list(values)}


def _range(low: float, high: float) -> dict[str, Any]:
    return {"minimum": low, "maximum": high}


class ThemeColors(BaseModel):
    """语义色令牌；缺失项由 ``extends`` 或客户端默认推导。"""

    model_config = ConfigDict(extra="allow")

    bg_primary: str | None = None
    bg_panel: str | None = None
    bg_elevated: str | None = None
    text_primary: str | None = None
    text_muted: str | None = None
    accent: str | None = None
    accent_hover: str | None = None
    border: str | None = None
    dialogue_bg: str | None = None
    success: str | None = None
    warning: str | None = None
    danger: str | None = None
    info: str | None = None
    seal: str | None = Field(default=None, description="印章/朱砂强调色")
    overlay: str | None = Field(default=None, description="模态遮罩色")
    shadow: str | None = None


class ThemeMetrics(BaseModel):
    """度量令牌（像素按 1920×1080 设计分辨率计）。"""

    model_config = ConfigDict(extra="allow")

    corner_radius: float | None = Field(default=None, json_schema_extra=_range(0, 32))
    ui_scale: float | None = Field(default=None, json_schema_extra=_range(0.8, 1.5))
    dialogue_opacity: float | None = Field(default=None, json_schema_extra=_range(0.3, 1.0))
    font_size_base: float | None = None
    font_size_dialogue: float | None = None
    font_size_name: float | None = None
    font_size_hud: float | None = None
    font_size_title: float | None = None
    font_size_choice: float | None = None
    spacing_unit: float | None = Field(default=None, json_schema_extra=_range(2, 8))
    border_width: float | None = Field(default=None, json_schema_extra=_range(0, 6))
    shadow_size: float | None = Field(default=None, json_schema_extra=_range(0, 48))
    icon_size: float | None = Field(default=None, json_schema_extra=_range(12, 48))


class ThemeLayout(BaseModel):
    """形态令牌：决定组件“长什么样”，而不只是“什么颜色”。"""

    model_config = ConfigDict(extra="allow")

    name_plate_style: str | None = Field(
        default=None, json_schema_extra=_enum(LAYOUT_ENUMS["name_plate_style"])
    )
    dialogue_align: str | None = Field(
        default=None, json_schema_extra=_enum(LAYOUT_ENUMS["dialogue_align"])
    )
    dialogue_max_width: float | None = Field(default=None, json_schema_extra=_range(640, 2400))
    choice_layout: str | None = Field(
        default=None, json_schema_extra=_enum(LAYOUT_ENUMS["choice_layout"])
    )
    continue_indicator: str | None = Field(
        default=None, json_schema_extra=_enum(LAYOUT_ENUMS["continue_indicator"])
    )
    hud_style: str | None = Field(default=None, json_schema_extra=_enum(LAYOUT_ENUMS["hud_style"]))
    button_shape: str | None = Field(
        default=None, json_schema_extra=_enum(LAYOUT_ENUMS["button_shape"])
    )
    border_style: str | None = Field(
        default=None, json_schema_extra=_enum(LAYOUT_ENUMS["border_style"])
    )
    panel_texture: str | None = Field(
        default=None, json_schema_extra=_enum(LAYOUT_ENUMS["panel_texture"])
    )
    typewriter_cps: float | None = Field(default=None, json_schema_extra=_range(0, 240))
    vignette: float | None = Field(default=None, json_schema_extra=_range(0, 1))
    grain: float | None = Field(default=None, json_schema_extra=_range(0, 1))


class ThemeMotion(BaseModel):
    """动效令牌（秒）；玩家开启“减弱动效”时客户端一律取 0。"""

    model_config = ConfigDict(extra="allow")

    duration_fast: float | None = Field(default=None, json_schema_extra=_range(0, 2))
    duration_normal: float | None = Field(default=None, json_schema_extra=_range(0, 2))
    duration_slow: float | None = Field(default=None, json_schema_extra=_range(0, 4))
    easing: str | None = Field(default=None, json_schema_extra=_enum(MOTION_ENUMS["easing"]))


class ThemeFonts(BaseModel):
    """角色→字体：``builtin:sans`` / ``builtin:serif`` 或主题目录内 ``.ttf``/``.otf`` 相对路径。"""

    model_config = ConfigDict(extra="allow")

    body: str | None = None
    title: str | None = None
    name: str | None = None
    mono: str | None = None


class ThemeRequires(BaseModel):
    model_config = ConfigDict(extra="allow")

    ui_api: int | None = Field(default=None, description="所需最低 UI API 版本")


class ComponentStyle(BaseModel):
    """样式选择器覆盖属性表，字段全部可选。"""

    model_config = ConfigDict(extra="allow")

    bg: str | None = None
    border: str | None = None
    border_width: float | None = None
    radius: float | None = None
    shadow: str | None = None
    shadow_size: float | None = None
    pad_h: float | None = None
    pad_v: float | None = None
    texture: str | None = Field(default=None, description="``assets`` 中的键名")
    texture_margin: float | None = None
    text: str | None = None
    font_size: float | None = None
    opacity: float | None = None


class ThemeSpec(BaseModel):
    """``plugins/themes/<id>/theme.json`` 清单（协议 v2，兼容 v1）。"""

    model_config = ConfigDict(extra="allow")

    schema_version: int = THEME_SCHEMA_VERSION
    id: str = Field(pattern=THEME_ID_PATTERN)
    name: str
    version: str = "1.0.0"
    author: str = ""
    license: str = Field(default="", description="SPDX 标识，如 CC0-1.0、CC-BY-4.0")
    description: str = ""
    homepage: str = ""
    scope: str = Field(default="both", json_schema_extra=_enum(("both", "studio", "stage")))
    appearance: str | None = Field(default=None, json_schema_extra=_enum(("dark", "light")))
    extends: str | None = Field(default=None, pattern=THEME_ID_PATTERN)
    requires: ThemeRequires = Field(default_factory=ThemeRequires)
    colors: ThemeColors = Field(default_factory=ThemeColors)
    metrics: ThemeMetrics = Field(default_factory=ThemeMetrics)
    layout: ThemeLayout = Field(default_factory=ThemeLayout)
    motion: ThemeMotion = Field(default_factory=ThemeMotion)
    fonts: ThemeFonts = Field(default_factory=ThemeFonts)
    icons: dict[str, str] = Field(default_factory=dict, description="图标名→主题内 PNG 相对路径")
    components: dict[str, ComponentStyle] = Field(
        default_factory=dict, description="样式选择器 ``<component>.<variant>[:<state>]`` 覆盖"
    )
    assets: dict[str, str] = Field(
        default_factory=dict,
        description="九宫格贴图与音效：dialogue_box / name_plate / choice_button / title_button / "
        "title_bg / logo / preview / sfx_*",
    )


class ThemeReport(BaseModel):
    """主题校验结果：``errors`` 非空即拒绝加载，``warnings`` 仅提示。"""

    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def parse_color(value: str) -> tuple[float, float, float, float] | None:
    """解析 ``#RRGGBB`` / ``#RRGGBBAA`` 为 0–1 浮点 RGBA；非法返回 ``None``。"""
    if not isinstance(value, str) or not _COLOR_RE.match(value):
        return None
    raw = value[1:]
    channels = [int(raw[i : i + 2], 16) / 255.0 for i in range(0, len(raw), 2)]
    if len(channels) == 3:
        channels.append(1.0)
    return channels[0], channels[1], channels[2], channels[3]


def _linear(channel: float) -> float:
    return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4


def contrast_ratio(foreground: str, background: str) -> float | None:
    """WCAG 对比度（忽略 alpha）；任一颜色非法返回 ``None``。"""
    fg = parse_color(foreground)
    bg = parse_color(background)
    if fg is None or bg is None:
        return None

    def luminance(rgba: tuple[float, float, float, float]) -> float:
        return 0.2126 * _linear(rgba[0]) + 0.7152 * _linear(rgba[1]) + 0.0722 * _linear(rgba[2])

    high, low = sorted((luminance(fg), luminance(bg)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def theme_asset_refs(spec: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """列出主题引用的全部文件路径，返回 ``(section, key, relative_path)``。

    ``fonts`` 中的 ``builtin:*`` 取值不是文件，会被跳过。
    """
    refs: list[tuple[str, str, str]] = []
    for section in _PATH_SECTIONS:
        table = spec.get(section)
        if not isinstance(table, Mapping):
            continue
        for key, rel in table.items():
            if not isinstance(rel, str) or rel == "":
                continue
            if section == "fonts" and rel.startswith(BUILTIN_FONT_PREFIX):
                continue
            refs.append((section, str(key), rel))
    return refs


def _check_number(
    report: ThemeReport, label: str, value: Any, bounds: tuple[float, float] | None
) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        report.warnings.append(f"{label}: expected a number, got {value!r} (ignored)")
        return
    if bounds is not None and not bounds[0] <= float(value) <= bounds[1]:
        report.warnings.append(
            f"{label}: {value} outside [{bounds[0]}, {bounds[1]}] (will be clamped)"
        )


def _check_ref_path(
    report: ThemeReport,
    label: str,
    rel: Any,
    allowed_exts: frozenset[str],
    base_dir: Path | None,
) -> None:
    if not isinstance(rel, str) or not is_safe_relative_posix_path(rel):
        report.errors.append(f"{label}: unsafe path {rel!r}")
        return
    ext = PurePosixPath(rel).suffix.lower()
    if ext not in allowed_exts:
        report.errors.append(f"{label}: disallowed extension {ext!r} ({rel})")
        return
    if base_dir is not None and not (base_dir / rel).is_file():
        report.errors.append(f"{label}: missing file {rel!r}")


def validate_theme(
    data: Mapping[str, Any],
    base_dir: Path | None = None,
    *,
    known_ids: set[str] | None = None,
) -> ThemeReport:
    """校验主题清单字典。

    安全项（路径、扩展名、缺失文件）写入 ``errors``；其余写入 ``warnings``。
    ``known_ids`` 给出时用于检查 ``extends`` 目标是否存在。
    """
    report = ThemeReport()
    theme_id = data.get("id")
    if not isinstance(theme_id, str) or not _THEME_ID_RE.match(theme_id):
        report.errors.append(f"id: must match {THEME_ID_PATTERN}, got {theme_id!r}")
    if not isinstance(data.get("name"), str) or not data.get("name"):
        report.errors.append("name: required")

    schema_version = data.get("schema_version", 1)
    if not isinstance(schema_version, int) or schema_version > THEME_SCHEMA_VERSION:
        report.warnings.append(
            f"schema_version {schema_version!r} is newer than supported {THEME_SCHEMA_VERSION}"
        )
    requires = data.get("requires")
    if isinstance(requires, Mapping):
        needed = requires.get("ui_api")
        if isinstance(needed, int) and needed > UI_API_VERSION:
            report.warnings.append(
                f"requires.ui_api {needed} > client ui_api {UI_API_VERSION}: "
                "unsupported features fall back to defaults"
            )

    scope = data.get("scope", "both")
    if scope not in ("both", "studio", "stage"):
        report.warnings.append(f"scope: unknown value {scope!r} (treated as 'both')")
    appearance = data.get("appearance")
    if appearance is not None and appearance not in ("dark", "light"):
        report.warnings.append(f"appearance: unknown value {appearance!r} (derived from colors)")

    extends = data.get("extends")
    if extends is not None:
        if not isinstance(extends, str) or not _THEME_ID_RE.match(extends):
            report.errors.append(f"extends: invalid theme id {extends!r}")
        elif extends == theme_id:
            report.errors.append("extends: a theme cannot extend itself")
        elif known_ids is not None and extends not in known_ids:
            report.warnings.append(f"extends: parent theme {extends!r} not found (using defaults)")

    colors = data.get("colors")
    if isinstance(colors, Mapping):
        for key, value in colors.items():
            if parse_color(value) is None:
                report.warnings.append(f"colors.{key}: invalid color {value!r} (ignored)")
            elif key not in COLOR_KEYS:
                report.warnings.append(f"colors.{key}: unknown color token (kept as extension)")

    metrics = data.get("metrics")
    if isinstance(metrics, Mapping):
        for key, value in metrics.items():
            _check_number(report, f"metrics.{key}", value, METRIC_RANGES.get(key))

    layout = data.get("layout")
    if isinstance(layout, Mapping):
        for key, value in layout.items():
            if key in LAYOUT_ENUMS:
                if value not in LAYOUT_ENUMS[key]:
                    report.warnings.append(
                        f"layout.{key}: unknown value {value!r}, expected one of "
                        f"{list(LAYOUT_ENUMS[key])} (using default)"
                    )
            elif key in LAYOUT_RANGES:
                _check_number(report, f"layout.{key}", value, LAYOUT_RANGES[key])
            else:
                report.warnings.append(f"layout.{key}: unknown layout token (ignored)")

    motion = data.get("motion")
    if isinstance(motion, Mapping):
        for key, value in motion.items():
            if key in MOTION_ENUMS:
                if value not in MOTION_ENUMS[key]:
                    report.warnings.append(f"motion.{key}: unknown value {value!r}")
            else:
                _check_number(report, f"motion.{key}", value, MOTION_RANGES.get(key))

    fonts = data.get("fonts")
    if isinstance(fonts, Mapping):
        for role, value in fonts.items():
            label = f"fonts.{role}"
            if role not in FONT_ROLES:
                report.warnings.append(f"{label}: unknown font role (ignored)")
            if isinstance(value, str) and value.startswith(BUILTIN_FONT_PREFIX):
                if value[len(BUILTIN_FONT_PREFIX) :] not in BUILTIN_FONT_NAMES:
                    report.warnings.append(f"{label}: unknown builtin font {value!r}")
            else:
                _check_ref_path(report, label, value, FONT_EXTS, base_dir)

    icons = data.get("icons")
    if isinstance(icons, Mapping):
        for name, rel in icons.items():
            _check_ref_path(report, f"icons.{name}", rel, ICON_EXTS, base_dir)

    assets = data.get("assets")
    asset_keys: set[str] = set()
    if isinstance(assets, Mapping):
        for key, rel in assets.items():
            asset_keys.add(str(key))
            _check_ref_path(report, f"assets.{key}", rel, SAFE_THEME_ASSET_EXTS, base_dir)

    components = data.get("components")
    if isinstance(components, Mapping):
        for selector, props in components.items():
            label = f"components[{selector!r}]"
            if "." not in str(selector) and ":" in str(selector):
                report.warnings.append(f"{label}: selector should be <component>[.variant][:state]")
            if not isinstance(props, Mapping):
                report.warnings.append(f"{label}: expected an object (ignored)")
                continue
            for prop, value in props.items():
                if prop not in COMPONENT_PROPS:
                    report.warnings.append(f"{label}.{prop}: unknown property (ignored)")
                elif prop in COMPONENT_COLOR_PROPS and parse_color(value) is None:
                    report.warnings.append(f"{label}.{prop}: invalid color {value!r} (ignored)")
                elif prop == "texture" and value not in asset_keys and extends is None:
                    report.warnings.append(f"{label}.texture: {value!r} is not in assets")

    has_files = bool(theme_asset_refs(data))
    if has_files and not data.get("license"):
        report.warnings.append("license: themes shipping fonts/textures/audio should declare one")

    if isinstance(colors, Mapping):
        panel = colors.get("bg_panel")
        for key, minimum in (("text_primary", 4.5), ("text_muted", 3.0)):
            ratio = contrast_ratio(colors.get(key, ""), panel or "")
            if ratio is not None and ratio < minimum:
                report.warnings.append(
                    f"colors.{key}: contrast {ratio:.2f}:1 against bg_panel is below {minimum}:1"
                )
    return report


def _merge_section(parent: Mapping[str, Any], child: Mapping[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = dict(parent)
    merged.update(child)
    return merged


def _merge_components(
    parent: Mapping[str, Any], child: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {
        key: dict(value) for key, value in parent.items() if isinstance(value, Mapping)
    }
    for key, value in child.items():
        if isinstance(value, Mapping):
            merged.setdefault(key, {}).update(value)
    return merged


ThemeLookup = Callable[[str], tuple[Mapping[str, Any], Path | None] | None]


def resolve_theme(
    spec: Mapping[str, Any],
    lookup: ThemeLookup,
    base_dir: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """沿 ``extends`` 链合并主题，返回 ``(合并结果, 警告列表)``。

    - 子主题字段覆盖父主题；``components`` 按选择器逐属性合并。
    - 结果中 ``assets``/``icons``/``fonts`` 的相对路径会被改写为**绝对 POSIX 路径**
      （来源目录已知时），保证继承来的文件仍能被定位与打包。
    - 找不到的父主题、循环与超长链只产生警告，结果仍可用（缺失令牌走客户端默认）。
    - 结果中保留 ``extends_chain`` 以便排查。
    """
    warnings: list[str] = []
    chain: list[tuple[Mapping[str, Any], Path | None]] = [(spec, base_dir)]
    seen: set[str] = {str(spec.get("id", ""))}
    cursor: Mapping[str, Any] = spec
    while cursor.get("extends"):
        parent_id = str(cursor["extends"])
        if parent_id in seen:
            warnings.append(f"extends: cycle detected at {parent_id!r}")
            break
        if len(chain) > MAX_EXTENDS_DEPTH:
            warnings.append(f"extends: chain longer than {MAX_EXTENDS_DEPTH}, truncated")
            break
        found = lookup(parent_id)
        if found is None:
            warnings.append(f"extends: parent theme {parent_id!r} not found")
            break
        parent_spec, parent_dir = found
        chain.append((parent_spec, parent_dir))
        seen.add(parent_id)
        cursor = parent_spec

    merged: dict[str, Any] = {}
    for layer, layer_dir in reversed(chain):
        for key, value in layer.items():
            if key in ("colors", "metrics", "layout", "motion", "fonts", "icons", "assets"):
                section = dict(value) if isinstance(value, Mapping) else {}
                if key in _PATH_SECTIONS and layer_dir is not None:
                    for name, rel in list(section.items()):
                        is_file = isinstance(rel, str) and not rel.startswith(BUILTIN_FONT_PREFIX)
                        if is_file and is_safe_relative_posix_path(rel):
                            section[name] = (layer_dir / rel).as_posix()
                current = merged.get(key)
                merged[key] = _merge_section(
                    current if isinstance(current, Mapping) else {}, section
                )
            elif key == "components":
                current = merged.get(key)
                merged[key] = _merge_components(
                    current if isinstance(current, Mapping) else {},
                    value if isinstance(value, Mapping) else {},
                )
            elif key == "requires":
                current = merged.get(key)
                merged[key] = _merge_section(
                    current if isinstance(current, Mapping) else {},
                    value if isinstance(value, Mapping) else {},
                )
            else:
                merged[key] = value
    merged["id"] = spec.get("id", merged.get("id"))
    merged["name"] = spec.get("name", merged.get("name"))
    if len(chain) > 1:
        merged["extends_chain"] = [str(layer.get("id", "")) for layer, _ in chain]
        merged.pop("extends", None)
    return merged, warnings


__all__ = [
    "BUILTIN_FONT_PREFIX",
    "COLOR_KEYS",
    "DEFAULT_COLORS",
    "FONT_ROLES",
    "LAYOUT_ENUMS",
    "LAYOUT_RANGES",
    "MAX_EXTENDS_DEPTH",
    "SAFE_THEME_ASSET_EXTS",
    "THEME_ID_PATTERN",
    "THEME_SCHEMA_VERSION",
    "UI_API_VERSION",
    "ComponentStyle",
    "ThemeColors",
    "ThemeFonts",
    "ThemeLayout",
    "ThemeLookup",
    "ThemeMetrics",
    "ThemeMotion",
    "ThemeReport",
    "ThemeRequires",
    "ThemeSpec",
    "contrast_ratio",
    "parse_color",
    "resolve_theme",
    "theme_asset_refs",
    "validate_theme",
]
