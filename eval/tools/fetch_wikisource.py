"""下载并清洗公版原文，生成 `eval/gold/<work>/source.txt`。

维基文库的《故乡》《祝福》是校对页（Page: 命名空间）的转写，`action=raw` 只有页头，
所以要取 `action=render` 的渲染结果，再按 `<p>` 提取正文。校对页固定为繁体，服务端的
`variant=zh-hans` 不会转换转写内容，因此本地用 `zhconv` 做繁转简。

用法：

    python eval/tools/fetch_wikisource.py guxiang zhufu

脚本只写 `source.txt`，不改金标；重新抓取后要重跑 `n2s eval draft --force` 并重标，
因为原文哈希和片段 ID 都可能变化。
"""

import re
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from zhconv import convert

WORKS = {
    "guxiang": {
        "title": "故鄉",
        "cut": ("据《中华人民共和国著作权法释义》", "这部作品在", "1996年1月1日", "Public domain"),
    },
    "zhufu": {
        "title": "祝福",
        "cut": ("据《中华人民共和国著作权法释义》", "这部作品在", "1996年1月1日", "Public domain"),
    },
}

ZERO_WIDTH = re.compile("[\u200b\u200e\u200f\ufeff]")
USER_AGENT = "Novel2Stage-eval/0.1 (corpus preparation)"


class _ParagraphExtractor(HTMLParser):
    """取正文段落：优先 prp-pages-output，否则取不在表格里的 <p>。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.content_depth: int | None = None
        self.table_depth = 0
        self.paragraphs: list[str] = []
        self._buffer: list[str] = []
        self._in_p = False
        self._skip_p = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = attributes.get("class") or ""
        if tag == "div":
            self.depth += 1
            if "prp-pages-output" in classes:
                self.content_depth = self.depth
        elif tag == "table":
            self.table_depth += 1
        elif tag == "p":
            self._in_p = True
            self._buffer = []
            self._skip_p = self.table_depth > 0 or "mw-empty-elt" in classes

    def handle_endtag(self, tag):
        if tag == "div":
            if self.content_depth == self.depth:
                self.content_depth = None
            self.depth -= 1
        elif tag == "table":
            self.table_depth = max(0, self.table_depth - 1)
        elif tag == "p" and self._in_p:
            if not self._skip_p:
                self.paragraphs.append("".join(self._buffer))
            self._in_p = False

    def handle_data(self, data):
        if self._in_p:
            self._buffer.append(data)


def fetch(title: str) -> str:
    """下载一个作品的渲染 HTML。"""
    query = urllib.parse.urlencode({"title": title, "action": "render", "variant": "zh-hans"})
    request = urllib.request.Request(
        f"https://zh.wikisource.org/w/index.php?{query}",
        headers={"User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8")


def clean(html: str, cut: tuple[str, ...]) -> str:
    """提取段落、繁转简、去掉版权说明和作者落款。"""
    parser = _ParagraphExtractor()
    parser.feed(html)
    paragraphs: list[str] = []
    for raw in parser.paragraphs:
        text = convert(ZERO_WIDTH.sub("", raw), "zh-hans")
        text = re.sub(r"[ \t]+", " ", text.replace("\u3000", " ")).strip()
        if not text:
            continue
        if text.startswith(cut):
            break
        paragraphs.append(text)
    while paragraphs and paragraphs[-1].startswith(("（一九", "一九二")):
        paragraphs.pop()
    return "\n\n".join(paragraphs).strip("\n ") + "\n"


def main(names: list[str]) -> None:
    for name in names:
        if name not in WORKS:
            raise SystemExit(f"unknown work: {name}")
        work = WORKS[name]
        html = fetch(work["title"])
        text = clean(html, work["cut"])
        target = Path("eval/gold") / name / "source.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"{name}: {len(text)} chars -> {target}")


if __name__ == "__main__":
    main(sys.argv[1:] or list(WORKS))
