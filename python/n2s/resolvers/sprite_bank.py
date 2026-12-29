"""人物立绘库（CharacterSpriteBank）、表情近义回退链、VLM 批次生成任务与 PNG 边界测量（阶段二）。

核心职责：
1. 三级立绘库结构：以 ``CharacterSpriteBank``（角色 -> 变体 -> 表情 + 稀疏动作）管理立绘；
2. 两阶段锁定选图：先按角色名/别名或 ``style_tags`` 重合度锁定唯一立绘包，再按变体与
   15 种受控表情近义回退链（``EXPRESSION_FALLBACK_CHAIN``）取图，支持稀疏 ``action`` 加分；
3. 面向 VLM 的批次生成契约：将单图请求聚合成 ``CharacterGenerationTask``（先 ``base_asset_id``，
   后派生表情差分），供后续 VLM / 文生图 Resolver 直接消费；
4. 纯标准库 PNG Alpha 边界与明度测量（``measure_png_sprite_metrics``）：校准立绘脚底基准线。
"""

import struct
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from n2s.core.expression_fallback import (
    EXPRESSION_FALLBACK_CHAIN as EXPRESSION_FALLBACK_CHAIN,
)
from n2s.core.expression_fallback import (
    resolve_expression_fallback as resolve_expression_fallback,
)
from n2s.core.models import AssetRequest


@dataclass(frozen=True)
class SpriteMetrics:
    """立绘 PNG 前景 Alpha 边界框与明度归一化测量指标。"""

    canvas_width: int
    canvas_height: int
    bbox_left: float
    bbox_top: float
    bbox_right: float
    bbox_bottom: float
    mean_luma: float
    visual_scale: float
    bottom_offset_pct: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "canvas_width": self.canvas_width,
            "canvas_height": self.canvas_height,
            "bbox_left": round(self.bbox_left, 4),
            "bbox_top": round(self.bbox_top, 4),
            "bbox_right": round(self.bbox_right, 4),
            "bbox_bottom": round(self.bbox_bottom, 4),
            "mean_luma": round(self.mean_luma, 2),
            "visual_scale": round(self.visual_scale, 4),
            "bottom_offset_pct": round(self.bottom_offset_pct, 2),
        }


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def measure_png_sprite_metrics(
    png_bytes: bytes,
    *,
    target_height_ratio: float = 0.88,
) -> SpriteMetrics | None:
    """纯标准库解析 8-bit PNG 字节流，计算非透明前景（alpha >= 16）边界框与明度。"""
    if len(png_bytes) < 33 or png_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        return None

    pos = 8
    width = 0
    height = 0
    bit_depth = 0
    color_type = 0
    interlace = 0
    palette: bytes = b""
    trns: bytes = b""
    idat_chunks: list[bytes] = []

    while pos + 8 <= len(png_bytes):
        length = struct.unpack(">I", png_bytes[pos : pos + 4])[0]
        chunk_type = png_bytes[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + length
        if data_end + 4 > len(png_bytes):
            break
        chunk_data = png_bytes[data_start:data_end]
        pos = data_end + 4

        if chunk_type == b"IHDR" and len(chunk_data) >= 13:
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(
                ">IIBBBBB", chunk_data[:13]
            )
        elif chunk_type == b"PLTE":
            palette = chunk_data
        elif chunk_type == b"tRNS":
            trns = chunk_data
        elif chunk_type == b"IDAT":
            idat_chunks.append(chunk_data)
        elif chunk_type == b"IEND":
            break

    if width <= 0 or height <= 0 or bit_depth != 8 or interlace != 0 or not idat_chunks:
        return None

    channels_by_type = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    bpp = channels_by_type.get(color_type)
    if bpp is None:
        return None

    try:
        raw = zlib.decompress(b"".join(idat_chunks))
    except zlib.error:
        return None

    stride = width * bpp
    expected_len = height * (1 + stride)
    if len(raw) < expected_len:
        return None

    prev_row = bytearray(stride)
    curr_row = bytearray(stride)

    min_x = width
    min_y = height
    max_x = -1
    max_y = -1
    row_counts = [0] * height
    col_counts = [0] * width
    luma_sum = 0.0
    opaque_count = 0

    for y in range(height):
        row_offset = y * (1 + stride)
        filter_type = raw[row_offset]
        line = raw[row_offset + 1 : row_offset + 1 + stride]

        if filter_type == 0:
            curr_row[:] = line
        elif filter_type == 1:
            for i in range(stride):
                left = curr_row[i - bpp] if i >= bpp else 0
                curr_row[i] = (line[i] + left) & 0xFF
        elif filter_type == 2:
            for i in range(stride):
                curr_row[i] = (line[i] + prev_row[i]) & 0xFF
        elif filter_type == 3:
            for i in range(stride):
                left = curr_row[i - bpp] if i >= bpp else 0
                up = prev_row[i]
                curr_row[i] = (line[i] + ((left + up) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(stride):
                left = curr_row[i - bpp] if i >= bpp else 0
                up = prev_row[i]
                up_left = prev_row[i - bpp] if i >= bpp else 0
                curr_row[i] = (line[i] + _paeth_predictor(left, up, up_left)) & 0xFF
        else:
            return None

        # 扫描当前行像素前景与明度
        for x in range(width):
            px_i = x * bpp
            if color_type == 6:  # RGBA
                r, g, b, a = (
                    curr_row[px_i],
                    curr_row[px_i + 1],
                    curr_row[px_i + 2],
                    curr_row[px_i + 3],
                )
            elif color_type == 4:  # Grayscale + Alpha
                r = g = b = curr_row[px_i]
                a = curr_row[px_i + 1]
            elif color_type == 2:  # RGB
                r, g, b = curr_row[px_i], curr_row[px_i + 1], curr_row[px_i + 2]
                a = 255
            elif color_type == 0:  # Grayscale
                r = g = b = curr_row[px_i]
                a = 255
            else:  # Indexed palette (color_type == 3)
                idx_p = curr_row[px_i]
                if idx_p * 3 + 2 < len(palette):
                    r = palette[idx_p * 3]
                    g = palette[idx_p * 3 + 1]
                    b = palette[idx_p * 3 + 2]
                else:
                    r = g = b = 0
                a = trns[idx_p] if idx_p < len(trns) else 255

            if a >= 16:
                row_counts[y] += 1
                col_counts[x] += 1
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
            if a >= 128:
                luma_sum += 0.2126 * r + 0.7152 * g + 0.0722 * b
                opaque_count += 1

        prev_row[:] = curr_row

    if max_x < min_x or max_y < min_y:
        return None

    if width >= 64 and height >= 64:
        row_thresh = max(2, int(width * 0.005))
        col_thresh = max(2, int(height * 0.005))
        dense_rows = [y for y, c in enumerate(row_counts) if c >= row_thresh]
        dense_cols = [x for x, c in enumerate(col_counts) if c >= col_thresh]
        if dense_rows and dense_cols:
            min_y, max_y = dense_rows[0], dense_rows[-1]
            min_x, max_x = dense_cols[0], dense_cols[-1]

    bbox_left = min_x / width
    bbox_top = min_y / height
    bbox_right = (max_x + 1) / width
    bbox_bottom = (max_y + 1) / height
    occ_height = max(0.05, bbox_bottom - bbox_top)
    is_stature_ruler = height >= 1200 and bbox_bottom >= 0.985 and 0.08 <= bbox_top <= 0.46
    if is_stature_ruler:
        visual_scale = 1.0
        bottom_offset_pct = 0.0
    else:
        raw_scale = target_height_ratio / occ_height
        visual_scale = max(0.75, min(1.25, raw_scale))
        bottom_offset_pct = max(0.0, (1.0 - bbox_bottom) * 100.0)
    mean_luma = (luma_sum / opaque_count) if opaque_count > 0 else 128.0

    return SpriteMetrics(
        canvas_width=width,
        canvas_height=height,
        bbox_left=bbox_left,
        bbox_top=bbox_top,
        bbox_right=bbox_right,
        bbox_bottom=bbox_bottom,
        mean_luma=mean_luma,
        visual_scale=visual_scale,
        bottom_offset_pct=bottom_offset_pct,
    )


@dataclass
class VariantGenerationSpec:
    """单个角色变体（时期/装束）的立绘生成规范。"""

    variant: str
    variant_prompt: str
    base_asset_id: str
    base_request: AssetRequest
    expression_requests: dict[str, tuple[str, AssetRequest]] = field(default_factory=dict)


@dataclass
class CharacterGenerationTask:
    """面向后续 VLM / 文生图 Resolver 的角色立绘整包生成任务（三级结构）。"""

    character_id: str
    color_hex: str
    appearance_prompt: str
    style_tags: list[str] = field(default_factory=list)
    variants: dict[str, VariantGenerationSpec] = field(default_factory=dict)


def build_character_generation_tasks(
    asset_requests: Mapping[str, tuple[AssetRequest, str]],
) -> dict[str, CharacterGenerationTask]:
    """将扁平的 ``asset_requests`` 聚合成按角色、变体、基准图与表情差分分层组织的生成任务树。"""
    tasks: dict[str, CharacterGenerationTask] = {}

    # 先按角色归组所有 portrait 请求
    by_char: dict[str, list[tuple[str, AssetRequest, str]]] = {}
    for asset_id, (req, color_hex) in sorted(asset_requests.items()):
        if req.kind == "portrait" and req.character:
            by_char.setdefault(req.character, []).append((asset_id, req, color_hex))

    for char_id, items in by_char.items():
        first_req = items[0][1]
        color_hex = items[0][2]
        task = CharacterGenerationTask(
            character_id=char_id,
            color_hex=color_hex,
            appearance_prompt=first_req.prompt_hint or "",
            style_tags=list(first_req.tags),
        )
        # 按 variant 分组
        by_var: dict[str, list[tuple[str, AssetRequest]]] = {}
        for asset_id, req, _ in items:
            var_key = req.variant or "default"
            by_var.setdefault(var_key, []).append((asset_id, req))

        for var_key, var_items in by_var.items():
            # 寻找 neutral 或 base_asset_id 对应的基准请求
            base_pair = next(
                (
                    (aid, r)
                    for aid, r in var_items
                    if (r.expression or "neutral") == "neutral" or r.base_asset_id is None
                ),
                var_items[0],
            )
            base_aid, base_req = base_pair
            expr_reqs: dict[str, tuple[str, AssetRequest]] = {}
            for aid, r in var_items:
                expr_name = r.expression or "neutral"
                expr_reqs[expr_name] = (aid, r)

            task.variants[var_key] = VariantGenerationSpec(
                variant=var_key,
                variant_prompt=base_req.prompt_hint or "",
                base_asset_id=base_req.base_asset_id or base_aid,
                base_request=base_req,
                expression_requests=expr_reqs,
            )

        tasks[char_id] = task

    return tasks
