"""Browse installed media and convert an author's choice into project library entries."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

from n2s.core.library_convention import LibraryLicenseSpec
from n2s.studio.image_gen import png_size
from n2s.studio.image_jobs import GenTarget
from n2s.studio.library import LibraryError, ScanItem, ScanReport, is_safe_rel, item_license

# 项目常用匹配词的中文名。未知标签只按命中集合折叠，不根据共现猜测译名。
BROWSE_TAG_ALIASES = {
    "male": "男",
    "男性": "男",
    "female": "女",
    "女性": "女",
    "child": "儿童",
    "youth": "青少年",
    "young adult": "青年",
    "middle aged": "中年",
    "elder": "老人",
    "modern": "现代",
    "ancient": "古风",
    "fantasy": "奇幻",
    "sci fi": "科幻",
    "xianxia": "仙侠",
    "wuxia": "武侠",
    "student": "学生",
    "long hair": "长发",
    "short hair": "短发",
    "glasses": "眼镜",
    "suit": "西装",
    "uniform": "制服",
}


def portrait_group(item: ScanItem) -> tuple[str, str]:
    key = item.labels.get("bank_id") or item.labels.get("character")
    return str(key or item.rel_file), str(item.labels.get("variant") or "default")


def _tag_name(raw: str) -> str:
    value = unicodedata.normalize("NFKC", raw).strip().removeprefix("索引:").strip()
    key = re.sub(r"[\s_-]+", " ", value.casefold()).strip()
    if key in {"ai", "ai来源", "ai生成", "已发布ai素材"}:
        return "AI来源"
    return BROWSE_TAG_ALIASES.get(key, key)


def _browse_tags(report: ScanReport) -> list[list[str]]:
    """先识别同包内的系列，再按素材去重。原始标签仍用于标题、全文搜索和自动匹配。"""
    rows = []
    series: dict[str, set[int]] = defaultdict(set)
    stems = {}
    for item in report.items:
        tags = []
        for value in (*item.labels.get("tags", []), item.labels.get("tag", "")):
            name = _tag_name(value)
            if not name or ":" in name or re.fullmatch(r"[a-z](?:\d{2,})?", name):
                continue
            if name.isdecimal() and not re.fullmatch(r"(?:19|20)\d{2}", name):
                continue
            # 接受分隔符或补零序号，保留独立的门牌号和年份。
            match = re.fullmatch(r"(.+?)(?:[ #(\[]|(?<=\D)(?=0\d))(\d{1,4})[)\]]?", name)
            if match:
                base, number = match.groups()
                base = _tag_name(base)
                if base and base != "AI来源" and not 1900 <= int(number) <= 2099:
                    stems[name] = base
                    series[base].add(int(number))
            tags.append(name)
        rows.append(tags)
    for tags in rows:
        for i, name in enumerate(tags):
            base = stems.get(name)
            if base and (len(series[base]) > 1 or base in tags):
                tags[i] = base
    return [list(dict.fromkeys(tags)) for tags in rows]


def library_summary(report: ScanReport) -> dict[str, Any]:
    hits: dict[str, list[int]] = defaultdict(list)
    has_ai = False
    for index, tags in enumerate(_browse_tags(report)):
        for tag in tags:
            hits[tag].append(index)
        if not has_ai:
            item = report.items[index]
            entry = report.declarations.get(item.rel_file)
            spec = item_license(report, item.rel_file)
            # 来源只认原始声明，不能从合并后的系列名或使用限制推断。
            has_ai = bool(
                (entry and entry.generated) or (spec and spec.generator) or "AI来源" in tags
            )
    # 用包内编号标识完全相同的结果集，无需向界面传输每个标签的文件列表。
    groups: dict[tuple[int, ...], int] = {}
    return {
        "asset_count": len(report.items),
        "has_ai": has_ai,
        "tag_counts": {tag: len(ids) for tag, ids in hits.items()},
        "tag_groups": {
            tag: groups.setdefault(tuple(ids), len(groups)) for tag, ids in hits.items()
        },
    }


def browse_items(
    report: ScanReport, kind: str | None, query: str, *, tag: str = ""
) -> list[dict[str, Any]]:
    """大厅浏览整个包；作品选用时限定类型，立绘只列可作为定妆照的主图。"""
    terms = unicodedata.normalize("NFKC", query).casefold().split()
    selected_tag = _tag_name(tag)
    if tag and not selected_tag:
        return []
    result = []
    for item, browse_tags in zip(report.items, _browse_tags(report), strict=True):
        if kind is not None and item.asset_kind != kind:
            continue
        if kind == "portrait" and (
            item.labels.get("expression", "neutral") != "neutral"
            or Path(item.rel_file).suffix.lower() != ".png"
        ):
            continue
        if selected_tag and selected_tag not in browse_tags:
            continue
        if terms:
            text = unicodedata.normalize(
                "NFKC", f"{item.rel_file} {item.labels} {browse_tags}"
            ).casefold()
            if not all(_matches_term(term, text, browse_tags) for term in terms):
                continue
        license_spec = item_license(report, item.rel_file)
        row = item.to_dict()
        row["browse_tags"] = browse_tags
        if item.asset_kind == "portrait" and item.labels.get("character") == "generic":
            tags = item.labels.get("tags", [])
            if tags and tags[0].startswith("名称:"):
                row["labels"] = {**item.labels, "character": tags[0][3:], "tags": tags[1:]}
        result.append({**row, "license": license_spec.spdx if license_spec else "unknown"})
    return result


def _matches_term(term: str, text: str, tags: list[str]) -> bool:
    if _tag_name(term) in tags:
        return True
    # 英文别名按完整单词查找，避免 male 命中 female。
    if term.isascii() and term in BROWSE_TAG_ALIASES:
        return bool(re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", text))
    return term in text


def selected_entry(
    report: ScanReport,
    item: ScanItem,
    *,
    library_id: str,
    asset_id: str,
    target: GenTarget | None = None,
    master_sha: str | None = None,
) -> tuple[dict[str, Any], bytes]:
    source = Path(report.root) / item.rel_file
    if target and not is_safe_rel(target.rel_file):
        raise LibraryError("角色造型的素材路径不合法")
    data = source.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if target and png_size(data) is None:
        raise LibraryError(f"立绘素材需要可读取的 PNG：{item.rel_file}")
    license_spec = item_license(report, item.rel_file) or LibraryLicenseSpec()
    row: dict[str, Any] = {
        "id": asset_id,
        "file": target.rel_file if target else f"selected/{digest}{source.suffix.lower()}",
        "kind": item.asset_kind,
        "sha256": digest,
        "selected": True,
        "license": license_spec.model_dump(mode="json", exclude_none=True),
        "source_library": library_id,
        "source_file": item.rel_file,
    }
    if item.asset_kind == "background" and item.labels.get("time_of_day"):
        row["time_of_day"] = item.labels["time_of_day"]
    if target:
        row.update(character=target.character, variant=target.variant, expression=target.expression)
        for key in ("bank_id", "portrait_facing"):
            if item.labels.get(key):
                row[key] = item.labels[key]
    if master_sha:
        row["reference_sha256"] = master_sha
    return row, data


def select_portraits(
    report: ScanReport,
    item: ScanItem,
    library_id: str,
    master: GenTarget,
    expressions: set[str],
) -> list[tuple[dict[str, Any], bytes]]:
    primary = selected_entry(
        report, item, library_id=library_id, asset_id=master.asset_id, target=master
    )
    master_sha = primary[0]["sha256"]
    group = portrait_group(item)
    entries = [primary]
    used = {"neutral"}
    for candidate in report.items:
        if candidate.asset_kind != "portrait" or portrait_group(candidate) != group:
            continue
        expression = str(candidate.labels.get("expression", "neutral"))
        if (
            expression not in expressions
            or expression in used
            or Path(candidate.rel_file).suffix.lower() != ".png"
        ):
            continue
        used.add(expression)
        target = GenTarget(master.character, expression, master.variant)
        entries.append(
            selected_entry(
                report,
                candidate,
                library_id=library_id,
                asset_id=target.asset_id,
                target=target,
                master_sha=master_sha,
            )
        )
    return entries
