"""Stage cache compatibility, artifact keys and rebuild decisions."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from n2s.core.ids import sha256_text
from n2s.core.io import atomic_write_json, dump_canonical_json
from n2s.core.models import OverridesFile
from n2s.core.models_internal import SourceDocument
from n2s.pipeline.chapter_cache import chapter_snapshot
from n2s.pipeline.workspace import Workspace

SCENE_DIRECTION_REVISION = "stage-effects-sfx-history-v19"
ANNOTATION_REVISION = "s4:v49"
STAGING_REVISION = "s5:v28"
MERGE_REVISION = "s2:v40"
_SCENE_REVISIONS = {
    "s4_annotate": ANNOTATION_REVISION,
    "s5_staging": STAGING_REVISION,
    "s6_direction": SCENE_DIRECTION_REVISION,
}
RAW_ARTIFACTS = (
    "10_entities_raw.json",
    "20_entities.raw.json",
    "30_scenes.raw.json",
    "40_annotations.raw.json",
    "60_direction.raw.json",
)


REQUEST_FAILURES = {
    "s1_entities": {"S1_CHUNK_FALLBACK"},
    "s2_merge": {"S2_IDENTITY_FALLBACK", "S2_LLM_FALLBACK"},
    "s3_scenes": {"S3_FALLBACK", "S3_CONTINUITY"},
    "s4_annotate": {"S4_WINDOW_FAILED", "S4_QUOTE_ROLE", "S4_SPEAKER_REQUEST"},
    "s6_direction": {"S6_LLM_FALLBACK"},
}


def _file_sha256(path: Path) -> str:
    if not path.is_file():
        return "missing"
    return sha256_text(path.read_text(encoding="utf-8", errors="replace"))


def _overrides_hash(overrides: OverridesFile, ops: frozenset[str]) -> str:
    relevant = [e.model_dump(mode="json") for e in overrides.entries if e.op in ops]
    # Reapply affected overrides without invalidating raw model responses.
    revision = "merge:v3:" if any(e["op"] == "merge_characters" for e in relevant) else ""
    if any(e["op"] == "edit_text" or e["field"] == "edited_text" for e in relevant):
        revision += "edit:v3:"
    return sha256_text(revision + dump_canonical_json(relevant))


def _override_files_key(ws: Workspace) -> str:
    paths = [ws.overrides_path, *sorted((ws.root / "overrides.d").glob("*.json"))]
    outfits = ws.root / "outfits.json"
    if outfits.is_file():
        paths.append(outfits)
    return sha256_text(dump_canonical_json([_file_sha256(p) for p in paths]))


def _load_stage_cache(art_dir: Path) -> dict[str, dict[str, Any]]:
    cache_file = art_dir / ".stage_cache.json"
    if cache_file.is_file():
        try:
            return json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _chapter_history(art: Path, saved: dict, s0: dict) -> dict:
    path = art / "00_source.json"
    if (saved.get("chapter_hashes") and saved.get("segmentation_key")) or not path.is_file():
        return saved
    legacy = SourceDocument.model_validate_json(path.read_bytes())
    return {
        **chapter_snapshot(legacy),
        "legacy_text_sha256": legacy.normalized_sha256,
        "legacy_segmenter": legacy.segmenter_version,
        "source_key": s0.get("raw_key", legacy.normalized_sha256),
        **saved,
    }


@dataclass
class StageCache:
    directory: Path
    state: dict[str, dict[str, Any]]
    from_idx: int
    explicit_from: bool
    force: bool
    explicit_scenes: bool
    replay_semantics: bool
    reuse_identity_edits: bool = False
    retry_failed: bool = False

    def decide(
        self,
        stage_idx: int,
        stage_name: str,
        raw_key: str,
        eff_key: str,
        out_path: Path,
        raw_path: Path | None = None,
    ) -> tuple[bool, bool]:
        """返回 ``(need_compute_raw, need_apply_overrides)``。"""
        if stage_idx < self.from_idx and out_path.is_file():
            return False, False
        cached_entry = self.state.get(stage_name, {})
        if (
            self.replay_semantics
            and raw_path
            and raw_path.is_file()
            and cached_entry.get("raw_key")
        ):
            return False, True
        if self.force or (self.explicit_from and stage_idx >= self.from_idx):
            return True, True
        if stage_name in _SCENE_REVISIONS and (
            self.explicit_scenes or cached_entry.get("revision") != _SCENE_REVISIONS[stage_name]
        ):
            return True, True
        if (
            self.reuse_identity_edits
            and stage_name in ("s3_scenes", "s4_annotate", "s6_direction")
            and raw_path
            and raw_path.is_file()
            and cached_entry.get("raw_key")
        ):
            return False, not out_path.is_file() or cached_entry.get("effective_key") != eff_key
        if self.retry_failed and not self.reuse_identity_edits:
            if self.state.get("s0_ingest", {}).get("failed_windows", {}).get(stage_name):
                return True, True
        if not out_path.is_file():
            if raw_path and raw_path.is_file() and cached_entry.get("raw_key") == raw_key:
                return False, True
            return True, True
        if cached_entry.get("raw_key") != raw_key:
            return True, True
        if cached_entry.get("effective_key") != eff_key:
            if raw_path and raw_path.is_file():
                return False, True
            return True, True
        return False, False

    def save(self) -> None:
        atomic_write_json(self.directory / ".stage_cache.json", self.state)
