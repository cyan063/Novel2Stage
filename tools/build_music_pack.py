"""Rebuild a reviewed CC0 music library into a new directory using FFmpeg."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def transcode(source: Path, target: Path) -> int:
    cmd = [
        FFMPEG,
        "-nostdin",
        "-hide_banner",
        "-xerror",
        "-protocol_whitelist",
        "file",
        "-i",
        str(source),
        "-vn",
        "-map_metadata",
        "-1",
    ]
    filters = "aformat=sample_rates=44100:channel_layouts=stereo,asetpts=N/SR/TB"
    measure = filters + ",ebur128=peak=true:framelog=verbose"
    stats = subprocess.run(
        [*cmd, "-af", measure, "-f", "null", "-"],
        capture_output=True,
        check=True,
    ).stderr.decode(errors="replace")
    duration = re.findall(r"time=(\d+):(\d+):([\d.]+)", stats)
    loudness = re.search(r"I:\s+([-\d.]+) LUFS", stats)
    peak = re.search(r"Peak:\s+([-\d.]+) dBFS", stats)
    if not (duration and loudness and peak):
        raise ValueError(f"Cannot measure {source}")
    gain = min(-20 - float(loudness[1]), -2 - float(peak[1]))
    subprocess.run(
        [
            *cmd,
            "-loglevel",
            "error",
            "-af",
            f"{filters},volume={gain:.2f}dB",
            "-c:a",
            "libvorbis",
            "-q:a",
            "2",
            "-fflags",
            "+bitexact",
            str(target),
        ],
        check=True,
    )
    hours, minutes, seconds = duration[-1]
    return 3600 * int(hours) + 60 * int(minutes) + round(float(seconds))


def build(manifest: Path, output: Path, cache: Path) -> None:
    if output.exists():
        raise FileExistsError(output)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    vocab = Path(__file__).resolve().parents[1] / "spec/vocab/music_tags.json"
    tags = json.loads(vocab.read_text(encoding="utf-8"))["music_tags"]
    cache.mkdir(parents=True, exist_ok=True)
    lines = [
        "# " + data["library"]["name"],
        "",
        "CC0 1.0 · Ogg Vorbis · 固定增益向 −20 LUFS 对齐，保留峰值余量。",
        "「循环版」表示来源提供循环版本。仅明确声明无缝的曲目标注「无缝循环」。",
        "「估算 BPM」供筛选参考，速度档按曲目风格和剧情节奏分类。",
        "",
        "| 主标签 | 曲名 | 风格与场景 | 时长 | 作者与发布页 |",
        "| --- | --- | --- | ---: | --- |",
    ]
    if data["library"]["id"] == "n2s_story_music":
        lines[2:2] = [
            f"{len(data['assets'])} 首内置配乐覆盖 15 个主题。作者指定曲目和作品素材库优先。"
            "`silence` 表示停曲，不对应文件。",
            "主标签记录主题与速度。风格栏里的英文主题是兼用标签，带速度后缀的兼用标签只适用于该档。"
            "缺少同速曲目时优先选相邻速度，按风格偏好在同一档内选曲。",
            "同等匹配的曲目可按章轮换。重逢母题和连续场次可沿用原录音。"
            "可在工坊「配乐音效 → 从库选用」试听、搜索和换曲。",
            "工程 n2s.toml 的 [assets] 下设置 bundled_music = false 可关闭内置补齐。",
            "其他曲库可从大厅「导入素材包」选择 ZIP 或文件夹，再加入作品素材方案。",
            "",
        ]
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        root = Path(temp) / "pack"
        (root / "bgm").mkdir(parents=True)
        for item in data["assets"]:
            lic = data["licenses"][item["license_ref"]]
            name = item["file"]
            if (
                lic["spdx"] != "CC0-1.0"
                or not lic["author"]
                or not lic["source_url"]
                or item["tag"] not in tags
                or item["kind"] != "bgm"
                or not re.fullmatch(r"bgm/[\w-]+\.ogg", name)
            ):
                raise ValueError(name)
            target = root / name
            if target.exists():
                raise ValueError(f"Duplicate: {name}")
            if sha := item.get("source_sha256"):
                url = item["source_file"]
                parsed = urlsplit(url)
                if (
                    not re.fullmatch("[0-9a-f]{64}", sha)
                    or parsed.scheme != "https"
                    or parsed.hostname != "opengameart.org"
                    or not parsed.path.startswith("/sites/default/files/")
                ):
                    raise ValueError(url)
                source = cache / sha
                if not source.exists():
                    part = Path(temp) / sha
                    with urllib.request.urlopen(url, timeout=120) as response, part.open("wb") as f:
                        shutil.copyfileobj(response, f)
                    if digest(part) != sha:
                        raise ValueError(f"Changed source: {url}")
                    part.replace(source)
                if digest(source) != sha:
                    raise ValueError(f"Invalid cache: {source}")
                seconds = transcode(source, target)
                item["tags"] = [t for t in item["tags"] if not t.startswith("时长:")]
                item["tags"].append(f"时长:{seconds // 60}:{seconds % 60:02}")
                item["sha256"] = digest(target)
            else:
                # Original releases include archive members. Preserve their verified encodes.
                shutil.copyfile(manifest.parent / name, target)
                if digest(target) != item["sha256"]:
                    raise ValueError(name)
            title = next(t[3:] for t in item["tags"] if t.startswith("曲名:"))
            length = next(t[3:] for t in item["tags"] if t.startswith("时长:"))
            labels = "、".join(t for t in item["tags"] if not t.startswith(("曲名:", "时长:")))
            lines.append(
                f"| `{item['tag']}` | {title} | {labels} | {length} | "
                f"[{lic['author']}]({lic['source_url']}) |"
            )
        (root / "library.json").write_text(
            json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8"
        )
        (root / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        root.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("build/music-cache"))
    args = parser.parse_args()
    build(args.manifest, args.output, args.cache)
