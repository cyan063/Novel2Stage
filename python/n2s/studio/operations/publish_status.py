"""Build the publish status from project and inbox data."""

from typing import Any

from n2s.studio.workshop import publish_checks


def _publish_status(
    project_id: str, playable: bool, chapters: dict[str, Any], inbox_count: int
) -> dict[str, Any]:
    checks = publish_checks(
        playable=playable,
        inbox_count=inbox_count if playable else 0,
        chapter_total=int(chapters.get("total", 0)),
        chapter_done=int(chapters.get("done", 0)),
    )
    return {
        "project_id": project_id,
        "playable": playable,
        "checks": checks,
    }
