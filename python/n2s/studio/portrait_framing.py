"""Head-aligned framing for transparent portrait masters."""

import math
from dataclasses import dataclass
from statistics import median
from typing import Any

from n2s.studio.image_gen import (
    ImageGenError,
    _portrait_bounds,
    _portrait_center_x,
    decode_png_rgba,
    encode_png_rgba,
    normalize_portrait_framing,
    png_size,
    portrait_height_ratio,
    remove_portrait_background,
    render_portrait_transform,
)
from n2s.studio.matting import RULER_CANVAS_HEIGHT, RULER_CANVAS_WIDTH, SLATE_BACKDROP_RGB


@dataclass(frozen=True)
class FramingMarks:
    """Normalized head selection with an optional explicit crop for older callers."""

    crown: float
    chin: float
    crop: float | None = None

    @classmethod
    def parse(cls, value: Any) -> "FramingMarks":
        if isinstance(value, dict):
            rows = [value.get(key) for key in ("crown", "chin")]
            if all(type(item) in (int, float) and 0 <= item <= 1 for item in rows):
                crown, chin = map(float, rows)
                if crown + 0.02 < chin:
                    if "crop" not in value:
                        return cls(crown, chin)
                    crop = value["crop"]
                    if type(crop) in (int, float) and chin + 0.05 < crop <= 1:
                        return cls(crown, chin, float(crop))
                    raise ValueError("下巴离裁切线太近，请重选头部范围或补图")
        raise ValueError("请拖选从头顶到下巴的完整头部")

    def to_dict(self) -> dict[str, float]:
        marks = {"crown": self.crown, "chin": self.chin}
        if self.crop is not None:
            marks["crop"] = self.crop
        return marks


def calibrate_portrait(
    png: bytes,
    marks: FramingMarks,
    reference: FramingMarks,
    height_cm: int,
    *,
    setting_reference: bool = False,
) -> tuple[bytes, FramingMarks]:
    """Fit the head to the project reference and require coverage down to the crop."""
    decoded = decode_png_rgba(png)
    if decoded is None:
        raise ValueError("无法读取立绘 PNG")
    width, height, rgba = decoded
    bounds = _portrait_bounds(*decoded)
    if bounds is None or all(
        rgba[(y * width + x) * 4 + 3] >= 128 for y in (0, height - 1) for x in (0, width - 1)
    ):
        raise ValueError("构图校准需要已抠图的透明立绘")
    left, top, right, bottom = bounds
    crown = marks.crown * height
    if abs(crown - top) > (bottom - top + 1) * 0.12:
        raise ValueError("请从头顶附近开始选择头部范围")
    canvas_height = RULER_CANVAS_HEIGHT
    visible = round(canvas_height * portrait_height_ratio(height_cm))
    head = (marks.chin - marks.crown) * height
    if marks.crop is None:
        # Match the last sampled destination row to the last foreground row.
        source_span = available = bottom - crown
        target_span = visible - 1
    else:
        # Preserve the coverage tolerance for legacy explicit crop marks.
        source_span = marks.crop * height - crown
        available = min(source_span, bottom + 1 - crown) / 0.975
        target_span = visible
    coverage_error = "头部对齐后会露出下身截断线，请补画到膝上或重新生成定妆照"
    if source_span <= head:
        raise ValueError(coverage_error)
    target_head = (
        target_span * head / source_span
        if setting_reference
        else canvas_height * (reference.chin - reference.crown)
    )
    inv_scale = head / target_head
    if available + 1e-6 < target_span * inv_scale:
        raise ValueError(coverage_error)
    target_top = canvas_height - visible
    rendered = FramingMarks.parse(
        {
            "crown": target_top / canvas_height,
            "chin": (target_top + target_head) / canvas_height,
            "crop": 1.0,
        }
    )
    target_first = max(0, math.floor(target_top + (top - crown) / inv_scale))
    center = _portrait_center_x(width, rgba, left, top, right, bottom)
    png = render_portrait_transform(
        decoded,
        (RULER_CANVAS_WIDTH, canvas_height),
        (center, crown),
        (RULER_CANVAS_WIDTH * 0.5, target_top),
        range(target_first, canvas_height),
        inv_scale,
    )
    return png, rendered


def composition_guide(marks: FramingMarks, height_cm: int) -> bytes:
    """Give image backends silhouette proportions without another character's face."""
    width, height = 320, 480
    crop = 432
    body = round(height * portrait_height_ratio(height_cm))
    crown = crop - body
    head = max(1, round(height * (marks.chin - marks.crown)))
    shoulder = crown + round(head * 1.28)
    hip = crown + round(body * 0.69)
    pixels = bytearray(width * height * 4)
    for y in range(crown, crop + 21):
        if y < crown + head:
            v = (y - crown) * 2 / head - 1
            half = round(head * 0.37 * math.sqrt(max(0.0, 1.0 - v * v)))
        elif y < shoulder:
            half = round(head * 0.22)
        elif y < hip:
            half = round(head * (0.92 - 0.20 * (y - shoulder) / max(1, hip - shoulder)))
        else:
            half = round(head * 0.72)
        half = min(half, width // 2 - 1)
        left, right = width // 2 - half, width // 2 + half + 1
        index = (y * width + left) * 4
        pixels[index : index + (right - left) * 4] = bytes((193, 199, 210, 255)) * (right - left)
    return encode_png_rgba(width, height, pixels)


def _head_box(
    width: int, height: int, rgba: bytearray, marks: FramingMarks | None
) -> tuple[int, int, int]:
    """Use the selected crown/chin, or estimate them from the upper silhouette."""
    error = ImageGenError("无法定位定妆照的面部，请先校准头顶和下巴", kind="output")
    bounds = _portrait_bounds(width, height, rgba)
    if not bounds:
        raise error
    left, top, right, bottom = bounds
    visible = bottom - top + 1
    if marks:
        top = round(marks.crown * height)
        head = round(marks.chin * height) - top
    else:
        head = round(visible * 0.23)
    centers, widths = [], []
    for y in range(top + head // 3, top + head * 3 // 4):
        row = rgba[(y * width + left) * 4 + 3 : (y * width + right + 1) * 4 : 4]
        xs = [x for x, a in enumerate(row, left) if a >= 128]
        if xs:
            centers.append(xs[len(xs) // 2])
            widths.append(len(xs))
    if not centers or head < 6:
        raise error
    if not marks:
        # shortcut: assumes a knees-up portrait, use framing marks for other crops.
        head = round(max(visible * 0.18, min(visible * 0.27, max(widths) * 1.16)))
    return round(median(centers)), top, head


def _face_mask(
    rgba: bytearray, side: int, cx: int, crown: int, head: int, calibrated: bool
) -> bytearray:
    error = ImageGenError("无法确定面部范围，请先校准定妆照的头部", kind="output")
    # Sample the cheek and forehead rather than assuming a fixed skin tone.
    samples = [
        rgba[i : i + 3]
        for y in range(crown + head // 2, min(side, crown + round(head * 0.92)))
        for x in range(max(0, cx - head // 5), min(side, cx + head // 5 + 1))
        if rgba[(i := (y * side + x) * 4) + 3] >= 128
    ]
    if not samples:
        raise error
    samples.sort(key=sum)
    r, g, b = (median(p[c] for p in samples[len(samples) // 2 :]) for c in range(3))
    mask = bytearray(side * side)
    gap = max(1, head // 70)
    chin = min(side - gap, crown + round(head * (0.96 if calibrated else 1.1)))
    for y in range(max(gap, crown + round(head * 0.36)), chin):
        for x in range(max(gap, cx - head // 2), min(side - gap, cx + head // 2 + 1)):
            i = (y * side + x) * 4
            dr, dg, db = rgba[i] - r, rgba[i + 1] - g, rgba[i + 2] - b
            if rgba[i + 3] >= 128 and max(abs(dr), abs(dg), abs(db)) < 55 and abs(dr - db) < 30:
                mask[y * side + x] = 1

    # Bridge thin lines such as glasses, but discard isolated highlights and earrings.
    face = []
    start = 0
    adjacent = (1, -1, side, -side)
    glasses = (*adjacent, gap * side, -gap * side)
    cheeks = (crown + round(head * 0.75)) * side
    while (start := mask.find(1, start)) >= 0:
        patch = [start]
        mask[start] = 0
        for pixel in patch:
            for offset in glasses if pixel < cheeks else adjacent:
                nb = pixel + offset
                if mask[nb]:
                    patch.append(nb)
                    mask[nb] = 0
        if len(patch) > len(face):
            face = patch
    if len(face) < head * head * 0.035 or face[0] >= cheeks:
        raise error
    left, right = [side] * side, [-1] * side
    for pixel in face:
        y, x = divmod(pixel, side)
        left[y] = min(left[y], x)
        right[y] = max(right[y], x)
    feather = max(1, round(head * 0.04))
    top, bottom = face[0] // side, max(face) // side
    for y in range(top + round((bottom - top) * 0.65), bottom):
        if median(right[y : y + feather]) - median(left[y : y + feather]) < head * 0.25:
            bottom = min(bottom, y + feather)
            break
    face_x = median((left[y] + right[y]) / 2 for y in range(top, bottom + 1))
    # Dark eyes and brows can leave just the nose bridge in a skin-color scanline.
    cheeks_band = slice((top + bottom) // 2, top + (bottom - top) * 2 // 3 + 1)
    cheek_left, cheek_right = round(median(left[cheeks_band])), round(median(right[cheeks_band]))
    for y in range(top, bottom + 1):
        near = slice(max(top, y - feather), min(bottom + 1, y + feather + 1))
        x0, x1 = round(median(left[near])), round(median(right[near]))
        v = (y - top) / max(1, bottom - top)
        if v < 0.5:
            x0, x1 = min(x0, cheek_left), max(x1, cheek_right)
        radius = head * 0.29 * math.sqrt(max(0, 1 - ((v - 0.46) / 0.52) ** 2))
        for x in range(x0, x1 + 1):
            edge = min(radius - abs(x - face_x), x - x0, x1 - x, y - top, bottom - y)
            if edge > 0 and rgba[(y * side + x) * 4 + 3] >= 128:
                mask[y * side + x] = round(255 * min(1, edge / feather))
    if not any(mask):
        raise error
    return mask


def _align_crop(
    source: tuple[int, int, bytearray], base: bytearray, mask: bytearray, side: int
) -> bytearray:
    """Register on the surrounding hair and outline, never on the moving features."""
    width, height, rgba = source
    if abs(width / height - 1) > 0.05:
        raise ImageGenError("差分未沿用面部裁图的构图，请重新生成", kind="output")
    center = (side - 1) / 2
    sx, sy = (width - 1) / 2, (height - 1) / 2
    scale = min(width, height) / side
    step = max(1, side // 40)
    points = []
    for y in range(side // 8, side * 7 // 8, step):
        for x in range(side // 8, side * 7 // 8, step):
            i = y * side + x
            if not mask[i]:
                value = base[i * 4 + 1] if base[i * 4 + 3] >= 128 else SLATE_BACKDROP_RGB[1]
                points.append((x - center, y - center, value))

    def score(x0: float, y0: float, ratio: float) -> int:
        delta = 0
        for x, y, value in points:
            px, py = round(x0 + x * ratio), round(y0 + y * ratio)
            if not (0 <= px < width and 0 <= py < height):
                return 255 * len(points)
            i = (py * width + px) * 4
            sample = rgba[i + 1] if rgba[i + 3] >= 128 else SLATE_BACKDROP_RGB[1]
            delta += abs(sample - value)
        return delta

    if points and score(sx, sy, scale):
        for fraction in (0.025, 0.012, 0.006, 0.002):
            steps = (0, -fraction, fraction)
            sx, sy, scale = min(
                (
                    (sx + dx * width, sy + dy * height, scale * (1 + ds * 2))
                    for dx in steps
                    for dy in steps
                    for ds in steps
                ),
                key=lambda t: score(*t),
            )
    if (width, height) == (side, side) and (sx, sy, scale) == (center, center, 1):
        return rgba
    aligned = render_portrait_transform(
        source, (side, side), (sx, sy), (center, center), range(side), scale
    )
    decoded = decode_png_rgba(aligned)
    assert decoded is not None
    return decoded[2]


class FaceEdit:
    """The model sees the surrounding head, but only the masked RGB can be published."""

    def __init__(self, master: bytes, marks: FramingMarks | None) -> None:
        pixels = decode_png_rgba(master)
        if not pixels:
            raise ImageGenError("无法读取定妆照 PNG", kind="output")
        self.master = master
        self.pixels = pixels
        width, height, rgba = pixels
        # Some workflows export an opaque background. Use the matte only for detection.
        if min(rgba[3::4]) >= 250 and min(width, height) >= 64:
            matte = decode_png_rgba(remove_portrait_background(master))
            if not matte or min(matte[2][3::4]) >= 250:
                raise ImageGenError("无法定位面部，请选用透明背景的定妆照", kind="output")
            rgba = matte[2]
        cx, crown, head = _head_box(width, height, rgba, marks)
        self.head = head
        self.side = min(width, height, round(head * 1.3))
        self.left = max(0, min(width - self.side, cx - self.side // 2))
        self.top = max(0, min(height - self.side, crown - head // 8))
        self.base = self.crop(rgba)
        self.mask = _face_mask(
            self.base, self.side, cx - self.left, crown - self.top, head, marks is not None
        )

    def crop(self, rgba: bytearray) -> bytearray:
        out = bytearray()
        for y in range(self.top, self.top + self.side):
            i = (y * self.pixels[0] + self.left) * 4
            out.extend(rgba[i : i + self.side * 4])
        return out

    def reference(self) -> bytes:
        return encode_png_rgba(self.side, self.side, self.base)

    def compose(self, png: bytes, *, cropped: bool) -> bytes:
        width, height, original = self.pixels
        # A fixed-size workflow may return a complete sprite despite the square request.
        size = png_size(png)
        if (
            cropped
            and size
            and width < height * 0.9
            and math.isclose(size[0] * height, width * size[1], rel_tol=0.05)
        ):
            cropped = False
        if not cropped:
            png = normalize_portrait_framing(png, reference=self.master)
        source = decode_png_rgba(png)
        side = self.side
        if not source or (not cropped and source[:2] != (width, height)):
            raise ImageGenError("无法将差分对齐到定妆照，请重新生成", kind="output")
        current = (
            _align_crop(source, self.base, self.mask, side) if cropped else self.crop(source[2])
        )
        # An opaque edit can have a slate or workflow-specific solid backdrop.
        opaque = min(source[2][3::4]) >= 250 and min(self.base[3::4]) < 64
        if opaque:
            background = [
                i
                for i in range(0, len(current), 4 * max(1, side // 8))
                if self.base[i + 3] < 64 and current[i + 3] >= 250
            ]
            if not background:
                raise ImageGenError("差分未保留定妆照的构图，请重新生成", kind="output")
            r, g, b = (median(current[i + c] for i in background) for c in range(3))
        intersection = union = 0
        for i in range(0, len(current), 4):
            visible = current[i + 3] >= 64
            if (
                opaque
                and max(abs(current[i] - r), abs(current[i + 1] - g), abs(current[i + 2] - b)) <= 12
            ):
                visible = False
                current[i + 3] = 0
            expected = self.base[i + 3] >= 64
            intersection += visible and expected
            union += visible or expected
        if not union or intersection / union < 0.75:
            raise ImageGenError("差分的头部轮廓偏离定妆照，请重新生成", kind="output")
        out = original.copy()
        coverage = 0
        for i, weight in enumerate(self.mask):
            if not weight or current[4 * i + 3] < 128:
                continue
            coverage += weight
            y, x = divmod(i, side)
            j = ((self.top + y) * width + self.left + x) * 4
            for c in range(3):
                out[j + c] += round((current[4 * i + c] - out[j + c]) * weight / 255)
        if coverage < sum(self.mask) * 0.95:
            raise ImageGenError("差分面部不完整，请重新生成", kind="output")
        return encode_png_rgba(width, height, out)
