"""生成内置字体子集（设计文档 6.9.11）。

- 输入：系统或下载得到的 Noto Sans SC / Noto Serif SC 可变字体（SIL OFL 1.1）。
- 输出：``runtimes/godot-player/fonts/`` 下的静态实例化子集 TTF（保留字重 400/700）。
- 字符集：GB2312 一、二级汉字 + ASCII + 常用中英文标点与符号。

用法::

    .venv\\Scripts\\python tools/subset_fonts.py --sans C:\\Windows\\Fonts\\NotoSansSC-VF.ttf \\
        --serif C:\\Windows\\Fonts\\NotoSerifSC-VF.ttf

依赖 ``fonttools``（仅开发期，不进入运行时依赖）。
"""

import argparse
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "runtimes" / "godot-player" / "fonts"

EXTRA_CHARS = (
    "　、。〃〈〉《》「」『』【】〔〕〖〗〝〞‘’“”…‥—–·•※→←↑↓↔▲△▶▼◆◇○●★☆♪"
    "①②③④⑤⑥⑦⑧⑨⑩❖✦✧✓✗×÷±≤≥≠≈°′″℃％‰¥€£§©®™"
    "，．：；！？（）［］｛｝～＠＃＄＆＊＋－／＝＜＞｜＼＾＿｀"
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
    "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ"
    "零一二三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾"
    "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥"
)


def gb2312_charset() -> str:
    chars: list[str] = []
    for hi in range(0xB0, 0xF8):
        for lo in range(0xA1, 0xFF):
            try:
                chars.append(bytes([hi, lo]).decode("gb2312"))
            except UnicodeDecodeError:
                continue
    for hi in range(0xA1, 0xA8):
        for lo in range(0xA1, 0xFF):
            try:
                chars.append(bytes([hi, lo]).decode("gb2312"))
            except UnicodeDecodeError:
                continue
    ascii_chars = "".join(chr(code) for code in range(0x20, 0x7F))
    return "".join(sorted(set(chars) | set(ascii_chars) | set(EXTRA_CHARS)))


def build_instance(source: Path, weight: int, text: str, dest: Path, family: str) -> None:
    font = TTFont(source)
    if "fvar" in font:
        axes = {axis.axisTag: axis for axis in font["fvar"].axes}
        limits = {"wght": max(axes["wght"].minValue, min(axes["wght"].maxValue, weight))}
        font = instancer.instantiateVariableFont(font, limits)
    options = subset.Options()
    options.layout_features = ["*"]
    options.name_IDs = [0, 1, 2, 3, 4, 5, 6, 13, 14]
    options.notdef_outline = True
    options.glyph_names = False
    options.hinting = False
    options.desubroutinize = True
    options.drop_tables += ["DSIG"]
    subsetter = subset.Subsetter(options)
    subsetter.populate(text=text)
    subsetter.subset(font)
    name_table = font["name"]
    style = "Bold" if weight >= 600 else "Regular"
    for record in list(name_table.names):
        if record.nameID == 1:
            record.string = family
        elif record.nameID == 2:
            record.string = style
        elif record.nameID == 4:
            record.string = f"{family} {style}"
        elif record.nameID == 6:
            record.string = f"{family.replace(' ', '')}-{style}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    font.save(dest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sans", type=Path, required=True)
    parser.add_argument("--serif", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    args = parser.parse_args()
    text = gb2312_charset()
    print(f"charset: {len(text)} characters")
    jobs = [
        (args.sans, 400, "n2s_sans_regular.ttf", "N2S Sans SC"),
        (args.sans, 700, "n2s_sans_bold.ttf", "N2S Sans SC"),
        (args.serif, 500, "n2s_serif_regular.ttf", "N2S Serif SC"),
        (args.serif, 700, "n2s_serif_bold.ttf", "N2S Serif SC"),
    ]
    for source, weight, filename, family in jobs:
        dest = args.out / filename
        build_instance(source, weight, text, dest, family)
        print(f"{filename}: {dest.stat().st_size / 1024:.0f} KiB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
