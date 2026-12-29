"""Deterministic scene direction from source text and action cues."""

import hashlib
import re
from itertools import pairwise

from n2s.core.models_internal import (
    DirectedBeat,
    DirectedEffectIntent,
    DirectedItemPopupIntent,
    DirectedMusicCue,
    DirectedSfxIntent,
    SceneDirection,
    ScenePlan,
    Segment,
    SegmentAnnotation,
    performance_sentences,
)
from n2s.core.story_brief import UNCERTAIN_NARRATION
from n2s.core.vocab import Vocab
from n2s.ingest.config import THOUGHT_VERBS

MOOD_TO_BGM: dict[str, str] = {
    "calm": "calm_slow",
    "warm": "warm_slow",
    "melancholy": "melancholy_slow",
    "tense": "tense_mid",
    "fearful": "danger_fast",
    "joyful": "joyful_mid",
    "mysterious": "mysterious_slow",
    "solemn": "solemn_slow",
    "comic": "comic_mid",
    "despair": "melancholy_slow",
}


_SOUND = re.compile(
    r"(?P<coin_drop>(?:排出|丢下|扔下|撒下|掷出|拍下|放下).{0,6}(?:文大钱|银子|铜钱|硬币)"
    r"|(?:铜钱|硬币|银子).{0,5}(?:落地|掉在|叮当|洒落))"
    r"|(?P<door_knock>敲(?:了[一两三几]下|了敲|响了?)?[木房院]?门|叩门)"
    r"|(?P<doorbell>门铃响|按响了?门铃)"
    r"|(?P<car_door_open>(?:推开|拉开|打开)了?车门)"
    r"|(?P<car_door_close>关上了?车门|车门关上)"
    r"|(?P<door_open>(?:推|拉|打)开了?.{0,3}门|推门|开门|门开了)"
    r"|(?P<door_slam>摔门|猛地关上了?门)"
    r"|(?P<door_close>关(?:上了?|了)?[木房院]?门|门关上了)"
    r"|(?P<window_open>(?:推|拉|打)开了?[木纱]?窗)"
    r"|(?P<window_close>关上了?[木纱]?窗)"
    r"|(?P<footsteps>脚步声|(?:响起|传来).{0,5}脚步|脚步.{0,3}(?:逼近|远去|传来))"
    r"|(?P<sweep>扫帚.{0,4}扫过|扫地声|挥动扫帚)"
    r"|(?P<chair_scrape>拖开了?椅子|椅子.{0,4}擦过地面)"
    r"|(?P<cup_place>(?:放下|搁下|扣下|碰了碰|轻碰).{0,6}[杯碗盏]"
    r"|(?:把|将).{0,6}[杯碗盏].{0,6}(?:搁|放|磕|碰)(?:在|下|到|回)"
    r"|[杯碗盏](?:沿|底|口)?(?:相碰|磕在|碰在))"
    r"|(?P<bowl_break>[碗杯盏].{0,6}(?:摔碎|砸碎|碎裂|粉碎|摔破)|摔碎了?.{0,3}[碗杯盏])"
    r"|(?P<glass_break>玻璃.{0,5}(?:碎裂|破碎|炸裂|碎了)|打碎了?玻璃)"
    r"|(?P<table_slam>拍(?:了下|了拍|了)?桌|一掌拍在桌|拍案而起)"
    r"|(?P<book_close>合上了?.{0,3}书)"
    r"|(?P<book_flip>翻了?一页|翻动书页|翻书声|翻开了?.{0,3}书)"
    r"|(?P<pour_water>倒了?.{0,3}[杯碗盏](?:茶|水|酒)|斟满了?.{0,3}[茶酒])"
    r"|(?P<sword_draw>拔(?:出|出一把|出长|出腰间的)?[剑刀]|[剑刀]出鞘)"
    r"|(?P<sword_sheathe>还剑入鞘|[剑刀]入鞘|收[剑刀]回鞘)"
    r"|(?P<sword_swing>挥[剑刀]|[剑刀].{0,2}(?:横扫|劈下|斩下|划过)|一[刀剑](?:斩|劈|刺)"
    r"|(?:向前|反手|迎面|当头)(?:劈|斩)(?:下|去|来))"
    r"|(?P<sword_clash>金铁交鸣|(?:两剑|双剑|刀剑|双刀|兵刃|兵器|剑刃).{0,3}"
    r"(?:相交|相撞|相碰|交击|碰撞)"
    r"|[刀剑].{0,3}(?:架住|格开|挡住).{0,4}[刀剑])"
    r"|(?P<whoosh>破空声|呼啸而过)"
    r"|(?P<arrow_shot>箭矢?离弦|弓弦一响|箭矢?破空)"
    r"|(?P<slap>(?:扇|打|抽).{0,5}(?:耳光|巴掌))"
    r"|(?P<punch>一拳(?:打|砸|击|捶|轰|落)在|一拳(?:击中|打中|砸中)|挨了一拳)"
    r"|(?P<kick>一脚(?:踹|踢)(?:中|在|倒|飞)|重重踹在)"
    r"|(?P<heavy_fall>(?:重重|轰然|砰然).{0,4}(?:倒地|倒下|落地|摔在|跌在)|摔倒在地|摔落在地)"
    r"|(?P<gunshot>枪响|枪声响起|开了一枪|扣动了?扳机)"
    r"|(?P<shell_drop>弹壳.{0,3}落地)|(?P<gun_cock>子弹上膛|拉动枪栓)"
    r"|(?P<explosion>轰然爆炸|爆炸声响起|炸弹爆炸)"
    r"|(?P<phone_ring>电话铃响|手机铃声响起)|(?P<notification>消息提示音)"
    r"|(?P<camera_flash>按下了?快门|快门声响起)|(?P<keyboard>敲击键盘|键盘声)"
    r"|(?P<heartbeat>心跳如鼓|心脏猛地一跳)|(?P<cough>咳嗽了几声|咳嗽声)"
    r"|(?P<thunder>雷声(?:响起|滚滚|轰鸣)|一声惊雷|响起.{0,4}雷声)"
    r"|(?P<crowd_laugh>哄笑)|(?P<applause>掌声响起|响起.{0,4}掌声)"
    r"|(?P<sigh>叹息|叹道|叹了口气|叹了一口气)"
)
_UNHEARD = re.compile(
    r"没|并未|未曾|不肯|不敢|若是|如果|假如|记得|想起|仿佛|好像|犹如|宛如|正要|准备|打算|想要"
)


_MUSIC_ENDS = re.compile(
    r"^\s*(?:乐声|音乐|琴声|笛声|歌声)(?:突然|忽然|渐渐|终于|也|随之)?"
    r"(?:戛然而止|停了下来|停了|消失了|止歇了)"
)


_ITEM_REVEAL_VERB_RE = re.compile(
    r"(?:掏出|取出|摸出|抽出|递过|递给|塞进|摊开|展开|翻开|举起|亮出|拍在|放在桌上|排开|排出|捧出|捧着|拾起|捡起|握紧|盯着手中|呈上)"
)


_ITEM_NEGATION_RE = re.compile(r"(?:还没|没有|并未|未曾|不肯|不敢|若是|如果|假如)")


_BOOK_PROP_RE = re.compile(r"《([^》\n]{2,12})》")


_RELIC_PROP_RE = re.compile(
    r"((?:半块|染血的?|残破的?|古旧的?|青铜|羊脂|烫金|九文)?(?:玉佩|玉玦|断剑残片|断剑|残卷|密信|血书|账册|令牌|腰牌|虎符|铜钥匙|钥匙|银票|怀表|手札|锦囊|发簪|木匣|印信|文大钱|长命锁))"
)


_CLIMAX_LEXICAL_RE = re.compile(
    r"(?:拔剑|剑光|寒光|破门|鲜血|血泊|闪电|雷电|跪倒|怒喝|绝望|真相|枪响|崩塌|决裂|一刀|碎裂|嘶吼)"
)


def _slug_prop_id(label: str) -> str:
    clean = label.strip().strip("《》“”「」")
    digest = hashlib.sha1(clean.encode("utf-8")).hexdigest()[:8]
    return f"prop_{digest}"


def _extract_segment_item_popup(seg: Segment) -> DirectedItemPopupIntent | None:
    for clause in re.split(r"[。！？!?；;\n]", seg.text):
        if not clause or not _ITEM_REVEAL_VERB_RE.search(clause):
            continue
        if _ITEM_NEGATION_RE.search(clause):
            continue
        book_m = _BOOK_PROP_RE.search(clause)
        if book_m is not None:
            title = book_m.group(1).strip()
            label = f"《{title}》"
            return DirectedItemPopupIntent(
                at_segment=seg.id,
                item_id=_slug_prop_id(title),
                label=label,
                description=clause.strip()[:48],
                prompt_hint=f"特写信物：{label}，{clause.strip()[:36]}",
            )
        relic_m = _RELIC_PROP_RE.search(clause)
        if relic_m is not None:
            raw_label = relic_m.group(1).strip()
            if raw_label == "文大钱" and "九文大钱" in clause:
                raw_label = "九文大钱"
            return DirectedItemPopupIntent(
                at_segment=seg.id,
                item_id=_slug_prop_id(raw_label),
                label=raw_label,
                description=clause.strip()[:48],
                prompt_hint=f"特写器物：{raw_label}，{clause.strip()[:36]}",
            )
    return None


def _score_climax_segment(
    plan: ScenePlan,
    seg: Segment,
    ann: SegmentAnnotation | None,
    has_instant_fx: bool,
    *,
    opening: bool,
    accented: bool,
    nominated: bool,
) -> float | None:
    score = 2.5 if has_instant_fx else 0.0
    if ann is not None:
        if ann.delivery in ("shout", "roar"):
            score += 3.0
        elif ann.delivery in ("tremble", "sob"):
            score += 2.0
        if ann.action in ("fall", "rush_in", "flee"):
            score += 2.5
        elif ann.action == "tremble":
            score += 1.5
    # A nomination, mood or punctuation alone cannot turn the opening or ordinary speech into a CG.
    if opening or seg.kind == "quote" or (ann and ann.block_type == "dialogue"):
        if score < 2 and not accented and not (ann and ann.action_intensity == "strong"):
            return None
    if any(m in ("tense", "fearful", "despair", "solemn") for m in plan.mood):
        score += 1.5
    if ann is not None:
        if ann.expression in ("angry", "hurt", "afraid", "surprised"):
            score += 1.5
        elif ann.expression in ("sad", "proud", "bitter"):
            score += 1.0
    if nominated:
        return score + 5
    if _CLIMAX_LEXICAL_RE.search(seg.text):
        score += 2.0
    if "！" in seg.text or "!" in seg.text:
        score += 0.8
    return score if score >= 5 else None


def _rule_direct_scene(
    plan: ScenePlan,
    scene_segments: list[Segment],
    ann_by_seg: dict[str, SegmentAnnotation],
    vocab: Vocab,
    cue_map: dict[str, str],
) -> SceneDirection:
    primary_mood = plan.mood[0] if plan.mood else "calm"
    music_tag = MOOD_TO_BGM.get(primary_mood, "calm_slow")

    sfx_list: list[DirectedSfxIntent] = []
    effects_list: list[DirectedEffectIntent] = []
    beats: list[DirectedBeat] = []
    music_cues: list[DirectedMusicCue] = []
    item_popups: list[DirectedItemPopupIntent] = []
    visual = re.compile("|".join(map(re.escape, cue_map))) if cue_map else None

    # The following narration identifies the person reacting to this line. Stay on
    # that listener during the line; leave their actual movement on its original cue.
    for spoken, following in pairwise(scene_segments):
        line = ann_by_seg.get(spoken.id)
        reaction = ann_by_seg.get(following.id)
        if (
            line
            and line.block_type == "dialogue"
            and line.target
            and line.target != line.speaker
            and reaction
            and reaction.block_type == "narration"
            and reaction.actor == line.target
            and reaction.presence == "on_stage"
            and (reaction.action != "none" or reaction.expression not in (None, "neutral"))
            and not (
                line.needs_review or reaction.needs_review or line.condition or reaction.condition
            )
        ):
            beats.append(DirectedBeat(at_segment=spoken.id, kind="listener"))

    for seg in scene_segments:
        ann = ann_by_seg.get(seg.id)
        sentences = performance_sentences(seg, ann)
        if seg.kind == "narration" and not music_cues:
            for idx, sentence in enumerate(sentences):
                if _MUSIC_ENDS.search(sentence.text):
                    music_cues.append(
                        DirectedMusicCue(at_segment=seg.id, at_sentence=idx, action="stop")
                    )
                    break
        match = None
        if seg.kind == "narration" and (ann is None or ann.block_type == "narration"):
            for idx, line in enumerate(sentences or [seg]):
                offset = 0
                for clause in re.split(r"[，,。！？；;：:\n]", line.text):
                    if not match and visual and (cue := visual.search(clause)):
                        if not _UNHEARD.search(clause[: cue.end()]) and "想象" not in clause:
                            match = (cue_map[cue.group()], idx)
                    for sound in _SOUND.finditer(clause):
                        prefix = line.text[: offset + sound.end()]
                        if (
                            not sound.lastgroup
                            or _UNHEARD.search(prefix)
                            or UNCERTAIN_NARRATION.search(prefix)
                            or any(verb in prefix for verb in THOUGHT_VERBS)
                        ):
                            continue
                        sfx_list.append(
                            DirectedSfxIntent(
                                tag=sound.lastgroup, at_segment=seg.id, at_sentence=idx
                            )
                        )
                    offset += len(clause) + 1

            if prop_intent := _extract_segment_item_popup(seg):
                item_popups.append(prop_intent)

        if match:
            name, at_sentence = match
            persistent = vocab.effects[name].kind == "persistent"
            effects_list.append(
                DirectedEffectIntent(
                    effect=name,
                    action="start" if persistent else "trigger",
                    at_segment=seg.id,
                    at_sentence=at_sentence,
                    confidence=0.82,
                )
            )

    return SceneDirection(
        scene_key=plan.scene_key,
        prompt_hint=f"{plan.title}（{plan.time_of_day}/{plan.weather}）"[:60],
        music_tag=music_tag,
        music_cues=music_cues,
        beats=beats,
        sfx=sfx_list,
        effects=effects_list,
        item_popups=item_popups,
    )
