"""Check effect parameters, timing, lifecycle and runtime fallbacks."""

from collections.abc import Container
from math import isfinite

from n2s.core.loader import is_safe_relative_posix_path
from n2s.core.models import (
    EffectBlock,
    StoryPackage,
)
from n2s.core.validation.context import EffectFallback, SceneChecks
from n2s.core.vocab import EffectSpec, Vocab, load_vocab

RUNTIME_SUPPORTED_EFFECTS: dict[str, set[str]] = {
    "reference_player": {
        "rain",
        "snow",
        "lightning",
        "flash",
        "screen_shake",
        "character_hit",
        "camera_push",
    },
    "minimal": {"flash", "screen_shake"},
}
RUNTIME_SUPPORTED_EFFECTS["godot"] = set(load_vocab().effects)


def supported_runtime_effects(
    pkg: StoryPackage, vocab: Vocab, target_runtime: str, supported_effects: set[str] | None
) -> set[str]:
    runtime_effects = (
        supported_effects
        if supported_effects is not None
        else RUNTIME_SUPPORTED_EFFECTS.get(
            target_runtime, RUNTIME_SUPPORTED_EFFECTS["reference_player"]
        )
    )
    if target_runtime == "godot" and supported_effects is None:
        plan = pkg.manifest.extensions.get("asset_plan")
        flipbooks = plan.get("flipbooks") if isinstance(plan, dict) else None
        if isinstance(flipbooks, dict):
            runtime_effects = runtime_effects | {
                name
                for name, spec in flipbooks.items()
                if name in vocab.effects
                and isinstance(spec, dict)
                and isinstance(file := spec.get("file"), str)
                and file.startswith("assets/fx/")
                and file.endswith(".png")
                and is_safe_relative_posix_path(file)
            }
    return runtime_effects


def effect_param_error(
    effect: str, spec: EffectSpec, key: str, value: object, characters: Container[str]
) -> tuple[str, str] | None:
    param = spec.params.get(key)
    code = "EFFECT_PARAM_RANGE"
    if param is None:
        return code, f"Unknown param {key!r} for effect {effect!r}"
    if param.type in ("number", "integer"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return code, f"Param {key!r} must be a {param.type}"
        if param.type == "integer" and not isinstance(value, int):
            return code, f"Param {key!r} must be an integer"
        if (
            (isinstance(value, float) and not isfinite(value))
            or (param.min is not None and value < param.min)
            or (param.max is not None and value > param.max)
        ):
            return code, f"Param {key!r}={value} out of range [{param.min}, {param.max}]"
    elif param.type == "enum" and param.values and value not in param.values:
        return code, f"Param {key!r}={value!r} not in {param.values}"
    elif param.type == "character_ref" and (not isinstance(value, str) or value not in characters):
        return "REF_UNKNOWN_CHARACTER", f"Effect {effect!r} references unknown character {value!r}"
    return None


def check_effect(check: SceneChecks, block: EffectBlock, b_ptr: str, b_idx: int | None) -> None:
    eff_name = block.effect
    if eff_name not in check.context.vocab.effects:
        check.context.report.add_issue(
            "error",
            "VOCAB_UNKNOWN",
            check.file,
            f"{b_ptr}/effect",
            f"Unknown effect {eff_name!r}",
        )
        return

    eff_spec = check.context.vocab.effects[eff_name]

    for p_name, p_val in block.params.items():
        error = effect_param_error(eff_name, eff_spec, p_name, p_val, check.context.refs.characters)
        if error:
            code, message = error
            check.context.report.add_issue(
                "error", code, check.file, f"{b_ptr}/params/{p_name}", message
            )

    if eff_spec.kind == "instant":
        if b_idx is not None:
            if eff_spec.min_interval_blocks is not None and eff_name in check.last_effect_index:
                gap = b_idx - check.last_effect_index[eff_name]
                if gap < eff_spec.min_interval_blocks:
                    check.context.report.add_issue(
                        "warning",
                        "EFFECT_DENSITY",
                        check.file,
                        b_ptr,
                        (
                            f"Effect {eff_name!r} triggered within {gap} blocks "
                            f"(< min_interval_blocks={eff_spec.min_interval_blocks})"
                        ),
                    )
            check.last_effect_index[eff_name] = b_idx
            check.instant_effect_indices.append(b_idx)
            recent = [i for i in check.instant_effect_indices if b_idx - i < 10]
            if len(recent) > check.context.vocab.density.max_instant_per_10_blocks:
                check.context.report.add_issue(
                    "warning",
                    "EFFECT_DENSITY",
                    check.file,
                    b_ptr,
                    (
                        f"More than {check.context.vocab.density.max_instant_per_10_blocks} "
                        "instant effects within 10 blocks"
                    ),
                )
    else:
        if block.action == "start":
            count = check.persistent_counts.get(eff_name, 0) + 1
            check.persistent_counts[eff_name] = count
            check.active_persistent.add(eff_name)
            if eff_spec.max_per_scene is not None and count > eff_spec.max_per_scene:
                check.context.report.add_issue(
                    "warning",
                    "EFFECT_DENSITY",
                    check.file,
                    b_ptr,
                    (
                        f"Persistent effect {eff_name!r} started {count} times "
                        f"(> max_per_scene={eff_spec.max_per_scene})"
                    ),
                )
        elif block.action == "stop":
            check.active_persistent.discard(eff_name)

    if eff_name not in check.context.runtime_effects:
        curr_fallback = eff_spec.fallback
        while curr_fallback is not None and curr_fallback not in check.context.runtime_effects:
            curr_fallback = (
                check.context.vocab.effects[curr_fallback].fallback
                if curr_fallback in check.context.vocab.effects
                else None
            )
        check.context.report.fallbacks.append(
            EffectFallback(
                scene_id=check.scene_id,
                block_id=block.id,
                requested=eff_name,
                resolved=curr_fallback,
                reason=f"Unsupported by runtime {check.context.target_runtime!r}",
            )
        )
        if curr_fallback is not None:
            check.context.report.add_issue(
                "info",
                "EFFECT_FALLBACK",
                check.file,
                b_ptr,
                (
                    f"Effect {eff_name!r} falls back to "
                    f"{curr_fallback!r} on {check.context.target_runtime!r}"
                ),
            )
        else:
            check.context.report.add_issue(
                "warning",
                "EFFECT_DROPPED",
                check.file,
                b_ptr,
                (
                    f"Effect {eff_name!r} has no supported fallback "
                    f"on {check.context.target_runtime!r} and will be skipped"
                ),
            )
