"""Project file and adaptation settings."""

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from n2s.core.io import atomic_write_text
from n2s.core.stage_adaptation import ADAPTATION_MODES
from n2s.pipeline.runner import Workspace


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name.strip())
    return cleaned or "story"


def _sync_toml_adaptation_mode(ws_dir: Path, mode: str) -> bool:
    if mode not in ADAPTATION_MODES:
        return False
    return _sync_toml_settings(ws_dir, {"project": {"adaptation_mode": mode}})


def _sync_toml_settings(ws_dir: Path, changes: dict[str, dict[str, Any]]) -> bool:
    """Only edit the Studio-owned keys. Verify custom TOML sections survive unchanged."""
    path = ws_dir / "n2s.toml"
    if not path.is_file():
        return False
    raw = path.read_text(encoding="utf-8")
    expected = tomllib.loads(raw)
    lines = raw.splitlines()
    for section, patch in changes.items():
        data = expected
        for part in section.split("."):
            data = data.setdefault(part, {})
        start = next((i for i, line in enumerate(lines) if line.strip() == f"[{section}]"), None)
        if start is None:
            lines.extend(["", f"[{section}]"])
            start = len(lines) - 1
        for key, value in patch.items():
            if data.get(key) == value:
                continue
            for i in range(start + 1, len(lines)):
                if lines[i].lstrip().startswith("["):
                    break
                if lines[i].partition("=")[0].strip() == key:
                    lines.pop(i)
                    break
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
                lines.insert(start + 1, f"{key} = {json.dumps(value, ensure_ascii=False)}")
    updated = "\n".join(lines) + "\n"
    if tomllib.loads(updated) != expected:
        raise ValueError("无法安全更新手工编辑过的工程配置，请检查 n2s.toml")
    if updated == raw:
        return False
    atomic_write_text(path, updated)
    return True


def _project_phase(ws: Workspace) -> str:
    if (ws.default_pack_dir / "manifest.json").is_file():
        return "story_ready"
    if (ws.artifacts_dir / "20_entities.json").is_file():
        return "characters_ready"
    return "imported" if (ws.artifacts_dir / "00_source.json").is_file() else "initialized"
