"""Workspace exploration plans and portable artwork with location anchors."""

import json
import os
import re
import tempfile
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from n2s.core.io import atomic_write_json
from n2s.core.models import (
    AssetEntry,
    AssetRequest,
    AssetsFile,
    LicenseEntry,
    LicensesFile,
    LocationSpec,
    StoryPackage,
)

MAP_ASSET_ID = "bg.n2s.exploration_map"
MAP_LICENSE_ID = "exploration_map"
ROOT_AREA = "root"


class MapArea(BaseModel):
    id: str = Field(pattern=r"^(?:root|area_[a-f0-9]{12})$")
    name: str = Field(min_length=1, max_length=80)
    parent_id: str | None = None
    location_ids: list[str] = Field(default_factory=list)
    groups: list[list[str]] = Field(default_factory=list)


class MapHierarchy(BaseModel):
    areas: list[MapArea] = Field(default_factory=lambda: [MapArea(id=ROOT_AREA, name="总地图")])
    previous: list[MapArea] | None = None
    auto_regions: bool = True
    undo_auto_regions: bool = True

    @model_validator(mode="after")
    def check_tree(self) -> "MapHierarchy":
        by_id = {area.id: area for area in self.areas}
        if len(by_id) != len(self.areas) or ROOT_AREA not in by_id or by_id[ROOT_AREA].parent_id:
            raise ValueError("地图需要唯一的根节点和区域 ID")
        locations: set[str] = set()
        for area in self.areas:
            own = set(area.location_ids)
            if len(own) != len(area.location_ids) or locations.intersection(own):
                raise ValueError("同一个剧情地点只能归属一张地图")
            for group in area.groups:
                if len(group) < 2 or len(set(group)) != len(group) or not own.issuperset(group):
                    raise ValueError("共用地标的地点必须唯一且位于同一区域")
                own.difference_update(group)
            locations.update(area.location_ids)
            seen = {area.id}
            node = area
            while node.id != ROOT_AREA:
                parent = node.parent_id
                if parent not in by_id or parent in seen:
                    raise ValueError("地图层级存在缺失的父节点或循环")
                seen.add(parent)
                node = by_id[parent]
        return self


def map_directory(workspace: Path, area_id: str = ROOT_AREA) -> Path:
    root = workspace / "generated" / "exploration-map"
    if area_id != ROOT_AREA:
        if not re.fullmatch(r"area_[a-f0-9]{12}", area_id):
            raise ValueError("无效的地图区域 ID")
        root = root / "areas" / area_id
    if os.name == "nt":
        absolute = str(root.absolute())
        # A selected artwork adds a separator, 64 hex digits and ".png".
        if len(absolute) + 69 >= 260 and not absolute.startswith("\\\\?\\"):
            prefix = "\\\\?\\UNC\\" if absolute.startswith("\\\\") else "\\\\?\\"
            return Path(prefix + (absolute[2:] if absolute.startswith("\\\\") else absolute))
    return root


def map_hierarchy_path(workspace: Path) -> Path:
    return map_directory(workspace) / "hierarchy.json"


def load_map_hierarchy(workspace: Path) -> MapHierarchy:
    path = map_hierarchy_path(workspace)
    return MapHierarchy.model_validate_json(path.read_bytes()) if path.is_file() else MapHierarchy()


def map_hints(location: LocationSpec) -> tuple[list[str], str, list[str]]:
    hints = location.extensions.get("map")
    hints = hints if isinstance(hints, dict) else {}
    regions = hints.get("regions")
    if not regions or not isinstance(regions, list) or not all(isinstance(x, str) for x in regions):
        regions = re.split(r"\s*(?:/|／|>|＞|→|::)\s*", location.display_name)[:-1]
    landmark = hints.get("landmark")
    aliases = hints.get("aliases")
    return (
        [r.strip() for r in regions[:4] if 0 < len(r.strip()) <= 80],
        landmark.strip() if isinstance(landmark, str) else "",
        [a for a in aliases if isinstance(a, str) and a] if isinstance(aliases, list) else [],
    )


def organize_regions(
    package: StoryPackage, workspace: Path, hierarchy: MapHierarchy
) -> MapHierarchy:
    """Only unassigned sites without existing artwork may enter inferred regions."""
    nodes = hierarchy.model_copy(deep=True).areas
    claimed = {key for node in nodes for key in node.location_ids}
    selected = selected_map(workspace)
    if selected:
        claimed.update(row["id"] for row in selected[0]["locations"])
    paths = {loc.id: tuple(map_hints(loc)[0]) for loc in package.locations if loc.id not in claimed}
    counts = Counter(path[:i] for path in paths.values() for i in range(1, len(path) + 1))
    children = {(node.parent_id, node.name): node for node in nodes}
    root = next(node for node in nodes if node.id == ROOT_AREA)
    for key, path in sorted(paths.items()):
        owner = root
        for depth, name in enumerate(path, 1):
            parent = owner.id
            child = children.get((parent, name))
            digest = sha256(f"{parent}/{name}".encode()).hexdigest()[:12]
            area_id = f"area_{digest}"
            if child is None:
                if counts[path[:depth]] < 2:
                    break
                child = MapArea(id=area_id, parent_id=parent, name=name)
                nodes.append(child)
                children[parent, name] = child
            elif child.id != area_id:
                break
            owner = child
        if owner is not root:
            owner.location_ids.append(key)
    if nodes == hierarchy.areas:
        return hierarchy
    return MapHierarchy(areas=nodes, previous=hierarchy.areas, undo_auto_regions=False)


def map_asset_id(area_id: str) -> str:
    return MAP_ASSET_ID if area_id == ROOT_AREA else f"{MAP_ASSET_ID}.{area_id}"


class VisitDialogue(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    character_id: str = Field(min_length=1)
    location_id: str = Field(min_length=1)
    dialogue: list[str] = Field(min_length=1, max_length=20)
    label: str = Field(default="", max_length=80)


VisitId = Annotated[
    str, Field(pattern=r"^(?:visit_[a-z0-9_]{1,64}|explore_[0-9a-f]{12}_[0-9a-f]{12})$")
]


def exploration_id(anchor: str) -> str:
    return "explore_" + sha256(anchor.encode()).hexdigest()[:12]


class ExplorationVisit(VisitDialogue):
    id: VisitId | None = None
    after_visit: VisitId | None = None

    def option_id(self, anchor: str, redirects: dict[str, str]) -> str:
        if self.id:
            return self.id
        character = redirects.get(self.character_id, self.character_id)
        pair = sha256(f"{self.location_id}:{character}".encode()).hexdigest()[:12]
        return f"{exploration_id(anchor)}_{pair}"


class ExplorationWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    after_segment_id: str
    anchor_sha256: str
    next_paragraph_id: str
    visits: list[ExplorationVisit] = Field(min_length=1, max_length=128)


class ExplorationPlan(BaseModel):
    windows: list[ExplorationWindow] = Field(default_factory=list)
    disabled_anchors: list[str] = Field(default_factory=list)


def visit_link_errors(
    windows: list[ExplorationWindow], order: dict[str, int], redirects: dict[str, str]
) -> dict[str, str]:
    """Resolve prerequisite visits in source order, independent of row order within a map."""
    ordered = sorted(
        (window for window in windows if window.after_segment_id in order),
        key=lambda window: order[window.after_segment_id],
    )
    groups = [
        [
            (visit.option_id(window.after_segment_id, redirects), visit.after_visit)
            for visit in window.visits
        ]
        for window in ordered
    ]
    counts = Counter(key for group in groups for key, _ in group)
    errors = {key: "拜访标识重复" for key, count in counts.items() if count > 1}
    reachable: set[str] = set()
    for group in groups:
        pending = {key: parent for key, parent in group if key not in errors}
        while pending:
            ready = {
                key for key, parent in pending.items() if parent is None or parent in reachable
            }
            if not ready:
                for key, parent in pending.items():
                    if parent not in counts:
                        errors[key] = f"找不到前置拜访 {parent}"
                    elif parent not in pending and parent not in errors:
                        errors[key] = f"前置拜访 {parent} 位于后面的原文入口"
                    else:
                        errors[key] = f"前置拜访 {parent} 的依赖链有循环或无法到达"
                break
            reachable.update(ready)
            for key in ready:
                del pending[key]
    return errors


class AutomaticExplorationEntry(BaseModel):
    fingerprint: str
    window: ExplorationWindow | None


class AutomaticExploration(BaseModel):
    entries: dict[str, AutomaticExplorationEntry] = Field(default_factory=dict)


AUTOMATIC_EXPLORATION_FILE = "45_exploration_auto.json"


def exploration_plan_path(workspace: Path) -> Path:
    return workspace / "exploration.json"


def load_exploration_plan(workspace: Path) -> ExplorationPlan:
    path = exploration_plan_path(workspace)
    if not path.is_file():
        return ExplorationPlan()
    return ExplorationPlan.model_validate_json(path.read_bytes())


def load_automatic_exploration(artifacts: Path) -> AutomaticExploration:
    path = artifacts / AUTOMATIC_EXPLORATION_FILE
    if not path.is_file():
        return AutomaticExploration()
    return AutomaticExploration.model_validate_json(path.read_bytes())


def effective_exploration(
    authored: ExplorationPlan, automatic: AutomaticExploration
) -> ExplorationPlan:
    windows = {
        anchor: entry.window
        for anchor, entry in automatic.entries.items()
        if entry.window is not None and anchor not in authored.disabled_anchors
    }
    windows.update({window.after_segment_id: window for window in authored.windows})
    return ExplorationPlan(windows=list(windows.values()))


def selected_map(workspace: Path, area_id: str = ROOT_AREA) -> tuple[dict[str, Any], Path] | None:
    root = map_directory(workspace, area_id)
    try:
        data = json.loads((root / "selected.json").read_bytes())
        digest = data["sha256"]
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            return None
        image = root / f"{digest}.png"
        if image.is_file():
            return data, image
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def save_map(
    workspace: Path, png: bytes, metadata: dict[str, Any], area_id: str = ROOT_AREA
) -> dict[str, Any]:
    root = map_directory(workspace, area_id)
    root.mkdir(parents=True, exist_ok=True)
    digest = sha256(png).hexdigest()
    image = root / f"{digest}.png"
    if not image.exists():
        temp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=root, suffix=".png", delete=False) as pending:
                temp = Path(pending.name)
                pending.write(png)
            temp.replace(image)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
    data = {**metadata, "sha256": digest}
    atomic_write_json(root / "selected.json", data)
    return data


def is_map_point(point: object) -> bool:
    return (
        isinstance(point, list)
        and len(point) == 2
        and all(type(value) in (int, float) and 0 <= value <= 1 for value in point)
    )


def map_positions(data: dict[str, Any]) -> dict[str, list[float]]:
    """Read anchors tied to this image, including layouts saved by older Studio versions."""
    positions = data.get("positions")
    rows = data["locations"]
    if positions is None:
        positions = {row["id"]: [row.get("x"), row.get("y")] for row in rows}
    return {
        row["id"]: positions[row["id"]] for row in rows if is_map_point(positions.get(row["id"]))
    }


def group_positions(
    points: dict[str, list[float]], groups: list[list[str]]
) -> dict[str, list[float]]:
    result = points.copy()
    for members in groups:
        anchor = next((points[k] for k in members if k in points), None)
        if anchor is not None:
            result.update(dict.fromkeys(members, anchor))
    return result


def validate_map_extension(spec: dict[str, Any], package: StoryPackage) -> None:
    if "areas" not in spec:
        return
    areas = spec["areas"]
    if not isinstance(areas, dict) or spec.get("root_area") != ROOT_AREA:
        raise ValueError("地图层级缺少根区域")
    if not all(isinstance(area, dict) for area in areas.values()):
        raise ValueError("地图区域必须是对象")
    hierarchy = MapHierarchy.model_validate(
        {"areas": [{**area, "id": area_id} for area_id, area in areas.items()]}
    )
    locations = {location.id for location in package.locations}
    backgrounds = {asset.id for asset in package.assets if asset.kind == "background"}
    for node in hierarchy.areas:
        area = areas[node.id]
        children = {other.id for other in hierarchy.areas if other.parent_id == node.id}
        if not set(node.location_ids) <= locations:
            raise ValueError(f"地图区域 {node.name} 引用了不存在的剧情地点")
        if area.get("background_asset") is not None and area["background_asset"] not in backgrounds:
            raise ValueError(f"地图区域 {node.name} 引用了不存在的底图")
        for key, valid_ids in (("locations", set(node.location_ids)), ("portals", children)):
            points = area.get(key, {})
            if (
                not isinstance(points, dict)
                or not points.keys() <= valid_ids
                or not all(is_map_point(point) for point in points.values())
            ):
                raise ValueError(f"地图区域 {node.name} 的落点有无效引用或坐标")


def _bundle_art(
    package: StoryPackage,
    pack_dir: Path,
    selected: tuple[dict[str, Any], Path],
    area_id: str,
) -> str:
    data, image = selected
    png = image.read_bytes()
    if sha256(png).hexdigest() != data["sha256"]:
        raise ValueError("探索地图图片与保存的版本不一致")
    relative = f"assets/bg/exploration_map_{data['sha256'][:16]}.png"
    (pack_dir / relative).parent.mkdir(parents=True, exist_ok=True)
    (pack_dir / relative).write_bytes(png)
    asset_id = map_asset_id(area_id)
    license_id = MAP_LICENSE_ID if area_id == ROOT_AREA else f"{MAP_LICENSE_ID}.{area_id}"
    package.assets = [asset for asset in package.assets if asset.id != asset_id]
    package.assets.append(
        AssetEntry(
            id=asset_id,
            kind="background",
            file=relative,
            sha256=data["sha256"],
            request=AssetRequest(kind="background"),
            license_ref=license_id,
            resolver="generated",
        )
    )
    package.licenses[license_id] = LicenseEntry.model_validate(data["license"])
    return asset_id


def bundle_map(
    package: StoryPackage, pack_dir: Path, workspace: Path, *, automatic: bool = False
) -> MapHierarchy | None:
    """Return inferred workspace changes for publication only after package validation."""
    hierarchy = load_map_hierarchy(workspace)
    original = hierarchy
    if automatic and hierarchy.auto_regions and len(package.locations) > 12:
        hierarchy = organize_regions(package, workspace, hierarchy)
    selected_root = selected_map(workspace)
    grouped = any(area.groups for area in hierarchy.areas)
    if len(hierarchy.areas) == 1 and selected_root is None and not grouped:
        return None
    location_ids = {location.id for location in package.locations}
    areas: dict[str, Any] = {}
    assigned = {location for area in hierarchy.areas for location in area.location_ids}
    for area in hierarchy.areas:
        area_locations = set(area.location_ids) & location_ids
        if area.id == ROOT_AREA:
            area_locations |= location_ids - assigned
        children = {child.id for child in hierarchy.areas if child.parent_id == area.id}
        selected = selected_root if area.id == ROOT_AREA else selected_map(workspace, area.id)
        points = map_positions(selected[0]) if selected else {}
        groups = []
        for group in area.groups:
            members = [key for key in group if key in area_locations]
            if len(members) < 2:
                continue
            groups.append(members)
        points = group_positions(points, groups)
        areas[area.id] = {
            "name": area.name,
            "parent_id": area.parent_id,
            "location_ids": sorted(area_locations),
            "locations": {key: point for key, point in points.items() if key in area_locations},
            "portals": {key: point for key, point in points.items() if key in children},
            **({"groups": groups} if groups else {}),
        }
        if selected:
            areas[area.id]["background_asset"] = _bundle_art(package, pack_dir, selected, area.id)
    if len(areas) == 1 and not grouped:
        assert selected_root is not None
        data = selected_root[0]
        spec = {
            "background_asset": MAP_ASSET_ID,
            "location_ids": sorted({row["id"] for row in data["locations"]} & location_ids),
            "locations": areas[ROOT_AREA]["locations"],
        }
    else:
        spec = {"root_area": ROOT_AREA, "areas": areas}
    package.manifest.extensions["exploration_map"] = spec
    atomic_write_json(pack_dir / package.manifest.files.assets, AssetsFile(assets=package.assets))
    atomic_write_json(
        pack_dir / "licenses" / "assets.json", LicensesFile(licenses=package.licenses)
    )
    atomic_write_json(pack_dir / "manifest.json", package.manifest)
    return hierarchy if hierarchy != original else None
