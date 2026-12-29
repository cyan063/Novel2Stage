"""Keep unrelated later mentions out of earlier speaker requests."""

from collections.abc import Iterable

from n2s.llm import LLMClient, RenderedPrompt, Sampling


def speaker_prompt(
    llm: LLMClient,
    template: RenderedPrompt,
    sampling: Sampling,
    excerpt: Iterable[str],
    *,
    cast: dict[str, str],
    deferred: set[str] | None = None,
    **variables: object,
) -> RenderedPrompt:
    """Use a local first pass and retain access to exact pre-upgrade recordings."""
    crowd = cast.get("char_crowd", "")
    label, *aliases = crowd.split(" / ")
    text = "\n".join(excerpt)
    local = " / ".join([label, *(name for name in aliases if name in text)])
    if local == crowd and not deferred:
        return template.render(cast=cast, **variables)
    candidates = {cid: name for cid, name in cast.items() if not deferred or cid not in deferred}
    if crowd:
        candidates["char_crowd"] = local
    prompt = template.render(cast=candidates, **variables)
    # Existing projects can replay the exact earlier request. Never copy a
    # response across keys or prefer a legacy variant over a cached local one.
    probe = getattr(llm, "has_cached_response", None)
    if probe and not probe(prompt, sampling):
        previous = template.render(cast=cast, **variables)
        if probe(previous, sampling):
            return previous
    return prompt
