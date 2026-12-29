"""Find earlier literal passages for the director, without treating dialogue as fact."""

import re
from collections import Counter

_WORDS = re.compile(r"[\u3400-\u9fffA-Za-z0-9]{5,}")


def _phrases(text):
    for part in _WORDS.finditer(text):
        # Reporting clauses introduce new speech or descriptions, often with identical wording.
        if text.startswith(("：", ":"), part.end()):
            continue
        word = part.group()
        for i in range(len(word) - 4):
            yield word[i : i + 5]


class SourceEchoes:
    def __init__(self):
        self.index = {}
        self.repeats = Counter()
        self.turns = {}
        self.passages = {}

    def match(self, plan, paragraphs, by_pid, annotations, excluded, names, chapter_end):
        """Query the prefix before indexing this scene. Keep at most two distinct recalls."""
        ranked = {}
        pending = []
        nearby = ""
        for p in paragraphs:
            segments = by_pid[p.id]
            if (
                p.is_heading
                or not segments
                or any(
                    s.id in excluded
                    or not (a := annotations.get(s.id))
                    or a.condition
                    or a.edited_text
                    or a.needs_review
                    or a.block_type not in ("dialogue", "narration")
                    for s in segments
                )
            ):
                nearby = ""
                continue
            closing = segments[-1].id == chapter_end and len(segments) == 1
            keys = dict.fromkeys(k for k in _phrases(p.text) if k not in names)
            hits = {}
            for key in keys:
                if (pid := self.index.get(key)) and self.repeats[key] < 2:
                    score, cue = hits.get(pid, (0, key))
                    hits[pid] = score + 1, cue
            short = []
            for seg in segments:
                ann = annotations[seg.id]
                if ann.block_type != "dialogue" or ann.speaker in (
                    None,
                    "char_unknown",
                    "char_crowd",
                ):
                    continue
                line = seg.text.strip(" “”‘’「」『』。！？!?…")
                if 2 <= len(line) <= 8 and line in p.text:
                    short.append((ann.speaker, line))
                # A short answer repeated for emphasis can carry an entire earlier exchange.
                for phrase in re.findall(r"([\u3400-\u9fff]{2,8}).{0,2}?\1", line):
                    if pid := self.turns.get((ann.speaker, phrase)):
                        hits[pid] = 4, phrase
            for pid, (score, cue) in hits.items():
                origin, chapter, prefix, text, old_closing = self.passages[pid]
                if chapter == plan.chapter_id:
                    continue
                # A repeated chapter sign-off alone is weak evidence of a callback.
                if closing and old_closing and p.text[-6:] == text[-6:]:
                    continue
                if score < 3 and max(len(text), len(p.text)) > 160:
                    continue
                at = text.index(cue)
                excerpt = (prefix + text[:at])[-80:] + text[at : at + 80]
                if origin not in ranked or score > ranked[origin][0]:
                    for length in range(len(cue) + 1, min(len(text) - at, 32) + 1):
                        if text[at : at + length] not in p.text:
                            break
                        cue = text[at : at + length]
                    ranked[origin] = score, pid, p.id, excerpt, cue
            if keys or short:
                pending.append((p, keys, short, nearby, closing))
            nearby = (nearby + p.text)[-80:]
        for p, keys, short, prefix, closing in pending:
            self.passages[p.id] = plan.scene_key, plan.chapter_id, prefix, p.text, closing
            for key in keys:
                if key in self.index:
                    self.repeats[key] += 1
                else:
                    self.index[key] = p.id
            for turn in short:
                self.turns[turn] = p.id
        return [
            {"scene": origin, "paragraph": pid, "target": target, "excerpt": excerpt, "cue": cue}
            for origin, (_, pid, target, excerpt, cue) in sorted(
                ranked.items(), key=lambda row: row[1], reverse=True
            )[:2]
        ]
