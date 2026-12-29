"""素材库文件名约定（设计文档 6.8 / 6.16.5）。

``bg/<地点>_<时辰>_<天气>.png``、``ch/<角色>/<变体_>表情.png``、``bgm|amb|sfx/<标签>.ogg``。
放在 ``core`` 是因为它既被解析器（``resolvers``）用于匹配，也被工坊的素材库导入向导
（``studio``）用于预览“将被识别为什么”，而两者之间不允许互相依赖。
"""

import hashlib
import re
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, Field

from n2s.core.models import AppearanceKey, AssetGeneratorInfo, AssetKind, LicenseEntry
from n2s.core.validate import ALLOWED_ASSET_EXTENSIONS

_KNOWN_TIMES = {"dawn", "morning", "noon", "afternoon", "dusk", "night", "late_night", "unknown"}
_KNOWN_WEATHERS = {"clear", "overcast", "rain", "heavy_rain", "snow", "fog", "wind", "unknown"}
NON_LOCATION_TAGS = _KNOWN_TIMES.union(
    _KNOWN_WEATHERS,
    {"indoor", "outdoor", "indoors", "outdoors", "memory", "present", "flashback", "imagined"},
    {"default", "室内", "室外", "户外", "回忆", "白天", "夜晚"},
)


BUNDLED_MUSIC_ID = "n2s_story_music"
BUNDLED_BACKGROUNDS_ID = "n2s_story_backgrounds"
BUNDLED_SFX_ID = "cc0_fx_foley"
BUNDLED_PORTRAITS_ID = "n2s_portraits"


_TRAIT_KEYWORDS: list[tuple[str, str]] = [
    ("少年", "youth"),
    ("少女", "youth"),
    ("青年", "young_adult"),
    ("年轻", "young_adult"),
    ("十一二岁", "youth"),
    ("十多岁", "youth"),
    ("童", "child"),
    ("孩子", "child"),
    ("小孩", "child"),
    ("小男孩", "child"),
    ("小女孩", "child"),
    ("中年", "middle_aged"),
    ("大叔", "middle_aged"),
    ("五十", "middle_aged"),
    ("四十", "middle_aged"),
    ("老人", "elder"),
    ("老者", "elder"),
    ("老先生", "elder"),
    ("老年", "elder"),
    ("年迈", "elder"),
    ("老头", "elder"),
    ("老太", "elder"),
    ("白发", "white_hair"),
    ("花白", "elder"),
    ("胡子", "beard"),
    ("络腮胡", "beard"),
    ("光头", "bald"),
    ("长衫", "scholar"),
    ("读书人", "scholar"),
    ("书生", "scholar"),
    ("秀才", "scholar"),
    ("老爷", "gentry"),
    ("短衣", "worker"),
    ("农", "peasant"),
    ("毡帽", "felt_hat"),
    ("包头", "headscarf"),
    ("竹篮", "basket"),
    ("拐杖", "staff"),
    ("木棍", "staff"),
    ("黑衣", "black_garb"),
    ("刺客", "martial"),
    ("死士", "martial"),
    ("侠", "martial"),
    ("剑", "sword"),
    ("骑士", "knight"),
    ("盔甲", "armor"),
    ("铠甲", "armor"),
    ("猎人", "hunter"),
    ("弓箭", "bow"),
    ("弓手", "bow"),
    ("医师", "healer"),
    ("学徒", "apprentice"),
    ("法师", "mage"),
    ("牧师", "cleric"),
    ("盗贼", "bandit"),
    ("商人", "merchant"),
    ("店主", "shopkeeper"),
    ("现代", "modern"),
    ("西装", "suit"),
    ("西服", "suit"),
    ("衬衫", "shirt"),
    ("校服", "uniform"),
    ("夹克", "jacket"),
    ("领带", "tie"),
    ("帽子", "hat"),
    ("眼镜", "glasses"),
    ("墨镜", "glasses"),
    ("马尾", "ponytail"),
    ("短发", "short_hair"),
    ("长发", "long_hair"),
    ("卷发", "curly_hair"),
    ("学生", "student"),
    ("老师", "teacher"),
    ("教师", "teacher"),
    ("讲师", "teacher"),
    ("经理", "manager"),
    ("记者", "reporter"),
    ("男", "male"),
    ("少年", "male"),
    ("父亲", "male"),
    ("先生", "male"),
    ("大叔", "male"),
    ("寡妇", "widow"),
    ("女", "female"),
    ("妇", "female"),
    ("婶", "female"),
    ("嫂", "female"),
    ("母亲", "female"),
    ("太太", "female"),
    ("小姐", "female"),
]


_ROLE_ENDINGS = {
    "male": ("叔", "伯父", "儿子", "丈夫", "堂弟", "表弟", "哥哥", "弟弟", "兄弟", "学长", "学弟"),
    "female": ("婆婆", "婆子", "妻子", "女儿", "堂妹", "表妹", "姐姐", "妹妹", "学姐", "学妹"),
    "teacher": ("班主任", "教授"),
    "student": ("同学", "学长", "学姐", "学弟", "学妹", "高中生", "初中生", "大学生"),
}


def portrait_prompt(
    anchors: dict[AppearanceKey, str],
    variant: str,
    detail: str | None,
    label: str = "",
    *,
    default_description: str = "",
) -> str:
    """Keep identity consistent without copying the default costume into a different look."""
    if variant == "default":
        detail = detail or default_description
    else:
        if variant.startswith("outfit_") and not label:
            label = variant.removeprefix("outfit_")
        detail = detail or label or variant
        if label and label not in detail:
            detail += f"（{label}）"
    traits = [
        text
        for key in get_args(AppearanceKey)
        if (text := anchors.get(key))
        and text not in detail
        and not (key == "age_group" and variant in ("youth", "middle_aged", "elder"))
    ]
    return "，".join(dict.fromkeys(filter(None, [*traits, detail])))


def portrait_traits(name: str, description: str = "", *details: str) -> list[str]:
    text = " ".join((name, description, *details))
    # 人物简介后半句常在讲别人的动作，例如“带着女儿”“注视男生”。
    role = re.split(r"[，,。；;]|带着|注视|照顾", description, maxsplit=1)[0].strip()
    identity = f"{name} {role}"
    traits = [
        tag
        for keyword, tag in _TRAIT_KEYWORDS
        if keyword in (identity if tag in {"male", "female"} else text)
    ]
    for tag, endings in _ROLE_ENDINGS.items():
        if name.endswith(endings) or role.endswith(endings):
            traits.append(tag)
    return list(dict.fromkeys(traits))


# 一条中文标签可同时描述年龄和性别。只做整词转换，避免把“名称:…”当成特征。
PORTRAIT_TAGS: dict[str, set[str]] = {
    "男性": {"male"},
    "女性": {"female"},
    "儿童": {"child"},
    "青少年": {"youth"},
}
for _word, _trait in _TRAIT_KEYWORDS:
    PORTRAIT_TAGS.setdefault(_word, set()).add(_trait)
for _trait, _roles in _ROLE_ENDINGS.items():
    for _word in _roles:
        PORTRAIT_TAGS.setdefault(_word, set()).add(_trait)


def recorded_voice_mod_dir(pack: Path, package_id: str) -> Path:
    suffix = hashlib.sha256(package_id.encode()).hexdigest()[:12]
    return pack.parent / "mods" / f"n2s_recorded_voices_{suffix}"


def bundled_music_directory() -> Path | None:
    return bundled_library_directory(BUNDLED_MUSIC_ID)


def bundled_library_directory(library_id: str) -> Path | None:
    package = Path(__file__).resolve().parents[1]
    for directory in (
        package / "data" / library_id,
        package.parents[1] / "plugins" / "libraries" / library_id,
    ):
        if (directory / "library.json").is_file():
            return directory
    return None


class LibraryLicenseSpec(BaseModel):
    """`library.json` 中的单条许可证声明。"""

    spdx: str = "unknown"
    author: str | None = None
    source_url: str | None = None
    generator: AssetGeneratorInfo | None = None
    terms_note: str | None = None
    confirmed_by_user: bool = False

    def to_license_entry(self) -> LicenseEntry:
        return LicenseEntry(
            spdx=self.spdx.strip() or "unknown",
            author=self.author,
            source_url=self.source_url,
            generator=self.generator,
            terms_note=self.terms_note,
            confirmed_by_user=self.confirmed_by_user,
        )


class LibraryAssetItem(BaseModel):
    """`library.json` 中的单个素材条目。"""

    file: str
    id: str | None = None
    kind: AssetKind | Literal["voice"] | None = None
    bank_id: str | None = None
    portrait_facing: Literal["left", "right"] | None = None
    character: str | None = None
    variant: str | None = None
    expression: str | None = None
    action: str | None = None
    outfit: str | None = None
    location: str | None = None
    time_of_day: str | None = None
    weather: str | None = None
    tag: str | None = None
    tags: list[str] = Field(default_factory=list)
    license_ref: str | None = None
    license: LibraryLicenseSpec | None = None
    generated: bool = False
    seed: int | None = None
    selected: bool = False
    sha256: str | None = None
    reference_sha256: str | None = None
    source_library: str | None = None
    source_file: str | None = None


class LibraryIdentity(BaseModel):
    id: str = ""
    name: str = ""


class LibraryManifest(BaseModel):
    """本地素材目录 `library.json` 顶层结构。"""

    default_license: LibraryLicenseSpec | None = None
    licenses: dict[str, LibraryLicenseSpec] = Field(default_factory=dict)
    assets: list[LibraryAssetItem] = Field(default_factory=list)
    library: LibraryIdentity | None = None


def infer_from_rel_path(rel_posix: str) -> LibraryAssetItem | None:
    """按 6.8 节文件名约定从相对路径推断素材属性。"""
    p = Path(rel_posix)
    ext = p.suffix.lower()
    parts = [part.strip() for part in p.parts[:-1] if part.strip()]
    stem = p.stem.strip()
    if not parts or not stem:
        return None

    head = parts[0].lower()

    # 1. 背景：bg/<location_or_tag>[_<time>[_<weather>]].png 或 backgrounds/...
    if head in ("bg", "background", "backgrounds"):
        if ext not in ALLOWED_ASSET_EXTENSIONS["background"]:
            return None
        tokens = [t for t in stem.split("_") if t]
        weather: str | None = None
        tod: str | None = None
        if len(tokens) >= 2 and tokens[-1].lower() in _KNOWN_WEATHERS:
            weather = tokens[-1].lower()
            tokens = tokens[:-1]
        if len(tokens) >= 3 and "_".join(tokens[-2:]).lower() == "late_night":
            tod = "late_night"
            tokens = tokens[:-2]
        elif len(tokens) >= 2 and tokens[-1].lower() in _KNOWN_TIMES:
            tod = tokens[-1].lower()
            tokens = tokens[:-1]
        loc_part = "_".join(tokens) if tokens else stem
        tag_list = [t.lower() for t in tokens if t]
        if len(parts) > 1:
            tag_list.extend(sub.lower() for sub in parts[1:])
        return LibraryAssetItem(
            file=rel_posix,
            kind="background",
            location=loc_part,
            time_of_day=tod,
            weather=weather,
            tags=tag_list,
        )

    # 1b. 信物特写与高潮事件 CG：item[s]/<tag>.png、cg[s]/<tag>.png
    if head in ("item", "items"):
        if ext not in ALLOWED_ASSET_EXTENSIONS["item"]:
            return None
        return LibraryAssetItem(
            file=rel_posix,
            kind="item",
            tag=stem.lower(),
            tags=[t.lower() for t in stem.split("_") if t],
        )
    if head in ("cg", "cgs"):
        if ext not in ALLOWED_ASSET_EXTENSIONS["cg"]:
            return None
        return LibraryAssetItem(
            file=rel_posix,
            kind="cg",
            tag=stem.lower(),
            tags=[t.lower() for t in stem.split("_") if t],
        )

    # 2. 立绘：ch/<character>/[<variant>_]<expression>.png 或 characters/...
    if head in ("ch", "char", "character", "characters", "portrait", "portraits"):
        if ext not in ALLOWED_ASSET_EXTENSIONS["portrait"]:
            return None
        if len(parts) >= 2:
            char_name = parts[1]
            sub_tokens = [t for t in stem.split("_") if t]
            if len(sub_tokens) >= 2:
                variant = sub_tokens[0]
                expr = "_".join(sub_tokens[1:])
            else:
                variant = None
                expr = stem
        else:
            sub_tokens = [t for t in stem.split("_") if t]
            if len(sub_tokens) >= 3:
                char_name = sub_tokens[0]
                variant = sub_tokens[1]
                expr = "_".join(sub_tokens[2:])
            elif len(sub_tokens) == 2:
                char_name = sub_tokens[0]
                variant = None
                expr = sub_tokens[1]
            else:
                char_name = stem
                variant = None
                expr = "neutral"
        return LibraryAssetItem(
            file=rel_posix,
            kind="portrait",
            character=char_name,
            variant=variant,
            expression=expr,
            tags=[char_name.lower(), expr.lower()],
        )

    # 3. 音频：bgm/<tag>.ogg, amb/<tag>.ogg, sfx/<tag>.ogg 或 audio/<kind>/<tag>.ogg
    audio_kind: AssetKind | Literal["voice"] | None = None
    if head in ("bgm", "music"):
        audio_kind = "bgm"
    elif head in ("amb", "ambient"):
        audio_kind = "ambient"
    elif head == "sfx":
        audio_kind = "sfx"
    elif head in ("voice", "voices"):
        audio_kind = "voice"
    elif head == "audio" and len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("bgm", "music"):
            audio_kind = "bgm"
        elif sub in ("amb", "ambient"):
            audio_kind = "ambient"
        elif sub == "sfx":
            audio_kind = "sfx"

    if audio_kind is not None:
        if ext not in ALLOWED_ASSET_EXTENSIONS["sfx" if audio_kind == "voice" else audio_kind]:
            return None
        return LibraryAssetItem(
            file=rel_posix,
            kind=audio_kind,
            tag=stem,
            tags=[stem.lower()],
        )

    return None
