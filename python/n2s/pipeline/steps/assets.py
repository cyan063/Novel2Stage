"""Update the existing package's asset requests without compiling scenes."""

from pathlib import Path
from typing import Any

from n2s.core.exploration_map import MAP_ASSET_ID, bundle_map
from n2s.core.expression_fallback import EXPRESSION_FALLBACK_CHAIN
from n2s.core.ids import audio_variant, sha256_text
from n2s.core.io import atomic_write_json, dump_canonical_json
from n2s.core.loader import is_safe_relative_posix_path
from n2s.core.models import (
    AssetEntry,
    AssetRequest,
    AssetsFile,
    CommandBlock,
    LicensesFile,
    NarrationBlock,
    StoryPackage,
)
from n2s.core.models_internal import (
    EntityTable,
    SceneAnnotationsDocument,
    SceneDirectionDocument,
    SourceDocument,
)
from n2s.pipeline.context import load_build_overrides, read_settings
from n2s.pipeline.workspace import Workspace, generated_portraits, portrait_revision
from n2s.resolvers.local_library import AssetMatchContext, ResolverChain
from n2s.resolvers.paths import asset_output_path
from n2s.stages.det.assembly_source import index_source
from n2s.stages.det.reading import available_backgrounds, bind_briefs


def portrait_snapshot(
    root: Path, previous: dict[str, str] | None = None, character: str = ""
) -> dict[str, Any]:
    # The package alone omits unused outfits and can substitute fallback expressions.
    portraits = {
        row["file"]: portrait_revision(row)
        for row in generated_portraits(root).values()
        if row.get("file") and row.get("sha256")
    }
    if character:
        prefix = f"ch/{character}/"
        portraits = {k: v for k, v in portraits.items() if k.startswith(prefix)}
        portraits.update({k: v for k, v in (previous or {}).items() if not k.startswith(prefix)})
    return {"portraits": portraits, "raw_key": sha256_text(dump_canonical_json(portraits))}


def _in_scope(asset: AssetEntry, scope: str, target: str) -> bool:
    if asset.id == MAP_ASSET_ID or asset.id.startswith(MAP_ASSET_ID + "."):
        return False
    if scope == "all":
        return True
    if scope == "portrait":
        return asset.kind == "portrait" and (not target or asset.request.character == target)
    if scope == "music":
        return asset.kind in ("bgm", "ambient", "sfx") and (
            not target
            or asset.id == target
            or (asset.kind == "sfx" and audio_variant(asset.id)[0] == target)
            or (asset.kind == "bgm" and asset.request.tag == target)
        )
    if scope == "background" and asset.kind == "background":
        return not target or asset.request.location == target
    return (scope, asset.kind) in (("background", "item"), ("cg", "cg")) and (
        not target or asset.id == target
    )


def _uses_changed_portrait(req: AssetRequest, changed: set[str]) -> bool:
    expression = req.expression or "neutral"
    expressions = EXPRESSION_FALLBACK_CHAIN.get(expression, (expression, "neutral"))
    prefixes = ("",) if req.variant in (None, "default") else ("", f"{req.variant}_")
    return any(
        f"ch/{req.character}/{prefix}{expr}.png" in changed
        for prefix in prefixes
        for expr in expressions
    )


def _refresh_setting_briefs(ws: Workspace, pkg: StoryPackage, staged: Path, old: set[str]) -> None:
    backgrounds = available_backgrounds(pkg.assets)
    changed = backgrounds ^ old
    if not changed:
        return
    art = ws.artifacts_dir
    path = art / "60_direction.json"
    source = art / "00_source.json"
    cast = art / "20_entities.json"
    annotations = art / "40_annotations.json"
    directions = {}
    if all(p.is_file() for p in (path, source, cast, annotations)):
        for row in SceneDirectionDocument.model_validate_json(path.read_bytes()).scenes:
            row.briefs = [b for b in row.briefs if b.kind == "setting"]
            if row.briefs:
                directions[row.scene_key] = row
    story = None
    for scene in pkg.scenes.values():
        if not any(
            isinstance(b, CommandBlock) and b.command == "background" and b.asset in changed
            for b in scene.blocks
        ):
            continue
        direction = directions.get(scene.source_span.from_)
        previous = [
            b
            for b in scene.blocks
            if isinstance(b, NarrationBlock)
            and isinstance(cue := b.extensions.get("n2s.brief"), dict)
            and cue.get("kind") == "setting"
        ]
        if not direction and not previous:
            continue
        for block in previous:
            del block.extensions["n2s.brief"]
            if block.extensions.get("n2s.verbatim_text") == block.text:
                del block.extensions["n2s.verbatim_text"]
        if direction:
            if story is None:
                story = index_source(
                    SourceDocument.model_validate_json(source.read_bytes()),
                    EntityTable.model_validate_json(cast.read_bytes()),
                    SceneAnnotationsDocument.model_validate_json(annotations.read_bytes()),
                )
            bind_briefs(scene.blocks, direction, story, backgrounds)
        rel = f"{pkg.manifest.files.scenes.rstrip('/')}/{scene.id}.json"
        if (
            not is_safe_relative_posix_path(rel)
            or not is_safe_relative_posix_path(scene.id)
            or "/" in scene.id
            or not (ws.default_pack_dir / rel).is_file()
        ):
            raise ValueError("无法安全更新故事包场景")
        atomic_write_json(staged / rel, scene)


def stage_assets(
    ws: Workspace,
    pkg: StoryPackage,
    staged: Path,
    scope: str,
    target: str,
    cache: dict,
    *,
    rematch: bool = False,
) -> dict[str, int]:
    counts = {}
    old_assets = pkg.assets
    old_licenses = pkg.licenses.copy()
    changed = set()
    if scope in ("all", "portrait"):
        previous = cache.get("s7_assets", {}).get("portraits", {})
        snapshot = portrait_snapshot(ws.root, previous, target)
        if not rematch:
            cache["s7_assets"] = snapshot
        changed = {file for file, _ in previous.items() ^ snapshot["portraits"].items()}

    if scope != "exploration_map":
        settings = read_settings(ws, activate_prompts=False)
        overrides, _ = load_build_overrides(ws)
        locked = {
            key
            for entry in overrides.entries
            if entry.op == "set_asset"
            for key in (entry.target, str(entry.value))
        }
        colors = {c.id: c.name_color for c in pkg.characters}
        chain = ResolverChain(
            chain=ws.resolver_chain or ["local_library", "placeholder"],
            library_dirs=ws.library_dirs or [],
            min_score=ws.min_score,
            pin=ws.pin and not rematch,
            bundled_music=ws.bundled_music and scope in ("all", "music"),
            context=AssetMatchContext.from_entities(pkg, style=settings.library_style),
        )
        # 一张锁定的表情也应保住该造型的脸。
        locked_outfits = {
            (a.request.character, a.request.variant or "default")
            for a in pkg.assets
            if a.id in locked and a.kind == "portrait"
        }
        requests = {}
        for asset in pkg.assets:
            if asset.id in locked or not _in_scope(asset, scope, target):
                continue
            req = asset.request
            if rematch:
                if (
                    req.kind == "item"
                    or asset.resolver not in ("placeholder", "local_library")
                    or asset.extensions.get("library_selected")
                    or asset.extensions.get("generated")
                    or (req.character, req.variant or "default") in locked_outfits
                    or (req.kind == "portrait" and _uses_changed_portrait(req, changed))
                    or (chain.local_library and chain.local_library.selected_asset(asset.id, req))
                ):
                    continue
            elif req.kind == "portrait" and changed and not _uses_changed_portrait(req, changed):
                continue
            if req.kind == "bgm" and rematch:
                req = req.model_copy(update={"tags": list(settings.music_tags)})
            if not is_safe_relative_posix_path(asset_output_path(asset.id, req, ".png")):
                raise ValueError(f"素材路径不合法：{asset.id}")
            requests[asset.id] = (req, colors.get(req.character or "", "#000000"))
        if target and not requests and not changed:
            raise ValueError("没有可更新的对应素材，请检查素材是否已锁定")
        if requests:
            resolved, licenses, issues = chain.resolve_all(
                requests,
                staged,
                previous_pack=ws.default_pack_dir,
                preserved=[a for a in old_assets if a.kind == "portrait" and a.id not in requests],
            )
            for issue in issues:
                if issue.code in ("RESOLVER_FAILED", "LIBRARY_MANIFEST_INVALID"):
                    raise ValueError(issue.message)
            updates = {asset.id: asset for asset in resolved}
            if rematch:
                counts = {
                    "matched": sum(a.resolver == "local_library" for a in resolved),
                    "unmatched": sum(a.resolver == "placeholder" for a in resolved),
                    "changed": sum(
                        a.id in updates and a.sha256 != updates[a.id].sha256 for a in old_assets
                    ),
                }
            pkg.assets = [updates.get(asset.id, asset) for asset in pkg.assets]
            pkg.licenses.update(licenses)

    if scope in ("all", "exploration_map"):
        bundle_map(pkg, staged, ws.root)
    if pkg.assets != old_assets:
        _refresh_setting_briefs(ws, pkg, staged, available_backgrounds(old_assets))
        atomic_write_json(staged / pkg.manifest.files.assets, AssetsFile(assets=pkg.assets))
    unused = {a.license_ref for a in old_assets} - {a.license_ref for a in pkg.assets}
    for key in unused:
        pkg.licenses.pop(key, None)
    if pkg.licenses != old_licenses:
        atomic_write_json(staged / "licenses/assets.json", LicensesFile(licenses=pkg.licenses))
    return counts
