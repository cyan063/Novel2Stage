"""Scene choices shown by both the portrait editor and the stage inspector."""

import json
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package, save_package
from n2s.core.validate import validate_package
from n2s.core.vocab import load_vocab
from n2s.pipeline.outfits import Outfits, Wardrobe, apply_outfits
from n2s.pipeline.runner import _commit_build
from n2s.pipeline.workspace import Workspace


def scene_choices(art: Path, book: Outfits) -> dict[str, list[dict]]:
    rows = defaultdict(list)
    if not (art / "30_scenes.json").is_file():
        return rows

    def scenes(name):
        path = art / f"{name}.json"
        return json.loads(path.read_bytes())["scenes"] if path.is_file() else []

    cast = defaultdict(set)
    for stage in scenes("50_staging"):
        groups = [stage.get("initial_commands", [])]
        for field in ("commands_by_segment", "commands_after_segment"):
            groups.extend(stage.get(field, {}).values())
        for sentences in stage.get("commands_by_sentence", {}).values():
            groups.extend(sentences.values())
        for group in groups:
            for cmd in group:
                if cmd.get("command") == "show" and not cmd.get("backstage"):
                    cast[stage["scene_key"]].add(cmd["character"])
    for cue in scenes("60_direction"):
        for cg in cue.get("event_cgs", []):
            cast[cue["scene_key"]].update(cg.get("characters", []))

    empty = Wardrobe()
    for i, scene in enumerate(scenes("30_scenes"), 1):
        anchor = scene["start_paragraph"]
        variants = scene.get("character_variants", {})
        for cid in (
            cast[scene["scene_key"]] | set(scene.get("characters_present", [])) | set(variants)
        ):
            wardrobe = book.root.get(cid, empty)
            rows[cid].append(
                {
                    "anchor": anchor,
                    "title": scene["title"],
                    "index": i,
                    "timeline": scene.get("timeline", "present"),
                    "variant": wardrobe.resolve(anchor, variants.get(cid, "default")),
                    "manual": anchor in wardrobe.scenes,
                }
            )
    return rows


def change_outfit(ws: Workspace, char: dict, body: dict) -> dict:
    cid = char["id"]
    variants = {slot["id"]: slot["label"] for slot in char["variants"]}
    scenes = char["scenes"]
    path = ws.root / "outfits.json"
    book = Outfits.read(ws.root)
    wardrobe = book.root.setdefault(cid, Wardrobe())
    op = body.get("op")
    vid = body.get("variant", "")
    if not isinstance(vid, str) or (op != "create" and vid not in variants):
        raise ValueError("造型不存在，请刷新后重试")
    if op in ("create", "rename"):
        label = body.get("label")
        if (
            not isinstance(label, str)
            or not label.isprintable()
            or not 1 <= len(label.strip()) <= 30
        ):
            raise ValueError("造型名称应为 1 至 30 个可见字符")
        if op == "create":
            vid = "look_" + uuid4().hex[:12]
        if any(name == label.strip() and v != vid for v, name in variants.items()):
            raise ValueError("该角色已有同名造型")
        wardrobe.labels[vid] = label.strip()
    elif op == "assign":
        anchors = body.get("anchors")
        if (
            not isinstance(anchors, list)
            or not anchors
            or not all(isinstance(a, str) for a in anchors)
            or not set(anchors) <= {s["anchor"] for s in scenes}
        ):
            raise ValueError("请选择该角色出场的场景")
        if body.get("follow") is True:
            if len(anchors) != 1:
                raise ValueError("延续换装需要指定一个起始场景")
            idx = next(i for i, row in enumerate(scenes) if row["anchor"] == anchors[0])
            start = scenes[idx]
            anchors = list(anchors)
            for row in scenes[idx + 1 :]:
                if (
                    row["timeline"] != start["timeline"]
                    or row["manual"]
                    or row["variant"] != start["variant"]
                ):
                    break
                anchors.append(row["anchor"])
        wardrobe.scenes.update(dict.fromkeys(anchors, vid))
    elif op == "delete":
        if vid == "default":
            raise ValueError("默认造型不能删除")
        in_use = any(row["variant"] == vid for row in scenes) or vid in wardrobe.scenes.values()
        replacement = body.get("replacement") if in_use else "default"
        if not isinstance(replacement, str) or replacement not in variants or replacement == vid:
            raise ValueError("请为使用中的造型选择替代造型")
        wardrobe.labels.pop(vid, None)
        for mapping in (wardrobe.removed, wardrobe.scenes):
            for key, old in mapping.items():
                if old == vid:
                    mapping[key] = replacement
        wardrobe.removed[vid] = replacement
        vid = replacement
    else:
        raise ValueError("未知造型操作")
    book = Outfits.model_validate(book.model_dump())
    if op == "assign" or (op == "delete" and ws.default_pack_dir.is_dir()):
        with TemporaryDirectory(dir=ws.root.parent, prefix=".n2s-outfit-") as tmp:
            staged = Path(tmp)
            pack = staged / "pack"
            pkg = load_package(ws.default_pack_dir)
            save_package(pkg, pack)
            apply_outfits(ws, pkg, book)
            report = validate_package(
                pack, strict=True, vocab=load_vocab(extra_vocab=ws.extra_vocab)
            )
            if not report.ok:
                raise ValueError(next(i.message for i in report.issues if i.level == "error"))
            atomic_write_json(staged / path.name, book)
            _commit_build(staged, [(staged / path.name, path), (pack, ws.default_pack_dir)])
    else:
        atomic_write_json(path, book)
    return {"character": cid, "variant": vid}
