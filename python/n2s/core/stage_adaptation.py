"""舞台精简、舞台凝练与原著全文的阅读模式及原文恢复。

本模块属于 ``n2s.core`` 纯函数层，不依赖 ``n2s.ingest`` 或任何 LLM / 外部网络库：
1. 在 ``stage_condensed`` 模式下，自动识别已被舞台动作、表情、语气和名牌完整表达的
   冗余说话引语与简单姿态过渡句（如“赵活对夏侯兰说：”“沈青崖按住剑柄低声道：”“祥林嫂忽然低声问。”），
   将其消化为静默舞台动作拍（不弹多余旁白框），并把原文完整锚定到相邻对白块的
   ``n2s.verbatim_lead`` / ``n2s.verbatim_tail`` 扩展字段；
2. 对前有实质叙事动作、末尾挂着冗余说话尾巴的复合叙述句
   （如“店小二端着热茶走近大堂，陪着笑脸对二人说道：”），
   自动裁去末尾冗余引语尾巴并收束句号，标为 ``presentation="condensed"``
   且在 ``n2s.verbatim_text`` 中保留逐字原文；
3. 提供 ``reconstruct_verbatim_text`` 供播放器与回看无损还原 100% 原著全文。
"""

import re
from collections.abc import Iterable
from typing import Any, Literal, get_args

from n2s.core.sentences import sentence_spans

AdaptationMode = Literal["stage_condensed", "faithful", "stage_brief"]
ADAPTATION_MODES = get_args(AdaptationMode)


def grounded_summary(source: str, excerpts: list[str] | str) -> bool:
    if isinstance(excerpts, str):
        excerpts = [excerpts[a:b] for a, b in sentence_spans(excerpts)]
    size = sum(map(len, excerpts))
    if not (0 < size <= 96 and size < len(source)):
        return False
    # Consume the iterator once so reordering or repeating an excerpt needs evidence.
    sentences = (source[a:b] for a, b in sentence_spans(source))
    return all(part.strip() and part in sentences for part in excerpts)


_BASE_SPEECH_VERBS: tuple[str, ...] = (
    "说",
    "道",
    "问",
    "答",
    "喊",
    "叫",
    "骂",
    "嚷",
    "叹",
    "笑",
    "吩咐",
    "嘱咐",
    "告诉",
    "说道",
    "问道",
    "答道",
    "喊道",
    "叫道",
    "骂道",
    "嚷道",
    "笑道",
    "叹道",
    "低声道",
    "回答",
    "大叫",
    "嘟囔",
    "嚷着",
    "喊着",
    "说着",
    "说著",
    "絮絮",
    "唠叨",
    "埋怨",
    "抱怨",
    "应和道",
    "惊叫",
    "独语",
    "开口说道",
    "低声说道",
    "轻声说道",
    "冷冷说道",
    "不耐烦地说道",
    "冷笑道",
    "苦笑道",
    "微笑道",
    "赔笑道",
    "陪笑道",
    "怒喝道",
    "厉声道",
    "沉声道",
    "轻声道",
    "柔声道",
    "喃喃道",
    "追问道",
    "反问道",
    "接口道",
    "接话道",
    "插嘴道",
    "冷冷道",
    "淡淡道",
    "缓缓道",
    "急忙道",
    "连声道",
    "叹息道",
    "哽咽道",
    "回答道",
    "高声道",
    "大声道",
    "喝道",
    "叱道",
    "斥道",
    "忙道",
    "开口道",
    "发问",
    "追问",
    "反问",
    "答话",
    "接话",
)

_BLOCKED_WORDS: tuple[str, ...] = (
    "不必说",
    "说不定",
    "说不清",
    "说不出",
    "知道",
    "难道",
    "道理",
    "道路",
    "道士",
    "道歉",
    "味道",
    "街道",
    "一道",
    "说明",
    "听说",
    "小说",
    "据说",
    "问题",
    "学问",
    "笑话",
    "可笑",
    "好笑",
    "笑声",
    "笑容",
    "笑影",
    "笑貌",
    "叫做",
    "名叫",
    "叫伊",
    "答应",
    "叹息",
    "说话",
    "说是",
    "道人",
    "口道",
    "说过",
    "道是",
)

_PRONOUNS: tuple[str, ...] = (
    "我们",
    "你们",
    "他们",
    "她们",
    "它们",
    "大家",
    "众人",
    "别人",
    "旁人",
    "有的",
    "有人",
    "咱们",
    "人们",
    "一个",
    "二人",
    "两人",
    "我",
    "你",
    "他",
    "她",
    "伊",
)

_CLAUSE_LEADING: tuple[str, ...] = (
    "好一会",
    "但是",
    "可是",
    "然而",
    "于是",
    "所以",
    "而且",
    "后来",
    "这时",
    "此时",
    "接着",
    "随后",
    "接著",
    "一面",
    "一边",
    "忽然",
    "突然",
    "立刻",
    "渐渐",
    "仿佛",
    "似乎",
    "好像",
    "之后",
    "此后",
    "便",
    "就",
    "又",
    "也",
    "但",
    "可",
    "而",
    "却",
    "还",
    "才",
    "只",
)

_STAGE_GESTURE_TOKENS: tuple[str, ...] = (
    "陪着笑脸",
    "赔着笑脸",
    "不耐烦地",
    "沙哑着声音",
    "压低声音",
    "叹了口气",
    "叹息一声",
    "长叹一声",
    "点了点头",
    "摇了摇头",
    "皱了皱眉",
    "脸色一沉",
    "脸色微变",
    "脸色铁青",
    "神色一凛",
    "面露难色",
    "按住剑柄",
    "握紧拳头",
    "一拍桌子",
    "拍了拍桌子",
    "冷笑一声",
    "苦笑一声",
    "轻笑一声",
    "冷冷地",
    "淡淡地",
    "低声地",
    "轻声地",
    "大声地",
    "高声地",
    "缓缓地",
    "慢慢地",
    "猛地",
    "蓦地",
    "连忙",
    "急忙",
    "不由得",
    "不禁",
    "随即",
    "当即",
    "顿时",
    "微微",
    "轻轻",
    "暗暗",
    "看着",
    "望着",
    "盯着",
    "瞧着",
    "瞥了",
    "转向",
    "转身",
    "回首",
    "回头",
    "扭头",
    "抬眼",
    "抬头",
    "低头",
    "垂眸",
    "上前",
    "走近",
    "退后",
    "后退",
    "半步",
    "一步",
    "对着",
    "朝着",
    "向着",
    "冲着",
    "笑了笑",
    "笑着",
    "冷笑",
    "微笑",
    "苦笑",
    "赔笑",
    "陪笑",
    "一笑",
    "叹气",
    "叹息",
    "皱眉",
    "凝眉",
    "蹙眉",
    "挑眉",
    "点头",
    "颔首",
    "摇头",
    "拱手",
    "抱拳",
    "摆手",
    "挥手",
    "拍桌",
    "低声",
    "轻声",
    "大声",
    "高声",
    "沉声",
    "厉声",
    "柔声",
    "颤声",
    "冷冷",
    "淡淡",
    "死死",
    "紧紧",
    "一眼",
    "一声",
    "一下",
)

_QUOTE_CHARS = frozenset('“”「」『』‘’"')
_SENTENCE_END_INTERNAL = re.compile(r"[。！？!?；;]")
_PUNCT_STRIP_RE = re.compile(r"[\s，。！？；：、,.!?;:…—（）()]+")
_NEGATION_CHARS = frozenset("不没未别莫非")
_HANZI_NAME_RE = re.compile(r"^[\u4e00-\u9fff]{2,3}$")
_DANGLING_RECIPIENT_RE = re.compile(r"(?:对|向|朝|冲|跟|同|与|和)[\u4e00-\u9fff]{1,5}$")

_ALL_SPEECH_VERBS: tuple[str, ...] = tuple(sorted(set(_BASE_SPEECH_VERBS), key=len, reverse=True))
_SPEECH_TAIL_RE = re.compile(
    r"(?P<verb>" + "|".join(re.escape(v) for v in _ALL_SPEECH_VERBS) + r")[：:，,。！？；;\s]*$"
)
_INLINE_SPEECH_SUFFIX_RE = re.compile(
    r"(?:笑着|低声|轻声|高声|大声|沉声|冷冷地|淡淡地)?(?:"
    + "|".join(re.escape(v) for v in _ALL_SPEECH_VERBS)
    + r")[：:]\s*$"
)
_DIRECT_ADDRESSED_SPEECH_RE = re.compile(
    r"^[\u4e00-\u9fff]{1,4}(?:对|向|朝|冲|跟|同|与)[\u4e00-\u9fff]{1,4}"
    r"(?:低声|轻声|高声|大声|沉声|笑着|冷冷地|淡淡地)?"
    r"(?:" + "|".join(re.escape(v) for v in _ALL_SPEECH_VERBS) + r")[：:，,。！？\s]*$"
)


def normalize_adaptation_mode(value: str | None) -> AdaptationMode:
    return value if value in ADAPTATION_MODES else "stage_condensed"


def can_absorb_attribution(speaker: str | None, confidence: float | None) -> bool:
    return speaker not in (None, "char_unknown") and confidence is not None and confidence >= 0.80


def _has_affirmative_speech_tail(text: str) -> re.Match[str] | None:
    clean = text.strip()
    if not clean:
        return None
    m = _SPEECH_TAIL_RE.search(clean)
    if m is None:
        return None
    v_start, v_end = m.span("verb")
    for bw in _BLOCKED_WORDS:
        idx = clean.find(bw)
        while idx != -1:
            if idx < v_end and v_start < idx + len(bw):
                return None
            idx = clean.find(bw, idx + 1)
    if any(ch in _NEGATION_CHARS for ch in clean[max(0, v_start - 2) : v_start]):
        return None
    return m


def _strip_stage_tokens(text: str, known_names: Iterable[str]) -> tuple[str, str]:
    """返回 ``(去除全部人名/代词/姿态/说话动词后的残余文本, 仅去人名/代词后的动作核)``。"""
    names = sorted({n.strip() for n in known_names if n and n.strip()}, key=len, reverse=True)

    core = text
    for token in (*names, *_PRONOUNS, *_CLAUSE_LEADING):
        core = core.replace(token, "")
    action_kernel = _PUNCT_STRIP_RE.sub("", core)

    rem = core
    for token in (*_STAGE_GESTURE_TOKENS, *_ALL_SPEECH_VERBS):
        rem = rem.replace(token, "")
    for particle in ("对", "向", "朝", "冲", "跟", "同", "与", "和", "地", "着", "了", "的"):
        rem = rem.replace(particle, "")
    residue = _PUNCT_STRIP_RE.sub("", rem)
    return residue, action_kernel


def _is_pure_speaker_residue(clean: str, residue: str) -> bool:
    if len(residue) <= 2:
        return True
    # 离线未抽取到实体表的主语人名（2~3 字位于句首，如“沈青崖按住剑柄低声道：”）
    return bool(_HANZI_NAME_RE.match(residue) and clean.lstrip("，, ").startswith(residue))


def adapt_pre_quote_narration(
    text: str,
    known_names: Iterable[str] = (),
) -> tuple[Literal["absorb", "condense", "keep"], str]:
    """分析紧邻同段对白前的叙述文本，决定 ``absorb`` / ``condense`` / ``keep``。"""
    clean = text.strip()
    if not clean or any(q in clean for q in _QUOTE_CHARS):
        return "keep", text
    tail_match = _has_affirmative_speech_tail(clean)
    if tail_match is None:
        return "keep", text

    # 1. 单句且仅含说话人/受话人 + 已被舞台化的神态微动作 + 说话动词 -> 整句静默吸收
    body_without_end = clean[:-1]
    is_single_sentence = _SENTENCE_END_INTERNAL.search(body_without_end) is None
    if is_single_sentence and len(clean) <= 32:
        if _DIRECT_ADDRESSED_SPEECH_RE.match(clean):
            return "absorb", ""
        residue, _ = _strip_stage_tokens(clean, known_names)
        if _is_pure_speaker_residue(clean, residue):
            return "absorb", ""

    # 2. 多分句末尾挂着纯说话引导分句（如“店小二端着热茶走近，陪笑说道：”）-> 裁去引语分句
    last_comma = max(clean.rfind("，"), clean.rfind(","))
    if last_comma >= 4:
        prefix = clean[:last_comma].strip()
        last_clause = clean[last_comma + 1 :].strip()
        if (
            last_clause
            and len(last_clause) <= 20
            and _has_affirmative_speech_tail(last_clause) is not None
        ):
            clause_residue, _ = _strip_stage_tokens(last_clause, known_names)
            _, prefix_kernel = _strip_stage_tokens(prefix, known_names)
            trimmed = prefix.rstrip("，,；;：:。 ")
            if (
                _is_pure_speaker_residue(last_clause, clause_residue)
                and len(prefix_kernel) >= 2
                and trimmed
                and not _DANGLING_RECIPIENT_RE.search(trimmed)
            ):
                end_punct = "。" if trimmed[-1] not in "。！？!?" else ""
                return "condense", f"{trimmed}{end_punct}"

    # 3. 无逗号粘连动作+说话后缀（如“店小二端着热茶走近笑道：”）-> 保留实质动作，裁掉末尾“笑道：”
    if is_single_sentence and clean.endswith(("：", ":")):
        suffix_m = _INLINE_SPEECH_SUFFIX_RE.search(clean)
        if suffix_m is not None and suffix_m.start() >= 4:
            prefix = clean[: suffix_m.start()].strip()
            prefix_residue, prefix_kernel = _strip_stage_tokens(prefix, known_names)
            trimmed = prefix.rstrip("，,；;：:。 ")
            if (
                len(prefix_kernel) >= 3
                and len(prefix_residue) >= 2
                and trimmed
                and not _DANGLING_RECIPIENT_RE.search(trimmed)
            ):
                return "condense", f"{trimmed}。"

    return "keep", text


def trim_suggested_tail(text: str, tail: str, names: Iterable[str]) -> str | None:
    if not tail or not text.endswith(tail) or len(tail) > 32:
        return None
    prefix = text.removesuffix(tail).rstrip()
    if not prefix.endswith(("。", "！", "？", "；")):
        return None
    if adapt_pre_quote_narration(tail, names)[0] != "absorb":
        return None
    return prefix.removesuffix("；") + ("。" if prefix.endswith("；") else "")


def is_pure_post_quote_attribution(
    text: str,
    known_names: Iterable[str] = (),
    *,
    speaker_name: str = "",
    quote: str = "",
) -> bool:
    """判断紧随同段对白之后的短叙述句是否为纯说话归属尾巴（如“祥林嫂忽然低声问。”）。"""
    clean = text.strip()
    if not clean or len(clean) > 22 or any(q in clean for q in _QUOTE_CHARS):
        return False
    if clean.endswith(("：", ":")):
        return False
    if _SENTENCE_END_INTERNAL.search(clean[:-1]) is not None:
        return False
    if _has_affirmative_speech_tail(clean) is None:
        return False
    # 短答本身能体现“简洁”，称呼仍须与画面名牌一致。
    brief = re.fullmatch(r"(.+?)简(?:短|洁|捷)[的地]?(?:说|答|回答|说道)。?", clean)
    if brief:
        return (
            bool(speaker_name)
            and brief[1] in (speaker_name, "这" + speaker_name, "那" + speaker_name)
            and 0 < len(quote.strip(" “”‘’「」『』")) <= 12
        )
    if _DIRECT_ADDRESSED_SPEECH_RE.match(clean):
        return True
    residue, _ = _strip_stage_tokens(clean, known_names)
    return _is_pure_speaker_residue(clean, residue)


def reconstruct_verbatim_text(block_or_dict: Any, *, include_gap: bool = True) -> str:
    """从单个组装后的块（Pydantic 模型或 JSON 字典）无损还原包含前置/后置引语的 100% 原著文本。"""
    if isinstance(block_or_dict, dict):
        text = str(block_or_dict.get("text") or "")
        ext = block_or_dict.get("extensions")
    else:
        text = str(getattr(block_or_dict, "text", "") or "")
        ext = getattr(block_or_dict, "extensions", None)
    if not isinstance(ext, dict):
        return text
    gap = str(ext.get("n2s.verbatim_gap") or "") if include_gap else ""
    lead = str(ext.get("n2s.verbatim_lead") or "")
    body = str(ext.get("n2s.verbatim_text") or text)
    tail = str(ext.get("n2s.verbatim_tail") or "")
    return f"{gap}{lead}{body}{tail}"


def reading_text(block: Any, mode: AdaptationMode) -> str:
    """Display a line without turning paragraph separators into extra rows on a page."""
    if mode == "faithful":
        return reconstruct_verbatim_text(block, include_gap=False)
    if block.type == "narration":
        brief = block.extensions.get("n2s.brief")
        if mode == "stage_brief" and isinstance(brief, dict) and isinstance(brief.get("text"), str):
            return brief["text"]
        condensed = block.extensions.get("n2s.condensed_text")
        if isinstance(condensed, str):
            return condensed
    return block.text
