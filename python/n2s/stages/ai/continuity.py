"""Read consecutive source passages as staged intervals, independently of the act outline."""

import re
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from typing import Literal, TypeVar

from pydantic import BaseModel, field_validator

from n2s.core.models_internal import Issue, Paragraph, ScenePlan
from n2s.core.story_brief import story_brief_context
from n2s.llm import (
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    Sampling,
)
from n2s.llm.prompts import load_prompt


class ContinuityFrame(BaseModel):
    first: int
    last: int
    evidence: str
    time: Literal["now", "remembered", "imagined"]
    place: str
    cast: list[str]
    change: Literal["continue", "time", "place", "cast"]

    @field_validator("first", "last", mode="before")
    @classmethod
    def _source_number(cls, value: object) -> int:
        if isinstance(value, str) and re.fullmatch(r"(?:p_)?[0-9]{1,9}", value):
            value = int(value.removeprefix("p_"))
        if type(value) is not int or value < 1:
            raise ValueError("expected a positive paragraph number")
        return value


class ContinuityResponse(BaseModel):
    frames: list[ContinuityFrame]


def reconcile_timelines(scenes: list[ScenePlan]) -> None:
    """Derive cuts from the resolved timeline, before merging shots or applying user edits."""
    for previous, current in pairwise(scenes):
        if previous.timeline != current.timeline:
            current.continuity = "timeline_shift"
        elif current.continuity == "timeline_shift":
            current.continuity = (
                "continuous"
                if current.location_id == previous.location_id
                and current.chapter_id == previous.chapter_id
                else "location_change"
            )


def _adjacent(a: Paragraph, b: Paragraph) -> bool:
    return a.chapter_id == b.chapter_id and int(a.id[2:]) + 1 == int(b.id[2:])


def _continuity_windows(paragraphs: list[Paragraph]):
    """Keep 18 paragraphs for dense text and combine short turns within one chapter."""
    start = 0
    while start < len(paragraphs):
        end = start
        chars = 0
        while end < min(start + 36, len(paragraphs)):
            p = paragraphs[end]
            if end > start and not _adjacent(paragraphs[end - 1], p):
                break
            chars += len(p.text)
            if end - start >= 18 and chars > 1100:
                break
            end += 1
        yield start, end
        start = end


T = TypeVar("T")


def ordered_windows(
    llm: LLMClient, windows: list[tuple[int, int]], request: Callable[[tuple[int, int]], T]
):
    """Bound submissions so a privacy or budget stop cannot drain a queued chapter."""
    limit = min(len(windows), getattr(getattr(llm, "endpoint", None), "concurrency", 1))
    if limit <= 1:
        yield from map(request, windows)
        return
    with ThreadPoolExecutor(max_workers=limit) as pool:
        for i in range(0, len(windows), limit):
            yield from pool.map(request, windows[i : i + limit])


def read_continuity(
    paragraphs: list[Paragraph],
    names: list[str],
    llm: LLMClient,
    issues: list[Issue],
    *,
    story_brief: str = "",
    on_progress: Callable[[int], None] | None = None,
) -> list[ContinuityFrame]:
    template = load_prompt("s3_continuity")

    def read_window(bounds: tuple[int, int]):
        frames: dict[int, ContinuityFrame] = {}
        problems: list[Issue] = []
        progress = []
        windows = deque([(*bounds, False)])
        while windows:
            start, stop, repair = windows.popleft()
            progress.append(start)
            left, right = start, stop
            for _ in range(2):
                if left and _adjacent(paragraphs[left - 1], paragraphs[left]):
                    left -= 1
                if right < len(paragraphs) and _adjacent(paragraphs[right - 1], paragraphs[right]):
                    right += 1
            window = paragraphs[left:right]
            source = "\n".join(f"{p.id}: {p.text}" for p in window)
            first = int(paragraphs[start].id.removeprefix("p_"))
            last = int(paragraphs[stop - 1].id.removeprefix("p_"))
            previous = "参照首段之前的原文，延续时标 continue" if left < start else "开篇"
            prompt = template.render(
                source=source, names=names, first=first, last=last, previous=previous
            )
            if story_brief:
                prompt.user += "\n\n" + story_brief_context(story_brief)
            try:
                response = llm.complete(
                    prompt, ContinuityResponse, sampling=Sampling(temperature=0.0)
                )
            except (LLMOutputInvalid, LLMTransportError, ContextOverflow) as error:
                if isinstance(error, ContextOverflow) and stop - start > 1:
                    mid = (start + stop) // 2
                    windows.extendleft([(mid, stop, repair), (start, mid, repair)])
                    continue
                problems.append(
                    Issue(
                        level="warning",
                        code="S3_CONTINUITY",
                        location=paragraphs[start].id,
                        message=f"镜头连续性复核未完成：{error}",
                    )
                )
                continue
            targets = {int(p.id[2:]): p for p in paragraphs[start:stop]}
            covered: set[int] = set()
            for frame in response.parsed.frames:
                span = (
                    set(range(frame.first, frame.last + 1))
                    if first <= frame.first <= frame.last <= last
                    else set()
                )
                if not span or not span <= targets.keys() or covered & span:
                    continue
                if not frame.evidence.strip():
                    continue
                if frame.evidence not in targets[frame.first].text:
                    # A chapter header can lead the interval while the quote anchors the body.
                    if not targets[frame.first].is_heading:
                        continue
                    hits = [i for i in span if frame.evidence in targets[i].text]
                    if len(hits) != 1:
                        continue
                    frame = frame.model_copy(update={"first": hits[0]})
                    span = set(range(frame.first, frame.last + 1))
                frames[frame.last] = frame
                covered.update(span)
            if missing := {i for i, p in targets.items() if not p.is_heading} - covered:
                # Repair each uncovered interval just once.
                if covered and not repair:
                    while missing:
                        end = max(missing)
                        begin = end
                        while begin - 1 in missing:
                            begin -= 1
                        windows.appendleft((start + begin - first, start + end - first + 1, True))
                        missing.difference_update(range(begin, end + 1))
                    continue
                problems.append(
                    Issue(
                        level="info",
                        code="S3_CONTINUITY_GAP",
                        location=targets[min(missing)].id,
                        message=f"{len(missing)} 段未得到可定位的复核，沿用分场计划",
                    )
                )
        return sorted(frames.values(), key=lambda f: f.first), problems, progress

    frames: list[ContinuityFrame] = []
    windows = list(_continuity_windows(paragraphs))
    for batch, problems, progress in ordered_windows(llm, windows, read_window):
        issues.extend(problems)
        if on_progress:
            for index in progress:
                on_progress(index)
        joins = {
            int(paragraphs[i].id[2:])
            for i in progress
            if i and _adjacent(paragraphs[i - 1], paragraphs[i])
        }
        for frame in batch:
            if (
                frames
                and frame.change == "continue"
                and frame.first in joins
                and frame.first == frames[-1].last + 1
            ):
                frame = frame.model_copy(update={"time": frames[-1].time})
            frames.append(frame)
    if on_progress:
        on_progress(len(paragraphs))
    return frames
