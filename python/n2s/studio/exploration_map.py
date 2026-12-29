"""Prepare map artwork from StoryPackage locations and authoring selections."""

import base64
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from n2s.core.exploration_map import ROOT_AREA, MapHierarchy, map_directory, map_hints
from n2s.core.models import ChoiceBlock, StoryPackage
from n2s.llm import LLMClient, RenderedPrompt
from n2s.studio.image_gen import ImageRequest, prepare_style_reference


def map_locations(package: StoryPackage) -> list[dict[str, Any]]:
    locations = {loc.id: loc for loc in package.locations}
    titles: dict[str, list[str]] = {}
    frequency: Counter[str] = Counter()
    exploration_sites: Counter[str] = Counter()
    for scene in package.scenes.values():
        if scene.timeline != "present":
            continue
        if scene.location_id in locations:
            titles.setdefault(scene.location_id, [])
            if not scene.id.startswith("sc_explore_"):
                frequency[scene.location_id] += 1
            if scene.title not in titles[scene.location_id] and not scene.id.startswith(
                "sc_explore_"
            ):
                titles[scene.location_id].append(scene.title)
        for block in scene.blocks:
            if not isinstance(block, ChoiceBlock):
                continue
            if block.extensions.get("presentation") != "exploration_map":
                continue
            for option in block.options:
                if option.id == block.extensions.get("continue_option_id"):
                    continue
                target = package.scenes.get(option.to or "")
                loc_id = (target and target.location_id) or option.extensions.get("location_id")
                if isinstance(loc_id, str) and loc_id in locations:
                    exploration_sites[loc_id] += 1
    keys = dict.fromkeys([*exploration_sites, *titles, *locations])
    return [
        {
            "id": key,
            "name": locations[key].display_name,
            "description": locations[key].description,
            "scene_titles": titles.get(key, [])[:4],
            "has_visits": key in exploration_sites,
            "visits": exploration_sites[key],
            "frequency": frequency[key],
            "regions": regions,
            "landmark": landmark,
            "aliases": aliases,
        }
        for key in keys
        for regions, landmark, aliases in [map_hints(locations[key])]
    ]


def map_request(
    locations: list[dict[str, Any]],
    *,
    story_brief: str,
    style: str,
    geography: str = "",
    reference: bytes | None = None,
) -> ImageRequest:
    by_id = {row["id"]: row["name"] for row in locations if "id" in row}
    lines = []
    seen: set[str] = set()
    for site in locations:
        if site.get("id") in seen:
            continue
        group = [key for key in site.get("group", []) if key in by_id]
        seen.update(group)
        name = (
            "、".join(by_id[key] for key in group) + "（共用一处地标）" if group else site["name"]
        )
        lines.append(f"- {name}：{site['description'][:160]}".rstrip("："))
    sites = "\n".join(lines)
    prompt = (
        "把这部二维视觉小说的舞台背景镜头拉高、拉远，绘制一张横向的区域鸟瞰场景。"
        "整幅画使用同一略倾斜的高机位、统一透视和光照，可同时辨认地形、屋顶和建筑立面。"
        "按区域描述让河流、街巷、小路、桥梁和地势自然连起来，让每处地标在空间中有明确归属。"
        "同一建筑的楼层、房间和门口归在同一处可识别的外观中。"
        "保持舞台背景的笔触、配色、材质和环境细节。"
        "如有参考图，沿用其画风与相关地点的建筑特征，用区域鸟瞰机位重新构图。"
        "绘制满幅的连续场景背景，禁止文字、图标、人物、框和图例。\n"
        f"作品背景：{story_brief[:800]}\n画风：{style}\n区域和地理关系：{geography}\n"
        f"构图涉及的地点：\n{sites}"
    )
    return ImageRequest(
        prompt=prompt,
        negative=(
            "text, typography, UI, icons, people, portraits, parchment, grid, diagram, "
            "separate tiles, landmark collage, border"
        ),
        width=2560,
        height=1440,
        label="bg/exploration-map",
        portrait=False,
        reference=reference,
    )


def area_catalog(
    package: StoryPackage, hierarchy: MapHierarchy, area_id: str
) -> list[dict[str, Any]]:
    area = next((node for node in hierarchy.areas if node.id == area_id), None)
    if area is None:
        raise ValueError("地图区域已变化，请刷新")
    assigned = {site for node in hierarchy.areas for site in node.location_ids}
    allowed = set(area.location_ids)
    sites = map_locations(package)
    if area_id == ROOT_AREA:
        allowed |= {row["id"] for row in sites} - assigned
    owners = {key: node.id for node in hierarchy.areas for key in node.location_ids}
    parents = {node.id: node.parent_id for node in hierarchy.areas}
    visits: Counter[str] = Counter()
    for row in sites:
        owner = owners.get(row["id"])
        while owner:
            visits[owner] += row["visits"]
            owner = parents[owner]
    catalog = [
        {
            "id": child.id,
            "name": child.name,
            "description": "、".join(
                row["name"] for row in sites if row["id"] in child.location_ids
            ),
            "has_visits": visits[child.id] > 0,
            "visits": visits[child.id],
            "kind": "area",
        }
        for child in hierarchy.areas
        if child.parent_id == area_id
    ] + [row for row in sites if row["id"] in allowed]
    ranked = sorted(
        catalog,
        key=lambda row: (-row["visits"], row.get("kind") != "area", -row.get("frequency", 0)),
    )
    grouped = {key: group for group in area.groups for key in group}
    for i, row in enumerate(ranked):
        row["recommended"] = i < 12 or row["has_visits"] or row.get("kind") == "area"
        row["group"] = grouped.get(row["id"], [])
        row["pending"] = (
            area_id == ROOT_AREA and row["id"] not in assigned and row.get("kind") != "area"
        )
    return ranked


def landmark_suggestions(catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[tuple[str, ...], str], list[str]] = defaultdict(list)
    for row in catalog:
        if row.get("kind") == "area" or row["group"]:
            continue
        for label in dict.fromkeys([row["name"], row["landmark"], *row["aliases"]]):
            if label:
                buckets[tuple(row["regions"]), label].append(row["id"])
    suggestions = []
    used: set[str] = set()
    for (_, label), ids in sorted(buckets.items(), key=lambda item: -len(item[1])):
        if len(ids) >= 2 and not used.intersection(ids):
            suggestions.append({"name": label, "ids": ids})
            used.update(ids)
    return suggestions


def map_candidates_dir(workspace: Path, area_id: str = ROOT_AREA) -> Path:
    return map_directory(workspace, area_id) / "candidates"


def read_map_candidate(
    workspace: Path, candidate: str, area_id: str = ROOT_AREA
) -> tuple[dict[str, Any], bytes] | None:
    if not re.fullmatch(r"r\d+_[0-3]", candidate):
        return None
    path = map_candidates_dir(workspace, area_id) / candidate
    if not path.with_suffix(".json").is_file() or not path.with_suffix(".png").is_file():
        return None
    return json.loads(path.with_suffix(".json").read_bytes()), path.with_suffix(".png").read_bytes()


def list_map_candidates(workspace: Path, area_id: str = ROOT_AREA) -> list[dict[str, Any]]:
    paths = sorted(map_candidates_dir(workspace, area_id).glob("*.json"), reverse=True)
    return [json.loads(path.read_bytes()) for path in paths if path.with_suffix(".png").is_file()]


class VisibleLandmark(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    x: float = Field(ge=0, le=1, strict=True)
    y: float = Field(ge=0, le=1, strict=True)
    feature: str = Field(min_length=1, max_length=120)


class VisualLandmarks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    landmarks: list[VisibleLandmark]


def locate_landmarks(
    llm: LLMClient, png: bytes, sites: list[dict[str, Any]], geography: str
) -> dict[str, list[float]]:
    image = base64.b64encode(prepare_style_reference(png)).decode("ascii")
    data = [
        {"id": site["id"], "name": site["name"], "description": site["description"][:180]}
        for site in sites
    ]
    prompt = RenderedPrompt(
        system=(
            "根据成图找出实际可辨认的场景地标。只返回候选表中已有的 id，附实际可见特征。"
            "x 从图像左边 0 到右边 1，y 从顶部 0 到底部 1，落在可辨认的入口或建筑中心。"
            "室内地点从外部无法分辨时，只有确定属于同一可见建筑才共用该建筑落点。"
            "地理关系只用于辨认，不要把文字中的位置直接当成成图坐标。"
            "看不到图、地标没有画出或分不清时省略。没有可辨认地点就返回空 landmarks。"
        ),
        user=f"区域关系：{geography}\n待识别的地点：{json.dumps(data, ensure_ascii=False)}",
        json_schema=VisualLandmarks.model_json_schema(),
        schema_name="VisualLandmarks",
        image_data_url=f"data:image/png;base64,{image}",
    )
    result = llm.complete(prompt, VisualLandmarks, stage="map_landmarks").parsed
    allowed = {site["id"] for site in sites}
    counts: dict[str, int] = {}
    for item in result.landmarks:
        counts[item.id] = counts.get(item.id, 0) + 1
    return {
        item.id: [round(item.x, 4), round(item.y, 4)]
        for item in result.landmarks
        if item.id in allowed and counts[item.id] == 1 and item.feature.strip()
    }
