"""生成内置 Lucide 图标包（设计文档 6.9.11）。

从 ``lucide-static``（ISC 许可）下载所需图标，抽取 SVG 内部图元，写入
``runtimes/godot-player/ui/icons/icons.json``（名称 → 内部图元字符串），并附 LICENSE。
运行时由 ``UIIcon`` 拼装为 24×24 描边 SVG 并栅格化。

用法::

    .venv\\Scripts\\python tools/build_icons.py
"""

import json
import re
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "runtimes" / "godot-player" / "ui" / "icons"
CDN = "https://cdn.jsdelivr.net/npm/lucide-static@{version}/{path}"
VERSION = "1.84.0"

ICON_NAMES: list[str] = [
    "play",
    "pause",
    "skip-forward",
    "skip-back",
    "fast-forward",
    "rewind",
    "step-forward",
    "step-back",
    "repeat",
    "history",
    "scroll-text",
    "book-open",
    "bookmark",
    "save",
    "folder-open",
    "folder",
    "file-text",
    "file-up",
    "file-down",
    "upload",
    "download",
    "settings",
    "sliders-horizontal",
    "palette",
    "puzzle",
    "users",
    "user",
    "user-plus",
    "map-pin",
    "map",
    "network",
    "git-branch",
    "git-merge",
    "list",
    "layout-grid",
    "image",
    "film",
    "clapperboard",
    "music",
    "volume-2",
    "volume-x",
    "mic",
    "type",
    "languages",
    "search",
    "filter",
    "eye",
    "eye-off",
    "lock",
    "unlock",
    "check",
    "check-circle",
    "x",
    "x-circle",
    "plus",
    "minus",
    "trash-2",
    "pencil",
    "copy",
    "clipboard-paste",
    "refresh-cw",
    "rotate-ccw",
    "undo-2",
    "redo-2",
    "external-link",
    "link",
    "link-2",
    "chevron-left",
    "chevron-right",
    "chevron-up",
    "chevron-down",
    "chevrons-right",
    "arrow-left",
    "arrow-right",
    "arrow-up",
    "arrow-down",
    "home",
    "log-out",
    "power",
    "maximize",
    "minimize",
    "info",
    "alert-triangle",
    "alert-circle",
    "help-circle",
    "sparkles",
    "wand-2",
    "zap",
    "flame",
    "snowflake",
    "cloud-rain",
    "wind",
    "moon",
    "sun",
    "star",
    "heart",
    "swords",
    "sword",
    "shield",
    "scroll",
    "feather",
    "brush",
    "stamp",
    "package",
    "box",
    "archive",
    "hard-drive",
    "database",
    "server",
    "cpu",
    "terminal",
    "message-square",
    "message-circle",
    "quote",
    "list-checks",
    "list-tree",
    "workflow",
    "gauge",
    "timer",
    "clock",
    "calendar",
    "flag",
    "target",
    "compass",
    "layers",
    "panel-left",
    "panel-right",
    "sidebar",
    "more-horizontal",
    "more-vertical",
    "menu",
    "keyboard",
    "mouse-pointer",
    "hand",
    "gamepad-2",
    "tv",
    "monitor",
    "smartphone",
    "book-marked",
    "library",
    "notebook-pen",
    "text-cursor-input",
    "wallet",
    "key-round",
    "circle",
    "circle-dot",
    "inbox",
    "file-plus",
    "clipboard-list",
    "clipboard-check",
    "loader",
    "rocket",
    "square-pen",
    "split",
    "merge",
    "scissors",
    "scan-text",
    "list-ordered",
    "grip-vertical",
    "user-round",
    "user-check",
    "map-pinned",
    "badge-check",
    "triangle-alert",
    "circle-alert",
    "chevron-first",
    "layout-dashboard",
    "wand-sparkles",
    "terminal",
    "bug",
    "ban",
]

PRIMITIVE_RE = re.compile(r"<(path|circle|rect|line|polyline|polygon|ellipse)\b[^>]*?/>", re.S)


def fetch(url: str) -> str | None:
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            return resp.read().decode("utf-8")
    except Exception as exc:
        print(f"  skip {url}: {exc}", file=sys.stderr)
        return None


def extract_primitives(svg: str) -> str:
    parts = [re.sub(r"\s+", " ", m.group(0)).strip() for m in PRIMITIVE_RE.finditer(svg)]
    return "".join(parts)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    icons: dict[str, str] = {}
    missing: list[str] = []
    for name in ICON_NAMES:
        svg = fetch(CDN.format(version=VERSION, path=f"icons/{name}.svg"))
        body = extract_primitives(svg) if svg else ""
        if body:
            icons[name] = body
        else:
            missing.append(name)
    if missing:
        print(f"missing icons: {missing}", file=sys.stderr)
    payload = {"source": f"lucide-static@{VERSION}", "license": "ISC", "icons": icons}
    (OUT_DIR / "icons.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    license_text = fetch(CDN.format(version=VERSION, path="LICENSE"))
    if license_text:
        (OUT_DIR / "LICENSE").write_text(license_text, encoding="utf-8", newline="\n")
    print(f"wrote {len(icons)} icons, {len(missing)} missing")
    return 1 if len(icons) < len(ICON_NAMES) * 0.9 else 0


if __name__ == "__main__":
    sys.exit(main())
