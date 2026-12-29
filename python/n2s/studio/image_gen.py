"""生图后端抽象（设计文档 6.16.3 / 6.8）。

``ImageBackend`` 只回答一件事：给定一次生成请求，返回图片字节与来源记录。
后端不决定“要生成什么”（由需求清单决定），也不碰故事包（由 ``image_jobs`` 写入）。

- ``ComfyUIBackend``：调用本地 ComfyUI 的 ``/prompt`` 与 ``/history``，工作流 JSON 由作者提供，
  仅做占位符替换（提示词、种子、参考图），不解释工作流内部结构，因此任意工作流都可用。
- ``HttpImageBackend``：兼容 OpenAI ``/images/generations`` 的云端接口。
- ``FakeImageBackend``：确定性假后端，用于测试，不发起任何网络请求。

安全：只向配置的端点发起请求；密钥只来自传入的配置，不落日志；返回的字节必须是 PNG 才接受。
"""

import base64
import hashlib
import http.client
import json
import math
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from n2s.studio.matting import (
    RULER_CANVAS_HEIGHT,
    RULER_CANVAS_WIDTH,
    SLATE_BACKDROP_RGB,
    ensure_png_bytes,
    run_neural_matting,
)

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PNG_END = b"\x00\x00\x00\x00IEND\xaeB`\x82"
MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_IMAGE_RESPONSE_BYTES = MAX_IMAGE_BYTES * 4 // 3 + 64 * 1024
PLACEHOLDER_TOKENS = (
    "{{prompt}}",
    "{{negative}}",
    "{{seed}}",
    "{{reference}}",
    "{{width}}",
    "{{height}}",
)


class ImageGenError(RuntimeError):
    """A generation failure with a client-facing message and an error type."""

    def __init__(self, message: str, *, kind: str = "server") -> None:
        super().__init__(message)
        self.kind = kind
        self.spent = False
        self.cost_cny: float | None = None


@dataclass
class ImageRequest:
    """一次生成请求，参考图可以是定妆照或项目的画风参考图。"""

    prompt: str
    negative: str = ""
    seed: int = 0
    width: int = 768
    height: int = 1152
    reference: bytes | None = None
    label: str = ""
    height_cm: int | None = None
    expression_edit: bool = False
    on_stage: Callable[[str], None] | None = None
    defer_framing: bool = False
    extra_references: tuple[bytes, ...] = ()
    portrait: bool = True

    def report(self, stage: str) -> None:
        if self.on_stage is not None:
            self.on_stage(stage)


@dataclass
class ImageResult:
    png: bytes
    model: str
    workflow: str | None
    seed: int
    extra: dict[str, Any] = field(default_factory=dict)
    cost_cny: float | None = None

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.png).hexdigest()


def _reported_cost(data: Any) -> float | None:
    if not isinstance(data, dict):
        return None
    usage = data.get("usage")
    value = data.get("cost_cny", usage.get("cost_cny") if isinstance(usage, dict) else None)
    if isinstance(value, bool) or not isinstance(value, (float, int, str)):
        return None
    try:
        amount = float(value)
    except (ValueError, OverflowError):
        return None
    return amount if math.isfinite(amount) and amount >= 0 else None


class ImageBackend(Protocol):
    id: str
    model: str

    def generate(self, req: ImageRequest) -> ImageResult: ...


def is_png(data: bytes) -> bool:
    return len(data) > 24 and data[:8] == PNG_MAGIC


def png_size(data: bytes) -> tuple[int, int] | None:
    if not is_png(data):
        return None
    try:
        return struct.unpack(">II", data[16:24])
    except struct.error:
        return None


def validate_output(data: bytes) -> bytes:
    if not data:
        raise ImageGenError("后端没有返回图片", kind="output")
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageGenError("返回的图片过大，已拒绝", kind="output")
    if not is_png(data):
        raise ImageGenError("返回的不是 PNG 图片", kind="output")
    size = png_size(data)
    if size is None or min(size) == 0 or PNG_END not in data:
        raise ImageGenError("返回的 PNG 图片不完整", kind="output")
    return data


def canvas_size_for_ratio(ratio: float, width: int = 768, height: int = 1152) -> tuple[int, int]:
    """在给定像素与长边预算内，寻找最接近目标宽高比的 32px 网格画布尺寸。"""
    if ratio <= 0 or width < 32 or height < 32:
        return max(32, (width // 32) * 32), max(32, (height // 32) * 32)
    budget = width * height
    long_edge = max(width, height)
    candidates = [
        (w, h)
        for w in range(32, long_edge + 1, 32)
        for h in range(32, long_edge + 1, 32)
        if w * h <= budget
    ]
    if not candidates:
        return 32, 32

    def _err(sz: tuple[int, int]) -> float:
        return abs((sz[0] / sz[1]) / ratio - 1.0)

    close = [sz for sz in candidates if _err(sz) <= 0.02]
    if close:
        return max(close, key=lambda sz: (sz[0] * sz[1], -_err(sz)))
    return min(candidates, key=lambda sz: (_err(sz), -sz[0] * sz[1]))


def decode_png_rgba(png_bytes: bytes) -> tuple[int, int, bytearray] | None:
    """纯标准库解码 8-bit PNG 为 RGBA 字节数组。"""
    if len(png_bytes) < 33 or png_bytes[:8] != PNG_MAGIC:
        return None
    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    palette = b""
    trns = b""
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
            if data_start != 16:
                return None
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
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if bpp is None:
        return None
    stride = width * bpp
    expected = height * (1 + stride)
    try:
        decoder = zlib.decompressobj()
        raw = decoder.decompress(b"".join(idat_chunks), expected + 1)
    except (zlib.error, OverflowError):
        return None
    if not decoder.eof or len(raw) != expected:
        return None
    prev_row = bytearray(stride)
    curr_row = bytearray(stride)
    rgba = bytearray(b"\xff" * (width * height * 4))
    for y in range(height):
        row_offset = y * (1 + stride)
        ft = raw[row_offset]
        line = raw[row_offset + 1 : row_offset + 1 + stride]
        if ft == 0:
            curr_row[:] = line
        elif ft == 1:
            for i in range(stride):
                curr_row[i] = (line[i] + (curr_row[i - bpp] if i >= bpp else 0)) & 0xFF
        elif ft == 2:
            for i in range(stride):
                curr_row[i] = (line[i] + prev_row[i]) & 0xFF
        elif ft == 3:
            for i in range(stride):
                left = curr_row[i - bpp] if i >= bpp else 0
                curr_row[i] = (line[i] + ((left + prev_row[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(stride):
                a = curr_row[i - bpp] if i >= bpp else 0
                b = prev_row[i]
                c = prev_row[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                curr_row[i] = (line[i] + pr) & 0xFF
        else:
            return None
        prev_row[:] = curr_row
        out_base = y * width * 4
        if color_type == 6:
            rgba[out_base : out_base + width * 4] = curr_row
        elif color_type == 2:
            rgba[out_base : out_base + width * 4 : 4] = curr_row[0::3]
            rgba[out_base + 1 : out_base + width * 4 : 4] = curr_row[1::3]
            rgba[out_base + 2 : out_base + width * 4 : 4] = curr_row[2::3]
        elif color_type == 0:
            rgba[out_base : out_base + width * 4 : 4] = curr_row
            rgba[out_base + 1 : out_base + width * 4 : 4] = curr_row
            rgba[out_base + 2 : out_base + width * 4 : 4] = curr_row
        elif color_type == 4:
            rgba[out_base : out_base + width * 4 : 4] = curr_row[0::2]
            rgba[out_base + 1 : out_base + width * 4 : 4] = curr_row[0::2]
            rgba[out_base + 2 : out_base + width * 4 : 4] = curr_row[0::2]
            rgba[out_base + 3 : out_base + width * 4 : 4] = curr_row[1::2]
        else:
            for x in range(width):
                idx_p = curr_row[x]
                di = out_base + x * 4
                if idx_p * 3 + 2 < len(palette):
                    rgba[di] = palette[idx_p * 3]
                    rgba[di + 1] = palette[idx_p * 3 + 1]
                    rgba[di + 2] = palette[idx_p * 3 + 2]
                rgba[di + 3] = trns[idx_p] if idx_p < len(trns) else 255
    return width, height, rgba


def encode_png_rgba(width: int, height: int, rgba: bytearray) -> bytes:
    """将 RGBA 字节数组编码为 8-bit PNG。"""
    row_bytes = width * 4
    raw = b"".join(
        b"\x00" + bytes(rgba[y * row_bytes : (y + 1) * row_bytes]) for y in range(height)
    )

    def _chunk(tag: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + tag
            + body
            + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        PNG_MAGIC
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=6))
        + _chunk(b"IEND", b"")
    )


def flatten_png_on_backdrop(
    png_bytes: bytes, backdrop_rgb: tuple[int, int, int] = SLATE_BACKDROP_RGB
) -> bytes:
    """将带透明通道的立绘垫上指定纯色幕布（默认 #4B5262 板岩蓝灰），避免白底回流白边。"""
    decoded = decode_png_rgba(png_bytes)
    if decoded is None:
        return png_bytes
    width, height, rgba = decoded
    a_ch = rgba[3::4]
    if min(a_ch) >= 250:
        return png_bytes
    br, bg, bb = backdrop_rgb
    for i in range(0, len(rgba), 4):
        a = rgba[i + 3]
        if a < 255:
            inv = 255 - a
            rgba[i] = (rgba[i] * a + br * inv) // 255
            rgba[i + 1] = (rgba[i + 1] * a + bg * inv) // 255
            rgba[i + 2] = (rgba[i + 2] * a + bb * inv) // 255
            rgba[i + 3] = 255
    return encode_png_rgba(width, height, rgba)


def flatten_png_on_white(png_bytes: bytes) -> bytes:
    """将带透明通道的参考图垫上纯白底 (#FFFFFF)。"""
    return flatten_png_on_backdrop(png_bytes, (255, 255, 255))


def prepare_style_reference(data: bytes) -> bytes:
    """Scale down style references without resizing the source or portrait edits."""
    png = ensure_png_bytes(data)
    size = png_size(png)
    if size is None or max(size) > 8192:
        raise ImageGenError("无法读取画风参考图尺寸", kind="output")
    decoded = decode_png_rgba(png)
    if decoded is None:
        raise ImageGenError("无法读取画风参考图", kind="output")
    width, height, rgba = decoded
    limit = 720 if height > width else 960
    ratio = min(1.0, limit / max(width, height))
    out_w, out_h = max(1, round(width * ratio)), max(1, round(height * ratio))
    columns = [(2 * x + 1) * width // (2 * out_w) * 4 for x in range(out_w)]
    scaled = bytearray(out_w * out_h * 4)
    for y in range(out_h):
        src_row = (2 * y + 1) * height // (2 * out_h) * width * 4
        for x, column in enumerate(columns):
            src = src_row + column
            dst = (y * out_w + x) * 4
            scaled[dst : dst + 4] = rgba[src : src + 4]
    return flatten_png_on_backdrop(encode_png_rgba(out_w, out_h, scaled))


def _portrait_sheet(images: tuple[bytes, ...]) -> bytes:
    """ComfyUI 工作流只有一个参考图插槽，按提示词顺序横排定妆照。"""
    portraits = []
    for image in images:
        decoded = decode_png_rgba(image)
        if not decoded:
            raise ImageGenError("无法读取角色定妆照", kind="output")
        portraits.append(decoded)
    width = sum(w for w, _, _ in portraits)
    height = max(h for _, h, _ in portraits)
    sheet = bytearray((*SLATE_BACKDROP_RGB, 255)) * (width * height)
    left = 0
    for w, h, pixels in portraits:
        for y in range(h):
            start = ((y + (height - h) // 2) * width + left) * 4
            sheet[start : start + w * 4] = pixels[y * w * 4 : (y + 1) * w * 4]
        left += w
    return encode_png_rgba(width, height, sheet)


def remove_portrait_background(png: bytes) -> bytes:
    return run_neural_matting(png) or remove_solid_background_and_pad_edges(png)


def remove_solid_background_and_pad_edges(png_bytes: bytes) -> bytes:
    """纯标准库边界泛洪软色键抠图 + 透明边缘 RGB 外扩（仅对 >=64x64 图像生效）。

    若四角像素不透明且颜色一致（如纯白/纯灰/色幕底），从画布四边向内泛洪抠除背景，
    由于仅移除与外框连通的背景区，人物闭合线稿内部的眼白与浅色衣领不会被误伤；
    随后对前景轮廓外侧透明像素填充内侧 RGB，消除双线性缩放时的白边毛刺。
    """
    sz = png_size(png_bytes)
    if sz is None or sz[0] < 64 or sz[1] < 64:
        return png_bytes
    decoded = decode_png_rgba(png_bytes)
    if decoded is None:
        return png_bytes
    width, height, rgba = decoded
    corners = [
        0,
        (width - 1) * 4,
        (height - 1) * width * 4,
        ((height - 1) * width + width - 1) * 4,
    ]
    if any(rgba[c + 3] < 32 for c in corners):
        return png_bytes
    bg_r = sum(rgba[c] for c in corners) // 4
    bg_g = sum(rgba[c + 1] for c in corners) // 4
    bg_b = sum(rgba[c + 2] for c in corners) // 4
    if any(
        max(abs(rgba[c] - bg_r), abs(rgba[c + 1] - bg_g), abs(rgba[c + 2] - bg_b)) > 24
        for c in corners
    ):
        return png_bytes

    n = width * height
    lut_r = bytes(abs(i - bg_r) for i in range(256))
    lut_g = bytes(abs(i - bg_g) for i in range(256))
    lut_b = bytes(abs(i - bg_b) for i in range(256))
    dr = rgba[0::4].translate(lut_r)
    dg = rgba[1::4].translate(lut_g)
    db = rgba[2::4].translate(lut_b)

    bg_mask = bytearray(n)
    q: deque[int] = deque()
    for x in range(width):
        for idx in (x, (height - 1) * width + x):
            if not bg_mask[idx] and dr[idx] <= 28 and dg[idx] <= 28 and db[idx] <= 28:
                bg_mask[idx] = 1
                q.append(idx)
    for y in range(1, height - 1):
        for idx in (y * width, y * width + width - 1):
            if not bg_mask[idx] and dr[idx] <= 28 and dg[idx] <= 28 and db[idx] <= 28:
                bg_mask[idx] = 1
                q.append(idx)

    w = width
    while q:
        idx = q.popleft()
        x = idx % w
        if x > 0:
            nb = idx - 1
            if not bg_mask[nb] and dr[nb] <= 28 and dg[nb] <= 28 and db[nb] <= 28:
                bg_mask[nb] = 1
                q.append(nb)
        if x + 1 < w:
            nb = idx + 1
            if not bg_mask[nb] and dr[nb] <= 28 and dg[nb] <= 28 and db[nb] <= 28:
                bg_mask[nb] = 1
                q.append(nb)
        if idx >= w:
            nb = idx - w
            if not bg_mask[nb] and dr[nb] <= 28 and dg[nb] <= 28 and db[nb] <= 28:
                bg_mask[nb] = 1
                q.append(nb)
        if idx + w < n:
            nb = idx + w
            if not bg_mask[nb] and dr[nb] <= 28 and dg[nb] <= 28 and db[nb] <= 28:
                bg_mask[nb] = 1
                q.append(nb)

    # Pass 2: 穿透被发丝、系带或叉腰手臂封闭的纯背景色孔洞（Interior Background Hole Piercing）
    hole_vis = bytearray(n)
    max_hole_px = max(64, (n // 20))
    for i in range(n):
        if not bg_mask[i] and not hole_vis[i] and dr[i] <= 14 and dg[i] <= 14 and db[i] <= 14:
            comp = [i]
            hole_vis[i] = 1
            hq: deque[int] = deque([i])
            while hq:
                cur = hq.popleft()
                cx = cur % w
                for nb in (
                    cur - 1 if cx > 0 else -1,
                    cur + 1 if cx + 1 < w else -1,
                    cur - w if cur >= w else -1,
                    cur + w if cur + w < n else -1,
                ):
                    if (
                        nb >= 0
                        and not bg_mask[nb]
                        and not hole_vis[nb]
                        and dr[nb] <= 26
                        and dg[nb] <= 26
                        and db[nb] <= 26
                    ):
                        hole_vis[nb] = 1
                        comp.append(nb)
                        hq.append(nb)
            if 36 <= len(comp) <= max_hole_px:
                for ci in comp:
                    bg_mask[ci] = 1

    a_ch = bytearray(rgba[3::4])
    for idx in range(n):
        if not bg_mask[idx]:
            continue
        a_ch[idx] = 0
        x = idx % w
        for nb in (
            idx - 1 if x > 0 else -1,
            idx + 1 if x + 1 < w else -1,
            idx - w if idx >= w else -1,
            idx + w if idx + w < n else -1,
        ):
            if nb >= 0 and not bg_mask[nb]:
                dmax = max(dr[nb], dg[nb], db[nb])
                if dmax < 72:
                    new_a = max(0, (dmax - 20) * 255 // 52)
                    if new_a < a_ch[nb]:
                        a_ch[nb] = new_a
                # 邻接透明像素复制前景边界 RGB（pad_transparent_rgb，消除白边）
                src_pi = nb * 4
                dst_pi = idx * 4
                rgba[dst_pi] = rgba[src_pi]
                rgba[dst_pi + 1] = rgba[src_pi + 1]
                rgba[dst_pi + 2] = rgba[src_pi + 2]

    rgba[3::4] = a_ch
    return encode_png_rgba(width, height, rgba)


def _solid_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    row = b"\x00" + bytes(rgb) * width
    raw = row * height

    def chunk(tag: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + tag
            + body
            + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        PNG_MAGIC + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    )


class FakeImageBackend:
    """确定性假后端：同一提示词与种子得到同一张图；可注入失败用于测试。"""

    id = "fake"
    model = "fake-image-v1"

    def __init__(self, *, fail_on: set[str] | None = None, latency_s: float = 0.0) -> None:
        self.calls: list[ImageRequest] = []
        self.fail_on = fail_on or set()
        self.latency_s = latency_s

    def generate(self, req: ImageRequest) -> ImageResult:
        self.calls.append(req)
        if self.latency_s:
            time.sleep(self.latency_s)
        if req.label in self.fail_on:
            raise ImageGenError(f"假后端按要求失败：{req.label}", kind="server")
        digest = hashlib.sha256(f"{req.prompt}|{req.seed}".encode()).digest()
        rgb = (digest[0], digest[1], digest[2])
        if req.expression_edit and req.reference and (source := decode_png_rgba(req.reference)):
            width, height, rgba = source
            for channel, value in enumerate(rgb):
                rgba[channel::4] = bytes([value]) * (width * height)
            png = encode_png_rgba(width, height, rgba)
        else:
            png = _solid_png(32, 48, rgb)
        return ImageResult(png=png, model=self.model, workflow="fake-workflow", seed=req.seed)


def _http(
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 60.0,
    max_bytes: int = MAX_IMAGE_BYTES,
    not_found: str = "找不到 ComfyUI 接口或任务，请检查服务地址",
) -> bytes:
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        reason = {
            400: "服务拒绝了生图参数或参考图",
            401: "生图服务鉴权失败，请检查 API Key",
            403: "当前账号无权执行此请求",
            404: not_found,
            413: "参考图或请求过大",
            429: "生图服务限流，请稍后再试",
            504: "生图网关等待模型返回超时",
        }.get(exc.code, "生图服务暂时不可用" if exc.code >= 500 else "生图服务拒绝了请求")
        raise ImageGenError(f"{reason}（HTTP {exc.code}）", kind="server") from exc
    except (OSError, http.client.HTTPException) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        if isinstance(reason, TimeoutError):
            raise ImageGenError(f"等待生图服务返回超时（{timeout:g} 秒）", kind="timeout") from exc
        raise ImageGenError("生图服务连接中断或无法连接", kind="network") from exc
    if len(data) > max_bytes:
        raise ImageGenError("生图返回超过大小限制", kind="output")
    return data


def substitute_workflow(template: Any, values: dict[str, Any]) -> Any:
    """递归替换工作流中的 ``{{token}}`` 占位符；整串等于占位符时保留原类型（如整数种子）。"""
    if isinstance(template, dict):
        return {k: substitute_workflow(v, values) for k, v in template.items()}
    if isinstance(template, list):
        return [substitute_workflow(v, values) for v in template]
    if isinstance(template, str):
        stripped = template.strip()
        if stripped in values:
            return values[stripped]
        out = template
        for token, val in values.items():
            if token in out:
                out = out.replace(token, str(val))
        return out
    return template


class ComfyUIBackend:
    """本地 ComfyUI：提交工作流 → 轮询 ``/history`` → 取回第一张输出图。"""

    id = "comfyui"

    def __init__(
        self,
        base_url: str,
        workflow_path: str,
        *,
        model_license: str = "",
        poll_interval_s: float = 1.0,
        timeout_s: float = 300.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.workflow_path = workflow_path
        self.model = model_license or "comfyui-workflow"
        self.poll_interval_s = poll_interval_s
        self.timeout_s = timeout_s

    def _load_template(self) -> tuple[Any, str]:
        path = Path(self.workflow_path)
        if not self.workflow_path or not path.is_file():
            raise ImageGenError("未找到 ComfyUI 工作流文件，请在连接中心选择", kind="config")
        raw = path.read_bytes()
        try:
            return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()[:16]
        except Exception as exc:
            raise ImageGenError(f"工作流 JSON 无法解析：{exc}", kind="config") from exc

    @property
    def supports_reference_images(self) -> bool:
        template, _ = self._load_template()
        return "{{reference}}" in json.dumps(template)

    def generate(self, req: ImageRequest) -> ImageResult:
        template, wf_hash = self._load_template()
        if req.expression_edit and "{{reference}}" not in json.dumps(template):
            raise ImageGenError("表情差分需要包含 {{reference}} 的 ComfyUI 工作流", kind="config")
        reference, prompt = req.reference, req.prompt
        if req.extra_references:
            if not reference or "{{reference}}" not in json.dumps(template):
                raise ImageGenError("多人 CG 需要包含 {{reference}} 的工作流", kind="config")
            reference = _portrait_sheet((reference, *req.extra_references))
            prompt += "\n多张定妆照已合为一张，图号按从左到右的顺序排列。"
        values: dict[str, Any] = {
            "{{prompt}}": prompt,
            "{{negative}}": req.negative,
            "{{seed}}": int(req.seed),
            "{{width}}": int(req.width),
            "{{height}}": int(req.height),
            "{{reference}}": base64.b64encode(reference).decode() if reference else "",
        }
        graph = substitute_workflow(template, values)
        payload = json.dumps({"prompt": graph}).encode("utf-8")
        req.report("提交 ComfyUI 工作流")
        try:
            queued = json.loads(
                _http(
                    f"{self.base_url}/prompt",
                    method="POST",
                    body=payload,
                    headers={"Content-Type": "application/json"},
                    timeout=30.0,
                )
            )
        except json.JSONDecodeError as exc:
            raise ImageGenError("ComfyUI 返回了无法解析的内容", kind="server") from exc
        prompt_id = str(queued.get("prompt_id", "")) if isinstance(queued, dict) else ""
        if not prompt_id:
            raise ImageGenError("ComfyUI 没有返回任务编号", kind="server")

        req.report("等待 ComfyUI 生成")
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            try:
                hist = json.loads(
                    _http(f"{self.base_url}/history/{prompt_id}", timeout=30.0) or b"{}"
                )
            except (ValueError, UnicodeError) as exc:
                raise ImageGenError("无法读取 ComfyUI 任务状态", kind="output") from exc
            if not isinstance(hist, dict):
                raise ImageGenError("ComfyUI 任务状态格式异常", kind="output")
            record = hist.get(prompt_id)
            status = record.get("status") if isinstance(record, dict) else None
            status = status if isinstance(status, dict) else {}
            if status.get("status_str") == "error":
                raise ImageGenError("ComfyUI 工作流执行失败，请查看 ComfyUI 日志", kind="server")
            if record and record.get("outputs"):
                for node_out in record["outputs"].values():
                    for img in node_out.get("images", []):
                        qs = urllib.parse.urlencode(
                            {
                                "filename": img.get("filename", ""),
                                "subfolder": img.get("subfolder", ""),
                                "type": img.get("type", "output"),
                            }
                        )
                        req.report("下载 ComfyUI 成图")
                        data = _http(
                            f"{self.base_url}/view?{qs}",
                            timeout=60.0,
                            not_found="找不到 ComfyUI 成图",
                        )
                        return ImageResult(
                            png=validate_output(data),
                            model=self.model,
                            workflow=wf_hash,
                            seed=req.seed,
                        )
                raise ImageGenError("工作流没有产出图片", kind="output")
            if status.get("completed"):
                raise ImageGenError("工作流已结束，但没有产出图片", kind="output")
            time.sleep(self.poll_interval_s)
        raise ImageGenError("ComfyUI 生成超时", kind="timeout")


class HttpImageBackend:
    """兼容 OpenAI ``/images/generations`` 与 Vertex/Gemini 参考图多模态生成的云端接口。"""

    id = "image_cloud"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout_s: float = 150.0,
        auto_remove_bg: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model.strip()
        self.timeout_s = timeout_s
        self.auto_remove_bg = auto_remove_bg

    def _effective_model(self) -> str:
        m = self.model.strip()
        if "/" not in m and "mioffice" in self.base_url.lower():
            low = m.lower()
            if "gemini" in low:
                return f"vertex_ai/{m}"
            if "seedream" in low:
                return f"volcengine_maas/{m}"
            if "gpt-image" in low:
                return f"azure_openai/{m}"
            if "qwen-image" in low:
                return f"tongyi/{m}"
        return m

    def _is_vertex_gemini(self, model_name: str) -> bool:
        low = model_name.lower()
        return low.startswith("vertex_ai/") or "gemini" in low

    @property
    def supports_reference_images(self) -> bool:
        model = self._effective_model().lower()
        return "gemini" in model or "seedream-4" in model or "seedream-5" in model

    def generate(self, req: ImageRequest) -> ImageResult:
        if not self.base_url:
            raise ImageGenError("尚未配置生图服务地址", kind="config")
        if not self.api_key:
            raise ImageGenError("尚未配置 API Key", kind="config")
        if not self.model:
            raise ImageGenError("请先选择生图模型或手动填写模型 ID", kind="config")
        eff_model = self._effective_model()
        low_model = eff_model.lower()
        if req.reference and not self.supports_reference_images:
            raise ImageGenError(
                "当前模型未接入参考图编辑，请选择 Gemini 或 Seedream", kind="config"
            )
        square = req.expression_edit or req.width == req.height
        matte = self.auto_remove_bg and req.portrait and not req.expression_edit
        if req.reference:
            req.report("准备参考图")
        references = [
            base64.b64encode(flatten_png_on_backdrop(image)).decode("ascii")
            for image in (req.reference, *req.extra_references)
            if image
        ]
        workflow = None
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "n2s/1.0",
        }
        if self._is_vertex_gemini(eff_model):
            parts: list[dict[str, Any]] = []
            for encoded in references:
                workflow = "vertex-ref-i2i"
                parts.append(
                    {
                        "inlineData": {
                            "mimeType": "image/png",
                            "data": encoded,
                        }
                    }
                )
            parts.append({"text": req.prompt})
            payload: dict[str, Any] = {
                "model": eff_model,
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
            }
            if square or not req.portrait:
                payload["generationConfig"]["imageConfig"] = {
                    "aspectRatio": "1:1" if square else "16:9"
                }
        elif "seedream" in low_model:
            sd_size = "1600x2400" if req.portrait else "2560x1440"
            payload = {
                "model": eff_model,
                "prompt": req.prompt,
                "size": "2048x2048" if square else sd_size,
                "watermark": False,
            }
            if references:
                workflow = "seedream-ref-i2i"
                images = [f"data:image/png;base64,{encoded}" for encoded in references]
                payload["image"] = images[0] if len(images) == 1 else images
        elif "gpt-image" in low_model:
            gpt_size = "1024x1536" if req.portrait else "1536x1024"
            payload = {
                "model": eff_model,
                "prompt": req.prompt,
                "size": "1024x1024" if square else gpt_size,
            }
            if matte:
                payload["background"] = "transparent"
        else:
            payload = {
                "model": eff_model,
                "prompt": req.prompt,
                "n": 1,
                "size": f"{req.width}x{req.height}",
                "response_format": "b64_json",
            }
        req.report("等待生图服务返回")
        raw = _http(
            f"{self.base_url}/images/generations",
            method="POST",
            body=json.dumps(payload).encode("utf-8"),
            headers=headers,
            timeout=self.timeout_s,
            max_bytes=MAX_IMAGE_RESPONSE_BYTES,
            not_found="找不到生图模型或 /images/generations 接口，请到连接中心核对地址和模型",
        )
        cost = None
        received = False
        extra = {}
        try:
            data = json.loads(raw.decode("utf-8"))
            cost = _reported_cost(data)
            image = self._extract_image_bytes(data, req)
            received = True
            req.report("解码成图")
            validated = validate_output(ensure_png_bytes(image))
            if matte:
                req.report("正在抠图")
                validated = remove_portrait_background(validated)
                if req.defer_framing:
                    extra["framing_deferred"] = True
                else:
                    req.report("应用身高标尺")
                    validated = normalize_portrait_framing(validated, height_cm=req.height_cm)
        except Exception as exc:
            error = (
                exc
                if isinstance(exc, ImageGenError)
                else ImageGenError("无法解码生图服务返回的图片", kind="output")
            )
            error.spent = received or cost is not None
            error.cost_cny = cost
            if error is exc:
                raise
            raise error from exc
        return ImageResult(
            png=validated,
            model=eff_model,
            workflow=workflow,
            seed=req.seed,
            extra=extra,
            cost_cny=cost,
        )

    def _extract_image_bytes(self, data: dict[str, Any], req: ImageRequest | None = None) -> bytes:
        if not isinstance(data, dict):
            raise ImageGenError("生图服务未返回有效结果", kind="output")
        if data.get("error"):
            raise ImageGenError("生图服务返回失败，请检查模型与请求参数", kind="server")
        # 1. OpenAI 标准 data[0].b64_json 或 data[0].url
        if isinstance(data.get("data"), list) and data["data"]:
            item = data["data"][0]
            if isinstance(item, dict):
                if item.get("b64_json"):
                    return base64.b64decode(item["b64_json"])
                if item.get("url"):
                    if req is not None:
                        req.report("下载云端成图")
                    return _http(
                        str(item["url"]),
                        timeout=self.timeout_s,
                        not_found="服务已返回图片链接，但下载失败，图片可能已过期或被删除",
                    )
        # 2. Vertex / Gemini candidates[0].content.parts[*].inlineData.data
        if isinstance(data.get("candidates"), list) and data["candidates"]:
            for cand in data["candidates"]:
                if not isinstance(cand, dict):
                    continue
                parts = (cand.get("content") or {}).get("parts") or []
                for part in parts:
                    if not isinstance(part, dict):
                        continue
                    inline = part.get("inlineData") or part.get("inline_data")
                    if isinstance(inline, dict) and inline.get("data"):
                        return base64.b64decode(inline["data"])
        raise ImageGenError("生图服务已返回，但结果中没有图片", kind="output")


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    clean = (hex_color or "").lstrip("#")
    if len(clean) == 6:
        try:
            return int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)
        except ValueError:
            pass
    return (160, 120, 80)


def make_debug_portrait_png(
    rgb: tuple[int, int, int],
    expression: str = "neutral",
    variant: str | None = None,
    width: int = 96,
    height: int = 168,
) -> bytes:
    """生成带透明通道、3/4 朝右轮廓、变体领口色带与 15 种眉眼表情的半身调试立绘 PNG。"""
    rows = [bytearray(width * 4) for _ in range(height)]

    def put_px(x: int, y: int, c: tuple[int, int, int, int]) -> None:
        if 0 <= x < width and 0 <= y < height:
            idx = x * 4
            rows[y][idx] = c[0]
            rows[y][idx + 1] = c[1]
            rows[y][idx + 2] = c[2]
            rows[y][idx + 3] = c[3]

    def fill_ellipse(
        cx: float, cy: float, rx: float, ry: float, c: tuple[int, int, int, int]
    ) -> None:
        x0, x1 = max(0, int(cx - rx - 1)), min(width - 1, int(cx + rx + 1))
        y0, y1 = max(0, int(cy - ry - 1)), min(height - 1, int(cy + ry + 1))
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                if ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1.0:
                    put_px(x, y, c)

    def draw_line(
        x0: int, y0: int, x1: int, y1: int, c: tuple[int, int, int, int], thickness: int = 2
    ) -> None:
        steps = max(abs(x1 - x0), abs(y1 - y0), 1)
        for i in range(steps + 1):
            lx = round(x0 + (x1 - x0) * i / steps)
            ly = round(y0 + (y1 - y0) * i / steps)
            for dy in range(-thickness // 2, thickness // 2 + 1):
                for dx in range(-thickness // 2, thickness // 2 + 1):
                    put_px(lx + dx, ly + dy, c)

    r, g, b = rgb
    robe_main = (r, g, b, 255)
    robe_dark = (max(12, int(r * 0.68)), max(12, int(g * 0.68)), max(12, int(b * 0.68)), 255)
    collar_color = (
        (242, 214, 128, 255)
        if variant == "youth"
        else ((168, 176, 188, 255) if variant == "middle_aged" else (232, 236, 242, 255))
    )
    skin = (244, 218, 196, 255)
    skin_shadow = (222, 190, 166, 255)
    hair_color = (32, 36, 46, 255)
    ink = (28, 30, 38, 255)

    for y in range(78, height):
        prog = (y - 78) / max(1, height - 78)
        half_w = int(22 + prog * 16)
        cx = 47 + int(prog * 2)
        for x in range(cx - half_w, cx + half_w + 1):
            if 0 <= x < width:
                is_edge = abs(x - cx) >= half_w - 2
                col = robe_dark if is_edge or x < cx - 8 else robe_main
                if y < 124 and abs((x - (cx - 4)) - (y - 78) * 0.42) <= 3.2:
                    col = collar_color
                elif 132 <= y <= 140:
                    col = collar_color
                put_px(x, y, col)

    for y in range(66, 82):
        for x in range(42, 54):
            put_px(x, y, skin_shadow if x < 45 else skin)

    fill_ellipse(44, 22, 9, 7, hair_color)
    fill_ellipse(47, 44, 21, 23, hair_color)
    fill_ellipse(50, 47, 17, 19, skin)
    fill_ellipse(45, 31, 18, 8, hair_color)
    fill_ellipse(35, 45, 6, 16, hair_color)

    if expression in ("gloomy", "bitter", "despair"):
        for x in range(38, 62, 4):
            draw_line(x, 32, x, 41, (58, 66, 92, 190), 1)
    if expression in ("shy", "happy", "proud"):
        fill_ellipse(43, 52, 3.5, 2.0, (242, 138, 148, 210))
        fill_ellipse(61, 52, 3.5, 2.0, (242, 138, 148, 210))
    if expression in ("awkward", "afraid"):
        fill_ellipse(39, 39, 2.2, 3.8, (110, 192, 245, 235))

    if expression in ("angry", "serious", "proud"):
        draw_line(41, 39, 48, 42, ink, 2)
        draw_line(55, 42, 62, 39, ink, 2)
    elif expression in ("sad", "bitter", "hurt", "afraid", "awkward"):
        draw_line(41, 42, 48, 39, ink, 2)
        draw_line(55, 39, 62, 42, ink, 2)
    elif expression in ("surprised", "doubt"):
        draw_line(41, 37, 48, 37, ink, 2)
        draw_line(55, 36, 62, 39, ink, 2)
    else:
        draw_line(41, 40, 48, 40, ink, 2)
        draw_line(55, 40, 62, 40, ink, 2)

    if expression in ("happy", "proud", "shy"):
        draw_line(42, 46, 45, 44, ink, 2)
        draw_line(45, 44, 48, 46, ink, 2)
        draw_line(56, 46, 59, 44, ink, 2)
        draw_line(59, 44, 62, 46, ink, 2)
    elif expression in ("thinking", "gloomy", "sad", "hurt"):
        draw_line(42, 46, 48, 46, ink, 2)
        draw_line(56, 46, 62, 46, ink, 2)
    elif expression in ("surprised", "afraid"):
        fill_ellipse(45, 46, 2.8, 3.4, ink)
        fill_ellipse(59, 46, 2.8, 3.4, ink)
        put_px(44, 45, (255, 255, 255, 255))
        put_px(58, 45, (255, 255, 255, 255))
    else:
        fill_ellipse(45, 46, 2.2, 2.6, ink)
        fill_ellipse(59, 46, 2.2, 2.6, ink)
        put_px(45, 45, (255, 255, 255, 255))
        put_px(59, 45, (255, 255, 255, 255))

    draw_line(53, 49, 55, 52, skin_shadow, 1)
    if expression in ("happy", "proud"):
        draw_line(48, 56, 52, 58, ink, 2)
        draw_line(52, 58, 57, 56, ink, 2)
    elif expression in ("sad", "bitter", "gloomy", "angry", "hurt"):
        draw_line(48, 58, 52, 56, ink, 2)
        draw_line(52, 56, 57, 58, ink, 2)
    elif expression in ("surprised", "afraid"):
        fill_ellipse(53, 57, 2.5, 3.0, ink)
    else:
        draw_line(49, 57, 56, 57, ink, 2)

    raw = b"".join(b"\x00" + bytes(r_row) for r_row in rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        PNG_MAGIC
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, level=6))
        + chunk(b"IEND", b"")
    )


class DebugPlaceholderImageBackend:
    """内置参数化调试立绘后端：零外部依赖生成带角色专属色系、发型与 15 种五官表情的半身 PNG。"""

    id = "debug_placeholder"
    model = "n2s-debug-portrait-v2"
    supports_reference_images = False

    def generate(self, req: ImageRequest) -> ImageResult:
        if not req.portrait:
            digest = hashlib.sha256(f"{req.label}|{req.seed}".encode()).digest()
            rgb = tuple(56 + byte // 2 for byte in digest[:3])
            return ImageResult(
                png=_solid_png(640, 640 if req.width == req.height else 360, rgb),
                model="n2s-debug-background",
                workflow="procedural-background",
                seed=req.seed,
            )
        parts = [p for p in (req.label or "").split("/") if p]
        char_id = parts[0] if parts else "char"
        expr = "neutral"
        variant = "default"
        if len(parts) >= 3 and parts[1] != "candidate":
            variant = parts[1]
            expr = parts[2]
        elif len(parts) >= 3 and parts[1] == "candidate":
            variants = ("default", "youth", "middle_aged", "default")
            exprs = ("neutral", "happy", "serious", "proud")
            idx = abs(int(req.seed)) % 4
            variant = variants[idx]
            expr = exprs[idx]

        digest = hashlib.sha256(f"{char_id}|{req.seed % 7}".encode()).digest()
        rgb = (
            64 + (digest[0] % 140),
            64 + (digest[1] % 140),
            64 + (digest[2] % 140),
        )
        png = make_debug_portrait_png(rgb, expression=expr, variant=variant, width=96, height=168)
        return ImageResult(
            png=validate_output(png),
            model=self.model,
            workflow="procedural-portrait",
            seed=req.seed,
        )


def measure_portrait_metrics(
    png_bytes: bytes, *, target_height_ratio: float = 0.88
) -> dict[str, Any] | None:
    """测量立绘 PNG 的非透明前景边界框、缩放比与底边留白（供 Studio 视图诊断使用）。"""
    decoded = decode_png_rgba(png_bytes)
    if decoded is None:
        return None
    width, height, rgba = decoded
    min_x, min_y = width, height
    max_x, max_y = -1, -1
    row_counts = [0] * height
    col_counts = [0] * width
    luma_sum = 0.0
    opaque_count = 0
    for y in range(height):
        row_base = y * width * 4
        for x in range(width):
            pi = row_base + x * 4
            a = rgba[pi + 3]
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
                luma_sum += 0.2126 * rgba[pi] + 0.7152 * rgba[pi + 1] + 0.0722 * rgba[pi + 2]
                opaque_count += 1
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
    visual_scale = max(0.75, min(1.25, target_height_ratio / occ_height))
    bottom_offset_pct = max(0.0, (1.0 - bbox_bottom) * 100.0)
    mean_luma = (luma_sum / opaque_count) if opaque_count > 0 else 128.0
    return {
        "canvas_width": width,
        "canvas_height": height,
        "bbox_left": round(bbox_left, 4),
        "bbox_top": round(bbox_top, 4),
        "bbox_right": round(bbox_right, 4),
        "bbox_bottom": round(bbox_bottom, 4),
        "mean_luma": round(mean_luma, 2),
        "visual_scale": round(visual_scale, 4),
        "bottom_offset_pct": round(bottom_offset_pct, 2),
    }


def choose_screen_color_for_reference(png_bytes: bytes) -> tuple[str, tuple[int, int, int]]:
    """借鉴 Shinsekai ``choose_screen_color``：选出与前景 5-bit 调色板色度距离最远的背景幕色。"""
    decoded = decode_png_rgba(png_bytes)
    if decoded is None:
        return "white", (255, 255, 255)
    width, height, rgba = decoded
    if width < 32 or height < 32:
        return "white", (255, 255, 255)
    buckets: set[int] = set()
    for i in range(0, len(rgba), 16):
        if rgba[i + 3] >= 64:
            r, g, b = rgba[i], rgba[i + 1], rgba[i + 2]
            if r + g + b > 32:
                buckets.add(((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3))
    if not buckets:
        return "white", (255, 255, 255)
    screens: tuple[tuple[str, tuple[int, int, int]], ...] = (
        ("white", (255, 255, 255)),
        ("green", (0, 255, 0)),
        ("magenta", (255, 0, 255)),
        ("cyan", (0, 255, 255)),
        ("blue", (0, 0, 255)),
    )
    best_name, best_rgb, best_dist = "white", (255, 255, 255), -1.0
    for name, s_rgb in screens:
        st = max(1, s_rgb[0] + s_rgb[1] + s_rgb[2])
        sx, sy, sz_c = s_rgb[0] / st, s_rgb[1] / st, s_rgb[2] / st
        min_d = 10.0
        for packed in buckets:
            pr = ((packed >> 10) & 31) * 8 + 4
            pg = ((packed >> 5) & 31) * 8 + 4
            pb = (packed & 31) * 8 + 4
            pt = max(1, pr + pg + pb)
            d = ((pr / pt - sx) ** 2 + (pg / pt - sy) ** 2 + (pb / pt - sz_c) ** 2) ** 0.5
            if d < min_d:
                min_d = d
        # 优先纯白底（若前景无大面积死白），否则选色度距离最远的幕布
        if name == "white" and min_d >= 0.06:
            return name, s_rgb
        if min_d > best_dist:
            best_dist = min_d
            best_name, best_rgb = name, s_rgb
    return best_name, best_rgb


def _portrait_bounds(width: int, height: int, rgba: bytearray) -> tuple[int, int, int, int] | None:
    """Find the foreground extent, ignoring isolated matte specks."""
    row_counts = [0] * height
    col_counts = [0] * width
    for y in range(height):
        row_base = y * width * 4
        for x in range(width):
            if rgba[row_base + x * 4 + 3] >= 24:
                row_counts[y] += 1
                col_counts[x] += 1
    row_thresh = max(2, int(width * 0.005))
    col_thresh = max(2, int(height * 0.005))
    dense_rows = [y for y, c in enumerate(row_counts) if c >= row_thresh]
    dense_cols = [x for x, c in enumerate(col_counts) if c >= col_thresh]
    if not dense_rows or not dense_cols:
        return None
    return dense_cols[0], dense_rows[0], dense_cols[-1], dense_rows[-1]


def _portrait_center_x(
    width: int, rgba: bytearray, left: int, top: int, right: int, bottom: int
) -> float:
    upper_end = min(bottom, top + max(16, int((bottom - top + 1) * 0.38)))
    sum_x = count = 0
    for y in range(top, upper_end + 1):
        row_base = y * width * 4
        for x in range(left, right + 1):
            if rgba[row_base + x * 4 + 3] >= 64:
                sum_x += x
                count += 1
    return sum_x / count if count else (left + right) * 0.5


def portrait_height_ratio(height_cm: int | None) -> float:
    height = max(130, min(205, height_cm)) if height_cm is not None else 172
    return max(0.60, min(0.86, 0.76 * (height / 175.0)))


def normalize_portrait_framing(
    png_bytes: bytes,
    *,
    height_cm: int | None = None,
    full_body_to_knees_ratio: float = 0.78,
    reference: bytes | None = None,
) -> bytes:
    """Fit a complete sprite to the reference framing or to the standard stature ruler."""
    size = png_size(png_bytes)
    if size is None or min(size) < 128:
        return png_bytes
    decoded = decode_png_rgba(png_bytes)
    if decoded is None:
        return png_bytes
    width, height, rgba = decoded
    bounds = _portrait_bounds(width, height, rgba)
    if bounds is None:
        return png_bytes

    left_x, top_y, right_x, bot_y = bounds
    master = decode_png_rgba(reference) if reference else None
    master_bounds = _portrait_bounds(*master) if master else None
    if master and master_bounds:
        dst_w, dst_h, master_rgba = master
        _, dst_top_y, _, dst_bottom = master_bounds
        dst_end_y = dst_bottom + 1
        dst_cx = _portrait_center_x(dst_w, master_rgba, *master_bounds)
    else:
        fg_w = right_x - left_x + 1
        fg_h = bot_y - top_y + 1
        # For new masters only, trim an accidental full-length crop to knees-up.
        if fg_h / fg_w > 2.25:
            bot_y = min(bot_y, top_y + int(fg_h * full_body_to_knees_ratio))
        height_ratio = portrait_height_ratio(height_cm)
        use_ruler = width >= 512 and height >= 512
        dst_w = RULER_CANVAS_WIDTH if use_ruler else width
        dst_h = RULER_CANVAS_HEIGHT if use_ruler else height
        if (
            (width, height) == (dst_w, dst_h)
            and bot_y >= dst_h - 4
            and abs((dst_h - top_y) / dst_h - height_ratio) <= 0.025
        ):
            return png_bytes
        dst_top_y = dst_h - max(64, round(dst_h * height_ratio))
        dst_end_y = dst_h
        dst_cx = dst_w * 0.5

    src_cx = _portrait_center_x(width, rgba, left_x, top_y, right_x, bot_y)
    if (
        (width, height) == (dst_w, dst_h)
        and (top_y, bot_y + 1) == (dst_top_y, dst_end_y)
        and abs(src_cx - dst_cx) <= 0.5
    ):
        return png_bytes

    inv_scale = (bot_y - top_y + 1) / (dst_end_y - dst_top_y)
    return render_portrait_transform(
        decoded,
        (dst_w, dst_h),
        (src_cx, top_y),
        (dst_cx, dst_top_y),
        range(dst_top_y, dst_end_y),
        inv_scale,
    )


def render_portrait_transform(
    source: tuple[int, int, bytearray],
    canvas: tuple[int, int],
    source_anchor: tuple[float, float],
    target_anchor: tuple[float, float],
    target_rows: range,
    inv_scale: float,
) -> bytes:
    """Apply one uniform scale and translation with alpha-correct sampling."""
    width, height, rgba = source
    dst_w, dst_h = canvas
    src_cx, top_y = source_anchor
    dst_cx, dst_top_y = target_anchor
    out_rgba = bytearray(dst_w * dst_h * 4)
    max_sx = width - 1
    max_sy = height - 1
    for dy in target_rows:
        fy = top_y + (dy - dst_top_y) * inv_scale
        if fy < 0.0 or fy > max_sy:
            continue
        y0 = int(fy)
        y1 = min(max_sy, y0 + 1)
        wy1 = fy - y0
        wy0 = 1.0 - wy1
        rb0 = y0 * width * 4
        rb1 = y1 * width * 4
        d_rb = dy * dst_w * 4
        for dx in range(dst_w):
            fx = src_cx + (dx - dst_cx) * inv_scale
            if fx < 0.0 or fx > max_sx:
                continue
            x0 = int(fx)
            x1 = min(max_sx, x0 + 1)
            wx1 = fx - x0
            wx0 = 1.0 - wx1
            i00 = rb0 + x0 * 4
            i10 = rb0 + x1 * 4
            i01 = rb1 + x0 * 4
            i11 = rb1 + x1 * 4
            w00 = wx0 * wy0
            w10 = wx1 * wy0
            w01 = wx0 * wy1
            w11 = wx1 * wy1
            a00, a10, a01, a11 = rgba[i00 + 3], rgba[i10 + 3], rgba[i01 + 3], rgba[i11 + 3]
            out_a = a00 * w00 + a10 * w10 + a01 * w01 + a11 * w11
            if out_a < 1.0:
                continue
            pa00, pa10, pa01, pa11 = a00 * w00, a10 * w10, a01 * w01, a11 * w11
            di = d_rb + dx * 4
            out_rgba[di] = min(
                255,
                round(
                    (rgba[i00] * pa00 + rgba[i10] * pa10 + rgba[i01] * pa01 + rgba[i11] * pa11)
                    / out_a
                ),
            )
            out_rgba[di + 1] = min(
                255,
                round(
                    (
                        rgba[i00 + 1] * pa00
                        + rgba[i10 + 1] * pa10
                        + rgba[i01 + 1] * pa01
                        + rgba[i11 + 1] * pa11
                    )
                    / out_a
                ),
            )
            out_rgba[di + 2] = min(
                255,
                round(
                    (
                        rgba[i00 + 2] * pa00
                        + rgba[i10 + 2] * pa10
                        + rgba[i01 + 2] * pa01
                        + rgba[i11 + 2] * pa11
                    )
                    / out_a
                ),
            )
            out_rgba[di + 3] = min(255, round(out_a))
    return encode_png_rgba(dst_w, dst_h, out_rgba)
