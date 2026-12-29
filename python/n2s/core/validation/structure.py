"""Validate package paths, IDs, graph structure and reachable branches."""

from n2s.core.exploration_map import validate_map_extension
from n2s.core.loader import is_safe_relative_posix_path
from n2s.core.models import (
    ChoiceBlock,
    SetBlock,
    StoryPackage,
)
from n2s.core.simulator import simulate_package
from n2s.core.validation.context import PackageIndex, ValidationReport
from n2s.core.vocab import Vocab


def check_manifest(pkg: StoryPackage, report: ValidationReport) -> None:
    files = pkg.manifest.files
    map_spec = pkg.manifest.extensions.get("exploration_map")
    if isinstance(map_spec, dict):
        try:
            validate_map_extension(map_spec, pkg)
        except ValueError as error:
            report.add_issue(
                "error",
                "INVALID_EXPLORATION_MAP",
                "manifest.json",
                "/extensions/exploration_map",
                str(error),
            )

    for field_name, path_val in [
        ("characters", files.characters),
        ("locations", files.locations),
        ("chapters", files.chapters),
        ("scenes", files.scenes.rstrip("/")),
        ("assets", files.assets),
    ]:
        if not is_safe_relative_posix_path(path_val):
            report.add_issue(
                "error",
                "PATH_UNSAFE",
                "manifest.json",
                f"/files/{field_name}",
                f"Unsafe relative path: {path_val!r}",
            )


def index_package(pkg: StoryPackage, report: ValidationReport) -> PackageIndex:
    def unique_ids(items, kind: str, collection: str) -> set[str]:
        found = set()
        for idx, item in enumerate(items):
            if item.id in found:
                report.add_issue(
                    "error",
                    "DUPLICATE_ID",
                    getattr(pkg.manifest.files, collection),
                    f"/{collection}/{idx}/id",
                    f"Duplicate {kind} id: {item.id}",
                )
            found.add(item.id)
        return found

    unique_ids(pkg.characters, "character", "characters")
    return PackageIndex(
        {char.id: char for char in pkg.characters},
        unique_ids(pkg.locations, "location", "locations"),
        unique_ids(pkg.chapters, "chapter", "chapters"),
        unique_ids(pkg.assets, "asset", "assets"),
        set(pkg.scenes),
    )


def check_references(
    pkg: StoryPackage, refs: PackageIndex, vocab: Vocab, report: ValidationReport
) -> None:
    for idx, char in enumerate(pkg.characters):
        if char.default_expression not in vocab.expressions:
            report.add_issue(
                "error",
                "VOCAB_UNKNOWN",
                pkg.manifest.files.characters,
                f"/characters/{idx}/default_expression",
                f"Unknown expression {char.default_expression!r}",
            )
        for e_idx, expr in enumerate(char.expressions):
            if expr not in vocab.expressions:
                report.add_issue(
                    "error",
                    "VOCAB_UNKNOWN",
                    pkg.manifest.files.characters,
                    f"/characters/{idx}/expressions/{e_idx}",
                    f"Unknown expression {expr!r}",
                )
        for key, asset_id in char.asset_ids.items():
            if asset_id not in refs.assets:
                report.add_issue(
                    "error",
                    "REF_UNKNOWN_ASSET",
                    pkg.manifest.files.characters,
                    f"/characters/{idx}/asset_ids/{key}",
                    f"Character {char.id} references unknown asset {asset_id!r}",
                )

    for idx, chap in enumerate(pkg.chapters):
        for s_idx, sc_id in enumerate(chap.scene_ids):
            if sc_id not in refs.scenes:
                report.add_issue(
                    "error",
                    "REF_UNKNOWN_SCENE",
                    pkg.manifest.files.chapters,
                    f"/chapters/{idx}/scene_ids/{s_idx}",
                    f"Chapter {chap.id} references unknown scene {sc_id!r}",
                )


def check_graph(
    pkg: StoryPackage, refs: PackageIndex, report: ValidationReport
) -> tuple[set[str], bool]:
    """Return the statically reachable scenes and whether state simulation is needed."""
    visited: set[str] = set()
    dynamic = False
    has_cycle = False
    entry_scene = pkg.manifest.entry_scene
    if entry_scene not in refs.scenes:
        report.add_issue(
            "error",
            "GRAPH_ENTRY_MISSING",
            "manifest.json",
            "/entry_scene",
            f"entry_scene {entry_scene!r} does not exist in scenes",
        )
    else:
        visiting: set[str] = set()
        stack = [(entry_scene, False)]
        while stack:
            curr, leaving = stack.pop()
            if leaving:
                visiting.remove(curr)
                continue
            if curr in visiting:
                has_cycle = True
                continue
            if curr in visited or curr not in pkg.scenes:
                continue
            visited.add(curr)
            visiting.add(curr)
            stack.append((curr, True))
            scene = pkg.scenes[curr]
            for edge in scene.next:
                if len(scene.next) > 1 or edge.condition is not None:
                    dynamic = True
                stack.append((edge.to, False))
            for block in scene.blocks:
                if isinstance(block, ChoiceBlock):
                    dynamic = True
                    stack.extend((opt.to, False) for opt in block.options if opt.to is not None)
                elif block.condition is not None or isinstance(block, SetBlock):
                    dynamic = True
        for sc_id in sorted(refs.scenes - visited):
            report.add_issue(
                "warning",
                "GRAPH_UNREACHABLE",
                f"{pkg.manifest.files.scenes.rstrip('/')}/{sc_id}.json",
                "/id",
                f"Scene {sc_id!r} is unreachable from entry_scene {entry_scene!r}",
            )
        if has_cycle:
            report.add_issue(
                "warning",
                "GRAPH_CYCLE",
                "manifest.json",
                "/entry_scene",
                "Scene graph contains a cycle",
            )

    if refs.scenes and not any(len(sc.next) == 0 for sc in pkg.scenes.values()):
        report.add_issue(
            "error",
            "GRAPH_NO_TERMINAL",
            "manifest.json",
            "/entry_scene",
            "Scene graph has no terminal scene (next == [])",
        )
    # A single unconditional, acyclic path through every scene has exactly one execution.
    return visited, dynamic or has_cycle or visited != refs.scenes


def check_reachability(
    pkg: StoryPackage, visited: set[str], strict: bool, report: ValidationReport
) -> None:
    # 有向图状态空间与双模分支可达性仿真（阶段一 1.1）
    if pkg.manifest.entry_scene in pkg.scenes and not any(
        i.code in ("INVALID_CONDITION_SYNTAX", "REF_UNKNOWN_SCENE") for i in report.issues
    ):
        sim = simulate_package(pkg)
        for de in sim.dead_ends:
            report.add_issue(
                "error",
                de.code,
                f"{pkg.manifest.files.scenes.rstrip('/')}/{de.scene_id}.json",
                de.pointer,
                de.message,
            )
        for cyc in sim.state_cycles:
            report.add_issue(
                "warning",
                cyc.code,
                f"{pkg.manifest.files.scenes.rstrip('/')}/{cyc.scene_id}.json",
                cyc.pointer,
                cyc.message,
            )
        if strict and not sim.truncated:
            for sc_id_u in sim.unreachable_scenes:
                if sc_id_u in visited:
                    report.add_issue(
                        "warning",
                        "SCENE_DYNAMICALLY_UNREACHABLE",
                        f"{pkg.manifest.files.scenes.rstrip('/')}/{sc_id_u}.json",
                        "/id",
                        (
                            f"Scene {sc_id_u!r} is statically linked but dynamically "
                            "unreachable under all variable states"
                        ),
                    )
            for sc_id_b, blk_id_b, b_ptr_b, cond_b in sim.never_true_blocks:
                report.add_issue(
                    "warning",
                    "BLOCK_CONDITION_NEVER_TRUE",
                    f"{pkg.manifest.files.scenes.rstrip('/')}/{sc_id_b}.json",
                    b_ptr_b,
                    (
                        f"Block {blk_id_b!r} condition {cond_b!r} never evaluates to true "
                        "on any reachable path"
                    ),
                )
            for sc_id_o, blk_id_o, opt_id_o, o_ptr_o, cond_o in sim.never_enabled_options:
                report.add_issue(
                    "warning",
                    "BRANCH_NEVER_ENABLED",
                    f"{pkg.manifest.files.scenes.rstrip('/')}/{sc_id_o}.json",
                    o_ptr_o,
                    (
                        f"ChoiceOption {opt_id_o!r} in {blk_id_o!r} condition {cond_o!r} "
                        "is never enabled on any reachable path"
                    ),
                )
            for sc_id_e, edge_i_e, e_ptr_e, cond_e in sim.never_taken_edges:
                report.add_issue(
                    "warning",
                    "EDGE_NEVER_TAKEN",
                    f"{pkg.manifest.files.scenes.rstrip('/')}/{sc_id_e}.json",
                    e_ptr_e,
                    (
                        f"Scene edge #{edge_i_e} (condition={cond_e!r}) in {sc_id_e!r} "
                        "is never taken on any reachable path"
                    ),
                )
