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
    lines = ["# " + data["library"]["name"], ""]
    if data["library"]["id"] == "n2s_story_music":
        lines.extend(
            [
                "在「素材 → 配乐音效」点「从库选用」，搜「钢琴」或「慢速」就能试听。"
                "点「应用到作品」后，同一主题会一直用你选的曲子。",
                "",
                "工坊会先用作品库里的配乐。找不到合适的曲子时，"
                f"才会从内置的 {len(data['assets'])} 首里选。想只用自己的音乐，"
                "可以在工程的 `n2s.toml` 文件里找到 `[assets]`，加上 `bundled_music = false`。",
                "",
                "## 曲目与来源",
                "",
            ]
        )
    lines.extend(
        [
            "以下曲目均采用 CC0 1.0，格式为 Ogg Vorbis。标明「循环版」的曲目可重复播放，"
            "只有注明「无缝循环」的才保证首尾衔接。表中的估算 BPM 仅供选曲参考。",
            "",
            "| 主标签 | 曲名 | 风格与场景 | 时长 | 作者与发布页 |",
            "| --- | --- | --- | ---: | --- |",
        ]
    )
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
