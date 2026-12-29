"""Validate a story package against its format and runtime contracts."""

from pathlib import Path

from n2s.core.loader import (
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_UNPACKED_BYTES,
    PackageLoadError,
    SchemaVersionError,
    load_package,
)
from n2s.core.models import StoryPackage
from n2s.core.simulator import (
    apply_set_block,
    apply_set_dict,
    collect_package_condition_variables,
    evaluate_condition,
    validate_condition_syntax,
    validate_set_key_syntax,
)
from n2s.core.validation.assets import ALLOWED_ASSET_EXTENSIONS, check_assets
from n2s.core.validation.context import (
    EffectFallback,
    SceneChecks,
    ValidationContext,
    ValidationIssue,
    ValidationReport,
)
from n2s.core.validation.effects import RUNTIME_SUPPORTED_EFFECTS, supported_runtime_effects
from n2s.core.validation.scenes import check_scene
from n2s.core.validation.structure import (
    check_graph,
    check_manifest,
    check_reachability,
    check_references,
    index_package,
)
from n2s.core.vocab import Vocab, load_vocab


def validate_package(
    pkg_or_path: StoryPackage | Path,
    *,
    target_runtime: str = "reference_player",
    strict: bool = False,
    public: bool = False,
    supported_effects: set[str] | None = None,
    vocab: Vocab | None = None,
    staged_assets: Path | None = None,
    max_unpacked_bytes: int = DEFAULT_MAX_UNPACKED_BYTES,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> ValidationReport:
    """对故事包执行全部 12 项静态检查，返回 ``ValidationReport``。"""
    report = ValidationReport(ok=False)
    if isinstance(pkg_or_path, Path):
        try:
            pkg = load_package(
                pkg_or_path,
                max_unpacked_bytes=max_unpacked_bytes,
                max_file_bytes=max_file_bytes,
            )
        except SchemaVersionError as error:
            report.add_issue(
                "error",
                "SPEC_INCOMPATIBLE",
                "manifest.json",
                "/spec_version",
                str(error),
                hint=f"Use spec_version compatible with {error.supported}",
            )
            return report
        except PackageLoadError as error:
            report.add_issue("error", error.code, error.path, "/", error.reason)
            return report
    else:
        pkg = pkg_or_path

    vocab = vocab or load_vocab()

    check_manifest(pkg, report)
    refs = index_package(pkg, report)
    check_references(pkg, refs, vocab, report)
    visited, needs_simulation = check_graph(pkg, refs, report)
    embedded_text = next(iter(pkg.embedded_sources.values()), None)
    source_length = len(embedded_text) if embedded_text is not None else None
    if source_length is None and len(pkg.sources.sources) == 1:
        source_length = pkg.sources.sources[0].char_count
    context = ValidationContext(
        report,
        refs,
        vocab,
        embedded_text,
        source_length,
        supported_runtime_effects(pkg, vocab, target_runtime, supported_effects),
        target_runtime,
        collect_package_condition_variables(pkg) if needs_simulation else set(),
    )
    for scene_id, scene in sorted(pkg.scenes.items()):
        path = f"{pkg.manifest.files.scenes.rstrip('/')}/{scene_id}.json"
        check_scene(SceneChecks(context, scene, scene_id, path))
    if needs_simulation:
        check_reachability(pkg, visited, strict, report)
    try:
        check_assets(
            pkg,
            report,
            strict=strict,
            public=public,
            staged_assets=staged_assets,
            max_unpacked_bytes=max_unpacked_bytes,
            max_file_bytes=max_file_bytes,
        )
    except PackageLoadError as error:
        report.add_issue("error", error.code, error.path, "/", error.reason)
    report.ok = not any(issue.level == "error" for issue in report.issues)
    return report


__all__ = [
    "ALLOWED_ASSET_EXTENSIONS",
    "RUNTIME_SUPPORTED_EFFECTS",
    "EffectFallback",
    "ValidationIssue",
    "ValidationReport",
    "apply_set_block",
    "apply_set_dict",
    "evaluate_condition",
    "validate_condition_syntax",
    "validate_package",
    "validate_set_key_syntax",
]
