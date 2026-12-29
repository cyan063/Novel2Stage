"""Appearance, expressions and character profiles derived from mentions."""

import re

from n2s.core.library_convention import portrait_traits
from n2s.core.models import AppearanceKey
from n2s.core.models_internal import (
    EntityCharacter,
    RawCharacterCandidate,
    SourceDocument,
)
from n2s.ingest.cues import CROWD_SUBJECTS, PRONOUN_STOPWORDS
from n2s.stages.ai.cast_names import _strip_period
from n2s.stages.ai.s1_entities import is_near_duplicate_trait


def _find_first_mention(
    canonical_name: str,
    document: SourceDocument,
    first_named_quote: str | None = None,
    *,
    mention_paragraphs: set[str] | None = None,
) -> tuple[str | None, str | None]:
    if not canonical_name:
        return None, None
    # A name outside the candidate's source windows can be a third-party mention.
    mentions = [
        s
        for s in document.segments
        if (not mention_paragraphs or s.paragraph_id in mention_paragraphs)
        and canonical_name in s.text
    ]
    if not mentions:
        return None, None
    quote = first_named_quote.strip() if first_named_quote else ""
    if quote.count(canonical_name) == 1:
        # A verbatim introduction can span a narrative lead and its quoted speech.
        matches = [
            p
            for p in document.paragraphs
            if (not mention_paragraphs or p.id in mention_paragraphs) and quote in p.text
        ]
        if len(matches) != 1 or matches[0].text.count(quote) != 1:
            return mentions[0].paragraph_id, mentions[0].id
        paragraph = matches[0]
        offset = paragraph.char_start + paragraph.text.index(quote) + quote.index(canonical_name)
        # A later formal introduction can repeat a name the narrator already used
        # for someone they actually met. A bare mention still preserves the reveal.
        encounter = re.compile(r"(?:遇见|遇到|碰见|碰到|认出)(?:了)?" + re.escape(canonical_name))
        for seg in mentions:
            if seg.char_start <= offset and offset + len(canonical_name) <= seg.char_end:
                return seg.paragraph_id, seg.id
            if seg.kind == "narration" and (match := encounter.search(seg.text)):
                clause = re.split(r"[，。！？；]", seg.text[: match.start()])[-1]
                if not re.search(
                    r"(?:没有|没|未|不曾|没能|如果|假如|希望|也许|可能|想要|打算)[^，。]{0,10}$",
                    clause,
                ):
                    return seg.paragraph_id, seg.id
    return mentions[0].paragraph_id, mentions[0].id


_STATE_MARKERS = {
    "stricken": re.compile(r"从此.{0,8}(?:呆滞|麻木|恍惚|木刻|消沉)|精神崩溃|备受打击"),
    "beggar": re.compile(r"乞丐|行乞|讨饭|乞讨"),
    "bereaved": re.compile(
        r"失去.{0,5}(?:亲人|孩子|儿子|女儿)|丧子|丧女|去世|遇难|被.{1,5}(?:衔去|害死|夺去生命)"
    ),
    "early_widow": re.compile(r"新寡|初寡|守寡|刚丧夫|初来|初到"),
}


def character_states(text: str) -> list[str]:
    return [state for state, pattern in _STATE_MARKERS.items() if pattern.search(text)]


AGE_MARKERS = {
    "youth": r"少年|童年|年少|十多岁|十[一二三四五六七八九]岁",
    "middle_aged": r"中年|年过四十|年逾四十",
    "elder": r"老年|暮年|年迈|晚年",
}


_CLOTHES = re.compile(
    r"(?:换上|换回|换成|穿上|改穿|戴上)(?:了)?(?:一[件套身顶条袭]|那[件套身顶条袭])?"
    r"((?:(?:深|浅|藏|纯|雪)?[黑白灰红蓝绿紫黄粉金银]色?)?)(?:的)?"
    r"(西装|西服|晚礼服|礼服|校服|制服|便装|常服|睡衣|婚纱|军装|运动服|正装|风衣|大衣|长裙|旗袍|铠甲|棒球帽)"
)


def outfit_changes(text: str, names: list[str]) -> list[str]:
    """Only an explicit, named change of clothing in narration is an offline cue."""
    changes = []
    for match in _CLOTHES.finditer(text):
        before = text[: match.start()].rstrip()
        if not any(
            name
            and before.endswith(name)
            and not re.search(r"(如果|假如|让|叫|要是|想象|希望|给|帮|为)$", before[: -len(name)])
            for name in names
        ):
            continue
        color, garment = match.groups()
        if not color and garment in ("常服", "便装") and match[0].startswith("换回"):
            changes.append("default")
        else:
            color = color.removesuffix("色") + "色" if color else ""
            changes.append("outfit_" + color + garment.replace("西服", "西装"))
    return changes


def outfit_key(variant: str) -> str:
    if not variant.startswith("outfit_"):
        return variant
    return re.sub("裙子$", "裙", variant.replace("西服", "西装"))


def _infer_character_variants_from_document(
    canonical_name: str,
    aliases: list[str],
    description: str,
    document: SourceDocument,
    existing_variants: list[str],
) -> list[str]:
    out = list(existing_variants)
    names = [canonical_name, *aliases]
    char_paras = [p.text for p in document.paragraphs if any(n and n in p.text for n in names)]
    joined = "\n".join([description, *char_paras])
    ages = [stage for stage, pattern in AGE_MARKERS.items() if re.search(pattern, joined)]
    if len(ages) >= 2:
        out.extend(ages)
    states = character_states(joined)
    if not re.search(r"寡妇|丧夫|守寡|新寡|初寡", joined):
        states = [state for state in states if state != "early_widow"]
    if len(states) >= 2:
        out.extend(states)
    if _CLOTHES.search(joined):
        for segment in document.segments:
            if segment.kind == "narration":
                out.extend(outfit_changes(segment.text, names))
    unique = {}
    for variant in out:
        unique.setdefault(outfit_key(variant), variant)
    return list(unique.values())


_BASELINE_EXPR_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("尖酸", "势利", "得意", "刻薄"), "proud"),
    (("麻木", "凄苦", "悲苦", "木刻", "苦相"), "bitter"),
    (("局促", "颓唐", "迂腐", "穷酸", "羞怯"), "awkward"),
    (("冷峻", "严肃", "威严", "理学", "沉稳", "不苟言笑"), "serious"),
    (("暴躁", "凶狠", "怒"), "angry"),
    (("机敏", "活泼", "欢喜", "热情"), "happy"),
]


def _merge_persona_and_traits(
    group_items: list[RawCharacterCandidate],
    description: str,
) -> tuple[str, list[str], list[str], str]:
    """跨分块聚合角色的 persona、catchphrases、habits 与常驻基线神态 default_expression。"""
    personas: list[str] = []
    catchphrases: list[str] = []
    habits: list[str] = []
    explicit_exprs: list[str] = []

    for item in group_items:
        p_val = (item.persona or "").strip().rstrip("。；; ")
        if p_val and p_val not in personas:
            personas.append(p_val)
        for cp in item.catchphrases:
            cp_clean = (cp or "").strip()[:28]
            if (
                cp_clean
                and not is_near_duplicate_trait(cp_clean, catchphrases)
                and len(catchphrases) < 4
            ):
                catchphrases.append(cp_clean)
        for hb in item.habits:
            hb_clean = (hb or "").strip()[:28]
            if hb_clean and not is_near_duplicate_trait(hb_clean, habits) and len(habits) < 4:
                habits.append(hb_clean)
        expr_val = (item.default_expression or "neutral").strip()
        if expr_val and expr_val != "neutral":
            explicit_exprs.append(expr_val)

    if not personas:
        merged_persona = ""
    elif len(personas) == 1 or len(personas[0]) >= 22:
        merged_persona = personas[0][:45]
    else:
        merged_persona = f"{personas[0]}；{personas[1]}"[:50]

    if explicit_exprs:
        default_expr = explicit_exprs[0]
    else:
        default_expr = "neutral"
        trait_text = f"{merged_persona} {description}"
        for kws, expr_tag in _BASELINE_EXPR_KEYWORDS:
            if any(kw in trait_text for kw in kws):
                default_expr = expr_tag
                break

    return merged_persona, catchphrases, habits, default_expr


def _merge_appearance(
    canonical_name: str,
    description: str,
    persona: str,
    variants: list[str],
    group_items: list[RawCharacterCandidate],
) -> tuple[list[str], dict[AppearanceKey, str], dict[str, str]]:
    # Chapter selection order can differ from the chronology of the manuscript.
    ordered = sorted(group_items, key=lambda c: min(c.mention_paragraphs, default="~"))
    outfits = {v.removeprefix("outfit_") for v in variants if v.startswith("outfit_")}
    outfits.update(
        prompt.strip()
        for item in ordered
        for key, prompt in item.variant_prompts.items()
        if key.startswith("outfit_")
    )

    def costume_specific(text: str) -> bool:
        return any(detail and detail in text for detail in outfits)

    anchors: dict[AppearanceKey, str] = {}
    explicit_vprompts: dict[str, str] = {}
    for item in ordered:
        for key, value in item.appearance_anchors.items():
            if not costume_specific(value):
                anchors.setdefault(key, value)
        for variant, detail in item.variant_prompts.items():
            vid = outfit_key(variant.strip())
            detail = detail.strip()
            if not vid or not detail or (vid == "default" and costume_specific(detail)):
                continue
            prior = explicit_vprompts.get(vid)
            if not prior or (vid != "default" and len(detail) > len(prior)):
                explicit_vprompts[vid] = detail

    base_desc = description.strip() or canonical_name
    if costume_specific(base_desc):
        base_desc = canonical_name
    if costume_specific(persona):
        persona = ""
    tags = portrait_traits(canonical_name, base_desc, *anchors.values(), persona)
    genders = {
        "男": "male",
        "男性": "male",
        "male": "male",
        "女": "female",
        "女性": "female",
        "female": "female",
    }
    explicit = {
        genders[g] for it in group_items if (g := (it.gender or "").strip().lower()) in genders
    }
    if len(explicit) == 1:
        tags = [t for t in tags if t not in ("male", "female")]
        tags.extend(explicit)

    variant_prompts: dict[str, str] = {}
    default_fallback = (
        f"{base_desc}；{persona}" if (persona and persona not in base_desc) else base_desc
    )
    for v in variants:
        if outfit_key(v) in explicit_vprompts:
            variant_prompts[v] = explicit_vprompts[outfit_key(v)]
            continue
        if v == "default":
            variant_prompts[v] = canonical_name if anchors else default_fallback
            continue
        if v.startswith("outfit_"):
            outfit = v.removeprefix("outfit_")
            variant_prompts[v] = f"{canonical_name}，穿戴{outfit}，保持人物五官、发型与体型一致"
            continue
        # 先从归并组内带对应时期前缀的候选中找专属描述
        cand_descs = [
            (
                f"{it.description.strip()}；{it.persona.strip()}"
                if (it.persona.strip() and it.persona.strip() not in it.description.strip())
                else it.description.strip()
            )
            for it in group_items
            if it.description.strip() and (_strip_period(it.name)[1] == v or v in it.variants)
        ]
        if cand_descs:
            variant_prompts[v] = f"{base_desc}（{v}：{cand_descs[0]}）"
        else:
            variant_prompts[v] = f"{base_desc}（状态/时期变体：{v}）"

    return tags, anchors, variant_prompts


def _infer_character_group(
    canonical_name: str,
    aliases: list[str],
    description: str,
    explicit_group: str | None,
) -> str | None:
    if explicit_group and explicit_group.strip():
        return explicit_group.strip()
    names = [canonical_name, *aliases]
    combined = " ".join([*names, description])
    # 1. 敌对/反派阵营识别
    if any(
        kw in combined for kw in ("刺客", "死士", "杀手", "山贼", "敌", "劫", "追兵", "黑衣死士")
    ):
        return "enemy"
    # 2. 主家/主角家庭或同伴阵营识别（通用亲属称谓与主方关键词）
    if any(n in ("我", "母亲", "父亲") for n in names) or any(
        kw in description
        for kw in ("叙述者", "我的母亲", "我的父亲", "我的侄儿", "本家", "主家", "我方", "同伴")
    ):
        return "host"
    return None


def _register_narrator(document, config, raw_entities, characters, registry) -> None:

    # 1. 检测第一人称叙述者“我”（排除“自我/忘我/我国/我军”等合成词）
    _compound_wo_re = re.compile(
        r"(?:自我|忘我|大我|小我|故我|无我|你死我活|我[军国方校院司局]|敌我)"
    )
    prose = [seg.text for seg in document.segments if seg.kind == "narration"]
    reported = re.compile(r"(?:说|喊|写|问)道?[，：:][^。！？]*")
    narrator_hits = sum("我" in _compound_wo_re.sub("", reported.sub("", t)) for t in prose)
    narrators = [c for c in raw_entities.characters if c.name == "我"]
    # 长篇中的零星引语、信件和模型猜测不足以确定叙事视角。
    if narrator_hits >= max(config.first_person_threshold, (len(prose) + 49) // 50, 1):
        profile = max((c.description for c in narrators), key=len, default="")
        variants = list(dict.fromkeys(["default", *(v for c in narrators for v in c.variants)]))
        tags, anchors, prompts = _merge_appearance("我", profile, "", variants, narrators)
        characters.append(
            EntityCharacter(
                id="char_narrator_self",
                display_name="我",
                aliases=["我"],
                description="第一人称亲历主角与叙述者",
                appearance_anchors=anchors,
                variant_prompts=prompts,
                style_tags=tags,
                default_expression="neutral",
                expressions=[
                    "neutral",
                    "sad",
                    "thinking",
                    "surprised",
                    "awkward",
                    "gloomy",
                    "bitter",
                    "doubt",
                    "happy",
                    "serious",
                ],
                variants=variants,
                first_named_paragraph=None,
                first_named_segment_id=None,
                group="host",
                name_color="#5B7083",
                is_narrator=True,
                mention_count=max(narrator_hits, 1),
            )
        )
        registry["我"] = "char_narrator_self"


def _register_fallback_characters(
    raw_entities, existing_registry, visible_text, characters, registry, redirects, unison_labels
) -> None:
    plural_names = {
        name
        for candidate in raw_entities.characters
        for name in (candidate.name, *candidate.aliases)
        if name.endswith("们")
    }
    plural_names.update(n for n in (existing_registry or {}) if n.endswith("们"))
    crowd_aliases = sorted(
        a
        for a in (CROWD_SUBJECTS | plural_names | unison_labels) - PRONOUN_STOPWORDS
        if a in visible_text
    )
    active_ids = {c.id for c in characters} | {"char_crowd", "char_unknown"}
    for name in crowd_aliases:
        previous = registry.get(name)
        if previous and previous not in active_ids:
            redirects[previous] = "char_crowd"
        registry[name] = "char_crowd"
    characters.append(
        EntityCharacter(
            id="char_crowd",
            display_name="众人",
            aliases=crowd_aliases,
            description="群体或围观众人",
            name_color="#888888",
            is_narrator=False,
        )
    )
    characters.append(unknown_speaker())


def unknown_speaker() -> EntityCharacter:
    return EntityCharacter(
        id="char_unknown",
        display_name="？？？",
        aliases=[],
        description="未识别或未指明身份的说话人",
        name_color="#666666",
        is_narrator=False,
    )
