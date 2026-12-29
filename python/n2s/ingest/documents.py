"""离线提取文档正文，保留段落和可供分章的标题。"""

import posixpath
import re
import zlib
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from n2s.core.loader import is_safe_relative_posix_path
from n2s.ingest.config import DEFAULT_CHAPTER_PATTERNS

HTML_SUFFIXES = {".html", ".htm", ".xhtml"}
DOCUMENT_SUFFIXES = HTML_SUFFIXES | {".epub", ".docx"}
_MAX_DOCUMENT_BYTES = 64 * 1024 * 1024
_HEADING = re.compile("|".join(DEFAULT_CHAPTER_PATTERNS))
_SKIP = {"head", "title", "script", "style", "nav", "noscript", "svg", "rt", "rp", "template"}
_BLOCKS = {"p", "br", "div", "section", "article", "li", "blockquote", "tr", "pre", "hr"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


def _heading(title: str) -> str:
    return title if _HEADING.match(title) else "# " + title


class _BodyParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []
        self.parts: list[str] = []
        self.hidden: list[str] = []
        self.heading = False
        self.links = 0

    def flush(self) -> None:
        text = re.sub(r"[ \t\r\n]+", " ", "".join(self.parts)).strip()
        if text:
            self.lines.append(_heading(text) if self.heading else text)
        self.parts.clear()

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.hidden.append(tag)
        elif not self.hidden and (tag in _BLOCKS or tag in _HEADINGS):
            self.flush()
            self.heading = tag in _HEADINGS
        elif not self.hidden and tag == "a" and "href" in dict(attrs):
            self.links += 1

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in _BLOCKS or tag in _HEADINGS:
            self.flush()
            self.heading = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def html_text(source: str, title: str = "") -> str:
    parser = _BodyParser()
    parser.feed(source)
    parser.close()
    parser.flush()
    lines = parser.lines
    if lines and parser.links and parser.links >= len(lines) - 1:
        first = "".join(lines[0].removeprefix("# ").lower().split())
        if first in {"目录", "丛书目录", "contents", "tableofcontents"}:
            return ""
    if title and lines:
        # Some EPUBs split the chapter number and name across two ordinary paragraphs.
        for count in (1, 2):
            prefix = "".join(lines[:count]).removeprefix("# ")
            if "".join(prefix.split()) == "".join(title.split()):
                lines[:count] = [_heading(title)]
                break
        else:
            if not _HEADING.match(lines[0]):
                lines.insert(0, _heading(title))
    return "\n\n".join(lines)


def _docx_text(document: ET.Element) -> str:
    paragraphs = []
    for paragraph in document.iterfind(".//{*}p"):
        parts = []
        for node in paragraph.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "t":
                parts.append(node.text or "")
            elif tag in {"br", "cr", "tab"}:
                parts.append("\t" if tag == "tab" else "\n")
        text = "".join(parts).strip()
        if text:
            style = paragraph.find("{*}pPr/{*}pStyle")
            if style is not None and any(
                re.fullmatch(r"(?:Heading|标题)\s*[1-6]", v, re.I) for v in style.attrib.values()
            ):
                text = _heading(text)
            paragraphs.append(text)
    return "\n\n".join(paragraphs)


def _relative_member(base: str, href: str) -> str:
    link = urlsplit(href)
    if link.scheme or link.netloc:
        raise ValueError("EPUB 正文必须位于书内")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(link.path)))


def _archive_text(archive: ZipFile, suffix: str) -> str:
    remaining = _MAX_DOCUMENT_BYTES

    def read(name: str) -> bytes:
        nonlocal remaining
        if not is_safe_relative_posix_path(name):
            raise ValueError("文档中的路径无效")
        info = archive.getinfo(name)
        remaining -= info.file_size
        if remaining < 0:
            raise ValueError("文档正文解压后超过 64 MiB，请分卷导入")
        return archive.read(info)

    def xml(name: str) -> ET.Element:
        data = read(name)
        if b"<!ENTITY" in data.replace(b"\x00", b""):
            raise ValueError("文档包含不支持的 XML 实体声明")
        return ET.fromstring(data)

    if suffix == ".docx":
        return _docx_text(xml("word/document.xml"))

    container = xml("META-INF/container.xml")
    root = container.find(".//{*}rootfile")
    if root is None:
        raise ValueError("EPUB 缺少书籍目录")
    opf = root.attrib["full-path"]
    package = xml(opf)
    items = {i.attrib["id"]: i for i in package.findall("{*}manifest/{*}item")}
    spine = package.find("{*}spine")
    if spine is None:
        raise ValueError("EPUB 缺少阅读顺序")
    titles = {}
    toc = items.get(spine.get("toc"))
    if toc is not None:
        ncx = _relative_member(opf, toc.attrib["href"])
        for point in xml(ncx).iterfind(".//{*}navPoint"):
            content = point.find("{*}content")
            label = point.findtext("{*}navLabel/{*}text", "").strip()
            if content is not None and label:
                titles.setdefault(_relative_member(ncx, content.attrib["src"]), label)
    else:
        for item in items.values():
            if "nav" not in item.get("properties", "").split():
                continue
            nav = _relative_member(opf, item.attrib["href"])
            for section in xml(nav).iterfind(".//{*}nav"):
                if "toc" not in section.get("{http://www.idpf.org/2007/ops}type", "toc").split():
                    continue
                for link in section.iterfind(".//{*}a[@href]"):
                    label = " ".join("".join(link.itertext()).split())
                    if label:
                        titles.setdefault(_relative_member(nav, link.attrib["href"]), label)

    front_matter = {
        _relative_member(opf, ref.attrib["href"])
        for ref in package.findall("{*}guide/{*}reference")
        if ref.get("type") in {"cover", "toc", "copyright-page"} and "#" not in ref.attrib["href"]
    }
    pages = []
    for ref in spine.findall("{*}itemref"):
        item = items[ref.attrib["idref"]]
        if ref.get("linear") == "no" or "nav" in item.get("properties", "").split():
            continue
        name = _relative_member(opf, item.attrib["href"])
        title = titles.get(name, "")
        if name in front_matter or title in {"版权信息", "版权页", "纸质版编目数据"}:
            continue
        if item.get("media-type") not in {"application/xhtml+xml", "text/html"} and (
            Path(name).suffix.lower() not in HTML_SUFFIXES
        ):
            continue
        data = read(name)
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        source = data.decode(encoding)
        text = html_text(source, title)
        if text:
            pages.append(text)
    return "\n\n".join(pages)


def archive_text(path: Path) -> str:
    try:
        with ZipFile(path) as archive:
            return _archive_text(archive, path.suffix.lower())
    except (BadZipFile, LookupError, ET.ParseError, RuntimeError, UnicodeError, zlib.error) as exc:
        raise ValueError(f"无法读取 {path.suffix[1:].upper()}，请检查文件是否完整且未加密") from exc
