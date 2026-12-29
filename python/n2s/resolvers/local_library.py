"""本地素材库解析器 `local_library` 与 Resolver 责任链（设计文档 6.8 节）。

职责：
1. `LocalLibraryResolver`：
   - 扫描用户配置的本地素材目录（`library_dirs`）；
   - 同时支持显式清单 `library.json` 与目录/文件名约定：
     * 背景：`bg/<地点或标签>_<time>[_<weather>].(png|jpg|jpeg|webp)` 或 `backgrounds/...`
     * 立绘：`ch/<角色>/[<variant>_]<表情>.(png|jpg|jpeg|webp)` 或 `characters/...`
     * 音乐/环境音/音效：`bgm/<tag>.(ogg|mp3|wav)`、`amb/<tag>.*`、`sfx/<tag>.*`
   - 按属性与标签重合度计算匹配得分 `score ∈ [0.0, 1.0]`，得分 `>= min_score` 时采用；
   - 自动关联 `library.json` 中的许可证声明；缺失许可证或 `spdx == "unknown"` 时
     标记为 `spdx="unknown", confirmed_by_user=False` 并记录 `ASSET_LICENSE_UNKNOWN` 警告。
2. `ResolverChain`：
   - 按配置顺序依次调用 Resolver（默认 `["local_library", "placeholder"]`），`placeholder` 兜底；
   - 支持 `pin=True`：若输出目录已有非 placeholder 解析出的同 ID 资产且文件哈希一致，直接复用；
   - 异常隔离：单个 Resolver 抛异常时记录 `RESOLVER_FAILED` warning 并自动回退到下一个 Resolver。
"""

import hashlib
import json
import re
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol

from n2s.core.exploration_map import map_hints
from n2s.core.ids import audio_variant, sha1_text
from n2s.core.library_convention import (
    BUNDLED_BACKGROUNDS_ID,
    BUNDLED_MUSIC_ID,
    BUNDLED_SFX_ID,
    NON_LOCATION_TAGS,
    PORTRAIT_TAGS,
    bundled_library_directory,
    portrait_prompt,
    portrait_traits,
)
from n2s.core.library_convention import (
    LibraryAssetItem as LibraryAssetItem,
)
from n2s.core.library_convention import (
    LibraryLicenseSpec as LibraryLicenseSpec,
)
from n2s.core.library_convention import (
    LibraryManifest as LibraryManifest,
)
from n2s.core.library_convention import (
    infer_from_rel_path as _infer_from_rel_path,
)
from n2s.core.models import (
    AssetEntry,
    AssetRequest,
    AssetsFile,
    LicenseEntry,
    LicensesFile,
    LocationSpec,
    StoryPackage,
)
from n2s.core.models_internal import EntityTable, Issue
from n2s.core.scene_lighting import ART_TIME
from n2s.core.validate import ALLOWED_ASSET_EXTENSIONS
from n2s.resolvers import local_vectors
from n2s.resolvers.paths import asset_output_path
from n2s.resolvers.placeholder import PlaceholderResolver
from n2s.resolvers.sprite_bank import (
    EXPRESSION_FALLBACK_CHAIN,
    SpriteMetrics,
    build_character_generation_tasks,
    measure_png_sprite_metrics,
)

_PLACE_SYNONYMS = (
    ("高架路", "高架公路", "高架桥"),
    ("洗手间", "卫生间", "盥洗室", "厕所"),
    ("起居室", "客厅"),
    ("卧室", "卧房"),
    ("教学楼走廊", "教学楼过道"),
    ("候车室", "候车大厅", "候车厅"),
)


@dataclass
class AssetMatchContext:
    """供本地素材匹配使用的实体名称、别名与地点标签上下文。"""

    character_terms: dict[str, set[str]] = field(default_factory=dict)
    location_terms: dict[str, set[str]] = field(default_factory=dict)
    style: tuple[str, ...] = ()
    inferred_style: tuple[str, ...] = ()
    character_traits: dict[str, set[str]] = field(default_factory=dict)
    portrait_queries: dict[str, tuple[str, ...]] = field(default_factory=dict)
    location_queries: dict[str, tuple[str, ...]] = field(default_factory=dict)
    music_hints: frozenset[str] = frozenset()

    @classmethod
    def from_entities(
        cls, entities: EntityTable | StoryPackage | None, *, style: tuple[str, ...] = ()
    ) -> "AssetMatchContext":
        if entities is None:
            return cls(style=style)
        char_terms: dict[str, set[str]] = {}
        char_traits: dict[str, set[str]] = {}
        portraits = {}
        for c in entities.characters:
            terms = {c.id.lower(), c.display_name.strip().lower()}
            if c.id.startswith("char_"):
                terms.add(c.id[5:].lower())
            for alias in c.aliases:
                if alias.strip():
                    terms.add(alias.strip().lower())
            char_terms[c.id] = {t for t in terms if t}
            # “四婶的儿子”不能继承四婶的特征。
            description = c.description
            prompt = portrait_prompt(
                c.appearance_anchors, "default", c.variant_prompts.get("default")
            )
            for other in entities.characters:
                if other is not c and len(other.display_name) > 1:
                    description = description.replace(other.display_name, "")
                    prompt = prompt.replace(other.display_name, "")
            tags = c.style_tags or portrait_traits(c.display_name, description, prompt)
            char_traits[c.id] = _portrait_tags({_norm(t) for t in tags if _norm(t)})
            if not c.is_narrator or tags:
                prompt = prompt.split("；", 1)[0]
                profile = f"{c.display_name} {description} {prompt}"
                cues = [w for w in PORTRAIT_TAGS if len(w) >= 2 and w in profile]
                cues.extend(re.findall("[黑金银棕灰红蓝]发", profile))
                texts = (c.display_name, prompt or description, " ".join(dict.fromkeys(cues)))
                portraits[c.id] = tuple(dict.fromkeys(t for t in texts if len(t) >= 2))

        loc_terms: dict[str, set[str]] = {}
        locations = {}
        for loc in entities.locations:
            terms = {loc.id.lower(), loc.display_name.strip().lower()}
            if loc.id.startswith("loc_"):
                terms.add(loc.id[4:].lower())
            aliases = map_hints(loc)[2] if isinstance(loc, LocationSpec) else loc.aliases
            for tag in (*loc.tags, *aliases):
                if tag.strip():
                    terms.add(tag.strip().lower())
            loc_terms[loc.id] = {t for t in terms if t}
            locations[loc.id] = (loc.display_name, *aliases)

        traits = [tag for c in entities.characters for tag in c.style_tags]
        music_hints = {_norm(tag) for tag in traits}
        for loc in entities.locations:
            if isinstance(loc, LocationSpec) or not loc.needs_review:
                music_hints.update(_norm(tag) for tag in loc.tags)
        traits.extend(loc.display_name for loc in entities.locations)
        return cls(
            character_terms=char_terms,
            character_traits=char_traits,
            portrait_queries=portraits,
            location_queries=locations,
            location_terms=loc_terms,
            style=style,
            inferred_style=(" ".join(traits).lower(),),
            music_hints=frozenset(music_hints),
        )

    def char_tokens(self, char_id: str | None) -> set[str]:
        if not char_id:
            return set()
        base = {char_id.lower()}
        if char_id.startswith("char_"):
            base.add(char_id[5:].lower())
        return base | self.character_terms.get(char_id, set())

    def loc_tokens(self, loc_id: str | None) -> set[str]:
        if not loc_id:
            return set()
        base = {loc_id.lower()}
        if loc_id.startswith("loc_"):
            base.add(loc_id[4:].lower())
        return base | self.location_terms.get(loc_id, set())


@dataclass
class _CandidateAsset:
    """经过扫描规整后的本地候选素材。"""

    source_path: Path
    rel_file: str
    item: LibraryAssetItem
    license_ref: str
    license_entry: LicenseEntry
    license_known: bool
    library_index: int
    style_score: int = 0
    music_genre: str = ""


class ResolverProtocol(Protocol):
    """资产解析器协议（6.8 节）。"""

    name: str


def _norm(value: str | None) -> str:
    return (value or "").strip().lower()


def _portrait_tags(tags: set[str]) -> set[str]:
    traits = {trait for tag in tags for trait in PORTRAIT_TAGS.get(tag, (tag,))}
    # 部分校园库给整套立绘附加了 student，包括教师。
    if "teacher" in traits:
        traits.discard("student")
    return traits


def _direct_match(asset_id: str, item: LibraryAssetItem) -> bool:
    key = _norm(asset_id)
    return bool(item.id and _norm(item.id) == key) or key in (
        _norm(item.file),
        _norm(Path(item.file).stem),
    )


_PORTRAIT_TRAITS = (
    {"male", "female"},
    {"child", "youth", "young_adult", "middle_aged", "elder"},
    {"teacher", "student"},
)

# 只排除明确冲突的题材和画法。没有风格标注的通用素材仍可补缺。
_GENRES = (
    ("古风", "古代", "武侠", "仙侠", "江湖", "古装", "玄幻", "wuxia", "xianxia", "martial"),
    ("现代", "都市", "校园", "城市", "职场", "modern", "urban", "student", "uniform"),
    ("和风", "和服", "浴衣"),
    ("西幻", "奇幻", "中世纪", "fantasy", "knight"),
    ("科幻", "赛博朋克", "sci-fi", "cyberpunk"),
)
_ART_STYLES = (
    ("水墨", "国画", "ink wash"),
    ("水彩", "watercolor"),
    ("赛璐珞", "二次元", "动漫", "anime"),
    ("写实", "实拍", "摄影", "realistic", "realism", "photo"),
    ("黑白", "monochrome"),
    ("像素", "pixel"),
    ("油画", "oil painting"),
)


def _style_group(text: str, groups: tuple[tuple[str, ...], ...]) -> str:
    found = [group[0] for group in groups if any(word in text for word in group)]
    return found[0] if len(found) == 1 else ""


_TEMPOS = ("slow", "mid", "fast")


def _music_parts(tag: str) -> tuple[str, int | None]:
    theme, _, suffix = tag.rpartition("_")
    if theme and suffix in _TEMPOS:
        return theme, _TEMPOS.index(suffix)
    return tag, None


def _music_score(request: str, primary: str, aliases: set[str]) -> float:
    if request == "silence":
        return 0.0
    if request == primary:
        return 1.0
    theme, tempo = _music_parts(request)
    other, speed = _music_parts(primary)
    if request in aliases or (theme == other and tempo is None):
        return 0.90
    # Only a declared base theme can serve other tempos of that theme.
    if theme != other and theme not in aliases:
        return 0.0
    if tempo is None or speed is None or tempo == speed:
        return 0.80
    if abs(tempo - speed) == 1:
        return 0.65 if theme == other else 0.60
    return 0.55 if theme == other else 0.50


def score_candidate(
    asset_id: str,
    req: AssetRequest,
    item: LibraryAssetItem,
    context: AssetMatchContext | None = None,
    *,
    similarity: float = 0.0,
) -> float:
    """计算候选素材与 `AssetRequest` 的匹配分（范围 `[0.0, 1.0]`）。"""
    ctx = context or AssetMatchContext()

    # 显式 ID 或文件路径直接命中（如通过 overrides.set_asset 指定）
    if item.kind in (None, req.kind) and _direct_match(asset_id, item):
        return 1.0

    if item.kind != req.kind:
        return 0.0

    item_tags = {_norm(t) for t in item.tags if _norm(t)}

    if req.kind == "portrait":
        char_targets = ctx.char_tokens(req.character)
        cand_char = _norm(item.character)
        cand_char_stripped = cand_char[5:] if cand_char.startswith("char_") else cand_char
        char_matched = bool(
            char_targets
            and (
                cand_char in char_targets
                or cand_char_stripped in char_targets
                or bool(char_targets & item_tags)
            )
        )
        req_style_tags = (
            _portrait_tags({_norm(t) for t in req.tags if _norm(t)})
            if req.tags
            else ctx.character_traits.get(req.character or "", set())
        )
        traits = _portrait_tags(item_tags)
        tag_overlap = len(req_style_tags & traits)
        is_generic_cand = cand_char in (
            "",
            "generic",
            "common",
            "pool",
            "template",
        ) or cand_char.startswith("bank_")
        if is_generic_cand:
            if not char_matched and "child" in traits and "child" not in req_style_tags:
                return 0.0
            for group in _PORTRAIT_TRAITS:
                wanted, offered = req_style_tags & group, traits & group
                if wanted and offered and wanted.isdisjoint(offered):
                    return 0.0
        if char_matched:
            score = 0.55 + min(0.05, 0.02 * tag_overlap)
        elif is_generic_cand and (tag_overlap or similarity >= 0.70):
            # 强语义证据至多相当于一个标签，不能胜过姓名或多个明确特征。
            score = 0.42 + min(0.12, 0.02 * max(1, tag_overlap))
        else:
            return 0.0

        req_var = _norm(req.variant) or "default"
        cand_var = _norm(item.variant) or "default"
        if req_var == cand_var:
            score += 0.10
        elif cand_var == "default":
            score += 0.05
        else:
            return 0.0

        req_expr = _norm(req.expression) or "neutral"
        cand_expr = _norm(item.expression) or "neutral"
        if req_expr == cand_expr or req_expr in item_tags:
            score += 0.35
        else:
            chain = EXPRESSION_FALLBACK_CHAIN.get(req_expr, (req_expr, "neutral"))
            if cand_expr in chain:
                rank = chain.index(cand_expr)
                score += max(0.15, 0.28 - 0.04 * rank)
            elif cand_expr == "neutral":
                score += 0.15
            else:
                return 0.0

        # 稀疏动作区分：请求含 action 时匹配动作图得 1.0、无动作标准图得 0.95
        req_act = _norm(req.action)
        cand_act = _norm(item.action)
        if req_act and req_act != "none":
            if cand_act == req_act or req_act in item_tags:
                score = min(1.0, score + 0.05)
            elif not cand_act or cand_act == "none":
                score = min(0.95, score)
            else:
                score = max(0.0, score - 0.05)
        elif cand_act and cand_act != "none":
            score = max(0.0, score - 0.03)

        return round(min(1.0, score), 4)

    if req.kind == "background":
        loc_targets = ctx.loc_tokens(req.location) - NON_LOCATION_TAGS
        cand_loc = _norm(item.location)
        places = ({cand_loc, cand_loc.removeprefix("loc_")} | item_tags) - NON_LOCATION_TAGS - {""}
        exact = bool(loc_targets & places)
        partial = [
            (target, place)
            for target in loc_targets
            for place in places
            if len(place) >= 2 and place in target
        ]
        if (
            not exact
            and not partial
            and not any(
                places.intersection(group) and any(t.endswith(group) for t in loc_targets)
                for group in _PLACE_SYNONYMS
            )
        ):
            return 0.0

        score = 0.60
        req_tod = _norm(req.time_of_day) or "unknown"
        cand_tod = _norm(item.time_of_day)
        if cand_tod:
            if req_tod == cand_tod:
                score += 0.25
            elif req_tod == "unknown" or cand_tod == "unknown":
                score += 0.12
            else:
                score -= 0.10
        elif req_tod in item_tags:
            score += 0.25
        else:
            score += 0.12

        req_wea = _norm(req.weather) or "unknown"
        cand_wea = _norm(item.weather)
        if cand_wea:
            if req_wea == cand_wea:
                score += 0.15
            elif req_wea in ("clear", "overcast", "unknown") and cand_wea in (
                "clear",
                "overcast",
                "unknown",
            ):
                score += 0.12
            else:
                score -= 0.05
        elif req_wea in item_tags:
            score += 0.15
        else:
            score += 0.10

        # 舞台能调节昼夜和天气，保留同名地点、同义词和“学院停车场 → 停车场”。
        if exact:
            return round(max(0.60, score), 4)
        if not partial:
            return round(max(0.50, score * 0.6), 4)
        suffix = any(
            part.endswith(place)
            for target, place in partial
            for part in re.split("[、与及]", target)
        )
        return round(max(0.50 if suffix else 0.0, score * 0.7), 4)

    if req.kind in ("bgm", "ambient", "sfx"):
        req_tag = _norm(req.tag)
        if not req_tag and "." in asset_id:
            req_tag = _norm(asset_id.split(".", 1)[1])
        cand_tag = _norm(item.tag)
        cand_tags = ({cand_tag} | item_tags) - {""}
        if not req_tag or not cand_tags:
            return 0.0
        if req.kind == "bgm":
            return _music_score(req_tag, cand_tag, item_tags)
        if req.kind == "sfx":
            # Descriptive search labels cannot replace an explicit sound identity.
            if req_tag == cand_tag or (not cand_tag and req_tag in item_tags):
                return 1.0
            stem, _, number = cand_tag.rpartition("_")
            return 1.0 if stem == req_tag and number.isdecimal() else 0.0
        if req_tag in cand_tags:
            return 1.0
        req_prefix = req_tag.split("_", 1)[0]
        for c_tag in cand_tags:
            c_prefix = c_tag.split("_", 1)[0]
            if req_prefix and req_prefix == c_prefix:
                return 0.65
            if req_tag in c_tag or c_tag in req_tag:
                return 0.60
        return 0.0

    return 0.0


class LocalLibraryResolver:
    """P1 本地素材目录解析器（设计文档 6.8 节）。"""

    name = "local_library"

    def __init__(
        self,
        library_dirs: Sequence[Path | str] = (),
        *,
        min_score: float = 0.5,
        context: AssetMatchContext | None = None,
    ) -> None:
        self.library_dirs: list[Path] = [Path(d) for d in library_dirs if d]
        self.min_score = min_score
        self.context = context or AssetMatchContext()
        self.issues: list[Issue] = []
        self._candidates: list[_CandidateAsset] = []
        self._licenses: dict[str, LicenseEntry] = {}
        self._locked_banks: dict[str, str] = {}
        self._bank_sources: dict[str, int] = {}
        self._bank_similarity: dict[str, float] = {}
        self._library_names: dict[int, str] = {}
        self._sprite_metrics: dict[str, SpriteMetrics | None] = {}
        self._scan_libraries()
        self._rank_styles()
        self._selected_assets = {
            cand.item.id: cand
            for cand in self._candidates
            if cand.item.id
            and (cand.item.selected or (cand.item.kind == "portrait" and cand.item.generated))
        }
        self._selected_masters = {
            (cand.item.character, cand.item.variant or "default"): cand
            for cand in self._candidates
            if (cand.item.selected or cand.item.generated)
            and cand.item.kind == "portrait"
            and cand.item.expression == "neutral"
        }

    def _rank_styles(self) -> None:
        # 各子页都从作品方案、人物地点和启用的库中确定同一组偏好。
        selected = {c.item.source_library for c in self._candidates if c.item.selected}
        master_tags = {
            (c.library_index, c.item.bank_id, c.item.variant or "default"): c.item.tags
            for c in self._candidates
            if c.item.kind == "portrait" and c.item.bank_id and c.item.expression == "neutral"
        }
        hints = [s.lower() for s in self.context.style]
        words = set(filter(None, re.split(r"[,，、。\s]+", hints[0]))) if hints else set()
        hints.extend(self.context.inferred_style)
        genre = art = ""
        required_genre = required_art = ""
        library_tags: dict[int, set[str]] = {}
        for cand in self._candidates:
            item = cand.item
            if item.kind == "portrait" and item.bank_id and item.expression != "neutral":
                key = (cand.library_index, item.bank_id, item.variant or "default")
                item.tags.extend(
                    t for t in master_tags.get(key, []) if t != "neutral" and t not in item.tags
                )
            if {"仅手选", "索引:手选", "索引：手选"}.intersection(item.tags):
                cand.style_score = -1
            elif item.kind in ("portrait", "background") and not (item.generated or item.selected):
                library_tags.setdefault(cand.library_index, set()).update(item.tags)
        # 手选来源优先。没有库名风格时，只用该库内没有歧义的标签。
        for index in sorted(library_tags, key=lambda i: self.library_dirs[i].name not in selected):
            hints.append(self._library_names.get(index, ""))
            hints.append(" ".join(library_tags[index]).lower())
        for i, hint in enumerate(hints):
            setting = _style_group(hint, _GENRES)
            technique = _style_group(hint, _ART_STYLES)
            if (genre and setting and genre != setting) or (art and technique and art != technique):
                continue
            genre = genre or setting
            art = art or technique
            # 从人物、地点和其他库推断的风格只参与排序。
            if i < len(self.context.style):
                required_genre, required_art = genre, art
        self.context = replace(self.context, inferred_style=(genre, art))
        self._required_genre = required_genre
        for cand in self._candidates:
            item = cand.item
            if item.kind not in ("portrait", "background", "bgm", "ambient", "sfx"):
                continue
            if item.generated or item.selected or cand.style_score < 0:
                continue
            name = self._library_names.get(cand.library_index, "")
            tags = " ".join(item.tags).lower()
            setting = _style_group(tags, _GENRES) or _style_group(name, _GENRES)
            if item.kind == "bgm":
                # A track request can override the project's visual genre.
                cand.music_genre = setting
            elif item.kind != "sfx" and required_genre and setting and required_genre != setting:
                cand.style_score = -1
                continue
            cand.style_score = int(bool(genre) and genre == setting)
            if item.kind == "bgm" and not genre:
                cand.style_score = int(not setting)
            if item.kind in ("portrait", "background"):
                technique = _style_group(tags, _ART_STYLES) or _style_group(name, _ART_STYLES)
                if required_art and technique and required_art != technique:
                    cand.style_score = -1
                    continue
                cand.style_score += int(bool(art) and art == technique)
                cand.style_score += sum(w in tags or w in name for w in words)

    def selected_asset(
        self, asset_id: str, req: AssetRequest, *, use_location_background: bool = True
    ) -> _CandidateAsset | None:
        if req.kind in ("bgm", "sfx"):
            asset_id, _ = audio_variant(asset_id)
        candidate = self._selected_assets.get(asset_id)
        if candidate is not None and candidate.item.kind != req.kind:
            candidate = None
        if (
            use_location_background
            and req.kind == "background"
            and candidate is None
            and req.location
        ):
            base = f"bg.{req.location}"
            scene_id = f"{base}.{req.time_of_day or 'unknown'}"
            if asset_id in (scene_id, f"{scene_id}.{req.weather}"):
                fallback = self._selected_assets.get(base)
                if fallback is not None and fallback.item.kind == "background":
                    return fallback
        if req.kind != "portrait":
            return candidate
        variant = req.variant or "default"
        scope = f"ch.{req.character}" if variant == "default" else f"ch.{req.character}.{variant}"
        if asset_id != f"{scope}.{req.expression or 'neutral'}":
            return candidate
        master = self._selected_masters.get((req.character, variant))
        if master is None:
            return candidate
        if not master.item.sha256 or (req.expression or "neutral") == "neutral":
            return master
        if candidate and candidate.item.reference_sha256 == master.item.sha256:
            return candidate
        # Keep generated expressions made against this master.
        for item in self._candidates:
            if (
                item.item.generated
                and item.item.character == req.character
                and (item.item.variant or "default") == variant
                and item.item.expression == req.expression
                and (not item.item.action or item.item.action == req.action)
                and item.item.reference_sha256 == master.item.sha256
            ):
                return item
        return master

    @property
    def licenses(self) -> dict[str, LicenseEntry]:
        return dict(self._licenses)

    def _register_license(
        self,
        lib_dir: Path,
        rel_file: str,
        spec: LibraryLicenseSpec | None,
        explicit_ref: str | None = None,
    ) -> tuple[str, LicenseEntry, bool]:
        if spec is None or not spec.spdx.strip() or spec.spdx.strip().lower() == "unknown":
            entry = LicenseEntry(
                spdx="unknown",
                author=spec.author if spec else None,
                source_url=spec.source_url if spec else None,
                terms_note=(spec.terms_note if spec else None)
                or f"Unlicensed local asset from {lib_dir.name}/{rel_file}",
                confirmed_by_user=False,
            )
            ref = explicit_ref or f"lic_unknown_{sha1_text(f'{lib_dir}:{rel_file}')[:8]}"
            return ref, entry, False

        entry = spec.to_license_entry()
        payload = json.dumps(entry.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
        ref = explicit_ref or f"lic_local_{sha1_text(payload)[:8]}"
        return ref, entry, True

    def _scan_libraries(self) -> None:
        for index, lib_dir in enumerate(self.library_dirs):
            if not lib_dir.is_dir():
                self.issues.append(
                    Issue(
                        stage="s7_assets",
                        level="warning",
                        code="LIBRARY_DIR_MISSING",
                        message=f"Local library directory does not exist: {lib_dir}",
                    )
                )
                continue

            manifest = LibraryManifest()
            manifest_path = lib_dir / "library.json"
            if manifest_path.is_file():
                try:
                    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
                    manifest = LibraryManifest.model_validate(raw)
                except Exception as exc:
                    self.issues.append(
                        Issue(
                            stage="s7_assets",
                            level="warning",
                            code="LIBRARY_MANIFEST_INVALID",
                            message=f"Failed to parse {manifest_path}: {exc}",
                        )
                    )

            if manifest.library:
                self._library_names[index] = manifest.library.name.lower()
            declared_files: set[str] = set()
            for item in manifest.assets:
                norm_rel = Path(item.file).as_posix()
                src_path = lib_dir / Path(norm_rel)
                if not src_path.is_file():
                    self.issues.append(
                        Issue(
                            stage="s7_assets",
                            level="warning",
                            code="LIBRARY_ASSET_MISSING",
                            message=f"Asset declared in {manifest_path} not found: {norm_rel}",
                        )
                    )
                    continue

                inferred = _infer_from_rel_path(norm_rel)
                merged_item = item.model_copy(deep=True)
                merged_item.file = norm_rel
                if merged_item.kind is None and inferred is not None:
                    merged_item.kind = inferred.kind
                if merged_item.kind is None:
                    ext = src_path.suffix.lower()
                    for k, exts in ALLOWED_ASSET_EXTENSIONS.items():
                        if ext in exts:
                            merged_item.kind = k  # type: ignore[assignment]
                            break
                if merged_item.kind is None:
                    continue

                ext = src_path.suffix.lower()
                if ext not in ALLOWED_ASSET_EXTENSIONS.get(merged_item.kind, set()):
                    continue

                if inferred is not None:
                    if not merged_item.character and inferred.character:
                        merged_item.character = inferred.character
                    if not merged_item.variant and inferred.variant:
                        merged_item.variant = inferred.variant
                    if not merged_item.expression and inferred.expression:
                        merged_item.expression = inferred.expression
                    if not merged_item.location and inferred.location:
                        merged_item.location = inferred.location
                    if not merged_item.time_of_day and inferred.time_of_day:
                        merged_item.time_of_day = inferred.time_of_day
                    if not merged_item.weather and inferred.weather:
                        merged_item.weather = inferred.weather
                    if not merged_item.tag and inferred.tag:
                        merged_item.tag = inferred.tag
                lic_spec = merged_item.license
                if lic_spec is None and merged_item.license_ref:
                    lic_spec = manifest.licenses.get(merged_item.license_ref)
                if lic_spec is None:
                    lic_spec = manifest.default_license

                ref, lic_entry, known = self._register_license(
                    lib_dir, norm_rel, lic_spec, merged_item.license_ref
                )
                declared_files.add(norm_rel)
                self._candidates.append(
                    _CandidateAsset(
                        library_index=index,
                        source_path=src_path,
                        rel_file=norm_rel,
                        item=merged_item,
                        license_ref=ref,
                        license_entry=lic_entry,
                        license_known=known,
                    )
                )

            # 扫描未在 library.json 显式列出、但符合目录/文件名约定的文件
            for file_path in sorted(p for p in lib_dir.rglob("*") if p.is_file()):
                if file_path.name == "library.json":
                    continue
                rel_posix = file_path.relative_to(lib_dir).as_posix()
                if rel_posix in declared_files:
                    continue
                inferred = _infer_from_rel_path(rel_posix)
                if inferred is None or inferred.kind is None:
                    continue
                ref, lic_entry, known = self._register_license(
                    lib_dir, rel_posix, manifest.default_license
                )
                self._candidates.append(
                    _CandidateAsset(
                        library_index=index,
                        source_path=file_path,
                        rel_file=rel_posix,
                        item=inferred,
                        license_ref=ref,
                        license_entry=lic_entry,
                        license_known=known,
                    )
                )

    @staticmethod
    def _candidate_bank_id(cand: _CandidateAsset) -> str:
        if cand.item.bank_id and cand.item.bank_id.strip():
            return _norm(cand.item.bank_id)
        if cand.item.character and cand.item.character.strip():
            return _norm(cand.item.character)
        parts = Path(cand.rel_file).parts
        if len(parts) >= 2:
            return _norm(parts[1])
        return _norm(Path(cand.rel_file).stem)

    def lock_character_banks(
        self,
        asset_requests: dict[str, tuple[AssetRequest, str]],
        *,
        context: AssetMatchContext | None = None,
        preserved: Sequence[AssetEntry] = (),
    ) -> dict[str, str]:
        """两阶段立绘库解析第一阶段：按角色聚合请求，为每个角色锁定唯一最佳 CharacterSpriteBank。"""
        active_ctx = context or self.context
        portrait_cands = [c for c in self._candidates if c.item.kind == "portrait"]
        banks: dict[tuple[int, str], list[_CandidateAsset]] = {}
        for cand in portrait_cands:
            bid = self._candidate_bank_id(cand)
            if bid and cand.style_score >= 0:
                banks.setdefault((cand.library_index, bid), []).append(cand)

        char_reqs: dict[str, list[tuple[str, AssetRequest]]] = {}
        for aid, (req, _color) in sorted(asset_requests.items()):
            if req.kind == "portrait" and req.character:
                char_reqs.setdefault(req.character, []).append((aid, req))

        # 手选的造型和本次不重建的角色也占用原库中的脸。
        locked: dict[str, str] = {}
        used_banks: set[str] = set()
        for (cid, _variant), master in self._selected_masters.items():
            if cid and master.item.bank_id:
                locked[cid] = self._candidate_bank_id(master)
                used_banks.add(locked[cid])
        for entry in preserved:
            cid = entry.request.character
            bid = entry.extensions.get("bank_id")
            if cid and cid not in locked and isinstance(bid, str) and bid and bid not in used_banks:
                locked[cid] = bid
                used_banks.add(bid)

        self._bank_sources.clear()
        self._bank_similarity.clear()
        labels = {}
        for key, candidates in banks.items():
            master = next((c for c in candidates if c.item.expression == "neutral"), candidates[0])
            if not (master.item.selected or master.item.generated or key[1] in used_banks):
                labels[key] = local_vectors.caption(master.item.tags)
        pair_scores: list[tuple[float, int, float, int, float, int, str, str]] = []
        options: dict[str, set[str]] = {}
        for cid, req_list in char_reqs.items():
            if cid in locked or not banks:
                continue
            winner, strength = local_vectors.best_label(
                active_ctx.portrait_queries.get(cid, ()), labels.values(), margin=0.015
            )
            for (index, bid), b_cands in banks.items():
                if bid in used_banks:
                    continue
                similarity = (
                    strength if strength >= 0.55 and labels.get((index, bid)) == winner else 0.0
                )
                scores = []
                for aid, req in req_list:
                    best = max(
                        (
                            score_candidate(aid, req, cand.item, active_ctx, similarity=similarity),
                            cand.style_score,
                        )
                        for cand in b_cands
                    )
                    if best[0] > 0 and best[0] >= self.min_score:
                        scores.append(best)
                if scores:
                    score, style = max(scores)
                    total = sum(s for s, _ in scores)
                    options.setdefault(cid, set()).add(bid)
                    pair_scores.append(
                        (score, len(scores), total, style, similarity, index, cid, bid)
                    )

        # 同分先照顾可选脸少的角色，再比较整套表情覆盖和回退质量。
        def priority(pair):
            score, coverage, total, style, sim, index, cid, bid = pair
            return -score, len(options[cid]), -coverage, -total, -style, -sim, index, cid, bid

        for *_, sim, index, cid, bid in sorted(pair_scores, key=priority):
            if cid not in locked and bid not in used_banks:
                locked[cid] = bid
                self._bank_sources[cid] = index
                self._bank_similarity[cid] = sim
                used_banks.add(bid)

        self._locked_banks = locked
        return dict(locked)

    def match(
        self,
        asset_id: str,
        req: AssetRequest,
        *,
        context: AssetMatchContext | None = None,
        use_location_background: bool = True,
    ) -> tuple[_CandidateAsset, float] | None:
        """返回得分最高且 `>= min_score` 的候选素材及得分。"""
        index = 0
        if req.kind in ("bgm", "sfx"):
            asset_id, index = audio_variant(asset_id)
        matches = self.best_matches(asset_id, req, context, use_location_background)
        return matches[index % len(matches)] if matches else None

    def best_matches(
        self,
        asset_id: str,
        req: AssetRequest,
        context: AssetMatchContext | None = None,
        use_location_background: bool = True,
    ) -> list[tuple[_CandidateAsset, float]]:
        selected = self.selected_asset(
            asset_id, req, use_location_background=use_location_background
        )
        if selected is not None:
            return [(selected, 1.0)]
        active_ctx = context or self.context
        best: list[tuple[_CandidateAsset, float]] = []
        best_rank = None
        styles = set()
        music_genre = ""
        if req.kind == "bgm":
            music_genre = _style_group(" ".join(req.tags).lower(), _GENRES) or self._required_genre
            styles = {_norm(t) for t in req.tags or active_ctx.style if t.strip()}
            if not styles:
                styles.update(active_ctx.music_hints)

        for cand in self._candidates:
            item = cand.item
            if item.kind != req.kind:
                continue
            # set_asset 明确指定的素材优先于自动匹配的风格和角色分配。
            if not use_location_background and _direct_match(asset_id, item):
                return [(cand, 1.0)]
            if cand.style_score < 0:
                continue
            if music_genre and cand.music_genre and music_genre != cand.music_genre:
                continue
            if (
                req.kind == "background"
                and item.kind == "background"
                and item.selected
                and item.generated
                and item.id == f"bg.{item.location}"
            ):
                # Location defaults are only used for that location's standard scene asset IDs.
                continue
            if req.kind == "portrait" and req.character and self._locked_banks:
                # 没有分到脸时不能回到全库捡走另一个角色的立绘。
                if self._candidate_bank_id(cand) != self._locked_banks.get(req.character):
                    continue
                source = self._bank_sources.get(req.character)
                if source is not None and cand.library_index != source:
                    continue
            score = score_candidate(
                asset_id,
                req,
                cand.item,
                active_ctx,
                similarity=self._bank_similarity.get(req.character or "", 0.0),
            )
            if score <= 0 or score < self.min_score:
                continue
            direct = req.kind in ("bgm", "sfx") and _direct_match(asset_id, item)
            overlap = len(styles.intersection(map(_norm, item.tags))) if styles else 0
            # Compare style within the same tempo range, keeping explicit IDs first.
            tier = (2 if score >= 0.8 else int(score >= 0.6)) if styles else 0
            style = int(music_genre == cand.music_genre) if music_genre else cand.style_score
            rank = (direct, tier, overlap, score, style, -cand.library_index)
            if best_rank is None or rank > best_rank:
                best_rank = rank
                best.clear()
            if rank == best_rank:
                best.append((cand, score))
        best.sort(key=lambda pair: pair[0].rel_file)
        return best

    def _semantic_background(
        self, req: AssetRequest, context: AssetMatchContext
    ) -> tuple[_CandidateAsset, float] | None:
        queries = context.location_queries.get(req.location or "", ())
        if not queries:
            return None
        groups: dict[str, list[_CandidateAsset]] = {}
        for cand in self._candidates:
            item = cand.item
            if item.kind != "background" or cand.style_score < 0 or item.generated or item.selected:
                continue
            tags = [t for t in item.tags if _norm(t) not in NON_LOCATION_TAGS]
            label = local_vectors.caption(tags) or item.location or ""
            if label:
                groups.setdefault(label, []).append(cand)
        if not groups:
            return None
        best, similarity = local_vectors.best_label(queries, groups, margin=0.04)
        if not best:
            return None
        # 地名已有较长的字面交集时允许语义补足时段差异；短词要防止“报摊 → 面摊”。
        minimum = 0.80 if len(best) <= 2 else 0.73
        if any(len(t) >= 3 and t in q for t in best.split() for q in queries):
            minimum = 0.65
        if similarity < max(self.min_score, minimum):
            return None
        candidate = max(
            groups[best],
            key=lambda c: (
                c.item.time_of_day == req.time_of_day,
                c.item.weather == req.weather,
                c.style_score,
                -c.library_index,
            ),
        )
        return candidate, similarity

    def resolve(
        self,
        asset_id: str,
        req: AssetRequest,
        pack_root: Path,
        *,
        color_hex: str = "#C0803A",
        context: AssetMatchContext | None = None,
        use_location_background: bool = True,
        semantic_background: bool = False,
    ) -> AssetEntry | None:
        """若匹配成功，复制素材到 `pack_root/assets/` 并返回 `AssetEntry`；否则返回 `None`。"""
        if semantic_background:
            matched = self._semantic_background(req, context or self.context)
        else:
            matched = self.match(
                asset_id, req, context=context, use_location_background=use_location_background
            )
        if matched is None:
            return None

        cand, _score = matched
        ext = cand.source_path.suffix.lower()
        rel_file = asset_output_path(asset_id, req, ext)
        target_path = pack_root / Path(rel_file)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if cand.source_path.resolve() != target_path.resolve():
            shutil.copyfile(cand.source_path, target_path)

        content = target_path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        self._licenses[cand.license_ref] = cand.license_entry

        if not cand.license_known:
            self.issues.append(
                Issue(
                    stage="s7_assets",
                    level="warning",
                    code="ASSET_LICENSE_UNKNOWN",
                    message=(
                        f"Asset {asset_id!r} resolved from {cand.rel_file!r} "
                        "has no license in library.json (marked as spdx='unknown')"
                    ),
                )
            )

        extensions: dict[str, object] = {}
        if req.kind == "portrait":
            if cand.item.bank_id:
                extensions["bank_id"] = self._candidate_bank_id(cand)
            if cand.item.portrait_facing:
                extensions["portrait_facing"] = cand.item.portrait_facing
        if req.kind in ("background", "cg") and _norm(cand.item.time_of_day) not in ("", "unknown"):
            extensions[ART_TIME] = _norm(cand.item.time_of_day)
        if cand.item.selected:
            extensions["library_selected"] = True
            if cand.item.source_library and cand.item.source_file:
                extensions["library_source"] = {
                    "library": cand.item.source_library,
                    "file": cand.item.source_file,
                }
        if req.kind == "portrait" and (req.expression or "neutral") != (
            cand.item.expression or "neutral"
        ):
            extensions["fallback_expression"] = cand.item.expression or "neutral"
        if req.kind == "portrait" and (req.variant or "default") != (
            cand.item.variant or "default"
        ):
            extensions["fallback_variant"] = cand.item.variant or "default"
        if cand.item.generated:
            extensions["generated"] = True
            if cand.item.seed is not None:
                extensions["seed"] = cand.item.seed
        if req.kind == "portrait" and ext == ".png":
            # Several expressions may fall back to the same full-size PNG.
            if digest not in self._sprite_metrics:
                self._sprite_metrics[digest] = measure_png_sprite_metrics(content)
            metrics = self._sprite_metrics[digest]
            if metrics is not None:
                extensions["sprite_metrics"] = metrics.to_dict()

        return AssetEntry(
            id=asset_id,
            kind=req.kind,
            file=rel_file,
            sha256=digest,
            request=req,
            resolver=self.name,
            license_ref=cand.license_ref,
            extensions=extensions,
        )


class ResolverChain:
    """按配置顺序执行资产解析并确保 `placeholder` 兜底（6.8 节）。"""

    def __init__(
        self,
        *,
        chain: Sequence[str] = ("local_library", "placeholder"),
        library_dirs: Sequence[Path | str] = (),
        min_score: float = 0.5,
        pin: bool = True,
        bundled_music: bool = False,
        context: AssetMatchContext | None = None,
        custom_resolvers: Sequence[object] = (),
    ) -> None:
        self.pin = pin
        self.context = context or AssetMatchContext()
        self.placeholder = PlaceholderResolver()
        normalized_chain = [name.strip() for name in chain if name.strip()]
        self.local_library = (
            LocalLibraryResolver(library_dirs, min_score=min_score, context=self.context)
            if library_dirs
            else None
        )
        self.bundled: dict[str, LocalLibraryResolver] = {}
        if "local_library" in normalized_chain:
            for kind, library_id in (
                ("bgm", BUNDLED_MUSIC_ID),
                ("sfx", BUNDLED_SFX_ID),
                ("background", BUNDLED_BACKGROUNDS_ID),
            ):
                if kind == "bgm" and not bundled_music:
                    continue
                if directory := bundled_library_directory(library_id):
                    self.bundled[kind] = LocalLibraryResolver(
                        [directory],
                        min_score=min_score,
                        context=self.local_library.context if self.local_library else self.context,
                    )
        self.custom_resolvers = list(custom_resolvers)
        if "placeholder" not in normalized_chain:
            normalized_chain.append("placeholder")
        self.chain_names = normalized_chain
        self.issues: list[Issue] = []
        if self.local_library is not None:
            self.issues.extend(self.local_library.issues)
        for library in self.bundled.values():
            self.issues.extend(library.issues)

    def _load_pinned_assets(
        self, pack_root: Path, asset_requests: dict[str, tuple[AssetRequest, str]]
    ) -> tuple[dict[str, AssetEntry], dict[str, LicenseEntry]]:
        if not self.pin:
            return {}, {}
        assets_path = pack_root / "story" / "assets.json"
        lic_path = pack_root / "licenses" / "assets.json"
        if not assets_path.is_file() or not lic_path.is_file():
            return {}, {}
        try:
            assets_file = AssetsFile.model_validate_json(assets_path.read_text(encoding="utf-8"))
            lic_file = LicensesFile.model_validate_json(lic_path.read_text(encoding="utf-8"))
        except Exception:
            return {}, {}

        pinned: dict[str, AssetEntry] = {}
        for entry in assets_file.assets:
            if entry.id not in asset_requests:
                continue
            if entry.resolver == "placeholder" or (entry.extensions or {}).get("generated"):
                continue
            if any(
                entry.extensions.get(key)
                for key in ("bundled_music", "bundled_sfx", "bundled_background")
            ):
                continue
            fp = pack_root / Path(entry.file)
            if not fp.is_file():
                continue
            actual_sha = hashlib.sha256(fp.read_bytes()).hexdigest()
            if actual_sha == entry.sha256 and entry.license_ref in lic_file.licenses:
                pinned[entry.id] = entry
        return pinned, dict(lic_file.licenses)

    def resolve_all(
        self,
        asset_requests: dict[str, tuple[AssetRequest, str]],
        pack_root: Path,
        *,
        overridden_asset_ids: set[str] | None = None,
        previous_pack: Path | None = None,
        preserved: Sequence[AssetEntry] = (),
    ) -> tuple[list[AssetEntry], dict[str, LicenseEntry], list[Issue]]:
        """批量解析所有 `asset_requests`，返回 `(assets, licenses, issues)`。"""
        pack_root.mkdir(parents=True, exist_ok=True)
        pinned_entries, pinned_licenses = self._load_pinned_assets(
            previous_pack or pack_root, asset_requests
        )
        overridden = overridden_asset_ids or set()

        resolved_assets: list[AssetEntry] = []
        licenses_out: dict[str, LicenseEntry] = {}

        if self.local_library is not None:
            pinned_faces = [
                entry
                for key, entry in pinned_entries.items()
                if entry.kind == "portrait" and key not in overridden
            ]
            banks = self.local_library.lock_character_banks(
                asset_requests, context=self.context, preserved=[*preserved, *pinned_faces]
            )
            for entry in pinned_faces:
                bid = entry.extensions.get("bank_id")
                if bid and bid != banks.get(entry.request.character):
                    pinned_entries.pop(entry.id)

        # 若自定义 Resolver 支持 VLM 角色立绘包批次生成接口 resolve_character_bank，先整包执行
        batch_resolved: dict[str, AssetEntry] = {}
        char_tasks = build_character_generation_tasks(asset_requests)
        for custom in self.custom_resolvers:
            batch_fn = getattr(custom, "resolve_character_bank", None)
            if not callable(batch_fn):
                continue
            r_name = getattr(custom, "name", custom.__class__.__name__)
            for cid, task in char_tasks.items():
                try:
                    bank_entries = batch_fn(task, pack_root)
                    if isinstance(bank_entries, dict):
                        batch_resolved.update(bank_entries)
                        lic_fn = getattr(custom, "license_entry", None)
                        if callable(lic_fn):
                            for be in bank_entries.values():
                                licenses_out[be.license_ref] = lic_fn()
                except Exception as exc:
                    self.issues.append(
                        Issue(
                            stage="s7_assets",
                            level="warning",
                            code="RESOLVER_FAILED",
                            message=f"Batch resolver {r_name!r} failed on character {cid!r}: {exc}",
                        )
                    )

        for asset_id, (req, color_hex) in sorted(asset_requests.items()):
            use_location_background = asset_id not in overridden
            selected_asset = (
                self.local_library is not None
                and "local_library" in self.chain_names
                and self.local_library.selected_asset(
                    asset_id, req, use_location_background=use_location_background
                )
                is not None
            )
            # 1. 若开启 pin 且之前已由非 placeholder 解析过（且未被 set_asset 新覆盖），直接保留
            if (
                self.pin
                and asset_id in pinned_entries
                and asset_id not in overridden
                and not selected_asset
                and pinned_entries[asset_id].kind == req.kind
                and (req.kind != "bgm" or pinned_entries[asset_id].request.tags == req.tags)
                and not pinned_entries[asset_id].extensions.get("fallback_expression")
                and not pinned_entries[asset_id].extensions.get("fallback_variant")
            ):
                pinned_entry = pinned_entries[asset_id]
                resolved_assets.append(pinned_entry)
                licenses_out[pinned_entry.license_ref] = pinned_licenses[pinned_entry.license_ref]
                continue

            entry: AssetEntry | None = None if selected_asset else batch_resolved.get(asset_id)

            # 2. 先尝试注入的自定义 Resolver（供测试或外部插件扩展）
            for custom in self.custom_resolvers if entry is None and not selected_asset else ():
                r_name = getattr(custom, "name", custom.__class__.__name__)
                try:
                    entry = custom.resolve(  # type: ignore[attr-defined]
                        asset_id, req, pack_root, color_hex=color_hex
                    )
                    if entry is not None:
                        lic_fn = getattr(custom, "license_entry", None)
                        if callable(lic_fn):
                            licenses_out[entry.license_ref] = lic_fn()
                        break
                except Exception as exc:
                    self.issues.append(
                        Issue(
                            stage="s7_assets",
                            level="warning",
                            code="RESOLVER_FAILED",
                            message=f"Resolver {r_name!r} failed on {asset_id!r}: {exc}",
                        )
                    )
                    entry = None

            # 3. 按 chain 顺序尝试内置 Resolver
            if entry is None:
                for name in self.chain_names:
                    if name == "local_library":
                        bundled = self.bundled.get(req.kind)
                        libraries = (self.local_library, bundled)
                        attempts = [(library, False) for library in libraries if library]
                        if req.kind == "background" and use_location_background:
                            # 扩展库的语义近似不能盖过内置库的明确地点。
                            attempts.extend((library, True) for library in libraries if library)
                        for library, semantic in attempts:
                            try:
                                entry = library.resolve(
                                    asset_id,
                                    req,
                                    pack_root,
                                    color_hex=color_hex,
                                    context=self.context,
                                    use_location_background=use_location_background,
                                    semantic_background=semantic,
                                )
                            except Exception as exc:
                                self.issues.append(
                                    Issue(
                                        stage="s7_assets",
                                        level="warning",
                                        code="RESOLVER_FAILED",
                                        message=(
                                            f"Resolver 'local_library' failed on {asset_id!r}: "
                                            f"{exc}"
                                        ),
                                    )
                                )
                            if entry is not None:
                                if library is bundled:
                                    kind = "music" if req.kind == "bgm" else req.kind
                                    entry.extensions[f"bundled_{kind}"] = True
                                licenses_out.update(library.licenses)
                                break
                        if entry is not None:
                            break
                    elif name == "placeholder":
                        entry = self.placeholder.resolve(
                            asset_id, req, pack_root, color_hex=color_hex
                        )
                        licenses_out[self.placeholder.license_ref] = (
                            self.placeholder.license_entry()
                        )
                        break

            # 4. 终极保底：无论如何都用 placeholder 生成，确保包 100% 完整可播放
            if entry is None:
                entry = self.placeholder.resolve(asset_id, req, pack_root, color_hex=color_hex)
                licenses_out[self.placeholder.license_ref] = self.placeholder.license_entry()

            resolved_assets.append(entry)

        if not licenses_out:
            licenses_out[self.placeholder.license_ref] = self.placeholder.license_entry()

        return resolved_assets, licenses_out, list(self.issues)
