"""Local gallery of full-size portrait sandbox renders."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from n2s.core.io import atomic_write_json
from n2s.studio.image_gen import png_size, validate_output

_CASE_ID = re.compile(r"[a-f0-9]{32}")


class PortraitCaseStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def record(
        self,
        png: bytes,
        *,
        title: str,
        model: str,
        height_cm: int | None = None,
        latency_ms: int | None = None,
        created_at: datetime | None = None,
        source: str = "sandbox",
    ) -> dict[str, Any]:
        validate_output(png)
        size = png_size(png)
        case_id = uuid4().hex
        row = {
            "id": case_id,
            "title": title.strip()[:100] or "定妆照试生",
            "model": model,
            "height_cm": height_cm,
            "latency_ms": latency_ms,
            "created_at": (created_at or datetime.now(UTC)).astimezone(UTC).isoformat(),
            "source": source,
            "width": size[0] if size else None,
            "height": size[1] if size else None,
        }
        self.root.mkdir(parents=True, exist_ok=True)
        image = self.root / f"{case_id}.png"
        try:
            image.write_bytes(png)
            atomic_write_json(self.root / f"{case_id}.json", row)
        except OSError:
            image.unlink(missing_ok=True)
            raise
        return row

    def list(self) -> list[dict[str, Any]]:
        cases = []
        for meta in self.root.glob("*.json"):
            if not _CASE_ID.fullmatch(meta.stem) or not meta.with_suffix(".png").is_file():
                continue
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and data.get("id") == meta.stem:
                cases.append(data)
        return sorted(cases, key=lambda case: str(case.get("created_at", "")), reverse=True)

    def read(self, case_id: str) -> bytes | None:
        if not _CASE_ID.fullmatch(case_id) or not (self.root / f"{case_id}.json").is_file():
            return None
        try:
            return (self.root / f"{case_id}.png").read_bytes()
        except FileNotFoundError:
            return None
