"""立绘零白边抠图、多格式转码与角色真实身高推导（设计文档 6.16.3）。

双层架构：
1. 桌面生产通道：通过独立子进程调用 ``.tools/matting/``（或 ``N2S_MATTING_PYTHON``）中的
   ``onnxruntime + isnet-anime.onnx`` 执行 1024x1024 二次元语义分割，叠加发丝分叉微孔洞抑制、
   解析反解混（Color Unmixing）与 4px 内部纯前景真色向外形态学传播，消除女性发叉白边并保护白衣；
2. 内置通道：未安装外部 ONNX 环境时，用 Pillow 抠除与画布边缘连通的纯色背景。
"""

import os
import struct
import subprocess
import tempfile
from pathlib import Path

SLATE_BACKDROP_HEX = "#4B5262"
SLATE_BACKDROP_RGB: tuple[int, int, int] = (75, 82, 98)
RULER_CANVAS_WIDTH = 1100
RULER_CANVAS_HEIGHT = 1700
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

_WORKER_CODE = """\
import sys
import numpy as np
import onnxruntime as ort
from PIL import Image

model_path, in_path, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
img = Image.open(in_path)
if img.mode == "RGBA" and np.array(img)[:, :, 3].min() < 16:
    img.save(out_path, format="PNG")
    sys.exit(0)

rgb = img.convert("RGB")
ow, oh = rgb.size
arr = np.array(rgb, dtype=np.float32)
bg_med = np.median([arr[0, 0], arr[0, -1], arr[-1, 0], arr[-1, -1]], axis=0)

sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
in_name, out_name = sess.get_inputs()[0].name, sess.get_outputs()[0].name
side = max(ow, oh)
sq = Image.new("RGB", (side, side), tuple(int(v) for v in bg_med))
sq.paste(rgb, (0, 0))
inp = np.transpose(
    np.array(sq.resize((1024, 1024), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0,
    (2, 0, 1),
)[None]
pred = np.clip(sess.run([out_name], {in_name: inp})[0][0, 0], 0.0, 1.0)
alpha_im = (
    Image.fromarray((pred * 255.0).astype(np.uint8))
    .resize((side, side), Image.Resampling.LANCZOS)
    .crop((0, 0, ow, oh))
)
# Segmentation confidence is not physical opacity. Only blend uncertain boundary pixels.
alpha = np.clip((np.array(alpha_im, dtype=np.float32) / 255.0 - 0.35) / 0.30, 0.0, 1.0)

bg_dist = np.max(np.abs(arr - bg_med[None, None, :]), axis=2)
hair_zone = np.zeros_like(alpha, dtype=bool)
hair_zone[: int(oh * 0.48), :] = True
pocket = hair_zone & (bg_dist < 11.0) & (alpha < 0.96)
alpha = np.where(pocket, alpha * np.clip((bg_dist - 3.0) / 8.0, 0.0, 1.0), alpha)

a_safe = np.clip(alpha[:, :, None], 0.20, 1.0)
unmixed = np.clip((arr - (1.0 - alpha[:, :, None]) * bg_med[None, None, :]) / a_safe, 0.0, 255.0)
valid = (alpha >= 0.90) & (bg_dist >= 10.0)
prop = unmixed.copy()
for _ in range(4):
    acc = np.zeros_like(prop)
    cnt = np.zeros((oh, ow, 1), dtype=np.float32)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            sv = np.roll(np.roll(valid, dy, axis=0), dx, axis=1)[:, :, None]
            acc += np.roll(np.roll(prop, dy, axis=0), dx, axis=1) * sv
            cnt += sv
    fz = (~valid) & (cnt[:, :, 0] > 0)
    prop[fz] = acc[fz] / cnt[fz]
    valid = valid | fz

fw = np.clip((0.88 - alpha) / 0.35, 0.0, 1.0)[:, :, None]
clean_rgb = unmixed * (1.0 - fw) + prop * fw
out = np.zeros((oh, ow, 4), dtype=np.uint8)
out[:, :, :3] = np.clip(clean_rgb, 0, 255).astype(np.uint8)
out[:, :, 3] = (alpha * 255.0).astype(np.uint8)
Image.fromarray(out, "RGBA").save(out_path, format="PNG")
"""

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def resolve_matting_runtime() -> tuple[Path, Path] | None:
    """查找可用的外部 Python 解释器与 isnet-anime.onnx 模型权重路径。"""
    env_py = os.environ.get("N2S_MATTING_PYTHON", "").strip()
    env_model = os.environ.get("N2S_MATTING_MODEL", "").strip()
    if env_py and env_model:
        py_p, md_p = Path(env_py), Path(env_model)
        if py_p.is_file() and md_p.is_file():
            return py_p, md_p

    candidates = [
        _repo_root() / ".tools" / "matting",
        Path.home() / ".n2s" / "matting",
    ]
    for base in candidates:
        py_win = base / "Scripts" / "python.exe"
        py_nix = base / "bin" / "python"
        py_p = py_win if py_win.is_file() else py_nix
        md_p = base / "isnet-anime.onnx"
        if py_p.is_file() and md_p.is_file():
            return py_p, md_p
    return None


def ensure_png_bytes(data: bytes) -> bytes:
    """将云端可能返回的 JPEG / WebP 图像字节无损转为标准 PNG 字节流。"""
    if len(data) > 24 and data[:8] == PNG_MAGIC:
        return data
    is_jpeg = len(data) > 16 and data[:3] == b"\xff\xd8\xff"
    is_webp = len(data) > 16 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if not (is_jpeg or is_webp):
        return data

    # 1. 若当前环境自带 Pillow，直接内存转码
    try:
        import io

        from PIL import Image  # type: ignore[import-not-found]

        buf = io.BytesIO()
        Image.open(io.BytesIO(data)).convert("RGBA").save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        pass

    # 2. 使用外部视觉 Python Worker 或 Windows System.Drawing 转码
    with tempfile.TemporaryDirectory(prefix="n2s_img_") as tmp:
        ext = ".jpg" if is_jpeg else ".webp"
        in_p = Path(tmp) / f"in{ext}"
        out_p = Path(tmp) / "out.png"
        in_p.write_bytes(data)

        rt = resolve_matting_runtime()
        if rt is not None:
            py_exe, _ = rt
            cmd = [
                str(py_exe),
                "-c",
                (
                    "import sys; from PIL import Image; "
                    "Image.open(sys.argv[1]).convert('RGBA').save(sys.argv[2], 'PNG')"
                ),
                str(in_p),
                str(out_p),
            ]
            res = subprocess.run(
                cmd, capture_output=True, timeout=20, creationflags=_CREATE_NO_WINDOW
            )
            if res.returncode == 0 and out_p.is_file():
                return out_p.read_bytes()

        if os.name == "nt" and is_jpeg:
            ps_script = (
                "Add-Type -AssemblyName System.Drawing; "
                f"$b = [System.Drawing.Bitmap]::FromFile('{in_p}'); "
                f"$b.Save('{out_p}', [System.Drawing.Imaging.ImageFormat]::Png); "
                "$b.Dispose()"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                timeout=20,
                creationflags=_CREATE_NO_WINDOW,
            )
            if res.returncode == 0 and out_p.is_file():
                return out_p.read_bytes()
    return data


def run_neural_matting(png_bytes: bytes) -> bytes | None:
    """调用外部 ONNX isnet-anime 子进程执行零白边抠图；不可用或小尺寸测试图返回 None。"""
    if len(png_bytes) < 33 or png_bytes[:8] != PNG_MAGIC:
        return None
    try:
        w, h = struct.unpack(">II", png_bytes[16:24])
    except struct.error:
        return None
    if w < 128 or h < 128:
        return None
    rt = resolve_matting_runtime()
    if rt is None:
        return None
    py_exe, model_p = rt
    with tempfile.TemporaryDirectory(prefix="n2s_mat_") as tmp:
        in_p = Path(tmp) / "in.png"
        out_p = Path(tmp) / "out.png"
        in_p.write_bytes(png_bytes)
        try:
            res = subprocess.run(
                [str(py_exe), "-c", _WORKER_CODE, str(model_p), str(in_p), str(out_p)],
                capture_output=True,
                timeout=45,
                creationflags=_CREATE_NO_WINDOW,
            )
            if res.returncode == 0 and out_p.is_file():
                out_data = out_p.read_bytes()
                if len(out_data) > 24 and out_data[:8] == PNG_MAGIC:
                    return out_data
        except Exception:
            return None
    return None


def infer_character_height_cm(explicit_height: int | None = None, *texts: str) -> int:
    """返回角色身高（cm）：优先使用显式值，否则按人设年龄/体格/性别词确定性推导。"""
    if isinstance(explicit_height, int) and 100 <= explicit_height <= 230:
        return explicit_height
    blob = " ".join(t for t in texts if t)
    rules: tuple[tuple[tuple[str, ...], int], ...] = (
        (("幼童", "孩童", "小童", "五六岁", "七八岁", "小女孩", "小男孩"), 134),
        (("十一二岁", "十二三岁", "半大孩子", "小徒弟"), 150),
        (("娇小", "萝莉", "小师妹", "小丫鬟", "少女", "女学生", "高中女生"), 156),
        (("魁梧", "壮汉", "铁塔", "巨汉", "虎背熊腰", "彪形大汉", "重装"), 188),
        (("高大", "颀长", "修长挺拔", "八尺"), 182),
        (("老妇", "老婆婆", "老太太", "老妪"), 156),
        (("佝偻", "微驼", "老翁", "老汉", "老者", "老头", "老神父", "老掌柜"), 168),
        (("御姐", "高挑", "贵妇", "女剑客", "女侠", "女法医", "夫人"), 167),
        (("女", "姑娘", "小姐", "丫鬟", "姐", "妹", "娘", "妇", "千金"), 163),
        (("少年", "小厮", "书童"), 168),
        (("男", "公子", "少侠", "大叔", "刑警", "掌柜", "镖师", "师兄", "先生", "老爷"), 176),
    )
    for keywords, cm in rules:
        if any(kw in blob for kw in keywords):
            return cm
    return 172
