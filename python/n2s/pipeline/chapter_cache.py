"""Source fingerprints and relocation of retained chapter artifacts."""

from collections.abc import Iterable
from dataclasses import dataclass, field

from n2s.core.ids import sha256_text
from n2s.core.io import dump_canonical_json
from n2s.core.models_internal import (
    EntitiesRawDocument,
    SceneDirectionDocument,
    ScenePlanDocument,
    SourceDocument,
)


def raw_chapters(data: bytes, doc: SourceDocument) -> list[str]:
    """Split decoded source at heading line starts, preserving indentation and line endings."""
    raw = data.decode(doc.encoding)
    starts = {p.id: line.raw_start for p, line in zip(doc.paragraphs, doc.offset_map, strict=True)}
    bounds = [0]
    for ch in doc.chapters[1:]:
        i = starts[ch.paragraph_ids[0]]
        bounds.append(max(raw.rfind("\n", 0, i), raw.rfind("\r", 0, i)) + 1)
    return [raw[start:end] for start, end in zip(bounds, [*bounds[1:], len(raw)], strict=True)]


def chapter_snapshot(doc: SourceDocument) -> dict:
    text = {p.id: p.text for p in doc.paragraphs}
    return {
        "chapter_hashes": {
            ch.id: sha256_text(dump_canonical_json([text[p] for p in ch.paragraph_ids]))
            for ch in doc.chapters
        },
        "chapter_titles": {ch.id: ch.title for ch in doc.chapters},
        "chapter_paragraphs": {ch.id: ch.paragraph_ids for ch in doc.chapters},
    }


@dataclass
class ChapterReuse:
    """Old paragraph IDs are positional. Only remap IDs within verified identical chapters."""

    kept: set[str] = field(default_factory=set)
    paragraphs: dict[str, str] = field(default_factory=dict)

    @classmethod
    def compare(cls, saved: dict, current: dict, completed: Iterable[str]) -> "ChapterReuse":
        result = cls()
        old_titles = saved.get("chapter_titles", {})
        titles = current["chapter_titles"]
        for cid in completed:
            if cid not in titles or (
                old_titles.get(cid) != titles[cid] and old_titles.get(cid) in titles.values()
            ):
                raise ValueError("原文或分章设置已变更，历史章节无法对齐，请保留旧工程并重新构建")
            if saved.get("chapter_hashes", {}).get(cid) != current["chapter_hashes"][cid]:
                continue
            old = saved["chapter_paragraphs"][cid]
            result.kept.add(cid)
            result.paragraphs.update(zip(old, current["chapter_paragraphs"][cid], strict=True))
        return result

    def segment(self, sid: str) -> str | None:
        pid, sep, suffix = sid.partition(".")
        if pid in self.paragraphs:
            return self.paragraphs[pid] + sep + suffix
        return None

    def candidates(self, previous: EntitiesRawDocument, new: EntitiesRawDocument) -> None:
        for old, fresh in (
            (previous.characters, new.characters),
            (previous.locations, new.locations),
        ):
            kept = []
            for c in old:
                pids = [
                    self.paragraphs[pid] for pid in c.mention_paragraphs if pid in self.paragraphs
                ]
                if pids:
                    kept.append(c.model_copy(update={"mention_paragraphs": pids}))
            fresh[:0] = kept
        new.memories[:0] = [
            note.model_copy(update={"paragraph_id": self.paragraphs[note.paragraph_id]})
            for note in previous.memories
            if note.paragraph_id in self.paragraphs
        ]

    def scenes(self, previous: ScenePlanDocument) -> ScenePlanDocument:
        return ScenePlanDocument(
            scenes=[
                plan.model_copy(
                    update={
                        "scene_key": self.paragraphs.get(plan.scene_key, plan.scene_key),
                        "start_paragraph": self.paragraphs[plan.start_paragraph],
                        "end_paragraph": self.paragraphs[plan.end_paragraph],
                    }
                )
                for plan in previous.scenes
                if plan.chapter_id in self.kept
                and plan.start_paragraph in self.paragraphs
                and plan.end_paragraph in self.paragraphs
            ]
        )

    def direction(self, previous: SceneDirectionDocument) -> SceneDirectionDocument:
        kept = []
        for sc in previous.scenes:
            if sc.scene_key not in self.paragraphs:
                continue
            sc = sc.model_copy(deep=True)
            sc.scene_key = self.paragraphs[sc.scene_key]
            sc.attribution_tails = {
                self.segment(sid) or sid: tail for sid, tail in sc.attribution_tails.items()
            }
            for items in (
                sc.briefs,
                sc.music_cues,
                sc.sfx,
                sc.beats,
                sc.entrances,
                sc.performances,
                sc.effects,
                sc.item_popups,
                sc.event_cgs,
                sc.choices,
            ):
                for item in items:
                    if item.at_segment:
                        item.at_segment = self.segment(item.at_segment) or item.at_segment
            kept.append(sc)
        return previous.model_copy(update={"scenes": kept})
