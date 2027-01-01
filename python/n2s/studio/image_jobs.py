"""素材生成任务（设计文档 6.16.3）：定妆照候选、补缺口、生成选中项。

职责：把“要生成哪些素材”（来自需求清单）交给 ``ImageBackend``，并把结果落成
“生成素材库”（工程内 ``generated/`` 目录 + ``library.json``），再由现有 ``local_library``
解析器在下一次构建时按需求命中——因此生成产物与手工导入的素材走同一条解析与许可证路径，
``pin``、``set_asset``、表情回退链、``sprite_metrics`` 全部沿用，不新增第二套解析逻辑。

约定：
- 生成目录 ``<workspace>/generated/``，文件名遵循 ``ch/<角色>/<变体_>表情.png`` 约定；
- ``library.json`` 的每条记录带 ``generator``（模型、工作流哈希、种子）与作者声明的许可证；
  作者未声明模型许可证时，许可证记为 ``unknown`` 且 ``confirmed_by_user=false``，
  ``--public`` 门禁会据此拦截；
- 已存在且被锁定的素材不会被覆盖；覆盖前旧文件移入 ``generated/.history/`` 以便回退。
"""

import concurrent.futures
import hashlib
import json
import shutil
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Lock
from typing import Any, TypeVar
from uuid import uuid4

from n2s.core.expression_fallback import EXPRESSION_FALLBACK_CHAIN
from n2s.core.io import atomic_write_json, file_sha256
from n2s.core.story_brief import story_brief_context
from n2s.studio.image_gen import (
    HttpImageBackend,
    ImageBackend,
    ImageGenError,
    ImageRequest,
    ImageResult,
    normalize_portrait_framing,
    png_size,
    prepare_candidate_matte,
)
from n2s.studio.matting import SLATE_BACKDROP_HEX, infer_character_height_cm
from n2s.studio.portrait_framing import (
    FaceEdit,
    FramingMarks,
    calibrate_portrait,
    composition_guide,
)

GENERATED_DIR = "generated"
HISTORY_DIR = ".history"
CANDIDATE_DIR = "candidates"
CANDIDATE_COUNT = 4
_candidate_lock = Lock()
_generated_lock = Lock()
REFERENCE_REQUIRED = "请先为当前造型选定定妆照，再搜索或生成表情差分"
REFERENCE_CHANGED = "定妆照已更换，请基于当前定妆照重新生成"
_PORTRAIT_NEGATIVE = (
    "lowres, blurry, extra limbs, text, watermark, signature, frame, border, "
    "chest-only crop, bust-up crop, waist-only crop, feet, shoes, full length, passport photo, "
    "stiff T-pose, {rendering}"
    "cluttered background, cast shadow, gradient backdrop, multiple people, cropped head"
)
FRAMING_NEGATIVE = _PORTRAIT_NEGATIVE.format(rendering="")
DEFAULT_NEGATIVE = _PORTRAIT_NEGATIVE.format(
    rendering="realistic nostrils, heavy nose bridge shadow, muddy orange cheek contour, "
    "western comic cross-hatching, dirty facial lines, glossy 3d plastic skin, airbrushed doll, "
)
DEFAULT_STYLE_LOCK = (
    "Official commercial 2D visual novel standing character sprite (tachie), high-end East Asian "
    "2D game illustration. Standardized 70mm KNEES-UP 3/4 standing shot showing the character from "
    "head down to just above the knees (clearly depicting full head, torso, waist, hips, and "
    "upper-to-mid thighs of their lower garment; NEVER crop at chest or waist, NEVER show feet, "
    "leave ~15% clean space above head). Proportional 7-head anatomy, "
    "crisp refined variable-weight "
    "dark ink lineart, minimalist clean luminous facial planes with only a tiny delicate dot nose "
    "shadow (NO realistic nostrils, NO muddy cheek contour, NO cross-hatching on skin), muted "
    "sophisticated color palette, natural expressive asymmetric body attitude (hands low near hip "
    "or side, never blocking face)"
)
PORTRAIT_BACKDROP = (
    "Isolate this single opaque character for compositing. Use story context only for the "
    "character design. No scenery, floor, props in the background, shadows or gradients. "
    "Keep the background transparent if supported, otherwise fill the entire background with "
    f"one flat solid color ({SLATE_BACKDROP_HEX}). Keep the character distinct from this color."
)
STYLE_REFERENCE_GUIDE = (
    " Use the supplied image as a style reference for linework, palette and rendering. "
    "Match its contour weight and shading. If it depicts a person, match the degree of "
    "facial stylization and the way eyes, nose and mouth are drawn. "
    "Create the described character and outfit with the requested framing and backdrop. "
    "Do not copy the reference subject's identity, features, pose or clothing."
)
REFERENCE_FRAMING_LOCK = (
    "preserve the reference image's exact framing, knees-up crop, camera angle, character scale, "
    "screen position{rendering}. Keep the exact margins and crop. "
    "Return the complete single portrait, with no text or panels"
)
EXPRESSION_ACTION_PHRASES: dict[str, str] = {
    "neutral": (
        "remain poised with a calm composed gaze, relaxed eyebrows, and natural "
        "closed lips, keeping both hands in their relaxed standing position"
    ),
    "happy": (
        "lift the mouth corners into a warm smile, slightly part the lips and gently "
        "lift the lower eyelids with the cheeks"
    ),
    "affection": "soften the gaze with a small, fond smile and relaxed eyebrows",
    "proud": ("show a confident spirited smirk with one eyebrow subtly arched and triumphant eyes"),
    "angry": ("draw both eyebrows inward and down, narrow the eyelids and press the lips together"),
    "sad": ("lower the gaze with raised inner eyebrows, glistening eyes and downturned lips"),
    "bitter": (
        "show a wry bitter smile with furrowed inner eyebrows and a faint forced curve of the lips"
    ),
    "gloomy": ("cast a heavy weary gaze with half-lidded eyes and a tight sighing mouth line"),
    "hurt": ("wince with one eye slightly squinted, furrowed brows and tightly pressed lips"),
    "surprised": ("raise both eyebrows, widen both eyes and part the lips into a small rounded O"),
    "afraid": ("show widened fearful eyes, tense raised brows and a cold sweat drop on the temple"),
    "awkward": (
        "avert the gaze slightly with a forced smile, uneasy brows and a sweat drop on the cheek"
    ),
    "shy": ("lower the eyelashes, blush softly on both cheeks and press the lips shyly"),
    "thinking": (
        "narrow the eyes in contemplation with a slightly upward gaze and relaxed closed lips"
    ),
    "doubt": ("squint skeptically with one eyebrow raised and a questioning side glance"),
    "serious": ("fix a solemn gaze forward with firm eyebrows and a straight mouth line"),
}
EXPRESSION_DESCRIPTIONS_ZH = {
    "neutral": "目光平静，眉眼放松，嘴唇自然闭合。",
    "happy": "嘴角上扬，双唇微张，脸颊微抬，露出温和的笑容。",
    "affection": "目光温柔，眉头放松，嘴角带着含蓄的笑意。",
    "proud": "一侧眉梢稍抬，嘴角带着得意的笑，眼神自信。",
    "angry": "双眉向内压低，眼睛微眯，双唇紧抿。",
    "sad": "目光低垂，眉头内侧抬起，眼眶含泪，嘴角下垂。",
    "bitter": "眉头微蹙，嘴角勉强牵起一丝苦笑。",
    "gloomy": "眼睑半垂，眼神沉郁疲惫，嘴唇轻抿。",
    "hurt": "一只眼因疼痛微眯，眉头紧皱，双唇紧抿。",
    "surprised": "双眉抬高，眼睛睁圆，嘴唇微张成圆形。",
    "afraid": "双眼惊恐睁大，眉毛紧张地扬起，太阳穴渗出冷汗。",
    "awkward": "视线略微移开，眉眼透着不安，嘴角挤出勉强的笑，脸颊有一滴汗。",
    "shy": "睫毛低垂，脸颊微红，双唇轻抿。",
    "thinking": "眼睛微眯，视线略微上移，双唇放松闭合。",
    "doubt": "一边眉毛抬起，眯眼侧视，露出怀疑的神情。",
    "serious": "目光肃然直视，眉眼坚定，双唇抿成一线。",
}

# Exact defaults that the older inspector could have saved as custom text.
_LEGACY_EXPRESSION_ACTION_PHRASES = {
    "happy": (
        "smile warmly with gentle curved crescent eyes, slightly raised eyebrows, and a "
        "bright genuine smile, keeping both hands relaxed within the frame"
    ),
    "proud": (
        "show a confident spirited smirk, slightly raised chin, one eyebrow subtly arched, "
        "and triumphant eyes, keeping posture steady within the frame"
    ),
    "angry": (
        "furrow both eyebrows deeply, glare with sharp piercing eyes, and clench the jaw with "
        "a tense stern mouth, keeping shoulders and hands within the original frame"
    ),
    "sad": (
        "lower the gaze with drooping inner eyebrows, glistening sorrowful eyes, and slightly "
        "trembling downturned lips, keeping hands still at the sides"
    ),
    "bitter": (
        "show a wry self-deprecating bitter smile with furrowed inner eyebrows, helpless "
        "melancholic eyes, and a faint forced curve of the lips, keeping both hands in their "
        "original position"
    ),
    "gloomy": (
        "cast a heavy weary gaze with half-lidded eyes, darkened upper face mood, and a tight "
        "sighing mouth line, keeping posture unchanged"
    ),
    "hurt": (
        "wince in pain with one eye slightly squinted, furrowed brows, and tightly pressed "
        "lips enduring pain, keeping the torso within the original frame"
    ),
    "surprised": (
        "widen both eyes in sudden shock with contracted pupils, raised eyebrows, and a "
        "slightly parted mouth, keeping hands within the original frame"
    ),
    "afraid": (
        "show widened fearful eyes with trembling pupils, tense raised brows, a pale "
        "expression, and a cold sweat drop on the temple, keeping posture within the frame"
    ),
    "awkward": (
        "avert the gaze slightly to the side with a stiff forced smile, raised uneasy "
        "eyebrows, and a small sweat drop on the cheek, keeping hands still"
    ),
    "shy": (
        "look down bashfully with soft blush on both cheeks, lowered eyelashes, and shyly "
        "pressed lips, keeping hands close to the body"
    ),
    "thinking": (
        "narrow the eyes in deep contemplation, looking slightly upward with a focused "
        "thoughtful mouth and one hand resting near the chest or chin within the frame"
    ),
    "doubt": (
        "squint the eyes skeptically with one eyebrow raised and a questioning side glance, "
        "keeping the standing posture unchanged"
    ),
    "serious": (
        "fix a solemn piercing gaze forward with straight firm eyebrows and a resolute "
        "straight mouth line, keeping posture poised and steady"
    ),
}
SEED_STRIDE = 7919


@dataclass
class GenTarget:
    """一个待生成的目标。"""

    character: str
    expression: str
    variant: str | None = None
    prompt: str = ""
    name: str = ""
    height_cm: int | None = None

    @property
    def rel_file(self) -> str:
        var = f"{self.variant}_" if self.variant and self.variant != "default" else ""
        return f"ch/{self.character}/{var}{self.expression}.png"

    @property
    def key(self) -> str:
        return f"{self.character}/{self.variant or 'default'}/{self.expression}"

    @property
    def asset_id(self) -> str:
        var = f"{self.variant}." if self.variant and self.variant != "default" else ""
        return f"ch.{self.character}.{var}{self.expression}"

    @property
    def prompt_key(self) -> str:
        variant = self.variant or "default"
        if self.expression == "neutral":
            return f"variant:{variant}"
        return self.expression if variant == "default" else f"{variant}:{self.expression}"


@dataclass(frozen=True)
class BackgroundTarget:
    location: str

    @property
    def kind(self) -> str:
        prefix = self.location.partition(".")[0]
        return prefix if self.location.startswith(("cg.", "item.")) else "background"

    @property
    def rel_file(self) -> str:
        return f"bg/{self.location}.png"

    @property
    def asset_id(self) -> str:
        if self.kind != "background":
            return self.location
        return f"bg.{self.location}"


@dataclass
class GenReport:
    generated: list[str] = field(default_factory=list)
    skipped_locked: list[str] = field(default_factory=list)
    skipped_existing: list[str] = field(default_factory=list)
    failed: list[dict[str, str]] = field(default_factory=list)
    charges: list[float | None] = field(default_factory=list)

    @property
    def spent_units(self) -> int:
        return len(self.charges)

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated": self.generated,
            "skipped_locked": self.skipped_locked,
            "skipped_existing": self.skipped_existing,
            "failed": self.failed,
            "spent_units": self.spent_units,
        }


def generated_root(workspace_dir: Path) -> Path:
    return Path(workspace_dir) / GENERATED_DIR


def stable_seed(*parts: str, salt: int = 0) -> int:
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).digest()
    return (int.from_bytes(digest[:4], "big") + salt * SEED_STRIDE) % (2**31 - 1)


def _expression_override(expression: str, text: str) -> str:
    value = text.strip()
    if value in (
        EXPRESSION_DESCRIPTIONS_ZH.get(expression),
        EXPRESSION_ACTION_PHRASES.get(expression),
        _LEGACY_EXPRESSION_ACTION_PHRASES.get(expression),
        f"expression: {expression}",
    ):
        return ""
    return value


def expression_description(expression: str, text: str = "") -> str:
    """Return an editable Chinese default or the author's description."""
    return _expression_override(expression, text) or EXPRESSION_DESCRIPTIONS_ZH.get(
        expression, f"调整眉眼、视线和嘴型，表现「{expression}」表情。"
    )


def build_prompt(
    target: GenTarget,
    appearance: str,
    base_prompt: str = "",
    *,
    has_reference: bool = False,
    visual_style: str = "",
    style_override: str = "",
    story_brief: str = "",
) -> str:
    """Describe a new master or a same-pose facial edit (design section 6.16.3)."""
    expr_key = (target.expression or "neutral").strip()
    action_phrase = EXPRESSION_ACTION_PHRASES.get(
        expr_key,
        f"show a vivid {expr_key} facial expression with matching eyebrows, gaze and mouth",
    )
    has_custom_variant = bool(target.variant and target.variant != "default")
    outfit = (target.variant or "").startswith(("look_", "outfit_"))

    if has_reference and expr_key != "neutral":
        edit = _expression_override(expr_key, base_prompt) or action_phrase
        return (
            f"Edit this head crop in place. Only change the facial expression: {edit}. "
            "Edit only eyebrows, eyes, cheeks and mouth. Keep the same identity, face shape, "
            "hair, accessories and head angle, and preserve the reference image's exact framing, "
            "feature positions, scale, lighting, linework and colors. Return the same square crop "
            "with the same background and margins, no zoom, text or panels."
        )
    if style_override:
        visual_style = f"Art style: {style_override}"
    if has_reference:
        parts = (
            story_brief_context(story_brief),
            visual_style,
            base_prompt.strip(),
            "Dress the same person in the requested outfit. Preserve their face, hair and build"
            if outfit
            else f"create the {target.variant} version of the same recognizable character",
            appearance.strip() if appearance.strip() != base_prompt.strip() else "",
            action_phrase,
            REFERENCE_FRAMING_LOCK.format(
                rendering="" if style_override else ", linework and colors"
            ),
        )
        return ", ".join(filter(None, parts)) + ". " + PORTRAIT_BACKDROP

    if visual_style:
        style_tail = (
            "single standing character, KNEES-UP three-quarter view, full head through mid-thighs, "
            "clear margin above the head and hands away from the face. Apply the specified medium "
            "and level of detail consistently to facial features, skin, hair and clothing across "
            "the cast"
        )
    elif base_prompt.strip():
        style_tail = (
            "commercial 2D visual novel knees-up character sprite, clean minimalist facial planes"
        )
    else:
        style_tail = DEFAULT_STYLE_LOCK
    variant_hint = f"outfit variant: {target.variant}" if has_custom_variant and not outfit else ""
    parts = [
        p
        for p in (
            story_brief_context(story_brief),
            visual_style,
            base_prompt.strip(),
            appearance.strip() if appearance.strip() != base_prompt.strip() else "",
            target.prompt.strip()
            if target.prompt.strip() not in (base_prompt.strip(), appearance.strip())
            else "",
            variant_hint,
            f"expression: {expr_key} ({action_phrase})",
            style_tail,
        )
        if p
    ]
    return ", ".join(parts) + ". " + PORTRAIT_BACKDROP


def _read_manifest(root: Path) -> dict[str, Any]:
    path = root / "library.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"licenses": {}, "assets": []}


def _write_manifest(root: Path, manifest: dict[str, Any]) -> None:
    atomic_write_json(root / "library.json", manifest)


def stage_library_selection(
    workspace_dir: Path,
    entries: list[tuple[dict[str, Any], bytes]],
    locked_files: set[str] | None = None,
) -> None:
    """Publish project-local copies with their original license in one manifest update."""
    root = generated_root(workspace_dir)
    root.mkdir(parents=True, exist_ok=True)
    with _generated_lock:
        manifest = _read_manifest(root)
        files: dict[str, bytes | Path | None] = {str(row["file"]): data for row, data in entries}
        ids = {row["id"] for row, _ in entries}
        manifest["assets"] = [
            row
            for row in manifest.get("assets", [])
            if row.get("id") not in ids
            and not (str(row.get("file", "")).startswith("ch/") and row.get("file") in files)
        ] + [row for row, _ in entries]
        _commit_images(root, manifest, files, locked_files)


def _switch_expressions(
    root: Path,
    manifest: dict[str, Any],
    master: GenTarget,
    digest: str | None,
    files: dict[str, bytes | Path | None],
    locked: set[str],
) -> None:
    """Switch only the last active selections. Manually deleted versions stay in history."""
    sets = manifest.get("portrait_sets", {})
    active = {a["file"]: a for a in manifest["assets"]}
    for expr in EXPRESSION_FALLBACK_CHAIN:
        if expr == "neutral":
            continue
        target = replace(master, expression=expr)
        rel = target.rel_file
        if locked.intersection((target.asset_id, target.key, rel)):
            continue
        saved = sets.get(rel, {}).pop(digest, None)
        old = active.get(rel)
        if rel in files or (old and digest and old.get("reference_sha256") == digest):
            continue
        if old:
            manifest["assets"].remove(old)
            if (root / rel).is_file():
                files[rel] = None
        if saved:
            path = _history_path(root, target, saved)
            row = json.loads(path.with_suffix(".json").read_bytes())
            if (
                not isinstance(row, dict)
                or row.get("reference_sha256") != digest
                or row.get("file") != rel
                or path.is_symlink()
                or not path.is_file()
            ):
                raise ValueError(REFERENCE_CHANGED)
            files[rel] = path
            manifest["assets"].append(row)


def _commit_images(
    root: Path,
    manifest: dict[str, Any],
    files: dict[str, bytes | Path | None],
    locked_files: set[str] | None,
) -> None:
    """Publish a selection under _generated_lock, rolling back all its files together."""
    previous = {a["file"]: a for a in _read_manifest(root).get("assets", [])}
    for rel in list(files):
        row = next((a for a in manifest["assets"] if a["file"] == rel), previous.get(rel, {}))
        if row.get("kind") == "portrait" and row.get("expression") == "neutral":
            master = GenTarget(row["character"], "neutral", row.get("variant"))
            if master.rel_file != rel:
                raise ValueError("无效的立绘位置")
            digest = row.get("sha256") if files[rel] is not None else None
            _switch_expressions(root, manifest, master, digest, files, locked_files or set())

    current = {a["file"]: a for a in manifest["assets"]}
    for rel in files:
        row = current.get(rel, {})
        if row.get("kind") == "portrait" and row.get("reference_sha256"):
            master = GenTarget(row["character"], "neutral", row.get("variant"))
            base = current.get(master.rel_file, {})
            if base.get("sha256") == row["reference_sha256"] and base.get("portrait_facing"):
                row["portrait_facing"] = base["portrait_facing"]
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    removed = manifest.get("removed_portraits", {})
    with TemporaryDirectory(dir=root) as tmp:
        replaced: dict[str, Path | None] = {}
        staging = Path(tmp)
        try:
            for index, (rel, data) in enumerate(files.items()):
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                backup = None
                if target.is_file():
                    backup = staging / f"{index}.old"
                    if rel.startswith(("ch/", "bg/")):
                        backup = root / HISTORY_DIR / f"{stamp}__{rel.replace('/', '__')}"
                        backup.parent.mkdir(parents=True, exist_ok=True)
                    if rel.startswith("ch/"):
                        old = previous.get(rel, {})
                        atomic_write_json(backup.with_suffix(".json"), old)
                        ref = old.get("reference_sha256")
                        new_ref = current.get(rel, {}).get("reference_sha256")
                        if ref and rel not in removed and ref != new_ref:
                            sets = manifest.setdefault("portrait_sets", {})
                            sets.setdefault(rel, {})[ref] = stamp
                    shutil.copyfile(target, backup)
                if data is None:
                    target.unlink()
                else:
                    if isinstance(data, Path):
                        staged = data
                    else:
                        staged = staging / f"{index}.new"
                        staged.write_bytes(data)
                    staged.replace(target)
                    removed.pop(rel, None)
                replaced[rel] = backup
            _write_manifest(root, manifest)
        except Exception:
            for rel, backup in reversed(replaced.items()):
                target = root / rel
                source = files[rel]
                if isinstance(source, Path):
                    target.replace(source)
                if backup is None:
                    target.unlink(missing_ok=True)
                else:
                    backup.replace(target)
                    backup.with_suffix(".json").unlink(missing_ok=True)
            raise
        for source in files.values():
            if isinstance(source, Path):
                with suppress(OSError):
                    source.with_suffix(".json").unlink(missing_ok=True)


def _license_entry(model: str, workflow: str | None, seed: int, declared: str) -> dict[str, Any]:
    spdx = declared.strip() or "unknown"
    return {
        "spdx": spdx,
        "author": "n2s-generated",
        "generator": {"model": model, "workflow": workflow, "seed": seed},
        "terms_note": "由生图后端生成；许可证为作者声明"
        if declared.strip()
        else "作者尚未声明模型许可证",
        "confirmed_by_user": bool(declared.strip()),
    }


def _publish_generated(
    root: Path,
    target: GenTarget | BackgroundTarget,
    result: ImageResult,
    declared_license: str,
    *,
    locked_files: set[str] | None = None,
    candidate_id: str | None = None,
    source_url: str = "",
    identity_reference: dict[str, str] | None = None,
    reference_sha256: str | None = None,
    framing: dict[str, Any] | None = None,
    replaced_asset_ids: frozenset[str] = frozenset(),
) -> None:
    model, workflow, seed = result.model, result.workflow, result.seed
    manifest = _read_manifest(root)
    manifest.setdefault("licenses", {})
    manifest.setdefault("assets", [])
    if identity_reference:
        lic_key = (
            "redraw_"
            + hashlib.sha256(
                f"{identity_reference['sha256']}|{source_url}|{model}|{workflow}|{seed}".encode()
            ).hexdigest()[:16]
        )
        license_info = _license_entry(model, workflow, seed, "")
        license_info["terms_note"] = "按人物形象参考图重绘，原图授权待核实"
        if source_url:
            license_info["source_url"] = source_url
        manifest["licenses"][lic_key] = license_info
    elif source_url:
        lic_key = "web_" + hashlib.sha256(source_url.encode()).hexdigest()[:16]
        manifest["licenses"][lic_key] = {
            "spdx": "unknown",
            "source_url": source_url,
            "terms_note": "网络搜图，尚未核实原图授权",
            "confirmed_by_user": False,
        }
    else:
        lic_key = (
            f"gen_{hashlib.sha1(f'{model}|{workflow}|{declared_license}'.encode()).hexdigest()[:8]}"
        )
        manifest["licenses"][lic_key] = _license_entry(model, workflow, seed, declared_license)
    selected = any(
        a.get("file") == target.rel_file and a.get("id") == target.asset_id
        for a in manifest["assets"]
    )
    manifest["assets"] = [
        a
        for a in manifest["assets"]
        if a.get("file") != target.rel_file and a.get("id") not in replaced_asset_ids
    ]
    if isinstance(target, BackgroundTarget):
        fields = {"kind": target.kind, "location": target.location, "selected": True}
    else:
        fields = {
            "kind": "portrait",
            "character": target.character,
            "expression": target.expression,
            "variant": target.variant,
        }
    record = {
        "file": target.rel_file,
        **fields,
        "license_ref": lic_key,
        "generated": True,
        "generated_at": datetime.now(UTC).isoformat(),
        "sha256": hashlib.sha256(result.png).hexdigest(),
        "seed": seed,
    }
    if candidate_id:
        record["candidate_id"] = candidate_id
    if source_url:
        record.update(selected=True, source_url=source_url)
    if identity_reference:
        record["identity_reference"] = identity_reference
    if candidate_id or selected:
        record["id"] = target.asset_id
    if reference_sha256:
        record["reference_sha256"] = reference_sha256
        if isinstance(target, GenTarget):
            # Old workspaces may have a master PNG without a digest in the manifest.
            master_file = replace(target, expression="neutral").rel_file
            for entry in manifest["assets"]:
                if entry.get("file") == master_file and not entry.get("sha256"):
                    entry["sha256"] = reference_sha256
    if framing is not None:
        record["framing"] = framing
        record["selected"] = True
    manifest["assets"].append(record)
    _commit_images(root, manifest, {target.rel_file: result.png}, locked_files)


def portrait_history(workspace_dir: Path) -> tuple[dict[str, list[str]], dict[str, str]]:
    root = generated_root(workspace_dir)
    versions: dict[str, list[str]] = {}
    with _generated_lock:
        manifest = _read_manifest(root)
        masters = {
            row["file"]: row.get("sha256")
            for row in manifest.get("assets", [])
            if row.get("expression") == "neutral"
        }
        for path in sorted((root / HISTORY_DIR).glob("*.png"), reverse=True):
            stamp, _, suffix = path.name.partition("__")
            if not _valid_history_stamp(stamp) or not suffix.startswith("ch__"):
                continue
            if not suffix.endswith("_neutral.png"):
                try:
                    row = json.loads(path.with_suffix(".json").read_bytes())
                except (OSError, ValueError):
                    continue
                if not isinstance(row, dict):
                    continue
                master = GenTarget(row.get("character", ""), "neutral", row.get("variant"))
                ref = row.get("reference_sha256")
                if not ref or ref != masters.get(master.rel_file):
                    continue
            versions.setdefault(suffix, []).append(stamp)
    return versions, manifest.get("removed_portraits", {})


def _valid_history_stamp(stamp: str) -> bool:
    digits = stamp[:8] + stamp[9:]
    return len(stamp) == 21 and stamp[8] == "T" and digits.isascii() and digits.isdigit()


def _history_path(root: Path, target: GenTarget, stamp: str) -> Path:
    if not _valid_history_stamp(stamp):
        raise ValueError("无效的立绘版本")
    suffix = target.rel_file.replace("/", "__")
    return root / HISTORY_DIR / f"{stamp}__{suffix}"


def read_portrait_version(workspace_dir: Path, target: GenTarget, stamp: str) -> bytes:
    with _generated_lock:
        path = _history_path(generated_root(workspace_dir), target, stamp)
        if not path.is_file():
            raise KeyError("立绘版本不存在")
        return path.read_bytes()


def set_portrait_facing(
    workspace_dir: Path, master: GenTarget, facing: str, expected: str, locked: set[str]
) -> None:
    if facing not in ("left", "right") or master.expression != "neutral":
        raise ValueError("请在当前定妆照上标注原图朝向")
    root = generated_root(workspace_dir)
    with _generated_lock:
        manifest = _read_manifest(root)
        rows = {a["file"]: a for a in manifest["assets"]}
        original = root / master.rel_file
        if (
            not expected
            or not original.is_file()
            or rows.get(master.rel_file, {}).get("sha256") != expected
            or file_sha256(original) != expected
        ):
            raise ValueError("当前定妆照已更换，请重新打开")
        for row in rows.values():
            if (
                row.get("character") != master.character
                or (row.get("variant") or "default") != (master.variant or "default")
                or (row["file"] != master.rel_file and row.get("reference_sha256") != expected)
            ):
                continue
            target = replace(master, expression=row["expression"])
            if locked.intersection((target.asset_id, target.key, target.rel_file)):
                raise ValueError("该造型含锁定的立绘，请先解除锁定")
            row["portrait_facing"] = facing
        _write_manifest(root, manifest)


def change_portrait_version(
    workspace_dir: Path,
    target: GenTarget,
    stamp: str = "",
    *,
    locked_files: set[str] | None = None,
    expected: str = "",
    applied_sha: str = "",
) -> None:
    root = generated_root(workspace_dir)
    with _generated_lock:
        manifest = _read_manifest(root)
        previous = root / target.rel_file
        assets = manifest.setdefault("assets", [])
        removed = manifest.setdefault("removed_portraits", {})
        previous_sha = (
            hashlib.sha256(previous.read_bytes()).hexdigest() if previous.is_file() else ""
        )
        if expected and previous_sha != expected:
            raise ValueError("当前立绘已更换，请刷新后重试")
        manifest["assets"] = [a for a in assets if a.get("file") != target.rel_file]
        if not stamp:
            if not previous.is_file():
                return
            removed[target.rel_file] = applied_sha or previous_sha
            _commit_images(root, manifest, {target.rel_file: None}, locked_files)
            return
        path = _history_path(root, target, stamp)
        if not path.is_file():
            raise KeyError("立绘版本不存在")
        png = path.read_bytes()
        sha = hashlib.sha256(png).hexdigest()
        meta = path.with_suffix(".json")
        record = json.loads(meta.read_text(encoding="utf-8")) if meta.is_file() else {}
        record = {
            "generated": not record,
            **record,
            "file": target.rel_file,
            "kind": "portrait",
            "id": target.asset_id,
            "character": target.character,
            "variant": target.variant,
            "expression": target.expression,
            "sha256": sha,
            "selected": True,
        }
        if target.expression != "neutral":
            master = read_reference(workspace_dir, target.character, variant=target.variant)
            if not master or record.get("reference_sha256") != hashlib.sha256(master).hexdigest():
                raise ValueError(REFERENCE_CHANGED)
        manifest["assets"].append(record)
        _commit_images(root, manifest, {target.rel_file: png}, locked_files)


def _new_variant_reference(
    workspace_dir: Path, character: str, variant: str | None, backend: ImageBackend
) -> bytes | None:
    if not variant or variant == "default":
        return None
    if not getattr(backend, "supports_reference_images", True):
        return None
    return read_reference(workspace_dir, character)


def get_framing_reference(workspace_dir: Path) -> dict[str, Any]:
    root = generated_root(workspace_dir)
    entry = _read_manifest(root).get("portrait_framing_reference")
    if not isinstance(entry, dict):
        return {}
    key = entry.get("id")
    if not isinstance(key, str) or len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        return {}
    return entry if (root / ".framing" / f"{key}.png").is_file() else {}


def read_framing_reference(workspace_dir: Path, key: str) -> bytes | None:
    if get_framing_reference(workspace_dir).get("id") != key:
        return None
    return (generated_root(workspace_dir) / ".framing" / f"{key}.png").read_bytes()


def save_framing_reference(
    workspace_dir: Path,
    target: GenTarget,
    marks: FramingMarks,
    height_cm: int,
    expected_sha256: str = "",
) -> dict[str, Any]:
    root = generated_root(workspace_dir)
    with _generated_lock:
        data = read_reference(workspace_dir, target.character, variant=target.variant)
        if data is None:
            raise ValueError("请先选用这张定妆照，再设为项目构图参考")
        if expected_sha256 and hashlib.sha256(data).hexdigest() != expected_sha256:
            raise ValueError("当前定妆照已更换，请重新打开构图校准")
        png, rendered = calibrate_portrait(data, marks, marks, height_cm, setting_reference=True)
        key = hashlib.sha256(png + repr(rendered).encode()).hexdigest()
        path = root / ".framing" / f"{key}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file():
            with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as handle:
                staged = Path(handle.name)
            try:
                staged.write_bytes(png)
                staged.replace(path)
            finally:
                staged.unlink(missing_ok=True)
        entry = {
            "id": key,
            "character": target.character,
            "variant": target.variant or "default",
            "marks": rendered.to_dict(),
        }
        manifest = _read_manifest(root)
        manifest["portrait_framing_reference"] = entry
        _write_manifest(root, manifest)
        return entry


def _calibrate_against_project(
    workspace_dir: Path,
    data: bytes,
    payload: dict[str, Any],
    height_cm: int,
) -> tuple[bytes, dict[str, Any]]:
    entry = get_framing_reference(workspace_dir)
    if not entry or payload.get("reference_id") != entry["id"]:
        raise ValueError("项目构图参考已更换，请重新打开构图校准")
    png, marks = calibrate_portrait(
        data,
        FramingMarks.parse(payload.get("marks")),
        FramingMarks.parse(entry["marks"]),
        height_cm,
    )
    return png, {"reference_id": entry["id"], "marks": marks.to_dict()}


def _prepare_candidate(data: bytes, candidate_id: str, item: dict[str, Any]) -> bytes:
    if item.get("framing_deferred") and not candidate_id.startswith("web-"):
        return prepare_candidate_matte(data, legacy="matting_pending" not in item)
    return data


def preview_portrait_framing(
    workspace_dir: Path,
    target: GenTarget,
    candidate_id: str,
    payload: dict[str, Any],
    height_cm: int,
) -> tuple[bytes, dict[str, Any]]:
    if candidate_id:
        path = _candidate_path(workspace_dir, target.character, candidate_id)
        if path is None:
            raise KeyError("候选图不存在")
        with _candidate_lock:
            item = _candidate_metadata(path)
            if item["expression"] != "neutral" or item["variant"] != (target.variant or "default"):
                raise ValueError("请选择当前造型的定妆照候选")
            data = path.read_bytes() if path.is_file() else None
        if data is not None:
            data = _prepare_candidate(data, candidate_id, item)
        height_cm = item.get("height_cm") or height_cm
    else:
        data = read_reference(workspace_dir, target.character, variant=target.variant)
    if data is None:
        raise KeyError("定妆照不存在")
    return _calibrate_against_project(workspace_dir, data, payload, height_cm)


def apply_current_portrait_framing(
    workspace_dir: Path,
    target: GenTarget,
    payload: dict[str, Any],
    height_cm: int,
    expected: str,
    locked_files: set[str] | None = None,
) -> None:
    root = generated_root(workspace_dir)
    with _generated_lock:
        data = read_reference(workspace_dir, target.character, variant=target.variant)
        if data is None or hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("当前定妆照已更换，请重新打开构图校准")
        png, framing = _calibrate_against_project(workspace_dir, data, payload, height_cm)
        manifest = _read_manifest(root)
        record = next(a for a in manifest["assets"] if a.get("file") == target.rel_file)
        record.update(id=target.asset_id, selected=True, framing=framing)
        record["sha256"] = hashlib.sha256(png).hexdigest()
        _commit_images(root, manifest, {target.rel_file: png}, locked_files)


def _master_framing(
    workspace_dir: Path,
    target: GenTarget,
    master_sha256: str | None,
) -> FramingMarks | None:
    neutral = replace(target, expression="neutral")
    for entry in _read_manifest(generated_root(workspace_dir)).get("assets", []):
        if entry.get("file") == neutral.rel_file and entry.get("sha256") == master_sha256:
            framing = entry.get("framing")
            return FramingMarks.parse(framing["marks"]) if isinstance(framing, dict) else None
    return None


def require_expression_reference(
    workspace_dir: Path, target: GenTarget, backend: ImageBackend | None = None
) -> bytes:
    reference = read_reference(workspace_dir, target.character, variant=target.variant)
    if reference is None:
        raise ValueError(REFERENCE_REQUIRED)
    if isinstance(backend, HttpImageBackend) and not backend.supports_reference_images:
        raise ValueError("当前模型未接入参考图编辑，请选择 Gemini 或 Seedream")
    return reference


def _generate_image(
    backend: ImageBackend, request: ImageRequest, marks: FramingMarks | None
) -> ImageResult:
    if not request.expression_edit:
        return backend.generate(request)
    if not request.reference:
        raise ImageGenError(REFERENCE_REQUIRED, kind="config")
    request.report("定位定妆照面部")
    face = FaceEdit(request.reference, marks)
    cropped = getattr(backend, "supports_reference_images", False)
    if cropped:
        request = replace(
            request,
            reference=face.reference(),
            height=request.width,
            negative="zoom, reframing, changed hairstyle, new accessories, text, watermark",
        )
    result = backend.generate(request)
    request.report("将表情合成回定妆照")
    try:
        return replace(result, png=face.compose(result.png, cropped=cropped))
    except ImageGenError as exc:
        exc.spent = True
        exc.cost_cny = result.cost_cny
        raise


def report_image_progress(
    callback: Callable[[dict[str, Any]], None] | None,
    stage: str,
    completed: int = 0,
    total: int = 1,
) -> None:
    if callback is not None:
        detail = f"已处理 {completed}/{total} 项 · {stage}" if total > 1 else stage
        callback(
            {
                "stage": detail,
                "progress": completed / total,
                "progress_indeterminate": completed == 0,
            }
        )


_Item = TypeVar("_Item")
_Result = TypeVar("_Result")


def run_image_batch(
    items: Sequence[_Item],
    render: Callable[[_Item, Callable[[str], None]], _Result],
    concurrency: int,
    on_progress: Callable[[dict[str, Any]], None] | None,
    *,
    completed: int = 0,
    total: int | None = None,
) -> list[_Result]:
    """Report completions as they happen, but return results in request order."""
    size = total or len(items)
    lock = Lock()

    def stage(label: str) -> None:
        with lock:
            report_image_progress(on_progress, label, completed, size)

    def run(item: _Item) -> _Result:
        nonlocal completed
        result = render(item, stage)
        with lock:
            completed += 1
            label = "正在整理生成结果" if completed == size else "等待其余图片"
            report_image_progress(on_progress, label, completed, size)
        return result

    workers = min(concurrency, len(items))
    if workers <= 1:
        return [run(item) for item in items]
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(run, items))


def generate_targets(
    workspace_dir: Path,
    backend: ImageBackend,
    targets: list[GenTarget],
    *,
    concurrency: int = 4,
    appearance: str = "",
    base_prompt: str = "",
    visual_style: str = "",
    style_reference: bytes | None = None,
    story_brief: str = "",
    locked_files: set[str] | None = None,
    overwrite: bool = False,
    declared_license: str = "",
    height_cm: int | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> GenReport:
    """依次生成默认定妆照、其他造型和表情。每组内并发，单项失败不影响其余。"""
    root = generated_root(workspace_dir)
    root.mkdir(parents=True, exist_ok=True)
    locked = locked_files or set()
    report = GenReport()
    total = max(1, len(targets))

    def phase(t: GenTarget) -> int:
        if t.expression != "neutral":
            return 2
        return 0 if t.variant in (None, "default") else 1

    references: dict[tuple[str, str], bytes | None] = {}
    failed_masters = set()

    def render(target: GenTarget, stage: Callable[[str], None]) -> GenReport:
        item = GenReport()
        name = target.name or target.key
        stage(f"准备 {name}")
        if locked.intersection((target.asset_id, target.rel_file, target.key)):
            item.skipped_locked.append(target.key)
            return item
        expression_edit = target.expression != "neutral"
        slot = (target.character, target.variant or "default")
        dependency = slot if expression_edit else (slot[0], "default")
        if (expression_edit or phase(target) == 1) and dependency in failed_masters:
            item.failed.append(
                {
                    "target": target.key,
                    "kind": "reference",
                    "error": "参考定妆照未成功生成，未提交依赖该图的请求",
                }
            )
            return item
        if expression_edit:
            with _generated_lock:
                if slot not in references:
                    references[slot] = read_reference(workspace_dir, slot[0], variant=slot[1])
                reference = references[slot]
        else:
            reference = _new_variant_reference(
                workspace_dir, target.character, target.variant, backend
            )
        reference_sha256 = (
            hashlib.sha256(reference).hexdigest() if expression_edit and reference else None
        )
        out = root / target.rel_file
        if out.is_file() and not overwrite:
            assets = _read_manifest(root).get("assets", [])
            old = next((a for a in assets if a.get("file") == target.rel_file), None)
            if not reference_sha256 or not old or old.get("reference_sha256") == reference_sha256:
                item.skipped_existing.append(target.key)
                return item
        seed = stable_seed(target.character, target.expression, target.variant or "")
        prompt = base_prompt.strip() or read_custom_prompts(workspace_dir, target.character).get(
            target.prompt_key, ""
        )
        if not expression_edit and prompt in target.prompt:
            prompt = ""
        eff_cm = infer_character_height_cm(
            target.height_cm or height_cm, appearance, target.prompt, prompt
        )
        try:
            if expression_edit and reference is None:
                raise ImageGenError(REFERENCE_REQUIRED, kind="config")
            if (
                expression_edit
                and read_reference(workspace_dir, slot[0], variant=slot[1]) != reference
            ):
                raise ImageGenError(REFERENCE_CHANGED, kind="config")
            use_style = style_reference if not expression_edit and not reference else None
            result = _generate_image(
                backend,
                ImageRequest(
                    prompt=build_prompt(
                        target,
                        (appearance or target.prompt) if reference else appearance,
                        prompt,
                        has_reference=bool(reference),
                        visual_style=visual_style,
                        story_brief=story_brief,
                    )
                    + (STYLE_REFERENCE_GUIDE if use_style else ""),
                    negative=FRAMING_NEGATIVE if visual_style or use_style else DEFAULT_NEGATIVE,
                    seed=seed,
                    reference=reference or use_style,
                    label=target.key,
                    height_cm=eff_cm,
                    expression_edit=expression_edit,
                    defer_framing=not expression_edit,
                    on_stage=lambda label: stage(f"{name} · {label}"),
                ),
                _master_framing(workspace_dir, target, reference_sha256)
                if expression_edit
                else None,
            )
            item.charges.append(result.cost_cny)
            if not expression_edit and result.extra.get("framing_deferred"):
                if result.extra.get("matting_pending"):
                    folder = candidate_dir(workspace_dir, target.character)
                    folder.mkdir(parents=True, exist_ok=True)
                    saved = _save_generated_candidate(
                        folder / f"pending-{uuid4().hex}.png",
                        result,
                        declared_license,
                        {"variant": slot[1], "expression": target.expression, "height_cm": eff_cm},
                    )
                    raise ImageGenError(
                        saved.get("error", "未能分离背景，原图已保留在「人物立绘」候选中"),
                        kind="output",
                    )
                stage(f"{name} · 应用身高标尺")
                result.png = normalize_portrait_framing(result.png, height_cm=eff_cm)
            stage(f"保存 {name}")
            with _generated_lock:
                if (
                    expression_edit
                    and read_reference(workspace_dir, slot[0], variant=slot[1]) != reference
                ):
                    raise ImageGenError(REFERENCE_CHANGED, kind="config")
                _publish_generated(
                    root,
                    target,
                    result,
                    declared_license,
                    locked_files=locked,
                    reference_sha256=reference_sha256,
                )
            item.generated.append(target.key)
        except ImageGenError as exc:
            if exc.spent and not item.charges:
                item.charges.append(exc.cost_cny)
            item.failed.append({"target": target.key, "kind": exc.kind, "error": str(exc)})
        except OSError:
            item.failed.append(
                {"target": target.key, "kind": "output", "error": "无法写入生成素材"}
            )
        return item

    completed = 0
    for _, group in groupby(sorted(targets, key=phase), key=phase):
        batch = list(group)
        results = run_image_batch(
            batch, render, concurrency, on_progress, completed=completed, total=total
        )
        for target, item in zip(batch, results, strict=True):
            if item.failed and target.expression == "neutral":
                failed_masters.add((target.character, target.variant or "default"))
            report.generated.extend(item.generated)
            report.skipped_locked.extend(item.skipped_locked)
            report.skipped_existing.extend(item.skipped_existing)
            report.failed.extend(item.failed)
            report.charges.extend(item.charges)
        completed += len(results)
    report_image_progress(on_progress, "生成完成", total, total)
    return report


STANDARD_VARIANT_SLOTS: tuple[dict[str, str], ...] = (
    {"id": "default", "group": "base", "label": "常服（默认造型）", "hint": "角色日常主造型"},
    {
        "id": "outfit",
        "group": "outfit",
        "label": "其他服装（夜行/战损/盛装）",
        "hint": "更换服饰或负伤状态",
    },
    {"id": "youth", "group": "age", "label": "幼年 / 少年时期", "hint": "回忆或早年时期形象"},
    {"id": "elder", "group": "age", "label": "中年 / 老年时期", "hint": "多年后或暮年形象"},
)


def custom_prompts_path(workspace_dir: Path, character: str) -> Path:
    return generated_root(workspace_dir) / "ch" / character / "_prompts.json"


def read_custom_prompts(workspace_dir: Path, character: str) -> dict[str, str]:
    path = custom_prompts_path(workspace_dir, character)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}
        except Exception:
            pass
    return {}


def save_custom_prompt(
    workspace_dir: Path, character: str, key: str, prompt_text: str
) -> dict[str, str]:
    prompts = read_custom_prompts(workspace_dir, character)
    clean_key = (key or "neutral").strip()
    if prompt_text.strip():
        prompts[clean_key] = prompt_text.strip()
    else:
        prompts.pop(clean_key, None)
    path = custom_prompts_path(workspace_dir, character)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, prompts)
    return prompts


def candidate_dir(workspace_dir: Path, character: str | BackgroundTarget) -> Path:
    root = generated_root(workspace_dir) / CANDIDATE_DIR
    if isinstance(character, BackgroundTarget):
        return root / "backgrounds" / character.location
    return root / character


def _parse_candidate_variant(stem: str) -> str:
    prefix, separator, _round = stem.rpartition("_r")
    return prefix if separator and prefix else "default"


def make_candidates(
    workspace_dir: Path,
    backend: ImageBackend,
    character: str,
    *,
    appearance: str,
    count: int = CANDIDATE_COUNT,
    concurrency: int = 4,
    round_index: int = 0,
    variant: str | None = None,
    height_cm: int | None = None,
    style_override: str = "",
    style_reference: bytes | None = None,
    style_reference_meta: dict[str, Any] | None = None,
    automatic_reference: bool = True,
    visual_style: str = "",
    story_brief: str = "",
    expression: str = "neutral",
    custom_prompt: str = "",
    declared_license: str = "",
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Generate isolated candidates for one character, variant and expression."""
    eff_var = variant if (variant and variant != "default") else None
    prefix = f"{eff_var}_" if eff_var else ""
    expression_edit = expression != "neutral"
    target = GenTarget(character=character, expression=expression, variant=eff_var)
    reference_sha256 = None
    if expression_edit:
        style_override = ""
        prefix += f"{expression}_"
        base_ref = require_expression_reference(workspace_dir, target, backend)
        reference_sha256 = hashlib.sha256(base_ref).hexdigest()
    elif automatic_reference:
        base_ref = _new_variant_reference(workspace_dir, character, eff_var, backend)
    else:
        base_ref = None
    eff_cm = infer_character_height_cm(height_cm, appearance)
    prompt_txt = build_prompt(
        target,
        appearance,
        custom_prompt if expression_edit else "",
        has_reference=bool(base_ref),
        visual_style=visual_style,
        style_override=style_override,
        story_brief=story_brief,
    )
    if not expression_edit and (project_ref := get_framing_reference(workspace_dir)):
        prompt_txt += (
            ". Use a medium-long shot, showing the full head through the knees. "
            "Leave a visible margin below both knees for cropping. "
            "Keep the same head-to-body proportions throughout the project."
        )
        if (
            automatic_reference
            and not base_ref
            and getattr(backend, "supports_reference_images", False)
        ):
            base_ref = composition_guide(FramingMarks.parse(project_ref["marks"]), eff_cm)
            prompt_txt += " Use the supplied figure only as a framing and proportion guide."
    if base_ref and automatic_reference:
        style_reference = None
        style_reference_meta = None
    if style_reference and not expression_edit:
        base_ref = style_reference
        if style_reference_meta and style_reference_meta.get("identity_reference"):
            prefix = "redraw-" + prefix
            prompt_txt += (
                " Use the supplied image only for the character's identity. Preserve their facial "
                "features, hairstyle and distinctive outfit details. Redraw the character alone in "
                "the requested project style, with a calm, clearly visible face. Extend the pose "
                "through the thighs even if the reference is a headshot. Ignore its background, "
                "framing, text, logos and other people."
            )
        else:
            prompt_txt += STYLE_REFERENCE_GUIDE
    seed_parts = (character, eff_var or "candidate")
    if expression_edit:
        seed_parts += (expression,)
    metadata = {"variant": eff_var or "default", "expression": expression, "height_cm": eff_cm}
    if not expression_edit:
        metadata.update(style_reference_meta or {})
    if reference_sha256:
        metadata["reference_sha256"] = reference_sha256
    return {
        "character": character,
        "variant": eff_var or "default",
        "expression": expression,
        "height_cm": eff_cm,
        **generate_candidate_batch(
            candidate_dir(workspace_dir, character),
            backend,
            ImageRequest(
                prompt=prompt_txt,
                negative=FRAMING_NEGATIVE
                if style_override or visual_style or style_reference
                else DEFAULT_NEGATIVE,
                reference=base_ref,
                label=target.key if expression_edit else f"{character}/candidate",
                height_cm=eff_cm,
                expression_edit=expression_edit,
                defer_framing=not expression_edit,
            ),
            seed_parts=seed_parts,
            prefix=prefix,
            round_index=round_index,
            count=count,
            concurrency=concurrency,
            metadata=metadata,
            declared_license=declared_license,
            on_progress=on_progress,
            master_framing=(
                _master_framing(workspace_dir, target, reference_sha256)
                if expression_edit
                else None
            ),
        ),
    }


def generate_candidate_batch(
    out_dir: Path,
    backend: ImageBackend,
    request: ImageRequest,
    *,
    seed_parts: tuple[str, ...],
    prefix: str = "",
    round_index: int,
    count: int,
    concurrency: int = 4,
    metadata: dict[str, Any],
    declared_license: str,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    master_framing: FramingMarks | None = None,
) -> dict[str, Any]:
    """Generate, save and report a candidate round for any image asset."""
    out_dir.mkdir(parents=True, exist_ok=True)
    eff_count = max(1, min(count, 8))
    made: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    def _gen_one(idx: int, stage: Callable[[str], None]) -> dict[str, Any]:
        def report_stage(label: str) -> None:
            stage(f"候选 {idx + 1} · {label}" if eff_count > 1 else label)

        seed = stable_seed(*seed_parts, salt=round_index * 100 + idx)
        cid = f"{prefix}r{round_index}_{idx}"
        report_stage("正在提交生图请求")
        try:
            result = _generate_image(
                backend,
                replace(
                    request,
                    seed=seed,
                    label=f"{request.label}/{cid}",
                    on_stage=report_stage,
                ),
                master_framing,
            )
        except ImageGenError as exc:
            return {
                "candidate": cid,
                "kind": exc.kind,
                "error": str(exc),
                "spent": exc.spent,
                "cost_cny": exc.cost_cny,
            }
        report_stage("正在保存成图")
        saved = _save_generated_candidate(
            out_dir / f"{cid}.png", result, declared_license, metadata
        )
        if "error" in saved:
            saved["spent"] = True
        if result.cost_cny is not None:
            saved["cost_cny"] = result.cost_cny
        return saved

    report_image_progress(on_progress, "准备生图请求", total=eff_count)
    for item in run_image_batch(range(eff_count), _gen_one, concurrency, on_progress):
        (failed if "error" in item else made).append(item)
    return {"candidates": made, "failed": failed}


def _save_generated_candidate(
    path: Path, result: ImageResult, declared_license: str, metadata: dict[str, Any]
) -> dict[str, Any]:
    item = {
        "id": path.stem,
        "seed": result.seed,
        "file": path.name,
        "model": result.model,
        "workflow": result.workflow,
        "declared_license": declared_license,
        **metadata,
    }
    if result.extra.get("framing_deferred"):
        item["framing_deferred"] = True
        item["matting_pending"] = result.extra.get("matting_pending", False)
    return save_candidate(path, result.png, item)


def save_candidate(path: Path, png: bytes, item: dict[str, Any]) -> dict[str, Any]:
    with _candidate_lock:
        try:
            candidate_file = path.open("xb")
        except FileExistsError:
            return {"candidate": path.stem, "kind": "conflict", "error": "该轮次已存在"}
        except OSError:
            return {"candidate": path.stem, "kind": "output", "error": "无法写入候选图片"}
        try:
            with candidate_file:
                candidate_file.write(png)
            atomic_write_json(path.with_suffix(".json"), item)
        except OSError:
            path.unlink(missing_ok=True)
            return {"candidate": path.stem, "kind": "output", "error": "无法保存候选图片"}
    return item


def _candidate_metadata(path: Path) -> dict[str, Any]:
    try:
        item = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        if isinstance(item, dict):
            return item
    except (OSError, ValueError):
        pass
    return {
        "id": path.stem,
        "file": path.name,
        "variant": _parse_candidate_variant(path.stem),
        "expression": "neutral",
    }


def list_candidates(workspace_dir: Path, character: str | BackgroundTarget) -> list[dict[str, Any]]:
    d = candidate_dir(workspace_dir, character)
    with _candidate_lock:
        # Concurrent renders finish out of order. Keep the same slots after applying a candidate.
        batches: dict[str, list[Path]] = {}
        for path in sorted(d.glob("*.png"), key=lambda p: (p.stat().st_mtime_ns, p.name)):
            batches.setdefault(path.stem.rsplit("_", 1)[0], []).append(path)
        return [
            _candidate_metadata(path)
            for batch in batches.values()
            for path in sorted(batch, key=lambda p: (len(p.name), p.name))
        ]


def _candidate_path(
    workspace_dir: Path, character: str | BackgroundTarget, candidate_id: str
) -> Path | None:
    subject = character.location if isinstance(character, BackgroundTarget) else character
    for name in (subject, candidate_id):
        if not name or name == "." or any(part in name for part in ("/", "\\", "..", ":", "\0")):
            return None
    return candidate_dir(workspace_dir, character) / f"{candidate_id}.png"


def read_candidate(
    workspace_dir: Path, character: str | BackgroundTarget, candidate_id: str
) -> bytes | None:
    path = _candidate_path(workspace_dir, character, candidate_id)
    if path is None:
        return None
    with _candidate_lock:
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None


def read_web_reference(
    workspace_dir: Path, target: GenTarget, candidate_id: str
) -> tuple[bytes, str]:
    """Resolve only a saved search result for the selected character and outfit."""
    path = _candidate_path(workspace_dir, target.character, candidate_id)
    if path is None or not candidate_id.startswith("web-"):
        raise ValueError("无效的网络候选")
    with _candidate_lock:
        item = _candidate_metadata(path)
        if (
            not item.get("source_url")
            or item.get("variant") != (target.variant or "default")
            or item.get("expression") != "neutral"
            or not path.is_file()
            or path.is_symlink()
        ):
            raise ValueError("网络候选已变更，请重新选择")
        data = path.read_bytes()
        if item.get("image_sha256") and hashlib.sha256(data).hexdigest() != item["image_sha256"]:
            raise ValueError("网络候选已变更，请重新搜索")
        return data, item["source_url"]


def delete_candidate(
    workspace_dir: Path, character: str | BackgroundTarget, candidate_id: str
) -> None:
    """Remove the candidate files only. Adopted portraits are stored separately."""
    path = _candidate_path(workspace_dir, character, candidate_id)
    if path is None or path.parent.resolve() != candidate_dir(workspace_dir.resolve(), character):
        raise ValueError("无效的候选图路径")
    with _candidate_lock:
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)


def adopt_candidate(
    workspace_dir: Path,
    character: str,
    candidate_id: str,
    *,
    declared_license: str = "",
    model: str = "candidate",
    variant: str | None = None,
    expression: str | None = None,
    locked_files: set[str] | None = None,
    calibration: dict[str, Any] | None = None,
    height_cm: int = 172,
) -> GenTarget | None:
    """Install the chosen candidate in its own variant and expression slot."""
    path = _candidate_path(workspace_dir, character, candidate_id)
    if path is None:
        return None
    with _candidate_lock:
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return None
        item = _candidate_metadata(path)
    if candidate_id.startswith("web-") and not item.get("source_url"):
        raise ValueError("网络候选来源记录缺失，请重新搜索")
    identity = item.get("identity_reference")
    if candidate_id.startswith("redraw-") and (
        not isinstance(identity, dict)
        or identity.get("kind") not in ("file", "web")
        or not identity.get("sha256")
        or (identity["kind"] == "web" and not item.get("source_url"))
    ):
        raise ValueError("重绘来源记录缺失，请重新生成")
    candidate_variant = str(item["variant"])
    candidate_expression = str(item["expression"])
    if expression is not None and expression != candidate_expression:
        raise ValueError("候选图与当前表情不一致")
    if variant is not None and variant != candidate_variant:
        raise ValueError("候选图与当前造型不一致")
    root = generated_root(workspace_dir)
    target = GenTarget(
        character=character,
        expression=candidate_expression,
        variant=None if candidate_variant == "default" else candidate_variant,
    )
    if (locked_files or set()).intersection((target.asset_id, target.rel_file, target.key)):
        raise ValueError("该素材已锁定，请先解除素材锁定")
    data = _prepare_candidate(data, candidate_id, item)
    reference_sha256 = item.get("reference_sha256")
    with _generated_lock:
        framing = None
        if calibration is not None:
            if candidate_expression != "neutral":
                raise ValueError("构图只在定妆照上校准")
            data, framing = _calibrate_against_project(
                workspace_dir,
                data,
                calibration,
                item.get("height_cm") or height_cm,
            )
        elif item.get("framing_deferred"):
            data = normalize_portrait_framing(data, height_cm=item.get("height_cm"))
        if candidate_expression != "neutral":
            reference = read_reference(workspace_dir, character, variant=target.variant)
            if reference is None or hashlib.sha256(reference).hexdigest() != reference_sha256:
                raise ValueError(REFERENCE_CHANGED)
        _publish_generated(
            root,
            target,
            ImageResult(
                png=data,
                model=str(item.get("model", model)),
                workflow=item.get("workflow"),
                seed=int(item.get("seed", 0)),
            ),
            str(item.get("declared_license", declared_license)),
            locked_files=locked_files,
            candidate_id=candidate_id,
            source_url=item.get("source_url", ""),
            identity_reference=identity,
            reference_sha256=reference_sha256,
            framing=framing,
        )
    return target


def background_inventory(
    workspace_dir: Path,
) -> tuple[dict[str, dict[str, Any]], str, set[str]]:
    root = generated_root(workspace_dir)
    manifest = _read_manifest(root)
    items = {
        entry["location"]: entry
        for entry in manifest.get("assets", [])
        if isinstance(entry, dict)
        and entry.get("kind") in ("background", "cg", "item")
        and isinstance(entry.get("location"), str)
        and entry.get("candidate_id")
        and entry.get("file") == BackgroundTarget(entry["location"]).rel_file
        and (root / entry["file"]).is_file()
    }
    reference = manifest.get("background_reference", "")
    selected_ids = {
        entry["id"]
        for entry in manifest.get("assets", [])
        if isinstance(entry, dict)
        and entry.get("kind") == "background"
        and entry.get("selected")
        and not entry.get("generated")
        and isinstance(entry.get("id"), str)
    }
    return (
        items,
        reference if isinstance(reference, str) and reference in items else "",
        selected_ids,
    )


def set_background_reference(workspace_dir: Path, target: BackgroundTarget) -> None:
    if target.kind != "background":
        raise ValueError("项目背景参考只能选择地点底图")
    with _generated_lock:
        items, _, _ = background_inventory(workspace_dir)
        if target.location not in items:
            raise ValueError("请先选用该地点的背景底图")
        root = generated_root(workspace_dir)
        manifest = _read_manifest(root)
        manifest["background_reference"] = target.location
        _write_manifest(root, manifest)


def adopt_background_candidate(
    workspace_dir: Path,
    target: BackgroundTarget,
    candidate_id: str,
    *,
    replaced_asset_ids: frozenset[str] = frozenset(),
    cg_cast: dict[str, str] | None = None,
) -> bool:
    path = _candidate_path(workspace_dir, target, candidate_id)
    if path is None:
        return False
    with _candidate_lock:
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return False
        item = _candidate_metadata(path)
    if item.get("location") != target.location:
        raise ValueError("候选图与当前地点不一致")
    if cg_cast is not None:
        # Earlier candidates only stored the subset that provided reference images.
        refs = zip(item.get("reference_ids", []), item.get("reference_variants", []), strict=True)
        if item.get("cg_cast", cg_cast) != cg_cast or any(cg_cast.get(c) != v for c, v in refs):
            raise ValueError("CG 的在场角色或造型已变更，请重新生成候选图")
    with _generated_lock:
        _publish_generated(
            generated_root(workspace_dir),
            target,
            ImageResult(
                png=data,
                model=str(item.get("model", "candidate")),
                workflow=item.get("workflow"),
                seed=int(item.get("seed", 0)),
            ),
            str(item.get("declared_license", "")),
            candidate_id=candidate_id,
            reference_sha256=item.get("reference_sha256"),
            replaced_asset_ids=replaced_asset_ids,
        )
    return True


def read_reference(
    workspace_dir: Path, character: str, *, variant: str | None = None
) -> bytes | None:
    """Read the selected master from the exact character and variant slot."""
    p = (
        generated_root(workspace_dir)
        / GenTarget(character=character, expression="neutral", variant=variant).rel_file
    )
    try:
        data = p.read_bytes()
    except FileNotFoundError:
        return None
    return data if png_size(data) is not None else None
