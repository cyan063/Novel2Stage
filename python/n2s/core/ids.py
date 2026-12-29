"""程序分配的确定性 ID 与文本哈希工具（设计文档 5.5.1 与 6.1 节）。

这些 ID 只依赖对象在规范化文本中的出现顺序或锚点内容，原文不变时保持稳定。
序号均从 1 开始，位数固定，便于排序和人工阅读。
"""

import hashlib
import re


def audio_variant(asset_id: str) -> tuple[str, int]:
    """Return the audio asset ID and zero-based rotation index."""
    match = re.fullmatch(r"((?:bgm|sfx)\.[^.]+)\.v([2-9]|[1-9][0-9]{1,5})", asset_id)
    return (match[1], int(match[2]) - 1) if match else (asset_id, 0)


def chapter_id(index: int) -> str:
    """返回第 ``index`` 个章节的 ID，例如 ``ch_0001``。"""
    return f"ch_{index:04d}"


def paragraph_id(index: int) -> str:
    """返回全文第 ``index`` 个段落的 ID，例如 ``p_000123``。"""
    return f"p_{index:06d}"


def segment_id(paragraph: str, index: int) -> str:
    """返回段落 ``paragraph`` 内第 ``index`` 个片段的 ID，例如 ``p_000123.s02``。"""
    return f"{paragraph}.s{index:02d}"


def scene_id(index: int) -> str:
    """返回第 ``index`` 个场景的 ID，例如 ``sc_0001``。"""
    return f"sc_{index:04d}"


def anchored_scene_id(start_paragraph: str) -> str:
    """Keep a scene address stable when earlier chapters are added to a selection."""
    return f"sc_{start_paragraph.removeprefix('p_')}"


def _slug(name: str) -> str:
    """把中文或英文名称转成无声调拼音/字母数字 slug；转不出可用字符时返回空串。

    多音字转错只影响可读性，不影响 ID 的稳定性：ID 一旦写入注册表就不再变化。
    """
    try:
        from pypinyin import lazy_pinyin
    except ImportError:  # pypinyin 是必需依赖，这里只是让裁剪环境也能运行
        return ""
    slug = "".join(lazy_pinyin(name))
    return "".join(char for char in slug.lower() if char.isalnum())


def stable_slug(name: str, taken: set[str], prefix: str) -> str:
    """用名称生成带 ``prefix`` 的唯一 ID（如 ``char_runtu``、``loc_luzhen``）。

    若名称无法转出字母数字字符，则回退为 ``<prefix>_0001`` 形式的序号；
    若与 ``taken`` 集合冲突，则依次追加 ``_2``、``_3``……
    """
    clean_prefix = prefix.rstrip("_")
    slug = _slug(name)
    base = f"{clean_prefix}_{slug}" if slug else f"{clean_prefix}_{len(taken) + 1:04d}"
    candidate = base
    suffix = 2
    while candidate in taken:
        candidate = f"{base}_{suffix}"
        suffix += 1
    return candidate


def character_id(name: str, taken: set[str]) -> str:
    """用名称生成角色 ID，例如“闰土”→ ``char_runtu``；冲突时加 ``_2``。"""
    return stable_slug(name, taken, "char")


def location_id(name: str, taken: set[str]) -> str:
    """用名称生成地点 ID，例如“鲁镇”→ ``loc_luzhen``；冲突时加 ``_2``。"""
    return stable_slug(name, taken, "loc")


def block_id(anchor_segment: str, block_type: str, sub_index: int = 0) -> str:
    """生成内容块 ID ``b_<hash8>``（取锚点+块类型+分句序号的 SHA-1 前 8 位）。"""
    raw = f"{anchor_segment}:{block_type}:{sub_index}".encode()
    digest = hashlib.sha1(raw).hexdigest()[:8]
    return f"b_{digest}"


def sha256_text(text: str) -> str:
    """计算 UTF-8 字符串的 SHA-256 十六进制摘要。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha1_text(text: str) -> str:
    """计算 UTF-8 字符串的 SHA-1 十六进制摘要（用于 overrides 锚点校验）。"""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()
