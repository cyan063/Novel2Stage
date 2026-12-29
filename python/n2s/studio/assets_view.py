"""素材需求清单（设计文档 6.16.3）：把已构建的故事包与补丁翻译为“需求 + 来源状态”。

只读、纯函数、不调用生成后端；缺失或损坏的产物一律降级为空清单，不抛异常。

来源状态（开放集合，客户端遇到未知值按字面显示）：
- ``lib``         素材库命中（resolver 为 ``local_library``）
- ``gen``         已生成（resolver 为生成后端，或带生成者信息）
- ``placeholder`` 占位
- ``pinned``      已锁定（``set_asset`` 补丁指向该素材）
- ``missing``     需求存在但包内没有对应条目
- ``unused``      本作品剧情没有用到的表情（可选扩充，不计入缺口与覆盖率）

“缺口”只指**本作品实际用到**的表情里仍是占位的那部分：故事包只会为剧情中出现过的表情推导素材需求，
为没用到的表情生成素材既不会进入故事包，也只是白花钱。
"""

import json
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from n2s.core.exploration_map import MAP_ASSET_ID
from n2s.core.expression_fallback import EXPRESSION_FALLBACK_CHAIN, resolve_expression_fallback
from n2s.core.models import SceneBlock, StoryPackage
from n2s.core.stage_state import StageSnapshot
from n2s.core.vocab import load_vocab

STATE_LIB = "lib"
STATE_GEN = "gen"
STATE_PLACEHOLDER = "placeholder"
STATE_PINNED = "pinned"
STATE_MISSING = "missing"
STATE_UNUSED = "unused"

KIND_ORDER = ("portrait", "background", "cg", "item", "bgm", "ambient", "sfx")
IMPORTANCE_POLICY: dict[str, dict[str, Any]] = {
    "lead": {"label": "主角", "expressions": None, "note": "全套表情 + 服装变体"},
    "key": {"label": "关键人物", "expressions": 8, "note": "常用表情，其余走回退链"},
    "support": {"label": "配角", "expressions": 4, "note": "默认 + 少量常用表情"},
    "extra": {"label": "路人", "expressions": 0, "note": "使用类型立绘库，不单独生成"},
}
COMMON_EXPRESSIONS: tuple[str, ...] = (
    "neutral",
    "happy",
    "sad",
    "angry",
    "surprised",
    "serious",
    "thinking",
    "afraid",
)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def entry_state(entry: dict[str, Any], pinned_ids: set[str]) -> str:
    """单个已解析素材的来源状态。"""
    if str(entry.get("id", "")) in pinned_ids:
        return STATE_PINNED
    resolver = str(entry.get("resolver", ""))
    ext = entry.get("extensions", {}) if isinstance(entry.get("extensions"), dict) else {}
    if resolver == "placeholder":
        return STATE_PLACEHOLDER
    if resolver == "local_library":
        return STATE_GEN if ext.get("generated") else STATE_LIB
    return STATE_GEN


def pinned_asset_ids(overrides: Any) -> set[str]:
    """从 ``overrides.json`` 取出被 ``set_asset`` 锁定的素材 id。"""
    out: set[str] = set()
    entries = overrides.get("entries", []) if isinstance(overrides, dict) else []
    for e in entries if isinstance(entries, list) else []:
        if isinstance(e, dict) and e.get("op") == "set_asset" and e.get("target"):
            out.add(str(e["target"]))
            if e.get("value"):
                out.add(str(e["value"]))
    return out


@dataclass
class ChapterArt:
    chapter_ids: list[str]
    portraits: dict[str, dict[str, set[str]]]
    assets: set[str]

    def uses_media(self, row: dict[str, Any]) -> bool:
        return any(c["asset_id"] in self.assets for c in row["combos"])


def chapter_art(package: StoryPackage, chapter_ids: list[str]) -> ChapterArt:
    """Read the selected scenes, including choice alternatives, without repricing the whole cast."""
    if (
        not isinstance(chapter_ids, list)
        or not chapter_ids
        or not all(isinstance(cid, str) for cid in chapter_ids)
    ):
        raise ValueError("请选择已加入作品的章节")
    selected = set(chapter_ids)
    ids = [c.id for c in package.chapters if c.id in selected]
    if len(ids) != len(chapter_ids):
        raise ValueError("章节范围已变化，请重新选择已加入作品的章节")
    result = ChapterArt(ids, {}, set())
    people = {p.id: p for p in package.characters}
    requests = {a.id: a.request for a in package.assets if a.kind == "portrait"}
    vocab = load_vocab()

    def portrait(cid: str, variant: str | None, expression: str | None) -> None:
        if cid not in people:
            return
        slot, expr = variant or "default", expression or "neutral"
        links = people[cid].asset_ids
        key = expr if slot == "default" else f"{slot}.{expr}"
        request = requests.get(links.get(key) or links.get("neutral"))
        owner = request.character if request and request.character else cid
        variants = result.portraits.setdefault(owner, {})
        variants.setdefault("default", set())
        variants.setdefault(slot, set()).add(expr)

    def visit(blocks: Sequence[SceneBlock], stage: StageSnapshot, variants: dict[str, str]) -> None:
        for block in blocks:
            if block.type == "choice":
                for option in block.options:
                    visit(option.blocks, deepcopy(stage), variants)
            elif block.type == "command":
                if block.asset and block.command in ("background", "item_popup"):
                    result.assets.add(block.asset)
                for cid in block.extensions.get("n2s.cg_characters", []):
                    portrait(cid, variants.get(cid), None)
                cid = block.character
                stage.apply_command(
                    block, set(), default_variant=variants.get(cid) if cid else None
                )
                if cid and (member := stage.on_stage.get(cid)) and member.visible:
                    portrait(cid, member.variant, member.expression)
            elif block.type in ("dialogue", "thought", "narration"):
                cid = block.actor if block.type == "narration" else block.speaker
                if cid and (member := stage.on_stage.get(cid)) and member.visible:
                    portrait(cid, member.variant, block.expression)
                for cue in stage.settle_performances(block, vocab):
                    for step in cue.steps:
                        if step.expression:
                            portrait(cue.actor, stage.on_stage[cue.actor].variant, step.expression)

    for scene in package.scenes.values():
        if scene.chapter_id in selected:
            visit(scene.blocks, StageSnapshot(), scene.character_variants)
    return result


def build_requirements(
    pack_dir: Path,
    overrides: Any,
    *,
    char_importance: dict[str, str] | None = None,
    char_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    """读取故事包素材清单，返回按类别分组的需求清单与覆盖率。"""
    assets_doc = _read_json(Path(pack_dir) / "story" / "assets.json")
    raw_assets = assets_doc.get("assets", []) if isinstance(assets_doc, dict) else []
    pinned = pinned_asset_ids(overrides)
    importance = char_importance or {}
    names = char_names or {}

    items: list[dict[str, Any]] = []
    for entry in raw_assets if isinstance(raw_assets, list) else []:
        if not isinstance(entry, dict) or entry.get("id") == MAP_ASSET_ID:
            continue
        req = entry.get("request", {}) if isinstance(entry.get("request"), dict) else {}
        kind = str(entry.get("kind", req.get("kind", "")))
        state = entry_state(entry, pinned)
        char_id = req.get("character")
        items.append(
            {
                "id": str(entry.get("id", "")),
                "kind": kind,
                "state": state,
                "file": str(entry.get("file", "")),
                "sha256": entry.get("sha256"),
                "resolver": str(entry.get("resolver", "")),
                "license_ref": str(entry.get("license_ref", "")),
                "character": char_id,
                "character_name": names.get(str(char_id), str(char_id)) if char_id else None,
                "importance": importance.get(str(char_id), "support") if char_id else None,
                "expression": req.get("expression"),
                "fallback_expression": (entry.get("extensions") or {}).get("fallback_expression"),
                "fallback_variant": (entry.get("extensions") or {}).get("fallback_variant"),
                "variant": req.get("variant"),
                "location": req.get("location"),
                "time_of_day": req.get("time_of_day"),
                "tag": req.get("tag"),
                "tags": list(req.get("tags") or []),
                "prompt_hint": req.get("prompt_hint"),
                "sprite_metrics": (entry.get("extensions") or {}).get("sprite_metrics"),
            }
        )
    items.sort(
        key=lambda x: (KIND_ORDER.index(x["kind"]) if x["kind"] in KIND_ORDER else 99, x["id"])
    )

    by_kind: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        by_kind.setdefault(it["kind"], []).append(it)
    coverage = {kind: coverage_of(rows) for kind, rows in by_kind.items()}
    return {"items": items, "by_kind": by_kind, "coverage": coverage, "total": len(items)}


def visual_gaps(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Report stand-in portraits as pending and count shared backgrounds by location."""
    masters: list[dict[str, Any]] = []
    expressions: list[dict[str, Any]] = []
    backgrounds: dict[str, dict[str, Any]] = {}
    cgs: list[dict[str, Any]] = []
    prop_items: list[dict[str, Any]] = []
    for row in items:
        missing = row["state"] in (STATE_PLACEHOLDER, STATE_MISSING)
        if (
            row["kind"] == "portrait"
            and row.get("importance") != "extra"
            and (missing or _portrait_uses_fallback(row))
        ):
            target = masters if (row["expression"] or "neutral") == "neutral" else expressions
            target.append(row)
        elif row["kind"] == "background" and missing:
            location = row.get("location") or row["id"]
            background = backgrounds.setdefault(location, {"location": location, "asset_ids": []})
            background["asset_ids"].append(row["id"])
        elif row["kind"] == "cg" and missing:
            cgs.append(row)
        elif row["kind"] == "item" and missing:
            prop_items.append(row)
    return {
        "masters": masters,
        "expressions": expressions,
        "backgrounds": list(backgrounds.values()),
        "cgs": cgs,
        "items": prop_items,
    }


def _portrait_uses_fallback(row: dict[str, Any]) -> bool:
    return row["state"] != STATE_PINNED and bool(
        row.get("fallback_expression") or row.get("fallback_variant")
    )


def coverage_of(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """立绘回退只保证能播放，不计入精确覆盖率。"""
    rows = [r for r in rows if r["state"] != STATE_UNUSED]
    total = len(rows)
    fallback = sum(
        _portrait_uses_fallback(r)
        for r in rows
        if r["state"] not in (STATE_PLACEHOLDER, STATE_MISSING)
    )
    real = sum(1 for r in rows if r["state"] not in (STATE_PLACEHOLDER, STATE_MISSING)) - fallback
    return {
        "total": total,
        "real": real,
        "fallback": fallback,
        "placeholder": sum(1 for r in rows if r["state"] == STATE_PLACEHOLDER),
        "missing": sum(1 for r in rows if r["state"] == STATE_MISSING),
        "ratio": round(real / total, 3) if total else 0.0,
    }


def portrait_grid(
    items: list[dict[str, Any]],
    character: str,
    importance: str,
    expressions: list[str],
    *,
    generated: set[str] | None = None,
    variant: str = "default",
) -> list[dict[str, Any]]:
    """某角色的表情格：每个格子给出来源状态、是否被剧情用到与回退提示。

    - 剧情用到的表情：来源状态取自故事包条目（库命中 / 已生成 / 占位 / 已锁定）；
    - 剧情没用到、但已有生成素材：状态为 ``gen``，``used`` 为假（已备好，待剧情用到）；
    - 剧情没用到且无素材：状态为 ``unused``，不是缺口；
    通过回退链给出“回退：X”，让作者知道缺的不等于画面空缺。
    """
    mine = {
        str(it.get("expression") or "neutral"): it
        for it in items
        if it["kind"] == "portrait"
        and it.get("character") == character
        and (it.get("variant") or "default") == variant
    }
    ready = {str(e) for e in (generated or set())}
    have = [
        e for e, item in mine.items() if item["state"] not in (STATE_PLACEHOLDER, STATE_MISSING)
    ] + list(ready)
    cells: list[dict[str, Any]] = []
    for expr in expressions:
        it = mine.get(expr)
        if it is not None:
            cells.append(
                {
                    "expression": expr,
                    "state": STATE_MISSING if _portrait_uses_fallback(it) else it["state"],
                    "asset_id": it["id"],
                    "used": True,
                    "fallback": it.get("fallback_expression"),
                }
            )
        elif expr in ready:
            cells.append(
                {
                    "expression": expr,
                    "state": STATE_GEN,
                    "asset_id": None,
                    "used": False,
                    "fallback": None,
                }
            )
        else:
            fb = resolve_expression_fallback(expr, have)
            cells.append(
                {
                    "expression": expr,
                    "state": STATE_UNUSED,
                    "asset_id": None,
                    "used": False,
                    "fallback": fb if fb and fb != expr else None,
                }
            )
    cells.sort(key=lambda c: (not c["used"], c["state"] == STATE_UNUSED))
    return cells


def expressions_for(importance: str, all_expressions: list[str]) -> list[str]:
    """按重要度裁剪需要关注的表情集合（路人为空：不单独生成）。"""
    policy = IMPORTANCE_POLICY.get(importance, IMPORTANCE_POLICY["support"])
    limit = policy["expressions"]
    pool = list(all_expressions) or list(EXPRESSION_FALLBACK_CHAIN)
    if limit is None:
        return pool
    if limit == 0:
        return []
    common = [e for e in COMMON_EXPRESSIONS if e in pool]
    return (common or pool)[:limit]


def gap_ids(grid: list[dict[str, Any]]) -> list[str]:
    """“只补缺口”的目标：剧情用到、但仍是占位或缺失的表情。

    ``unused`` 不是缺口（剧情用不到）；``lib`` / ``gen`` / ``pinned`` 已有真实来源，不动。
    """
    return [
        c["expression"]
        for c in grid
        if c.get("used", True)
        and not c.get("has_local", c.get("pending"))
        and c["state"] in (STATE_PLACEHOLDER, STATE_MISSING)
    ]
