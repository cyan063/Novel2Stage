"""Select enabled options and apply their effects to story variables."""

from typing import Any

from n2s.core.models import (
    ChoiceBlock,
    ChoiceOption,
)
from n2s.core.simulator import apply_set_dict, evaluate_condition


def choose_option(
    block: ChoiceBlock, variables: dict[str, Any], decision: str | int | None
) -> ChoiceOption:
    enabled_opts = [opt for opt in block.options if evaluate_condition(opt.condition, variables)]
    chosen = enabled_opts[0] if enabled_opts else block.options[0]
    if decision is not None:
        if isinstance(decision, int) and 0 <= decision < len(block.options):
            cand = block.options[decision]
            if cand in enabled_opts:
                chosen = cand
        elif isinstance(decision, str):
            for cand in enabled_opts:
                if cand.id == decision or cand.text == decision:
                    chosen = cand
                    break
    return chosen


def apply_option(chosen: ChoiceOption, variables: dict[str, Any]) -> None:
    if chosen.id:
        variables[chosen.id] = True
    for flag_name in chosen.flags:
        if flag_name:
            variables[flag_name] = True
    apply_set_dict(chosen.set, variables)
