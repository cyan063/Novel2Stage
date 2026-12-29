"""List and resolve the style reference selected for image generation."""

import base64
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from n2s.pipeline.workspace import generated_portraits
from n2s.studio.image_gen import (
    ImageBackend,
    ImageGenError,
    prepare_style_reference,
)
from n2s.studio.image_jobs import (
    BackgroundTarget,
    GenTarget,
    background_inventory,
    read_reference,
    read_web_reference,
)


def _style_reference_options(
    ws_dir: Path,
    names: dict[str, str],
    backgrounds: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    options = [
        {
            "kind": "portrait",
            "id": cid,
            "variant": variant,
            "label": f"立绘 · {names[cid]}" + (f" · {variant}" if variant != "default" else ""),
        }
        for cid, variant, expr in generated_portraits(ws_dir)
        if cid in names and expr == "neutral"
    ]
    selected, _, _ = background_inventory(ws_dir)
    labels = {row["location"]: row["name"] for row in backgrounds or []}
    options.extend(
        {"kind": "background", "id": loc, "label": f"背景 · {labels.get(loc, loc)}"}
        for loc in selected
    )
    return options


def _chosen_style_reference(
    ws_dir: Path,
    backend: ImageBackend | None,
    choice: dict[str, Any] | None,
    portrait: GenTarget | None = None,
) -> tuple[bytes | None, dict[str, Any]]:
    if choice is not None and not isinstance(choice, dict):
        raise ValueError("无效的参考图选择")
    if not choice:
        return None, {}
    kind, source_id = choice.get("kind"), str(choice.get("id") or "")
    purpose = choice.get("purpose", "style")
    if purpose == "identity":
        if not portrait or portrait.expression != "neutral" or kind not in ("file", "web"):
            raise ValueError("人物重绘只支持定妆照的网络候选或本地图")
        if choice.get("confirmed") is not True:
            raise ValueError("请确认将形象参考图发送给生图后端")
    elif purpose != "style":
        raise ValueError("未知参考图用途")
    if kind == "none":
        return None, {}
    if not getattr(backend, "supports_reference_images", True):
        raise ValueError("当前生图后端不支持参考图，请切换模型或选择不使用参考图")
    source_url = ""
    if kind == "file":
        raw = str(choice.get("image") or "")
        if not raw or len(raw) > 8 * 1024 * 1024:
            raise ValueError("无法读取参考图或文件过大")
        try:
            source = base64.b64decode(raw, validate=True)
        except ValueError as exc:
            raise ValueError("无法读取参考图") from exc
        source_id = Path(source_id).name[:100]
    elif kind == "web" and purpose == "identity" and portrait:
        source, source_url = read_web_reference(ws_dir, portrait, source_id)
    elif kind == "portrait":
        variant = str(choice.get("variant") or "default")
        if (source_id, variant, "neutral") not in generated_portraits(ws_dir):
            raise ValueError("所选参考立绘已变更，请重新选择")
        source = read_reference(ws_dir, source_id, variant=variant)
    elif kind == "background":
        selected, _, _ = background_inventory(ws_dir)
        if source_id not in selected:
            raise ValueError("所选参考背景已变更，请重新选择")
        source = (ws_dir / "generated" / BackgroundTarget(source_id).rel_file).read_bytes()
    else:
        raise ValueError("未知参考图来源")
    if not source:
        raise ValueError("无法读取所选参考图")
    digest = hashlib.sha256(source).hexdigest()
    if purpose == "identity":
        meta: dict[str, Any] = {
            "identity_reference": {"kind": kind, "id": source_id, "sha256": digest}
        }
        if source_url:
            meta["source_url"] = source_url
        return prepare_style_reference(source), meta
    return prepare_style_reference(source), {
        "style_reference_sha256": digest,
        "reference_kind": kind,
        "reference_id": source_id,
    }


def save_style_reference(ws_dir: Path, choice: dict[str, Any]) -> dict[str, str]:
    if not isinstance(choice, dict) or choice.get("kind") not in (
        "file",
        "portrait",
        "background",
        "none",
    ):
        raise ValueError("请选择本地图、作品内立绘或背景")
    try:
        image, meta = _chosen_style_reference(ws_dir, None, choice)
    except ImageGenError as exc:
        raise ValueError(str(exc)) from exc
    if not image:
        return {}
    key = hashlib.sha256(image).hexdigest()
    folder = ws_dir / "references"
    folder.mkdir(exist_ok=True)
    if folder.resolve().parent != ws_dir.resolve():
        raise ValueError("参考图目录超出工作区")
    with NamedTemporaryFile(dir=folder, delete=False) as f:
        staged = Path(f.name)
    try:
        staged.write_bytes(image)
        staged.replace(folder / f"{key}.png")
    finally:
        staged.unlink(missing_ok=True)
    return {"sha256": key, "label": str(choice.get("label") or meta["reference_id"])[:100]}


def read_style_reference(
    ws_dir: Path, entry: dict[str, str], backend: ImageBackend | None = None
) -> bytes | None:
    if not entry:
        return None
    if not getattr(backend, "supports_reference_images", True):
        raise ValueError("此模型不支持作品参考图，请切换模型或在「作品画风」中移除参考图")
    key = entry.get("sha256") if isinstance(entry, dict) else None
    if isinstance(key, str) and len(key) == 64 and all(c in "0123456789abcdef" for c in key):
        path = ws_dir / "references" / f"{key}.png"
        if (
            path.is_file()
            and path.resolve().is_relative_to(ws_dir.resolve())
            and path.stat().st_size <= 8 * 1024 * 1024
        ):
            image = path.read_bytes()
            if hashlib.sha256(image).hexdigest() == key:
                return image
    raise ValueError("作品画风参考图丢失或已变化，请重新选择")
