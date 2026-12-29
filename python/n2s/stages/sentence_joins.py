"""Source seams where adjacent narrated fragments can share a reading page."""

from collections.abc import Sequence

from n2s.core.models_internal import Segment, SegmentAnnotation
from n2s.ingest.sentences import split_sentences


def quote_seams(segments: Sequence[Segment], annotations: dict[str, SegmentAnnotation]) -> set[int]:
    return {
        edge
        for seg in segments
        if seg.kind == "quote"
        and (ann := annotations.get(seg.id))
        and ann.block_type == "narration"
        for edge in (seg.char_start, seg.char_end)
    }


def inside_parentheses(segments: Sequence[Segment]) -> set[int]:
    """Only a matching close in the same paragraph can suppress a sentence break."""
    pairs = {"(": ")", "（": "）", "【": "】", "[": "]", "〔": "〕"}
    stack: list[tuple[str, int]] = []
    spans: list[tuple[int, int]] = []
    paragraph = None
    for seg in segments:
        if seg.paragraph_id != paragraph:
            stack.clear()
            paragraph = seg.paragraph_id
        for i, ch in enumerate(seg.text, seg.char_start):
            if ch in pairs:
                stack.append((pairs[ch], i))
            elif stack and ch == stack[-1][0]:
                _, start = stack.pop()
                while spans and spans[-1][0] > start:
                    spans.pop()
                spans.append((start, i))
    return {edge for start, end in spans for edge in range(start + 1, end + 1)}


def continues_sentence(left: str, right: str) -> bool:
    return all(end != len(left) for _, end in split_sentences(left + right, len(left) + len(right)))
