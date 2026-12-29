"""Rank portrait candidates without requesting third-party source sites."""

import hashlib
import html
import json
import re
import subprocess
import time
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any

import httpx

from n2s.studio.image_gen import (
    ImageGenError,
    _portrait_bounds,
    decode_png_rgba,
    encode_png_rgba,
    png_size,
    remove_portrait_background,
    validate_output,
)
from n2s.studio.image_jobs import (
    CANDIDATE_COUNT,
    GenTarget,
    _master_framing,
    candidate_dir,
    list_candidates,
    report_image_progress,
    require_expression_reference,
    run_image_batch,
    save_candidate,
)
from n2s.studio.matting import ensure_png_bytes
from n2s.studio.portrait_framing import FaceEdit

_SEARCH_URL = "https://image.so.com/j"
_THUMB = re.compile(r"https://p[0-9]\.ssl\.qhimgs1\.com/(t[0-9a-f]{1,64}\.(?:jpg|jpeg|png))")
_BGM_IMAGE = re.compile(
    r"https://lain\.bgm\.tv/pic/crt/l/[0-9a-f]{2}/[0-9a-f]{2}/"
    r"[A-Za-z0-9_-]{1,100}\.(?:jpg|jpeg|png)(?:\?r=\d{1,16})?"
)
_MAX_EDGE = 2048
_MAX_ATTEMPTS = 12
SEARCH_SOURCES = {"360": "360 图片", "bangumi": "Bangumi"}


def _fetch(client: httpx.Client, url: str, limit: int, **kwargs: Any) -> bytes:
    method = "POST" if "json" in kwargs else "GET"
    with client.stream(method, url, **kwargs) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > limit:
                raise ImageGenError("搜图结果过大，已跳过", kind="output")
            data.extend(chunk)
        return bytes(data)


def _portrait_png(data: bytes, master: FaceEdit | None = None) -> tuple[bytes, int]:
    # Check JPEG frame dimensions before handing compressed data to the platform decoder.
    jpeg = data.startswith(b"\xff\xd8")
    if jpeg:
        offset = 2
        while offset + 9 <= len(data) and data[offset] == 0xFF:
            marker = data[offset + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                height = int.from_bytes(data[offset + 5 : offset + 7], "big")
                width = int.from_bytes(data[offset + 7 : offset + 9], "big")
                if 0 < min(width, height) and max(width, height) <= _MAX_EDGE:
                    data = ensure_png_bytes(data)
                    if not png_size(data):
                        raise ImageGenError("JPEG 转码失败，请检查本地抠图环境", kind="output")
                break
            if marker == 0xDA:
                break
            offset += 2 + int.from_bytes(data[offset + 2 : offset + 4], "big")
    size = png_size(data)
    if not size or not 128 <= size[0] < size[1] <= _MAX_EDGE:
        raise ImageGenError("图片尺寸或格式不支持", kind="output")
    if not jpeg:
        pixels = decode_png_rgba(validate_output(data))
        if not pixels:
            raise ImageGenError("无法读取网络图片", kind="output")
        data = encode_png_rgba(*pixels)
    portrait = decode_png_rgba(validate_output(remove_portrait_background(data)))
    bounds = _portrait_bounds(*portrait) if portrait else None
    if not portrait or not bounds:
        raise ImageGenError("未能抠出可见人物", kind="output")
    width, height, rgba = portrait
    alpha = rgba[3::4]
    left, top, right, bottom = bounds
    fg_w, fg_h = right - left + 1, bottom - top + 1
    transparent = sum(a < 32 for a in alpha) / len(alpha)
    if transparent < 0.05:
        raise ImageGenError("背景未能抠除", kind="output")
    rows = [sum(a >= 128 for a in alpha[i : i + width]) for i in range(0, len(alpha), width)]
    if fg_h < 256 or fg_w < 64 or sum(rows) < len(alpha) * 0.05:
        raise ImageGenError("人物过小或抠图不完整", kind="output")
    # Two stacked sprites can look like one tall figure in the bounding box.
    dense = [y for y, count in enumerate(rows) if count >= fg_w * 0.03]
    if any(b - a > fg_h * 0.08 for a, b in pairwise(dense)):
        raise ImageGenError("人物上下断开或包含多张立绘", kind="output")
    png = validate_output(encode_png_rgba(*portrait))
    score = 2 * (width >= 512) + (fg_h >= 512) + (0.2 <= transparent <= 0.85)
    score += 2 * (fg_h >= fg_w * 1.45) + (top > 0)
    score += all(alpha[i] < 32 for i in (0, width - 1, -width, -1))
    # An unmarked head is optional for ranking a master, required for an expression.
    try:
        face = FaceEdit(png, None)
    except ImageGenError:
        if master:
            raise ImageGenError("无法定位网络图片中的面部，请换用正面立绘", kind="output") from None
    else:
        score += 2 + (fg_h >= face.head * 3.8)
        if master:
            png = master.compose(face.reference(), cropped=True)
            if png == master.master:
                raise ImageGenError("网络图片的面部与定妆照相同", kind="output")
    return png, score


def _results(client: httpx.Client, source: str, query: str) -> list[tuple[int, str, dict]]:
    if source == "bangumi":
        raw = _fetch(
            client,
            "https://api.bgm.tv/v0/search/characters",
            512 * 1024,
            headers={
                "User-Agent": "cyan063/Novel2Stage/0.1.0 (https://github.com/cyan063/Novel2Stage)"
            },
            params={"limit": 36},
            json={"keyword": query, "filter": {"nsfw": False}},
        )
    else:
        raw = _fetch(client, _SEARCH_URL, 512 * 1024, params={"q": query, "sn": 0, "pn": 36})
    data = json.loads(raw)
    rows = data.get("data" if source == "bangumi" else "list") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ImageGenError(f"{SEARCH_SOURCES[source]}暂时不可用，请稍后重试", kind="output")
    results = []
    terms = [word for word in query.split() if word not in ("立绘", "人设", "定妆照", "全身")]
    for row in rows:
        if not isinstance(row, dict):
            continue
        if source == "bangumi":
            images, cid = row.get("images"), row.get("id")
            if row.get("type") != 1 or not isinstance(images, dict) or type(cid) is not int:
                continue
            thumb = str(images.get("large", ""))
            if not _BGM_IMAGE.fullmatch(thumb):
                continue
            link = f"https://bgm.tv/character/{cid}"
            title = str(row.get("name", ""))[:100]
            key, score = f"bangumi/{cid}", 3 * (title == query)
        else:
            thumb = str(row.get("thumb", ""))
            match = _THUMB.fullmatch(thumb)
            if not match:
                continue
            try:
                w, h = int(row["width"]), int(row["height"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if not 128 <= w < h <= _MAX_EDGE or h < 256:
                continue
            key = match[1]
            link = str(row.get("link", ""))
            if len(link) > 2048 or not re.fullmatch(r"https?://[\w.-]+(?:/[^\s\\]*)?", link):
                link = thumb
            title = " ".join(html.unescape(str(row.get("title", ""))).split())[:100]
            score = 2 * (h >= 512) + (w >= 512) + 2 * (0.4 <= w / h <= 0.78)
            score += sum(2 for word in terms if word in title)
            if re.search("立绘|人设|设定|全身|定妆", title):
                score += 3
            elif re.search("插画|原画|手绘", title):
                score += 1
            if re.search(
                "头像|封面|壁纸|表情包|漫画|合集|简笔画|Q版|截图|海报|年画|连环画", title, re.I
            ):
                score -= 5
        results.append(
            (score, thumb, {"source_url": link, "source_title": title, "image_key": key})
        )
    return sorted(results, key=lambda row: -row[0])


def search_portraits(
    workspace_dir: Path,
    character: str,
    variant: str,
    query: str,
    height_cm: int,
    on_progress: Callable[[dict[str, Any]], None],
    source: str = "360",
    expression: str = "neutral",
) -> dict[str, Any]:
    master = None
    reference_sha256 = None
    if expression != "neutral":
        target = GenTarget(character, expression, variant)
        reference = require_expression_reference(workspace_dir, target)
        reference_sha256 = hashlib.sha256(reference).hexdigest()
        master = FaceEdit(reference, _master_framing(workspace_dir, target, reference_sha256))
    name = SEARCH_SOURCES[source]
    report_image_progress(on_progress, f"正在搜索 {name}")
    existing = [
        item
        for item in list_candidates(workspace_dir, character)
        if item.get("variant") == variant
        and item.get("expression") == expression
        and item.get("reference_sha256") == reference_sha256
    ]
    seen = {item.get("image_key") for item in existing}
    hashes = {item.get("image_sha256") for item in existing}
    accepted = []
    failed = []
    with httpx.Client(
        timeout=10, follow_redirects=False, headers={"Accept-Encoding": "identity"}
    ) as client:
        try:
            results = _results(client, source, query)
        except (httpx.HTTPError, ValueError) as exc:
            raise ImageGenError(f"无法访问 {name}，请检查网络后重试", kind="network") from exc
        pool = []
        for row in results:
            key = row[2]["image_key"]
            if key not in seen:
                seen.add(key)
                pool.append(row)
                if len(pool) == _MAX_ATTEMPTS:
                    break
        if not pool:
            raise ImageGenError("没有找到新的竖版图，请更换关键词或搜索来源", kind="output")

        def download(index: int, stage: Callable[[str], None]) -> dict[str, Any]:
            score, url, info = pool[index]
            try:
                stage("下载网络候选")
                raw = _fetch(client, url, 5 * 1024 * 1024)
                stage("正在抠图与检查构图")
                png, quality = _portrait_png(raw, master)
            except (httpx.HTTPError, OSError, subprocess.TimeoutExpired, ImageGenError) as exc:
                return {
                    "error": str(exc) if isinstance(exc, ImageGenError) else "图片下载或转码失败"
                }
            return {
                **info,
                "png": png,
                "score": score + quality,
                "image_sha256": hashlib.sha256(png).hexdigest(),
            }

        attempted = 0
        while attempted < len(pool) and len(accepted) < CANDIDATE_COUNT:
            end = min(len(pool), attempted + 2, attempted + CANDIDATE_COUNT - len(accepted))
            for item in run_image_batch(
                range(attempted, end),
                download,
                2,
                on_progress,
                completed=attempted,
                total=len(pool),
            ):
                if "error" in item:
                    failed.append(item)
                elif item["image_sha256"] not in hashes:
                    hashes.add(item["image_sha256"])
                    accepted.append(item)
            attempted = end

    directory = candidate_dir(workspace_dir, character)
    directory.mkdir(parents=True, exist_ok=True)
    batch = time.time_ns()
    candidates = []
    for index, item in enumerate(sorted(accepted, key=lambda row: -row["score"])):
        path = directory / f"web-{batch}_{index}.png"
        png = item.pop("png")
        item.update(
            id=path.stem,
            file=path.name,
            model=name,
            variant=variant,
            expression=expression,
            height_cm=height_cm,
        )
        if master:
            item["reference_sha256"] = reference_sha256
        else:
            item["framing_deferred"] = True
        saved = save_candidate(path, png, item)
        (failed if "error" in saved else candidates).append(saved)
    if not candidates:
        reason = failed[0]["error"] if failed else "图片与已有候选重复"
        raise ImageGenError(f"没有可用的网络图片，{reason}", kind="output")
    report_image_progress(on_progress, "已完成搜图", attempted, attempted)
    return {"candidates": candidates, "failed": failed}
