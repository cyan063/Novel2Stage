"""Create saves and resolve resume positions after package edits."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from n2s.core.models import StoryPackage
from n2s.core.replay import StageSnapshot


class SaveSystem:
    """存档生成与容错定位恢复（设计文档 6.9.6 与 NFR-R-5 节）。"""

    @staticmethod
    def create_save(
        pkg: StoryPackage,
        scene_id: str,
        block_id: str,
        block_index_hint: int,
        stage_snapshot: StageSnapshot,
        variables: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        scenes_hash = hashlib.sha256(
            json.dumps(sorted(pkg.scenes.keys())).encode("utf-8")
        ).hexdigest()[:16]
        return {
            "save_version": 1,
            "package_id": pkg.manifest.package_id,
            "package_content_hash": scenes_hash,
            "scene_id": scene_id,
            "block_id": block_id,
            "block_index_hint": block_index_hint,
            "stage_snapshot": stage_snapshot.to_dict(),
            "variables": dict(variables or {}),
            "timestamp": datetime.now(UTC).isoformat(),
        }

    @staticmethod
    def resolve_resume_position(
        pkg: StoryPackage, save_data: dict[str, Any]
    ) -> tuple[str, int, str]:
        """按 6.9.6 节三级回退策略定位恢复位置：
        1. 在目标场景中按 ``block_id`` 精确查找；
        2. 找不到时按 ``block_index_hint`` 定位；
        3. 仍越界或场景被删时回退到场景开头（或 entry_scene 开头）。
        返回 ``(scene_id, block_index, resolution_mode)``。
        """
        target_scene_id = str(save_data.get("scene_id") or "")
        if target_scene_id not in pkg.scenes:
            return pkg.manifest.entry_scene, 0, "fallback_entry_scene"

        scene = pkg.scenes[target_scene_id]
        target_block_id = str(save_data.get("block_id") or "")
        for idx, blk in enumerate(scene.blocks):
            if blk.id == target_block_id:
                if (
                    target_block_id
                    and save_data.get("after_command") is True
                    and blk.type in ("command", "effect")
                ):
                    return target_scene_id, idx + 1, "after_command"
                return target_scene_id, idx, "exact_block_id"

        try:
            hint = int(save_data.get("block_index_hint"))
        except (TypeError, ValueError, OverflowError):
            return target_scene_id, 0, "fallback_scene_start"
        if 0 <= hint < len(scene.blocks):
            return target_scene_id, hint, "fallback_index_hint"

        return target_scene_id, 0, "fallback_scene_start"
