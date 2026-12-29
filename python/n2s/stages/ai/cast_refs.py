"""Resolve names to character IDs in paragraph and scene context."""

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING

from n2s.core.models_internal import (
    EntityCharacter,
    Paragraph,
    Segment,
    SegmentAnnotation,
)
from n2s.ingest.cues import CROWD_SUBJECTS, PRONOUN_STOPWORDS
from n2s.ingest.reporting import collective_report
from n2s.stages.identity import before_name_reveal

_MAX_WINDOW_CANDIDATES = 16


_CROWD_ALIASES = (
    "众人",
    "大家",
    "人们",
    "旁人",
    "他们",
    "有的",
    "有人",
    "一个",
    "一人",
    "另一个",
    "酒客",
    "看客",
)


if TYPE_CHECKING:
    from n2s.stages.ai.s4_context import Window


def redirect_staging(a: SegmentAnnotation, redirects: dict[str, str]) -> None:
    """Keep stage participants and their actions consistent with a confirmed identity."""
    for field_name in ("actor", "target", "with_character"):
        cid = getattr(a, field_name)
        if cid in redirects:
            setattr(a, field_name, redirects[cid])
    if a.target and a.target == (a.speaker or a.actor):
        a.target = None
    if a.with_character and a.with_character == (a.speaker or a.actor):
        a.with_character = None
    for event in a.staging_events:
        event.subjects = list(dict.fromkeys(redirects.get(cid, cid) for cid in event.subjects))
        event.anchors = list(
            dict.fromkeys(
                redirects.get(cid, cid)
                for cid in event.anchors
                if redirects.get(cid, cid) not in event.subjects
            )
        )


class CharacterRefs:
    """Keep every meaning of a surface name and find mentions in source segments."""

    def __init__(
        self,
        characters: list[EntityCharacter],
        paragraphs: list[Paragraph],
        segments: Sequence[Segment] = (),
    ) -> None:
        self.characters = {c.id: c for c in characters if c.display_name not in c.unresolved_labels}
        self.paragraph_order = {paragraph.id: idx for idx, paragraph in enumerate(paragraphs)}
        self.segment_order = {s.id: i for i, s in enumerate(segments)}
        self.paragraph_text = {paragraph.id: paragraph.text for paragraph in paragraphs}
        # Reserve disputed signatures even when no standalone role was extracted.
        names: dict[str, set[str]] = {
            label: set() for c in characters for label in c.unresolved_labels
        }
        for character in self.characters.values():
            for name in (character.display_name, *character.aliases):
                if name and (
                    name not in PRONOUN_STOPWORDS
                    or character.id in ("char_crowd", "char_narrator_self")
                ):
                    names.setdefault(name, set()).add(character.id)
        if "char_narrator_self" in self.characters:
            names.setdefault("我", set()).add("char_narrator_self")
        for alias in CROWD_SUBJECTS.union(_CROWD_ALIASES):
            names.setdefault(alias, {"char_crowd"})
        self.names = names
        searchable = sorted(
            (
                name
                for name, char_ids in names.items()
                if not char_ids or char_ids - {"char_narrator_self", "char_crowd", "char_unknown"}
            ),
            key=lambda name: (-len(name), name),
        )
        self.mention_pattern = (
            re.compile("|".join(map(re.escape, searchable))) if searchable else None
        )

    def mentions(self, text: str) -> list[str]:
        if self.mention_pattern is None:
            return []
        return [match[0] for match in self.mention_pattern.finditer(text)]

    def unique(self, name: str) -> str | None:
        identities = self.names.get(name, set())
        return next(iter(identities)) if len(identities) == 1 else None

    def identifiable(self, cid: str, turn: Segment, context: Sequence[Segment]) -> bool:
        """An attested earlier alias can identify a speaker without revealing their name."""
        person = self.characters[cid]
        if not before_name_reveal(person, turn, self.segment_order, self.paragraph_order):
            return True
        label = person.default_anonymous_label
        return bool(
            label
            and label != person.display_name
            and self.unique(label) == cid
            and any(
                s.kind == "narration"
                and s.char_end <= turn.char_start
                and label in self.mentions(s.text)
                for s in context
            )
        )

    def at_paragraph(self, name: str, pid: str) -> str | None:
        matches = self.names.get(name, set())
        if len(matches) <= 1:
            return self.unique(name)
        present = [
            self.characters[cid]
            for cid in matches
            if pid in self.characters[cid].mention_paragraphs
        ]
        local = [c.id for c in present if c.display_name == name]
        if local:
            return local[0] if len(local) == 1 else None
        # A former name loses its own card after a reveal. Require sole local support.
        if (
            len(present) == 1
            and present[0].first_named_segment_id
            and present[0].default_anonymous_label == name
        ):
            return present[0].id
        return None

    def tagged(self, segment: Segment, *, strong_only: bool = False) -> set[str]:
        roles = set()
        for cue in segment.attribution_cues:
            name = cue.mention_text
            if not name or (strong_only and cue.strength != "strong"):
                continue
            if cue.mention_source == "pronoun":
                if collective_report(name) and "char_crowd" in self.characters:
                    roles.add("char_crowd")
                    continue
                if name != "我" and name not in CROWD_SUBJECTS:
                    continue
            if role := self.at_paragraph(name, segment.paragraph_id):
                roles.add(role)
        return roles

    def candidates(
        self, grouped: dict[str, list[Segment]], window: "Window", max_chars: int
    ) -> tuple[list[dict[str, str]], list[str]]:
        ranked: dict[str, tuple[int, str, str]] = {}
        ambiguous: dict[str, None] = {}
        paragraphs = [*window.paragraph_ids, *window.context_ids, *window.following_ids]
        output_paragraphs = set(window.paragraph_ids)
        tags = {
            cue.mention_text
            for pid in window.paragraph_ids
            for segment in grouped.get(pid, [])
            if window.target_ids is None or segment.id in window.target_ids
            for cue in segment.attribution_cues
            if cue.mention_source != "pronoun"
        }
        for paragraph in paragraphs:
            for segment in grouped.get(paragraph, []):
                for name in self.mentions(segment.text[:max_chars]):
                    local = self.at_paragraph(name, paragraph)
                    identities = {local} if local else self.names[name]
                    if len(identities) != 1:
                        ambiguous.setdefault(name, None)
                        continue
                    character = next(iter(identities))
                    priority = 0 if name in tags else 1 if paragraph in output_paragraphs else 2
                    previous = ranked.get(character)
                    if previous is None or priority < previous[0]:
                        ranked[character] = (priority, name, segment.id)

        if window.scene is not None:
            for character in sorted(window.scene.characters_present):
                spec = self.characters.get(character)
                if spec is None or character in ("char_crowd", "char_unknown"):
                    continue
                nearby = next((pid for pid in paragraphs if pid in spec.mention_paragraphs), "")
                reveal = self.paragraph_order.get(spec.first_named_paragraph or "", -1)
                first = self.paragraph_order[window.paragraph_ids[0]]
                name = (
                    spec.default_anonymous_label or "未具名人物"
                    if reveal > first
                    else spec.display_name
                )
                ranked.setdefault(character, (3 if nearby else 4, name, nearby))

        prior_evidence: dict[str, str] = {}
        first = self.paragraph_order[window.paragraph_ids[0]]
        for name in (name for name in ambiguous if name in tags):
            for cid in sorted(self.names[name]):
                spec = self.characters.get(cid)
                if spec is None or ranked.get(cid, (4, "", ""))[0] < 3 or cid in prior_evidence:
                    continue
                for pid in reversed(spec.mention_paragraphs):
                    if self.paragraph_order.get(pid, first) >= first:
                        continue
                    text = self.paragraph_text[pid]
                    pos = text.find(name)
                    if pos < 0:
                        continue
                    excerpt = text[max(0, pos - 60) : pos + max_chars]
                    if not any(self.unique(term) == cid for term in self.mentions(excerpt)):
                        continue
                    prior_evidence[cid] = excerpt
                    ranked[cid] = (3, spec.display_name, pid)
                    break
                if len(prior_evidence) >= 4:
                    break
            if len(prior_evidence) >= 4:
                break

        rows = [
            {
                "id": character,
                "name": name[:40],
                "evidence": evidence,
                "prior_text": prior_evidence.get(character, ""),
            }
            for character, (_, name, evidence) in sorted(
                ranked.items(), key=lambda item: item[1][0]
            )[:_MAX_WINDOW_CANDIDATES]
        ]
        return rows, list(ambiguous)[:_MAX_WINDOW_CANDIDATES]
