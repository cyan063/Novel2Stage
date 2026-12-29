"""内置 ``placeholder`` 占位资产解析器（设计文档 6.8 节，v2 参数化高清生成）。

使用本地资源生成：
- 带 Alpha 透明通道、3/4 侧面朝向特征、服饰变体色带与 15 种眉眼表情的半身人物立绘 PNG；
- 按时辰色温、天体光晕、地点种子远山/屋檐层次与天气氛围渲染的宽屏背景 PNG；
- 按 BGM / 环境音 / SFX 标签合成包络的 WAV 音频文件；
确保零外部素材输入下产出的故事包能 100% 通过 ``n2s validate --strict`` 且具备直观可读的舞台画面。
"""

import hashlib
import math
import struct
import zlib
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

from n2s.core.models import AssetEntry, AssetRequest, LicenseEntry
from n2s.resolvers.paths import asset_output_path
from n2s.resolvers.sprite_bank import SpriteMetrics, measure_png_sprite_metrics

_MOOD_TIME_RGB: dict[str, tuple[int, int, int]] = {
    "dawn": (72, 84, 112),
    "morning": (88, 122, 148),
    "noon": (102, 138, 166),
    "afternoon": (118, 112, 92),
    "dusk": (92, 68, 76),
    "night": (28, 36, 56),
    "late_night": (15, 22, 42),
    "unknown": (64, 72, 84),
}

_SKY_PALETTES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "dawn": ((44, 52, 88), (188, 128, 118)),
    "morning": ((68, 112, 156), (178, 206, 224)),
    "noon": ((74, 126, 178), (168, 204, 232)),
    "afternoon": ((92, 108, 132), (196, 158, 112)),
    "dusk": ((58, 42, 74), (186, 98, 78)),
    "night": ((18, 24, 42), (42, 56, 84)),
    "late_night": ((10, 15, 31), (29, 40, 67)),
    "unknown": ((48, 58, 74), (98, 112, 128)),
}


def _encode_rgba_png(width: int, height: int, rows: list[bytearray]) -> bytes:
    raw = b"".join(b"\x00" + bytes(r) for r in rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(raw, level=6)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def make_solid_png(width: int, height: int, rgba: tuple[int, int, int, int]) -> bytes:
    """用标准库 ``zlib`` 生成合法的纯色 RGBA PNG 字节流（向后兼容接口）。"""
    r, g, b, a = rgba
    row = bytearray([r, g, b, a] * width)
    return _encode_rgba_png(width, height, [row for _ in range(height)])


@lru_cache(maxsize=32)
def make_background_png(
    time_of_day: str = "unknown",
    weather: str = "unknown",
    location_seed: str = "",
    width: int = 1280,
    height: int = 720,
) -> bytes:
    """生成带时辰色温渐变、日月灯火光晕、远山/屋檐剪影与天气雾气的宽屏背景 PNG。"""
    top_rgb, bot_rgb = _SKY_PALETTES.get(time_of_day or "unknown", _SKY_PALETTES["unknown"])
    seed_val = int(hashlib.md5((location_seed or "loc").encode("utf-8")).hexdigest()[:8], 16)
    phase1 = (seed_val & 0xFF) / 40.0
    phase2 = ((seed_val >> 8) & 0xFF) / 28.0
    is_indoor = any(
        k in location_seed for k in ("wu", "fang", "tang", "ting", "dian", "cang", "chufang")
    )

    weather_fog = 0.0
    if weather in ("rain", "heavy_rain", "storm"):
        top_rgb = (int(top_rgb[0] * 0.72), int(top_rgb[1] * 0.76), int(top_rgb[2] * 0.82))
        bot_rgb = (int(bot_rgb[0] * 0.72), int(bot_rgb[1] * 0.76), int(bot_rgb[2] * 0.82))
        weather_fog = 0.18
    elif weather in ("snow", "fog", "overcast"):
        weather_fog = 0.25 if weather != "overcast" else 0.12

    sky = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(sky)
    for y in range(height):
        t = y / max(1, height - 1)
        color = tuple(round(a + (b - a) * t) for a, b in zip(top_rgb, bot_rgb, strict=True))
        draw.line((0, y, width, y), fill=color)

    sun_x = int(width * (0.76 if time_of_day in ("dusk", "night") else 0.26))
    sun_y = int(height * (0.28 if time_of_day in ("noon", "morning", "night") else 0.42))
    light = (245, 232, 200) if time_of_day != "dusk" else (255, 188, 123)
    draw = ImageDraw.Draw(sky, "RGBA")
    for ring in range(32, 0, -1):
        radius = int(height * (0.035 + ring * 0.006))
        draw.ellipse(
            (sun_x - radius, sun_y - radius, sun_x + radius, sun_y + radius), fill=(*light, 5)
        )
    draw.ellipse(
        (sun_x - radius, sun_y - radius, sun_x + radius, sun_y + radius), fill=(*light, 173)
    )

    for i, phase in enumerate((phase1, phase2, phase1 + phase2)):
        ridge = []
        for x in range(width):
            u = x / width
            wave = 0.064 * math.sin(9 * u + phase) + 0.025 * math.cos(24 * u + phase)
            detail = 0.006 * math.sin(117 * u + phase) + 0.003 * math.cos(253 * u)
            ridge.append((x, round(height * (0.53 + i * 0.13 + wave + detail))))
        draw.polygon([(0, height), *ridge, (width, height)], fill=(21, 33, 51, 95 + 37 * i))
    if weather_fog:
        draw.rectangle(sky.getbbox(), fill=(210, 218, 226, int(weather_fog * 255)))
    if is_indoor:
        for left, right in ((0, 0.08), (0.23, 0.242), (0.758, 0.77), (0.92, 1)):
            draw.rectangle(
                (int(left * width), 0, int(right * width), height), fill=(24, 21, 30, 210)
            )
        for top, bottom in ((0, 0.15), (0.24, 0.25), (0.74, 1)):
            draw.rectangle(
                (0, int(top * height), width, int(bottom * height)), fill=(30, 24, 30, 220)
            )
    else:
        draw.rectangle((0, int(height * 0.82), width, height), fill=(21, 28, 40, 180))
        if weather == "snow":
            draw.rectangle((0, int(height * 0.82), width, int(height * 0.87)), fill=(215, 224, 236))

    output = BytesIO()
    sky.save(output, format="PNG")
    return output.getvalue()


def make_item_png(seed: str = "relic", width: int = 128, height: int = 128) -> bytes:
    """生成带暗金回纹边框、琥珀微光光晕与器物纹章剪影的信物特写（``item_popup``）PNG。"""
    digest = hashlib.md5((seed or "relic").encode("utf-8")).digest()
    motif = digest[0] % 4
    accent_r = 185 + (digest[1] % 55)
    accent_g = 135 + (digest[2] % 55)
    accent_b = 65 + (digest[3] % 45)
    cx, cy = width * 0.5, height * 0.5
    rows: list[bytearray] = []
    for y in range(height):
        row = bytearray(width * 4)
        for x in range(width):
            dx, dy = (x - cx) / max(1.0, cx), (y - cy) / max(1.0, cy)
            rad = math.sqrt(dx * dx + dy * dy)
            glow = max(0.0, 1.0 - rad * 1.15) ** 2
            pr = int(20 + accent_r * 0.34 * glow)
            pg = int(24 + accent_g * 0.30 * glow)
            pb = int(34 + accent_b * 0.28 * glow)
            # 外框与暗金内线
            on_outer = x in (2, 3, width - 3, width - 4) or y in (2, 3, height - 3, height - 4)
            on_inner = (8 <= x <= width - 9 and y in (8, height - 9)) or (
                8 <= y <= height - 9 and x in (8, width - 9)
            )
            if on_outer or on_inner:
                pr, pg, pb = 224, 174, 96
            else:
                # 4 类古风/悬疑信物中心纹章：玉玦环 / 卷轴册 / 剑锋刃 / 方印玺
                if motif == 0 and 0.19 <= rad <= 0.38 and not (dx > 0.12 and abs(dy) < 0.08):
                    pr, pg, pb = accent_r, min(245, accent_g + 35), min(210, accent_b + 55)
                elif motif == 1 and abs(dx) <= 0.28 and abs(dy) <= 0.36:
                    if abs(dy) >= 0.31 or int((y + 3) % 9) == 0:
                        pr, pg, pb = 236, 196, 122
                    else:
                        pr, pg, pb = 64, 52, 42
                elif motif == 2 and abs(dx * 0.85 + dy * 0.52) <= 0.075 and rad <= 0.46:
                    pr, pg, pb = 232, 238, 246
                elif motif == 3 and abs(dx) <= 0.26 and abs(dy) <= 0.26:
                    if abs(dx) >= 0.21 or abs(dy) >= 0.21 or (int(x // 7 + y // 7) % 2 == 0):
                        pr, pg, pb = 212, 82, 68
            idx = x * 4
            row[idx] = max(0, min(255, pr))
            row[idx + 1] = max(0, min(255, pg))
            row[idx + 2] = max(0, min(255, pb))
            row[idx + 3] = 255
        rows.append(row)
    return _encode_rgba_png(width, height, rows)


def make_cg_png(
    seed: str = "climax",
    time_of_day: str = "night",
    weather: str = "unknown",
    width: int = 192,
    height: int = 108,
) -> bytes:
    """生成带斜向聚光束、前景双人张力剪影与宽银幕暗金画框的高潮事件 CG 占位 PNG。"""
    base_top, base_bot = _SKY_PALETTES.get(time_of_day or "night", _SKY_PALETTES["night"])
    digest = hashlib.md5((seed or "climax").encode("utf-8")).digest()
    beam_shift = ((digest[0] % 40) - 20) / 100.0
    rows: list[bytearray] = []
    for y in range(height):
        t = y / max(1, height - 1)
        row = bytearray(width * 4)
        is_letterbox = y < 8 or y >= height - 8
        for x in range(width):
            nx = x / max(1, width - 1)
            if is_letterbox:
                pr, pg, pb = (12, 14, 20) if y not in (8, height - 9) else (214, 166, 92)
            else:
                pr = int(base_top[0] * (1.0 - t) + base_bot[0] * t)
                pg = int(base_top[1] * (1.0 - t) + base_bot[1] * t)
                pb = int(base_top[2] * (1.0 - t) + base_bot[2] * t)
                # 斜向戏剧追光束
                beam_dist = abs((nx - 0.52 - beam_shift) + (t - 0.45) * 0.48)
                if beam_dist < 0.22:
                    b_str = ((0.22 - beam_dist) / 0.22) ** 1.6 * 0.58
                    pr = int(pr * (1.0 - b_str) + 245 * b_str)
                    pg = int(pg * (1.0 - b_str) + 196 * b_str)
                    pb = int(pb * (1.0 - b_str) + 128 * b_str)
                # 前景戏剧对峙轮廓剪影
                left_sil = ((nx - 0.34) / 0.11) ** 2 + ((t - 0.72) / 0.34) ** 2 <= 1.0
                right_sil = ((nx - 0.67) / 0.12) ** 2 + ((t - 0.68) / 0.36) ** 2 <= 1.0
                if left_sil or right_sil:
                    edge = (
                        ((nx - 0.34) / 0.11) ** 2 + ((t - 0.72) / 0.34) ** 2 >= 0.80
                        if left_sil
                        else ((nx - 0.67) / 0.12) ** 2 + ((t - 0.68) / 0.36) ** 2 >= 0.80
                    )
                    if edge:
                        pr, pg, pb = 236, 188, 114
                    else:
                        pr, pg, pb = 18, 22, 32
                if weather in ("rain", "heavy_rain", "storm") and (x * 3 + y * 2) % 29 == 0:
                    pr, pg, pb = min(255, pr + 55), min(255, pg + 65), min(255, pb + 80)
            idx = x * 4
            row[idx] = max(0, min(255, pr))
            row[idx + 1] = max(0, min(255, pg))
            row[idx + 2] = max(0, min(255, pb))
            row[idx + 3] = 255
        rows.append(row)
    return _encode_rgba_png(width, height, rows)


def make_portrait_png(
    rgb: tuple[int, int, int],
    expression: str = "neutral",
    variant: str | None = None,
    width: int = 96,
    height: int = 168,
) -> bytes:
    """生成带透明通道、3/4 朝右轮廓、变体领口色带与 15 种眉眼表情的半身人物立绘 PNG。"""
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
    if variant == "youth":
        collar_color = (242, 214, 128, 255)
    elif variant == "middle_aged":
        collar_color = (168, 176, 188, 255)
    else:
        collar_color = (232, 236, 242, 255)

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

    return _encode_rgba_png(width, height, rows)


def make_silent_wav(duration_ms: int = 100, sample_rate: int = 8000) -> bytes:
    """生成一段极短的合法静音 PCM WAV 字节流（向后兼容接口）。"""
    num_samples = max(1, int(sample_rate * duration_ms / 1000))
    data_size = num_samples * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + (b"\x00\x00" * num_samples)


def make_synth_wav(
    kind: str, tag: str = "", duration_ms: int = 160, sample_rate: int = 8000
) -> bytes:
    """按资产类别与标签生成温和可辨识的合成 PCM WAV 音频。"""
    if tag == "silence":
        return make_silent_wav(duration_ms, sample_rate)
    num_samples = max(1, int(sample_rate * duration_ms / 1000))
    samples = bytearray(num_samples * 2)

    base_freq = 261.6
    if kind == "bgm":
        if any(k in tag for k in ("melancholy", "sad", "solemn", "despair")):
            base_freq = 220.0
        elif any(k in tag for k in ("tense", "danger")):
            base_freq = 196.0
        elif any(k in tag for k in ("joyful", "comic", "warm")):
            base_freq = 329.6
    elif kind == "sfx":
        if any(k in tag for k in ("impact", "heavy_fall", "slap", "door")):
            base_freq = 120.0
        elif any(k in tag for k in ("gasp", "scream", "coin")):
            base_freq = 580.0
        else:
            base_freq = 240.0

    for i in range(num_samples):
        t = i / sample_rate
        env = math.sin(math.pi * i / num_samples) ** 0.7
        if kind == "sfx":
            env = math.exp(-t * 14.0)
        wave = (
            0.6 * math.sin(2.0 * math.pi * base_freq * t)
            + 0.3 * math.sin(2.0 * math.pi * (base_freq * 1.25) * t)
            + 0.1 * math.sin(2.0 * math.pi * (base_freq * 1.5) * t)
        )
        val = int(max(-32767, min(32767, wave * env * 4200)))
        struct.pack_into("<h", samples, i * 2, val)

    data_size = len(samples)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + bytes(samples)


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    clean = hex_color.lstrip("#")
    if len(clean) == 6:
        try:
            return int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16)
        except ValueError:
            pass
    return (160, 120, 80)


@lru_cache(maxsize=256)
def _portrait_and_metrics(
    rgb: tuple[int, int, int], expression: str, variant: str | None
) -> tuple[bytes, SpriteMetrics | None]:
    """不同角色可共用相同的像素和测量值，文件、元数据和资产 ID 仍分别生成。"""
    content = make_portrait_png(rgb, expression=expression, variant=variant)
    return content, measure_png_sprite_metrics(content)


class PlaceholderResolver:
    """P0 内置参数化高清占位资产解析器（v2）。"""

    name = "placeholder"
    license_ref = "lic_placeholder_cc0"

    def license_entry(self) -> LicenseEntry:
        return LicenseEntry(
            spdx="CC0-1.0",
            author="n2s placeholder generator",
            terms_note="Auto-generated procedural placeholder asset",
            confirmed_by_user=True,
        )

    def resolve(
        self,
        asset_id: str,
        req: AssetRequest,
        pack_root: Path,
        *,
        color_hex: str = "#C0803A",
    ) -> AssetEntry:
        """在 ``pack_root/assets/`` 下生成参数化占位文件并返回 ``AssetEntry``。"""
        metrics = None
        if req.kind == "background":
            content = make_background_png(
                time_of_day=req.time_of_day or "unknown",
                weather=req.weather or "unknown",
                location_seed=req.location or asset_id,
            )
        elif req.kind == "item":
            content = make_item_png(seed=req.tag or req.prompt_hint or asset_id)
        elif req.kind == "cg":
            content = make_cg_png(
                seed=req.tag or req.prompt_hint or asset_id,
                time_of_day=req.time_of_day or "night",
                weather=req.weather or "unknown",
            )
        elif req.kind == "portrait":
            content, metrics = _portrait_and_metrics(
                _hex_to_rgb(color_hex), req.expression or "neutral", req.variant
            )
        elif req.kind in ("bgm", "ambient", "sfx"):
            content = make_synth_wav(req.kind, req.tag or asset_id, duration_ms=160)
        else:
            content = make_solid_png(16, 16, (100, 100, 100, 255))

        extension = ".wav" if req.kind in ("bgm", "ambient", "sfx") else ".png"
        rel_file = asset_output_path(asset_id, req, extension)
        target_path = pack_root / Path(rel_file)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()

        extensions: dict[str, object] = {}
        if metrics is not None:
            extensions["sprite_metrics"] = metrics.to_dict()

        return AssetEntry(
            id=asset_id,
            kind=req.kind,
            file=rel_file,
            sha256=digest,
            request=req,
            resolver=self.name,
            license_ref=self.license_ref,
            extensions=extensions,
        )
