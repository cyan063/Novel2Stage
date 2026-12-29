"""内容包注册表：特效包、改编风格、题材预设（设计文档 6.16.6）。

三类都是**纯数据**，不含脚本，且都用同一种“带 ``kind`` 的 JSON 清单”：

- ``fx``     特效包：沿用 ``plugins/fx/<id>/fx.json``，只能覆盖 ``effects.json`` 词表中的名字；
- ``style``  改编风格：``plugins/styles/<id>/style.json``，只含 S3/S4/S6 的文字偏好；
- ``preset`` 题材预设：引用其他包的 id，可指定配乐偏好与自动编排的特效题材。

校验原则：
- **整体拒绝而不是悄悄清洗**——不合规的包标为 ``valid = false`` 并给出原因，不会被应用；
- 未知字段忽略、缺失字段取默认值（前向兼容）；
- 同 ``kind`` 内 id 唯一，社区包不得覆盖内置包；
- 清单大小、文件数量有上限，路径只接受受控相对路径。
"""

import json
import re
import struct
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any

from n2s.core.loader import is_safe_relative_posix_path
from n2s.core.style_guide import StyleGuideRejected, parse_style_manifest
from n2s.core.vocab import load_vocab

PACK_KINDS: tuple[str, ...] = ("fx", "style", "preset")
REF_KIND_LABELS: dict[str, str] = {"libraries": "素材库", "fx": "特效包", "style": "改编风格"}
MAX_MANIFEST_BYTES = 256 * 1024
MAX_PRESET_REFS = 24
PARTICLE_KEYS: dict[str, tuple[type, ...]] = {
    "amount": (int, float),
    "lifetime": (int, float),
    "direction": (list,),
    "spread": (int, float),
    "gravity": (list,),
    "velocity": (list,),
    "scale": (list,),
    "color": (str,),
}
PARTICLE_RANGES: dict[str, tuple[float, float]] = {
    "amount": (1, 400),
    "lifetime": (0.2, 12.0),
    "spread": (0.0, 360.0),
}
SAFE_PACK_ASSET_EXTS: frozenset[str] = frozenset({".png", ".webp", ".ogg", ".wav"})
MAX_FLIPBOOK_BYTES = 4 * 1024 * 1024
BUILTIN_CLOUD_MOODS = Path(__file__).resolve().parents[1] / "player" / "static" / "cloud_moods.json"


@dataclass
class PackReport:
    """单个内容包的校验结果。"""

    kind: str
    id: str
    name: str = ""
    version: str = "1.0.0"
    author: str = ""
    license: str = ""
    builtin: bool = False
    valid: bool = True
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    dir: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "id": self.id,
            "name": self.name or self.id,
            "version": self.version,
            "author": self.author,
            "license": self.license,
            "builtin": self.builtin,
            "valid": self.valid,
            "errors": self.errors,
            "warnings": self.warnings,
            "dir": self.dir,
            "has_script": False,
            **self.detail,
        }


def _read_manifest(path: Path) -> dict[str, Any] | None:
    try:
        if path.stat().st_size > MAX_MANIFEST_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _base(kind: str, raw: dict[str, Any], folder: Path, builtin: bool) -> PackReport:
    return PackReport(
        kind=kind,
        id=str(raw.get("id", folder.name)),
        name=str(raw.get("name", ""))[:60],
        version=str(raw.get("version", "1.0.0"))[:24],
        author=str(raw.get("author", ""))[:60],
        license=str(raw.get("license", ""))[:64],
        builtin=builtin,
        dir=str(folder.resolve()),
    )


def effect_names() -> set[str]:
    try:
        return set(load_vocab().effects)
    except Exception:
        return set()


def validate_particle_preset(name: str, spec: Any) -> list[str]:
    """粒子预设：只接受已知键、合理类型与范围；未知键忽略（前向兼容）。"""
    if not isinstance(spec, dict):
        return [f"{name}: 粒子参数必须是对象"]
    errs: list[str] = []
    for key, types in PARTICLE_KEYS.items():
        if key not in spec:
            continue
        val = spec[key]
        if isinstance(val, bool) or not isinstance(val, types):
            errs.append(f"{name}.{key}: 类型不正确")
            continue
        if key in PARTICLE_RANGES and isinstance(val, (int, float)):
            lo, hi = PARTICLE_RANGES[key]
            if not (lo <= float(val) <= hi):
                errs.append(f"{name}.{key}: 超出范围 [{lo}, {hi}]")
        if key in ("direction", "gravity", "velocity", "scale"):
            if len(val) != 2 or not all(
                isinstance(x, (int, float)) and not isinstance(x, bool) for x in val
            ):
                errs.append(f"{name}.{key}: 需要两个数字")
    return errs


def _flipbook_problem(spec: Any, folder: Path) -> str | None:
    if not isinstance(spec, dict):
        return "逐帧特效必须是对象"
    rel = spec.get("file")
    if (
        not isinstance(rel, str)
        or not is_safe_relative_posix_path(rel)
        or Path(rel).suffix.lower() != ".png"
    ):
        return "file 必须是包内相对 PNG 路径"
    for key, lo, hi in (("frames", 1, 32), ("fps", 1, 40), ("height", 0.05, 0.8)):
        val = spec.get(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not lo <= val <= hi:
            return f"{key} 必须在 [{lo}, {hi}] 之间"
    if not isinstance(spec["frames"], int):
        return "frames 必须是整数"
    if spec.get("anchor") not in ("stage", "body", "feet"):
        return "anchor 必须是 stage、body 或 feet"
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?", str(spec.get("color", "#FFFFFF"))):
        return "color 必须为十六进制 RGB/RGBA"
    try:
        image = (folder / rel).resolve()
        if not image.is_relative_to(folder.resolve()) or image.stat().st_size > MAX_FLIPBOOK_BYTES:
            return "逐帧贴图超出包目录或 4 MiB 大小上限"
        with image.open("rb") as stream:
            header = stream.read(24)
    except (OSError, RuntimeError):
        return f"无法读取 PNG {rel!r}"
    if len(header) != 24 or header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        return "file 不是 PNG"
    width, height = struct.unpack(">II", header[16:24])
    if (
        width < spec["frames"]
        or width % spec["frames"]
        or not 0 < height <= 2048
        or width * height > 8 * 1024 * 1024
    ):
        return "PNG 必须是可按 frames 等分的单行横条，且像素数受限"
    return None


def validate_fx_pack(raw: dict[str, Any], folder: Path, builtin: bool) -> PackReport:
    rep = _base("fx", raw, folder, builtin)
    vocab = effect_names()
    presets = raw.get("particle_presets", {})
    masks = raw.get("transition_masks", {})
    flipbooks = raw.get("flipbooks", {})
    if not all(isinstance(table, dict) for table in (presets, masks, flipbooks)):
        rep.valid = False
        rep.errors.append("particle_presets、transition_masks、flipbooks 必须是对象")
        return rep
    covered: list[str] = []
    ignored: list[str] = []
    for name, spec in presets.items():
        if vocab and str(name) not in vocab:
            ignored.append(str(name))
            continue
        problems = validate_particle_preset(str(name), spec)
        if problems:
            rep.errors.extend(problems)
        else:
            covered.append(str(name))
    for key, rel in masks.items():
        if not is_safe_relative_posix_path(str(rel)):
            rep.errors.append(f"{key}: 不安全的路径 {rel!r}")
        elif Path(str(rel)).suffix.lower() not in SAFE_PACK_ASSET_EXTS:
            rep.errors.append(f"{key}: 不允许的文件类型")
        elif not (folder / str(rel)).resolve().is_relative_to(folder.resolve()):
            rep.errors.append(f"{key}: 文件超出包目录")
        elif not (folder / str(rel)).is_file():
            rep.errors.append(f"{key}: 文件不存在 {rel!r}")
    covered_flipbooks: list[str] = []
    instant_names = {
        name for name, definition in load_vocab().effects.items() if definition.kind == "instant"
    }
    for name, spec in flipbooks.items():
        if name not in instant_names:
            ignored.append(name)
            continue
        problem = _flipbook_problem(spec, folder)
        if problem:
            rep.errors.append(f"{name}: {problem}")
        else:
            covered_flipbooks.append(name)
    if ignored:
        rep.warnings.append("以下名字不在特效词表中，已忽略：" + "、".join(sorted(ignored)))
    if not covered and not covered_flipbooks and not masks and not rep.errors:
        rep.warnings.append("特效包没有覆盖任何词表内的特效")
    rep.valid = not rep.errors
    rep.detail = {
        "covers": sorted(set(covered) | set(covered_flipbooks)),
        "flipbooks": sorted(covered_flipbooks),
        "ignored": sorted(ignored),
        "transition_masks": sorted(str(k) for k in masks),
    }
    if rep.valid:
        rep.detail["preview"] = {
            "particles": {
                k: {p: v for p, v in presets[k].items() if p in PARTICLE_KEYS} for k in covered
            },
            "flipbooks": {
                k: {
                    p: v
                    for p, v in flipbooks[k].items()
                    if p in ("file", "frames", "fps", "height", "anchor", "color")
                }
                for k in covered_flipbooks
            },
            "masks": masks,
        }
    return rep


def validate_style_pack(raw: dict[str, Any], folder: Path, builtin: bool) -> PackReport:
    rep = _base("style", raw, folder, builtin)
    try:
        guide = parse_style_manifest(raw)
    except StyleGuideRejected as exc:
        rep.valid = False
        rep.errors.append(str(exc))
        return rep
    rep.detail = {
        "stages": sorted(guide.guides),
        "preview": {k: v[:80] for k, v in guide.guides.items()},
    }
    return rep


def plan_preferences(raw: dict[str, Any]) -> dict[str, str]:
    preferences = {}
    for key, label, limit in (
        ("visual_style", "美术风格", 1200),
        ("music_preference", "配乐偏好", 120),
    ):
        if key in raw:
            value = raw[key]
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f"{label}应为不超过 {limit} 字的文本")
            preferences[key] = value.strip()
    if "fx_genre" in raw:
        genre = raw["fx_genre"]
        if not isinstance(genre, str) or (genre and genre not in load_vocab().effect_genres()):
            raise ValueError("请选择有效的特效题材")
        preferences["fx_genre"] = genre
    return preferences


def validate_preset_pack(
    raw: dict[str, Any], folder: Path, builtin: bool, *, known: dict[str, set[str]]
) -> PackReport:
    """引用不到的包只给警告，不让预设整体失效。"""
    rep = _base("preset", raw, folder, builtin)
    refs: dict[str, list[str]] = {"libraries": [], "fx": [], "style": []}
    missing: list[str] = []
    skipped: list[str] = []
    settings: dict[str, Any] = {}
    total = 0
    for key, kind in (("libraries", "libraries"), ("fx", "fx"), ("style", "style")):
        val = raw.get(key, [] if key != "style" else None)
        items = [val] if isinstance(val, str) else (val if isinstance(val, list) else [])
        for item in items:
            sid = str(item).strip()
            if not sid:
                continue
            total += 1
            if total > MAX_PRESET_REFS:
                rep.errors.append(f"引用过多（上限 {MAX_PRESET_REFS}）")
                break
            refs[kind].append(sid)
            if sid in known.get(kind, set()):
                if kind == "style":
                    settings.setdefault("style", sid)
                else:
                    settings.setdefault(kind, []).append(sid)
            else:
                missing.append(sid)
                label = REF_KIND_LABELS.get(kind, kind)
                skipped.append(f"{label} {sid}")
                rep.warnings.append(f"{label}“{sid}”当前不可用，应用时将跳过")
    if refs["style"] and len(refs["style"]) > 1:
        rep.warnings.append("一个预设只应指定一个改编风格，多余的将被忽略")
    try:
        settings.update(plan_preferences(raw))
    except ValueError as exc:
        rep.errors.append(str(exc))
    if total == 0 and not settings and not rep.errors:
        rep.warnings.append("预设没有引用任何内容")
    rep.valid = not rep.errors
    rep.detail = {
        "refs": refs,
        "settings": settings,
        "skipped": skipped,
        "missing_refs": missing,
        "description": str(raw.get("description", ""))[:200],
    }
    return rep


class ContentPackRegistry:
    """扫描 ``plugins/{fx,styles,presets}``；``<plugins>/..`` 下的 ``mods`` 不在此处理。"""

    def __init__(self, plugins_dir: Path | None) -> None:
        self.plugins_dir = Path(plugins_dir) if plugins_dir else None

    def _scan_dir(self, sub: str, manifest: str) -> list[tuple[Path, dict[str, Any] | None]]:
        if self.plugins_dir is None:
            return []
        root = self.plugins_dir / sub
        if not root.is_dir():
            return []
        out: list[tuple[Path, dict[str, Any] | None]] = []
        for folder in sorted(
            p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")
        ):
            f = folder / manifest
            safe = folder.resolve().parent == root.resolve() and not f.is_symlink()
            out.append((folder, _read_manifest(f) if safe and f.is_file() else None))
        return out

    def scan(
        self, installed_library_ids: set[str] | None = None
    ) -> dict[str, list[dict[str, Any]]]:
        effects = load_vocab().effects
        stage = PackReport(
            "fx", "n2s_stage_fx", "通用舞台特效库", author="Novel2Stage", builtin=True
        )
        stage.detail = {
            "playback_only": True,
            "covers": list(effects),
            "description": f"内置 {len(effects)} 种特效。可在「演出」中为片段插入特效。",
        }
        fx_reports = {stage.id: stage}
        builtin = _read_manifest(BUILTIN_CLOUD_MOODS)
        if builtin is not None:
            rep = _base("fx", builtin, BUILTIN_CLOUD_MOODS.parent, builtin=True)
            rep.detail = {"playback_only": True, "description": builtin["description"]}
            fx_reports[rep.id] = rep
        for folder, raw in self._scan_dir("fx", "fx.json"):
            if raw is None:
                fx_reports.setdefault(
                    folder.name,
                    PackReport(
                        "fx",
                        folder.name,
                        valid=False,
                        errors=["fx.json 缺失或无法解析"],
                        dir=str(folder),
                    ),
                )
                continue
            rep = validate_fx_pack(raw, folder, builtin=False)
            fx_reports.setdefault(rep.id, rep)
        style_reports: dict[str, PackReport] = {}
        for folder, raw in self._scan_dir("styles", "style.json"):
            if raw is None:
                style_reports[folder.name] = PackReport(
                    "style",
                    folder.name,
                    valid=False,
                    errors=["style.json 缺失或无法解析"],
                    dir=str(folder),
                )
                continue
            rep = validate_style_pack(raw, folder, builtin=False)
            style_reports.setdefault(rep.id, rep)
        known = {
            "libraries": set(installed_library_ids or set()),
            "fx": {
                i for i, r in fx_reports.items() if r.valid and not r.detail.get("playback_only")
            },
            "style": {i for i, r in style_reports.items() if r.valid},
        }
        preset_reports: dict[str, PackReport] = {}
        for folder, raw in self._scan_dir("presets", "preset.json"):
            if raw is None:
                preset_reports[folder.name] = PackReport(
                    "preset",
                    folder.name,
                    valid=False,
                    errors=["preset.json 缺失或无法解析"],
                    dir=str(folder),
                )
                continue
            rep = validate_preset_pack(raw, folder, builtin=False, known=known)
            preset_reports.setdefault(rep.id, rep)
        return {
            "fx": [r.to_dict() for r in fx_reports.values()],
            "style": [r.to_dict() for r in style_reports.values()],
            "preset": [r.to_dict() for r in preset_reports.values()],
        }

    def style_manifest(self, style_id: str) -> dict[str, Any] | None:
        """按 id 取已通过校验的风格清单原文；找不到或不合规返回 None。"""
        for folder, raw in self._scan_dir("styles", "style.json"):
            if raw is not None and str(raw.get("id", folder.name)) == style_id:
                rep = validate_style_pack(raw, folder, builtin=False)
                return raw if rep.valid else None
        return None

    def fx_presets(self, fx_id: str) -> dict[str, Any]:
        """按 id 取已通过校验、且限定在词表内的粒子预设。"""
        for folder, raw in self._scan_dir("fx", "fx.json"):
            if raw is not None and str(raw.get("id", folder.name)) == fx_id:
                rep = validate_fx_pack(raw, folder, builtin=False)
                if not rep.valid:
                    return {}
                covered = set(rep.detail.get("covers", []))
                return {k: v for k, v in raw.get("particle_presets", {}).items() if k in covered}
        return {}

    def bundle_flipbooks(
        self, fx_ids: list[str], package_dir: Path, used: set[str] | None = None
    ) -> dict[str, Any]:
        """按作品选包顺序打包 PNG 横条，后选的包覆盖同名特效。"""
        installed = {}
        for folder, raw in self._scan_dir("fx", "fx.json"):
            if raw is not None:
                installed.setdefault(str(raw.get("id", folder.name)), (folder, raw))
        selected = {}
        for fx_id in fx_ids:
            if fx_id not in installed:
                continue
            folder, raw = installed[fx_id]
            report = validate_fx_pack(raw, folder, builtin=False)
            if report.valid:
                license_id = raw.get("license")
                for name in report.detail["flipbooks"]:
                    if used is not None and name not in used:
                        continue
                    spec = dict(
                        raw["flipbooks"][name],
                        license=license_id if isinstance(license_id, str) else "",
                    )
                    selected[name] = (folder / spec["file"], spec)
        bundled = {}
        for name, (png, spec) in selected.items():
            data = png.read_bytes()
            rel = f"assets/fx/{sha256(data).hexdigest()}.png"
            dst = package_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            bundled[name] = {**spec, "file": rel}
        return bundled
