"""Read chapter preview metadata and determine preview reusability."""

import json
from pathlib import Path
from typing import Any

from n2s.pipeline.runner import Workspace


def _read_preview_override_index(path: Path) -> dict[str, dict[str, Any]]:
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return index if isinstance(index, dict) else {}


def _chapter_previews(ws_dir: Path, source_key: str) -> dict[str, dict[str, Any]]:
    path = ws_dir / "artifacts" / "previews" / "index.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        chapters = value.get("chapters")
        if value.get("source_key") == source_key and isinstance(chapters, dict):
            return chapters
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def _reusable_preview_chapters(
    ws: Workspace, previews: dict[str, dict[str, Any]], selected: set[str]
) -> list[str]:
    scopes = [
        scope
        for row in previews.values()
        if isinstance(scope := row.get("chapter_ids"), list)
        and scope
        and selected.issuperset(scope)
        and all(previews.get(cid, {}).get("chapter_ids") == scope for cid in scope)
        and (ws.chapter_preview_dir(scope) / "manifest.json").is_file()
    ]
    return max(scopes, key=len, default=[])
