"""Read an existing chapter selection and rerun only the effective dialogue checks.

No workspace writes, overrides, remote calls, or source excerpts in the result.
This is a comparison of cached candidates, not a labelled accuracy test.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from n2s.core.models_internal import (
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlanDocument,
    SourceDocument,
)
from n2s.stages.ai.s4_speakers import rebind_confirmed_speakers
from n2s.stages.ai.speaker_audit import audit_speakers, prepare_audit
from n2s.stages.ai.speaker_memory import reconcile_speakers


def recheck(artifacts: Path) -> dict:
    digest = hashlib.sha256()

    def load(name: str):
        raw = (artifacts / f"{name}.json").read_bytes()
        digest.update(raw)
        return json.loads(raw)

    source = load("00_source")
    selection = (
        load("chapter_selection") if (artifacts / "chapter_selection.json").is_file() else None
    )
    if selection and not selection["use_full_source"]:
        chapters = set(selection["chapter_ids"])
        source["chapters"] = [c for c in source["chapters"] if c["id"] in chapters]
        source["paragraphs"] = [p for p in source["paragraphs"] if p["chapter_id"] in chapters]
        selected = {p["id"] for p in source["paragraphs"]}
        source["segments"] = [s for s in source["segments"] if s["paragraph_id"] in selected]
    doc = SourceDocument.model_validate(source)
    entities = EntityTable.model_validate(load("20_entities"))
    scenes = ScenePlanDocument.model_validate(load("30_scenes"))
    annotations = SceneAnnotationsDocument.model_validate(load("40_annotations.raw"))
    if Counter(a.segment_id for a in annotations.annotations) != Counter(
        s.id for s in doc.segments
    ):
        raise ValueError("原始标注与选章不一致，不能进行同一批对白的对照。")

    def turns():
        return {
            a.segment_id: (entities.id_redirects.get(a.speaker, a.speaker), a.needs_review)
            for a in annotations.annotations
            if a.block_type == "dialogue"
        }

    before = turns()
    cases = prepare_audit(annotations, doc, entities, scenes)
    memory = reconcile_speakers(
        annotations, doc, entities, disputed={case.segment_id for case in cases}
    )
    audit_speakers(annotations, doc, entities, memory, plans=scenes, prepared=cases)
    rebind_confirmed_speakers(annotations, doc, entities)
    after = turns()
    return {
        "input_sha256": digest.hexdigest(),
        "chapters": len(doc.chapters),
        "dialogue": len(after),
        "changed_type": len(before.keys() ^ after.keys()),
        "changed_id": sum(before[k][0] != after[k][0] for k in before.keys() & after.keys()),
        "raw_review": sum(review for _, review in before.values()),
        "effective_review": sum(review for _, review in after.values()),
        "unknown": sum(cid in (None, "char_unknown") for cid, _ in after.values()),
        "changes": dict(Counter(c.basis for c in memory.changes.values())),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", type=Path)
    args = parser.parse_args()
    print(json.dumps(recheck(args.artifacts), ensure_ascii=False, indent=2))
