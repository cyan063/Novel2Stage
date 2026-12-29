"""内置工坊扩展工具：导出全角色分幕配音台本 CSV 并生成外挂试听语音 Mod 包。"""

import csv
import json
import math
import struct
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

from n2s.core.loader import load_package
from n2s.pipeline.runner import load_workspace


def _synth_voice_cue(path: Path, base_freq: float, char_len: int) -> None:
    sr = 22050
    dur = min(0.55, max(0.18, char_len * 0.018))
    n = int(dur * sr)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        buf = bytearray()
        for i in range(n):
            t = i / sr
            p = i / n
            env = math.sin(min(1.0, p * 9.0) * math.pi * 0.5) * ((1.0 - p) ** 1.5)
            vib = 1.0 + 0.012 * math.sin(2 * math.pi * 5.5 * t)
            v = (
                (
                    math.sin(2 * math.pi * base_freq * vib * t) * 0.65
                    + math.sin(2 * math.pi * base_freq * 1.5 * t) * 0.35
                )
                * env
                * 0.22
            )
            buf.extend(struct.pack("<h", int(v * 32767)))
        wf.writeframes(bytes(buf))


def run_tool(
    workspace_dir: Path,
    params: dict[str, Any],
    on_progress: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    ws = load_workspace(workspace_dir)
    if not (ws.default_pack_dir / "manifest.json").is_file():
        raise ValueError("请先完成「生成分镜与舞台剧本 (S3–S9)」后再运行配音工具")

    pkg = load_package(ws.default_pack_dir)
    name_map = {c.id: c.display_name for c in pkg.characters}

    out_csv = workspace_dir / "exports" / "voice_recording_script.csv"
    out_csv.parent.mkdir(parents=True, exist_ok=True)

    gen_preview = bool(params.get("generate_synth_preview", True))
    max_lines = max(1, int(params.get("max_preview_lines", 24)))
    mod_dir = ws.default_pack_dir.parent / "mods" / f"{workspace_dir.stem}_voice_preview"
    if gen_preview:
        (mod_dir / "voices").mkdir(parents=True, exist_ok=True)
        (mod_dir / "mod.json").write_text(
            json.dumps(
                {
                    "id": f"{workspace_dir.stem}_voice_preview",
                    "name": f"《{pkg.manifest.title}》角色声部试听语音包",
                    "author": "Studio Voice Tool",
                    "version": "1.0.0",
                    "target_package_id": pkg.manifest.package_id,
                    "priority": 90,
                    "description": "由工坊配音扩展工具自动生成的分角色声部试听语音模组。",
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    rows: list[list[str]] = []
    synth_count = 0
    scene_ids = sorted(pkg.scenes.keys())
    for idx, sid in enumerate(scene_ids):
        on_progress(
            {
                "stage": f"扫描配音台本 ({idx + 1}/{len(scene_ids)})",
                "progress": round(0.2 + 0.7 * (idx + 1) / max(1, len(scene_ids)), 2),
            }
        )
        sc = pkg.scenes[sid]
        for blk in sc.blocks:
            if blk.type != "dialogue":
                continue
            spk = getattr(blk, "speaker", None) or "unknown"
            expr = getattr(blk, "expression", None) or "neutral"
            txt = getattr(blk, "text", "")
            rel_wav = f"voices/{sid}/{blk.id}.wav"
            rows.append([sid, blk.id, spk, name_map.get(spk, spk), expr, txt, rel_wav])
            if gen_preview and synth_count < max_lines:
                freq = 240.0 + float(abs(hash(spk)) % 180)
                _synth_voice_cue(mod_dir / rel_wav, freq, len(txt))
                synth_count += 1

    with out_csv.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(
            [
                "scene_id",
                "block_id",
                "character_id",
                "speaker_name",
                "expression",
                "text",
                "voice_rel_path",
            ]
        )
        writer.writerows(rows)

    return {
        "dialogue_lines": len(rows),
        "csv_path": str(out_csv),
        "preview_mod_dir": str(mod_dir) if gen_preview else None,
        "synthesized_clips": synth_count,
    }
