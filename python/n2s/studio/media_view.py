"""背景与音乐的素材视图（设计文档 6.16.3）。

- **背景以地点为管理单位**：故事包里的背景需求是“地点 × 时辰 × 天气”的组合，
  但作者只需要为每个地点准备一张基础图；时辰由运行时调色，天气由叠加层实现。
  因此本视图把同一地点的多个组合折叠为一行，状态取各组合中“最差”的一个，
  并列出每个组合的来源，便于发现“库里恰好有夜景图”这类可复用情况。
- **音乐以主题曲目为单位**：音乐需求按 ``tag`` 聚合（如 ``calm_slow``），
  环境音与音效单独成组，不提供生成，只走素材库与占位合成。

纯函数、只读；缺失或损坏的产物降级为空结果，不抛异常。
"""

import json
from pathlib import Path
from typing import Any

from n2s.studio.assets_view import (
    STATE_GEN,
    STATE_LIB,
    STATE_MISSING,
    STATE_PINNED,
    STATE_PLACEHOLDER,
    coverage_of,
)

STATE_BADNESS: dict[str, int] = {
    STATE_MISSING: 4,
    STATE_PLACEHOLDER: 3,
    STATE_GEN: 2,
    STATE_LIB: 1,
    STATE_PINNED: 0,
}


def _worst(states: list[str]) -> str:
    return max(states, key=lambda s: STATE_BADNESS.get(s, 3)) if states else STATE_MISSING


def location_details(pack_dir: Path) -> dict[str, dict[str, str]]:
    try:
        data = json.loads((Path(pack_dir) / "story" / "locations.json").read_text(encoding="utf-8"))
        return {
            str(loc["id"]): {
                "name": str(loc.get("display_name") or loc["id"]),
                "description": str(loc.get("description") or ""),
            }
            for loc in data.get("locations", [])
            if isinstance(loc, dict) and "id" in loc
        }
    except Exception:
        return {}


def background_locations(
    items: list[dict[str, Any]], names: dict[str, str]
) -> list[dict[str, Any]]:
    """按地点折叠背景需求。``state`` 为该地点所有组合中最差的来源状态。"""
    groups: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        if it.get("kind") != "background":
            continue
        groups.setdefault(str(it.get("location") or "unknown"), []).append(it)
    rows: list[dict[str, Any]] = []
    for loc, members in sorted(groups.items()):
        combos = [
            {
                "asset_id": m["id"],
                "time_of_day": m.get("time_of_day"),
                "state": m["state"],
                "file": m.get("file", ""),
                "sha256": m.get("sha256"),
            }
            for m in sorted(members, key=lambda x: x["id"])
        ]
        rows.append(
            {
                "location": loc,
                "name": names.get(loc, loc),
                "state": _worst([m["state"] for m in members]),
                "combos": combos,
                "combo_count": len(combos),
                "asset_id": members[0]["id"],
            }
        )
    return rows


def music_tracks(items: list[dict[str, Any]]) -> dict[str, Any]:
    """音乐按主题曲目聚合；环境音与音效单独成组。"""
    bgm: dict[str, dict[str, Any]] = {}
    recordings: dict[str, set[str]] = {}
    ambient: list[dict[str, Any]] = []
    sfx: dict[str, dict[str, Any]] = {}
    for it in items:
        kind = it.get("kind")
        tag = str(it.get("tag") or it["id"].split(".", 1)[-1])
        row = {"tag": tag, "asset_id": it["id"], "state": it["state"], "file": it.get("file", "")}
        if kind in ("bgm", "sfx"):
            track = (bgm if kind == "bgm" else sfx).setdefault(tag, row)
            files = recordings.setdefault(f"{kind}.{tag}", set())
            files.add(it.get("sha256") or it["id"])
            track["count"] = len(files)
        elif kind == "ambient":
            ambient.append(row)
    return {
        "bgm": [bgm[k] for k in sorted(bgm)],
        "ambient": sorted(ambient, key=lambda r: r["tag"]),
        "sfx": [sfx[k] for k in sorted(sfx)],
    }


def special_visuals(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """汇总高潮事件 CG 与关键信物特写需求。"""
    cgs: list[dict[str, Any]] = []
    props: list[dict[str, Any]] = []
    for it in items:
        kind = it.get("kind")
        if kind not in ("cg", "item"):
            continue
        row = {
            "asset_id": it["id"],
            "tag": str(it.get("tag") or it["id"].split(".", 1)[-1]),
            "state": it["state"],
            "file": it.get("file", ""),
            "prompt_hint": it.get("prompt_hint") or "",
            "characters": list(it.get("tags") or []),
        }
        if kind == "cg":
            cgs.append(row)
        else:
            props.append(row)
    return {
        "cgs": sorted(cgs, key=lambda r: r["asset_id"]),
        "items": sorted(props, key=lambda r: r["asset_id"]),
    }


def media_coverage(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "background": coverage_of([i for i in items if i.get("kind") == "background"]),
        "cg": coverage_of([i for i in items if i.get("kind") == "cg"]),
        "item": coverage_of([i for i in items if i.get("kind") == "item"]),
        "music": coverage_of([i for i in items if i.get("kind") in ("bgm", "ambient", "sfx")]),
    }
