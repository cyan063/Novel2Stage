"""Project file and adaptation settings."""

import re
from pathlib import Path

from n2s.core.io import atomic_write_text
from n2s.core.stage_adaptation import ADAPTATION_MODES
from n2s.pipeline.runner import Workspace


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name.strip())
    return cleaned or "story"


def _sync_toml_adaptation_mode(ws_dir: Path, mode: str) -> bool:
    toml_p = ws_dir / "n2s.toml"
    if not toml_p.is_file() or mode not in ADAPTATION_MODES:
        return False
    raw_toml = toml_p.read_text(encoding="utf-8")
    if re.search(r"(?m)^adaptation_mode\s*=", raw_toml):
        updated = re.sub(
            r"(?m)^adaptation_mode\s*=\s*.*$",
            f'adaptation_mode = "{mode}"',
            raw_toml,
            count=1,
        )
    elif "[project]" in raw_toml:
        updated = raw_toml.replace(
            "[project]\n",
            f'[project]\nadaptation_mode = "{mode}"\n',
            1,
        )
    else:
        updated = f'[project]\nadaptation_mode = "{mode}"\n\n' + raw_toml
    if updated != raw_toml:
        atomic_write_text(toml_p, updated)
        return True
    return False


def _project_phase(ws: Workspace) -> str:
    if (ws.default_pack_dir / "manifest.json").is_file():
        return "story_ready"
    if (ws.artifacts_dir / "20_entities.json").is_file():
        return "characters_ready"
    return "imported" if (ws.artifacts_dir / "00_source.json").is_file() else "initialized"
