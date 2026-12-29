"""Visibility of a character's name in source order."""

from n2s.core.models_internal import (
    EntityCharacter,
    EntityTable,
    Segment,
    SegmentAnnotation,
    SourceDocument,
)


def is_attribution_lead(lead: Segment, quote: Segment, ann: SegmentAnnotation | None) -> bool:
    """Only a complete attribution belongs to the following turn."""
    if ann and (ann.edited_text is not None or ann.condition or ann.time_changes):
        return False
    return lead.paragraph_id == quote.paragraph_id and any(
        cue.type == "pre"
        and not cue.is_inner_monologue
        and cue.narration_segment_id == lead.id
        and cue.char_start == lead.char_start
        and cue.char_start < cue.char_end <= lead.char_end
        and not lead.text[cue.char_end - lead.char_start :].strip(" ，,：:")
        for cue in quote.attribution_cues
    )


def cast_for_scene(entities: EntityTable, profiles: dict[str, dict] | None) -> EntityTable:
    """Keep identity and art bindings, apply only traits available at scene entry."""
    if profiles is None:
        return entities
    cast = []
    for c in entities.characters:
        known = profiles.get(c.id, {})
        if known or c.persona or c.habits or c.default_expression != "neutral":
            c = c.model_copy(
                update={
                    "persona": known.get("persona", ""),
                    "habits": known.get("habits", []),
                    "default_expression": known.get("default_expression", "neutral"),
                }
            )
        cast.append(c)
    return entities.model_copy(update={"characters": cast})


def label_visible(
    document: SourceDocument, segment: Segment, label: str, *, prior_only: bool = False
) -> bool:
    # A chapter selection shares the manuscript's full text, but only selected segments count.
    for part in document.segments:
        if part.char_start > segment.char_start or (prior_only and part.id == segment.id):
            break
        if label in part.text:
            return True
    return False


def before_name_reveal(
    character: EntityCharacter,
    segment: Segment,
    segment_order: dict[str, int],
    paragraph_order: dict[str, int],
) -> bool:
    """Use the actual introduction, including when two turns share a paragraph."""
    if character.is_narrator:
        return False
    reveal = character.first_named_segment_id
    if reveal in segment_order and segment.id in segment_order:
        return segment_order[segment.id] < segment_order[reveal]
    current = paragraph_order.get(segment.paragraph_id)
    named = paragraph_order.get(character.first_named_paragraph or "")
    return current is not None and named is not None and current < named
