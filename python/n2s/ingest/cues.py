"""说话线索抽取（FR-ING-6，设计文档 6.3 节“说话线索抽取”）。

只做确定性的**说话动词定位 + 已知角色名/代词匹配**，不做无词表人名盲猜；
最终说话人由 S4 结合上下文决定，线索用于 Prompt 提示与 S4 置信度交叉验证。

**动词归属。** 对每个引号片段，只看同一段落里紧挨着它的叙述片段：

- 引号后的叙述，第一句里的说话动词 → 前一个引号的 ``post`` 线索（``“……”母亲说。``）；
- 引号前的叙述，最后一句里的说话动词 → 后一个引号的 ``pre`` 线索（``母亲说：“……”``）；
- 叙述夹在两个引号之间、且中间没有句末标点时，动词只属于一处：

  - 前一个引号以逗号等非句末标点收尾（``“你好，”他笑道，“好久不见。”``），说明是一句话
    被叙述打断，动词对前一个引号记 ``post``，对后一个引号记 ``inner``；
  - 否则动词引出的是后一个引号（``“……！”掌柜说：“哦！”``），只对后一个引号记 ``pre``。

动词需在引号附近 ``window_chars`` 个字符内。以下匹配会被排除：落在“知道”“笑声”等非说话词
内部；前两个字符里有否定词（“不回答”“没有说”“不再问”）；后面紧跟“的”构成定语
（“问他的人”“说的话”）。

**候选说话人。** 从动词所在小句开始，在同一句内逐个小句向前找（最多回看
``mention_lookback_chars`` 个字符），先去掉小句开头的连词和副词（“但”“于是”“一面”等）：

1. 小句开头是已知名字（调用方传入的 ``known_names``）→ ``known_name``；
2. 小句开头是代词或泛指词（他、她们、大家、有的……）→ ``pronoun``；
3. 同一句内、动词之前出现过的已知名字（取离动词最近的一个，
   覆盖“某人转过身来……争辩道”）→ ``known_name``。

找不到就给 ``None``（仅记录说话动词位置）。
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from n2s.core.models_internal import AttributionCue, CueType, MentionSource, Segment, SourceDocument
from n2s.ingest.config import DEFAULT_CLAUSE_LEADING, DEFAULT_SPEECH_VERBS, THOUGHT_VERBS, CueConfig
from n2s.ingest.reporting import (
    collective_report,
    directive_prefix,
    explicit_unison,
    reporting_base,
    reporting_modifier,
)

# 小句分隔：标点和空白。候选说话人不会跨越这些字符。
_CLAUSE_BREAK = re.compile(r"[\s，。！？；：、,.!?;:…—（）()《》〈〉“”「」『』‘’\"]")
# 句子分隔：动词和候选说话人都不会跨句查找。
_SENTENCE_BREAK = re.compile(r"[。！？!?；;]")
# 引号内这些字符结尾（闭引号前），表示一句话还没说完，被叙述打断。
_OPEN_ENDINGS = frozenset("，,、：:—…")
_LISTENER_RE = re.compile(
    r"不回答|没有回答|不答|未答|不理|不语|没有说|听了|听罢|闻言|听见|闻声|"
    r"未曾开口|没有出声"
)
_RESPONSE_RE = re.compile(r"争辩|反驳|反问|抗议|回答|答道|接话|插嘴|打断")
# A manner phrase may follow the listener, but coordination and possessives
# introduce a different noun phrase and must never be swallowed.
LISTENER_MODIFIER = (
    r"(?:又|再|才|便|还|就)?(?:[轻低高小大]声|仔细|认真|反复|郑重|悄悄|缓缓|"
    r"(?:(?![的与和跟对向给把被让叫])[一-龥]){1,5}地)?"
)
_TO_LISTENER = re.compile(
    r"(?:[对向朝冲跟给](?:着|著)?|问|^叫|怨|(?:看|望|注视|盯)[着著])"
    r"(?:[那这](?:位|名|个)?)?"
)
_JOINT_REPORT = re.compile(
    r"(?:^|[，,。！？；;])(?:只见|只听)?"
    r"(?P<group>[^，,。！？；;、]{1,8}、[^，,。！？；;、]{1,8}"
    r"(?:一齐|一同|齐声|异口同声)(?:上前来?|拥至|围上来)?)[，,]?$"
)
PRIVATE_VERBS = frozenset(["想", "想道", *THOUGHT_VERBS])
_INNER_RE = re.compile(r"自言自语|喃喃自语|寻思道|独语")
_BEFORE_COLON = re.compile(
    r"(?:(?:压低|放低|降低|提高|抬高|放大)(?:了)?(?:声音|嗓音|嗓门)|"
    r"传(?:法)?旨|启奏|上奏|拜告|禀报|宣告|宣布|通报|告诫|叮嘱|喝令|答曰|问曰|笑曰)"
    r"(?=[：:])"
)
PRONOUN_STOPWORDS = frozenset(
    "他 她 它 你 您 我 他们 她们 它们 我们 你们 咱们 自己 别人 旁人 大家 众人 伊".split()
)
CROWD_SUBJECTS = frozenset(
    (
        "众人 大家 人们 旁人 他们 她们 有的 有人 一个 一人 另一个 另一人 "
        "别人 许多女人 男人们 酒客们"
    ).split()
)
EPISODIC_TITLES = frozenset("和尚 小和尚 僧人 道士 差役 侍卫 夜叉 小妖 老者 村长 老板 师父".split())
DESCRIPTIONS = tuple("男人 女人 男子 女子 男孩 女孩 姑娘 少年 青年 老人".split())
_ARRIVING_ROLE = re.compile(
    r"(?:^|[，,])(?:只见|忽见|却见)?有?一[个位名](?:[一-龥]{1,4}的)?([一-龥]{2,3})"
    r"(?:来报|[，,](?:挡住|拦住))$"
)
_REPORTING_ROLE = re.compile(
    r"[这那]?([一-龥]{2,3}?)(?:"
    r"(?:大怒|听说|听罢|闻言|大惊)[，,](?:(?:急|忙|连忙)?[转回赴赶][一-龥]{1,6}(?:传报|禀报))?"
    r"|(?:急急|慌忙|忙|急)?(?:跑[到入][一-龥]{1,5}|开了?门)[，,]"
    r"(?:(?:见是|见到)[一-龥]{1,6}[，,])?(?:急转身|慌忙)?报)"
)
_OCCUPATION = (
    r"短工|长工|掌柜|伙计|店小二|小二|车夫|船夫|轿夫|管家|门房|丫鬟|仆人|老妇人|老妇|老婆子|"
    r"婆子|妇人|老汉|大娘|大婶|大叔|大爷|先生|大夫|师父|方丈|道长|捕快|衙役|兵丁|门卫|"
    r"保安|护士|医生|老师|班长|队长|经理|司机|执事|长老|青年|少女|机器人|系统|服务员"
)
_SINGLE_SUBJECT = re.compile(rf"(?P<prefix>[一-龥]{{0,3}}?)(?P<title>{_OCCUPATION})")
_TITLED_NAME = re.compile(
    r"([一-龥]{1,6}(?:·[一-龥]{1,5})?(?:教授|医生|老师|主任|经理|先生|女士))"
    r"(?:又|便|也|忙|轻声|低声|高声|大声|笑着|点头|冷冷|[一-龥]{2,4}地){0,2}"
)
_LONG_NAME = re.compile(r"[一-龥]{4,8}|[一-龥]{1,6}·[一-龥]{1,6}")
_COMPOUND_NAME = re.compile(
    r"(?:欧阳|司马|诸葛|上官|东方|夏侯|皇甫|公孙|慕容|司徒|南宫|令狐|宇文|长孙|独孤)[一-龥]{2}"
)
_NON_PERSON = re.compile(
    r"^(?:因为|所以|这|那|有人|有个|众|各位|几位|[一二三四五六七八九十几两数]+[位个名])"
    r"|[他她我你它把被问叫请让见听和与的着了们对向朝冲给跟]"
)
_DETERMINER = re.compile(r"^(?:[我你他她](?:们)?的|[那这](?:个|位|名)?|(?:一|另一)[个位名])")
_REACTION_SUBJECT = re.compile(
    r"([一-龥]{2,3}?)(?:听完|听罢|听后|闻言|闻声|看罢|读罢|听了|低头|转身|抬头|点头|摇头|"
    r"沉吟|沉默|迟疑)(?:了|片刻|一会儿?|良久|不语)?$"
)
_NEGATIONS = frozenset("不没未别莫")
ROLL_CALL = re.compile(r'[“「『"]([一-龥]{2,6})(?:到了[吗么]|在吗|在不在)[？?][”」』"]')
_PUNCTUATION = frozenset('，。！？；：、,.!?;:…—（）()《》〈〉“”「」『』‘’"')


@dataclass(frozen=True)
class _Mention:
    text: str
    start: int
    source: MentionSource


def _longest_first(words: Iterable[str]) -> list[str]:
    return sorted({word for word in words if word}, key=len, reverse=True)


def _sentence_start(text: str, position: int) -> int:
    """``position`` 所在句子的起点。"""
    start = 0
    for match in _SENTENCE_BREAK.finditer(text, 0, position):
        start = match.end()
    return start


def _sentence_end(text: str, position: int) -> int:
    """``position`` 之后第一个句末标点的位置；没有时返回文本长度。"""
    match = _SENTENCE_BREAK.search(text, position)
    return match.start() if match else len(text)


def _has_sentence_break(text: str) -> bool:
    return _SENTENCE_BREAK.search(text) is not None


def _is_interrupted(quote: Segment, tag: str) -> bool:
    """引号片段是否以非句末标点收尾，即一句话被叙述打断。"""
    body = quote.text[:-1] if len(quote.text) > 1 else quote.text
    if not body or _LISTENER_RE.search(tag):
        return False
    return body[-1] in _OPEN_ENDINGS or (
        body[-1] in "。！？!?"
        and tag.rstrip().endswith(("，", ","))
        and not _RESPONSE_RE.search(tag)
    )


class _VerbMatcher:
    """查找说话动词，排除非说话词、否定和定语用法。"""

    def __init__(self, cfg: CueConfig) -> None:
        verbs = _longest_first(cfg.speech_verbs)
        patterns = [re.escape(verb) for verb in verbs]
        # Voice changes and announcements are only signatures before a colon.
        if cfg.speech_verbs == DEFAULT_SPEECH_VERBS:
            patterns.insert(0, _BEFORE_COLON.pattern)
            # Bare 想 only signs a direct thought, never 想说 or 想了想说.
            patterns.append(r"(?<![了想理梦猜设幻联回冥意思料念])想道?(?=[：:。]|$)")
        self._verb_pattern = re.compile("|".join(patterns))
        self._blocked = _longest_first(cfg.blocked_words)

    def _blocked_spans(self, text: str) -> list[tuple[int, int]]:
        spans: list[tuple[int, int]] = []
        for word in self._blocked:
            start = text.find(word)
            while start != -1:
                if not (word == "口道" and start and text[start - 1] == "开"):
                    spans.append((start, start + len(word)))
                start = text.find(word, start + 1)
        return spans

    def find(self, text: str, start: int, end: int) -> list[tuple[int, int]]:
        """返回 ``text[start:end]`` 内所有有效动词的偏移，按出现顺序排列。"""
        if start >= end:
            return []
        blocked = self._blocked_spans(text)
        matches: list[tuple[int, int]] = []
        for match in self._verb_pattern.finditer(text, start, end):
            verb_start, verb_end = match.span()
            # Hearing a preceding line does not identify its speaker.
            if (
                match[0] in {"说", "喊", "叫", "问", "答", "笑", "叹"}
                and verb_start
                and text[verb_start - 1] in "见听闻"
                and text.startswith(("，", ","), verb_end)
            ):
                continue
            if any(b_start < verb_end and verb_start < b_end for b_start, b_end in blocked):
                continue
            if any(char in _NEGATIONS for char in text[max(0, verb_start - 2) : verb_start]):
                continue
            following = text[verb_end : verb_end + 3]
            if "的" in following and not any(char in _PUNCTUATION for char in following):
                continue
            matches.append((verb_start, verb_end))
        return matches


class _MentionFinder:
    """在动词前的小句里匹配已知角色名或代词。"""

    def __init__(self, cfg: CueConfig, known_names: Iterable[str]) -> None:
        self._cfg = cfg
        self._known = _longest_first([*cfg.known_names, *known_names])
        self._pronouns = _longest_first(cfg.pronouns)
        self._leading = _longest_first(cfg.clause_leading)

    def listener(self, clause: str) -> tuple[str, int] | None:
        if not _TO_LISTENER.search(clause):
            return None
        # A direction or reporting verb can also be inside a known name.
        subject = self._at_start(clause, 0)
        start = (
            subject.start + len(subject.text) if subject and subject.source == "known_name" else 0
        )
        for direction in _TO_LISTENER.finditer(clause, start):
            tail = clause[direction.end() :]
            if not 1 <= len(tail) <= 12:
                continue
            for name in self._known:
                if tail.startswith(name) and re.fullmatch(LISTENER_MODIFIER, tail[len(name) :]):
                    return name, direction.start()
        return None

    def _strip_leading(self, clause: str, offset: int) -> tuple[str, int]:
        """去掉小句开头的连词和副词，返回剩余文本及其偏移。"""
        stripped = True
        while clause and stripped and not directive_prefix(clause):
            stripped = False
            for word in self._leading:
                if clause.startswith(word) and len(clause) > len(word):
                    clause, offset = clause[len(word) :], offset + len(word)
                    stripped = True
                    break
        return clause, offset

    def _clauses(self, text: str, verb_start: int, floor: int) -> list[tuple[str, int]]:
        """动词所在句中、动词之前的各个小句，从近到远排列，已去掉开头的连词。"""
        lower = max(floor, _sentence_start(text, verb_start))
        lower = max(lower, verb_start - self._cfg.mention_lookback_chars)
        bounds = [lower]
        bounds.extend(match.end() for match in _CLAUSE_BREAK.finditer(text, lower, verb_start))
        clauses: list[tuple[str, int]] = []
        for index, start in enumerate(bounds):
            end = verb_start if index + 1 == len(bounds) else bounds[index + 1] - 1
            clause = text[start:end]
            if clause:
                clauses.append(self._strip_leading(clause, start))
        return list(reversed(clauses))

    def _at_start(self, clause: str, offset: int) -> _Mention | None:
        qualifier = _DETERMINER.match(clause)
        for name in self._known:
            if clause.startswith(name):
                rest = clause[len(name) :]
                if not rest.startswith("的") or rest.startswith("的确"):
                    return _Mention(name, offset, "known_name")
        if qualifier:
            start = qualifier.end()
            for name in self._known:
                if clause.startswith(name, start):
                    return _Mention(name, offset + start, "known_name")
            if qualifier[0] in CROWD_SUBJECTS and (
                start == len(clause)
                or re.match(
                    r"(?:看[着著]|望[着著]|笑[着著]|摇头|点头|高声|低声|也|又|便)", clause[start:]
                )
            ):
                return _Mention(qualifier[0], offset, "pronoun")
            return None
        for pronoun in self._pronouns:
            if clause.startswith(pronoun):
                return _Mention(pronoun, offset, "pronoun")
        return None

    def _in_sentence(self, text: str, verb_start: int, floor: int) -> _Mention | None:
        """同一句内、动词之前的已知名字，取离动词最近的一个。"""
        lower = max(
            floor,
            _sentence_start(text, verb_start),
            verb_start - self._cfg.mention_lookback_chars,
        )
        window = text[lower:verb_start]
        best: _Mention | None = None
        for name in self._known:
            position = window.rfind(name)
            if position == -1 or re.search(
                r"[对向朝冲跟望把被给让请替与](?:着)?$", window[:position]
            ):
                continue
            rest = window[position + len(name) :]
            if rest.startswith("的") and not rest.startswith("的确"):
                continue
            start = lower + position
            if best is None or start > best.start:
                best = _Mention(name, start, "known_name")
        return best

    def find(self, text: str, verb_start: int, floor: int = 0) -> _Mention | None:
        limit = verb_start
        joint = _JOINT_REPORT.search(text, floor, verb_start)
        if joint and explicit_unison(joint["group"]):
            return _Mention(joint["group"], joint.start("group"), "pronoun")
        collective = None
        for clause, offset in self._clauses(text, verb_start, floor):
            if collective:
                # A distributive pronoun can refer back to a named group.
                actor = self._at_start(clause, offset)
                if actor and (actor.text.startswith(("众", "诸")) or actor.text.endswith("们")):
                    return actor
                return collective
            if collective_report(clause):
                collective = _Mention(clause, offset, "pronoun")
                if clause.startswith(("个个", "一个个", "人人")):
                    continue
                return collective
            if directive_prefix(clause):
                limit = offset
                continue
            if (block := re.fullmatch(r"被([一-龥]{2,6})(?:挡住|拦住)", clause)) and re.fullmatch(
                r"[，,](?:大喝|断喝|厉喝)(?:一声)?", text[offset + len(clause) : verb_start]
            ):
                # In 被某人拦住，大喝一声道 the agent can bear a title shared with another person.
                for name in self._known:
                    if block[1].startswith(name) and block[1][len(name) :] in {
                        "",
                        "行者",
                        "将军",
                        "师傅",
                        "先生",
                        "大人",
                    }:
                        return _Mention(name, offset + 1, "known_name")
                return None
            if listener := self.listener(clause):
                limit = min(limit, offset + listener[1])
                clause = clause[: listener[1]]
            found = self._at_start(clause, offset)
            if found:
                return found
        return collective or self._in_sentence(text, limit, floor)


def _make_cue(
    cue_type: CueType,
    narration: Segment,
    verb_span: tuple[int, int],
    mentions: _MentionFinder,
) -> AttributionCue:
    """根据叙述片段内的动词位置构造线索，偏移换算为全文偏移。"""
    verb_start, verb_end = verb_span
    if narration.text[verb_start:verb_end] == "念道":
        # “沈念道” can also be a complete name followed by 道.
        longer = mentions.find(narration.text, verb_start + 1)
        prefix = _CLAUSE_BREAK.split(narration.text[:verb_start])[-1]
        if (
            longer
            and longer.source == "known_name"
            and longer.start + len(longer.text) == verb_start + 1
        ) or (len(prefix) == 1 and not longer and prefix not in PRONOUN_STOPWORDS):
            verb_start += 1
    mention = mentions.find(narration.text, verb_start)
    local_start = mention.start if mention else verb_start
    clause = _CLAUSE_BREAK.split(narration.text[:verb_start])[-1]
    verb = narration.text[verb_start:verb_end]
    # Only a direct grammatical subject can override contextual inference.
    direct = (
        mention is not None
        and mention.source == "known_name"
        and clause.startswith(mention.text)
        and re.fullmatch(
            r"(?:又|便|才|也|忙|低声|轻声|大声|高声|冷冷|笑着|地|着)*", clause[len(mention.text) :]
        )
        is not None
        and verb not in {"笑", "叹", "叫", "打断", "冷哼"}
        and (
            not narration.text[verb_end:].strip("着著了道，,：:。！？!? \n")
            or (cue_type == "post" and narration.text[verb_end:].startswith(("，", ",")))
        )
    )
    # A simultaneous group reply is already identified by the source. A
    # descriptive distributive or a free-standing pronoun still needs review.
    if (
        mention
        and mention.source == "pronoun"
        and (mention.text == clause or "、" in mention.text)
        and explicit_unison(mention.text)
        and cue_type == "pre"
        and narration.text[verb_end:].strip() in {"：", ":"}
    ):
        direct = True
    addressed = mentions.listener(clause)
    if not clause and verb_start and narration.text[verb_start - 1] in "，,":
        prior = _CLAUSE_BREAK.split(narration.text[: verb_start - 1])[-1]
        addressed = mentions.listener(prior)
    return AttributionCue(
        type=cue_type,
        strength="strong" if direct else "medium" if mention else "weak",
        addressee_hint=addressed[0] if addressed else None,
        verb=verb,
        mention_text=mention.text if mention else None,
        mention_source=mention.source if mention else None,
        char_start=narration.char_start + local_start,
        char_end=narration.char_start + verb_end,
        narration_segment_id=narration.id,
        is_inner_monologue=verb in PRIVATE_VERBS
        or bool(_INNER_RE.search(_CLAUSE_BREAK.split(narration.text[:verb_end])[-1])),
    )


def _same_paragraph(segment: Segment | None, other: Segment, kind: str) -> bool:
    return (
        segment is not None and segment.kind == kind and segment.paragraph_id == other.paragraph_id
    )


def extract_attribution_cues(
    segments: list[Segment],
    cfg: CueConfig | None = None,
    known_names: Iterable[str] = (),
) -> None:
    """为每个引号片段填充 ``attribution_cues``（原地修改）。

    ``known_names`` 为已知角色名和别名（例如 S2 实体表）。每个引号每个方向至多一条线索。
    """
    cfg = cfg or CueConfig()
    verbs = _VerbMatcher(cfg)
    mentions = _MentionFinder(cfg, known_names)
    window = cfg.window_chars

    for segment in segments:
        if segment.kind == "quote":
            segment.attribution_cues = []

    for index, narration in enumerate(segments):
        if narration.kind != "narration":
            continue
        previous = segments[index - 1] if index > 0 else None
        following = segments[index + 1] if index + 1 < len(segments) else None
        has_previous = _same_paragraph(previous, narration, "quote")
        has_following = _same_paragraph(following, narration, "quote")
        text = narration.text

        if has_previous and has_following and not _has_sentence_break(text):
            found = verbs.find(text, max(0, len(text) - window), len(text))
            if not found:
                continue
            assert previous is not None and following is not None
            cue = _make_cue("post", narration, found[-1], mentions)
            other_subject = any(
                c.mention_text and cue.mention_text and c.mention_text != cue.mention_text
                for c in previous.attribution_cues
            )
            if _is_interrupted(previous, text) and not other_subject:
                cue.strength = "medium"
                previous.attribution_cues.append(cue)
                following.attribution_cues.append(cue.model_copy(update={"type": "inner"}))
            else:
                following.attribution_cues.append(_make_cue("pre", narration, found[-1], mentions))
            continue

        if has_previous:
            assert previous is not None
            end = min(_sentence_end(text, 0), window)
            found = verbs.find(text, 0, end)
            # A reaction explicitly described as silent cannot sign the preceding line.
            if found and _can_sign_previous(previous, text, found[0], end):
                post = _make_cue("post", narration, found[0], mentions)
                # An incidental mention later in the sentence cannot displace a direct signature.
                if post.char_start == narration.char_start or not any(
                    c.strength == "strong" for c in previous.attribution_cues
                ):
                    previous.attribution_cues.append(post)

        open_next_paragraph = bool(
            not has_following
            and following is not None
            and following.kind == "quote"
            and text.rstrip().endswith(("：", ":"))
        )
        if has_following or open_next_paragraph:
            assert following is not None
            trimmed = len(text.rstrip("，,：:、 —…"))
            start = max(_sentence_start(text, trimmed), len(text) - window)
            found = verbs.find(text, start, len(text))
            if found and (not open_next_paragraph or found[-1][1] == trimmed):
                following.attribution_cues.append(_make_cue("pre", narration, found[-1], mentions))

    for segment in segments:
        if segment.kind == "quote":
            order = {"pre": 0, "inner": 1, "post": 2}
            segment.attribution_cues.sort(key=lambda cue: order[cue.type])


def _can_sign_previous(
    previous: Segment, text: str, verb: tuple[int, int], sentence_end: int
) -> bool:
    start, end = verb
    # Only a short direct subject can sign a bare postposed 想, not a later reaction.
    if text[start:end] == "想" and not re.fullmatch(r"[一-龥]{1,4}(?<![的地在着])", text[:start]):
        return False
    if text[start:end] in {"笑", "叹", "冷哼"} and _LISTENER_RE.search(text, end, sentence_end):
        return False
    # After a signed quote, a verb taking its own object or introducing new
    # speech belongs to the next action, not to the preceding utterance.
    if previous.attribution_cues:
        if text[start:end] in PRIVATE_VERBS:
            return False
        tail = text[end:sentence_end].lstrip("了着著 ")
        if tail and not tail.startswith(("，", ",")):
            return False
    return True


def speech_subject_clause(cue: AttributionCue, narration: Segment) -> str:
    """The subject side of this reporting verb, bounded by the original clause."""
    verb_start = cue.char_end - narration.char_start - len(cue.verb)
    clause = _CLAUSE_BREAK.split(narration.text[:verb_start])[-1]
    if cue.verb.startswith(("心里", "心中")):
        clause = clause.removesuffix("在")
    for prefix in DEFAULT_CLAUSE_LEADING:
        if directive_prefix(clause):
            break
        clause = clause.removeprefix(prefix)
    if cue.verb in {"叫道", "喊道", "喝道"} and re.fullmatch(r"[这那][一-龥][高大]", clause):
        # The noun after the determiner is only one character. Keep the
        # following adverb out of a guessed name such as "人高" in 那人高喊道.
        clause = clause[:-1]
    return _DETERMINER.sub("", clause, count=1)


_REPORTING_ACTION = re.compile(
    r"(?:即|又|便|忙|急|一齐|齐声|各自|都|忽|只)?"
    r"(?:[轻低大高厉]声|应声|出声|开口|发声|启奏|上奏|回奏|复启|叩头|磕头|合掌|"
    r"跪倒|上前来?|前来|翻身|仰面|躬身|拱手|挥手|点头|摇头|轻轻|暗自|呵呵|"
    r"大惊|大喜|挡住|心中|口中|口里|里面|下面|当时|方才|却说|笑回|笑答|一声)"
    r"(?:高|大|冷|请|只|礼拜)?"
)


def reporting_subject_name(token: str, verb: str) -> str:
    """Filter ungrounded reporting actions before either heuristic can create a character."""
    token = reporting_base(token)
    if (
        _REPORTING_ACTION.fullmatch(token)
        or reporting_modifier(token)
        or collective_report(token)
        or re.match(r"^(?:忽|又|便)?[对向朝冲跟给]", token)
        or token.endswith(("把", "被"))
    ):
        return ""
    if verb in {"叫道", "喊道", "喝道"}:
        token = re.sub(r"(?<=[一-龥]{2})[高大]$", "", token)
    if verb == "笑道":
        token = re.sub(r"(?<=[一-龥]{2})暗$", "", token)
    if verb == "道" and token.endswith(("指", "报")) and token[:-1] in EPISODIC_TITLES:
        return token[:-1]
    return token


def individual_speech_subject(cue: AttributionCue, narration: Segment) -> str | None:
    clause = speech_subject_clause(cue, narration)
    if cue.mention_text and collective_report(cue.mention_text):
        return None
    if (
        cue.mention_source == "known_name"
        and cue.mention_text
        and clause.startswith(cue.mention_text)
    ):
        if cue.mention_text not in CROWD_SUBJECTS | PRONOUN_STOPWORDS:
            return cue.mention_text
    if re.fullmatch(r"[一-龥]{2,6}地", clause) and not _TITLED_NAME.fullmatch(clause):
        return None
    clause = re.split(r"(?<=[一-龥]{2})[对向朝冲跟给]", clause, maxsplit=1)[0]
    clause = reporting_subject_name(clause, cue.verb)
    if _COMPOUND_NAME.fullmatch(clause) and not _NON_PERSON.search(clause):
        return clause
    if titled := _TITLED_NAME.fullmatch(clause):
        return None if _NON_PERSON.search(titled[1]) else titled[1]
    match = _SINGLE_SUBJECT.match(clause)
    if not match:
        # Keep short, explicitly speaking subjects. Do not promote free-form actions
        # or a recipient to an entity when the grammatical boundary is uncertain.
        name = re.split(
            r"(?:又|便|轻声|低声|冷冷|大声|忽然|连忙|慌忙|站起来|转身|拦住|笑着|对着?|睁大|皱眉|点头|摇头)",
            clause,
        )[0]
        # 正 and 才 may be part of a two- or three-character name. A known
        # shorter subject was already resolved above.
        name = re.sub(r"(?<=[一-龥]{2})(?:还|也|却|忙)$", "", name)
        if (
            name in DEFAULT_SPEECH_VERBS
            or _REPORTING_ACTION.fullmatch(name)
            or reporting_modifier(name)
            or _RESPONSE_RE.fullmatch(name)
            or not re.fullmatch(r"[一-龥]{2,3}|[A-Za-z]{2,12}", name)
            or name in CROWD_SUBJECTS | PRONOUN_STOPWORDS
            or re.match(
                r"[对朝跟向冲给被请让把我他她你它您不再便才又只就很也却从即]|"
                r"随即|正在|一边|忽然|立刻|赶紧|没有|笑着|听见|看见",
                name,
            )
            or re.search(r"[的了着们]|(?:听见|看见|没有|只好|忍不住|连忙|[含微大冷]笑)$", name)
            or (name.endswith(("才", "正")) and name[:-1] in CROWD_SUBJECTS | PRONOUN_STOPWORDS)
            or (cue.verb in {"笑", "叹", "叫"} and not cue.mention_text)
        ):
            return None
        return name
    if clause[match.end() :].startswith(("们", "的", "让", "叫", "请", "听见")):
        return None
    prefix = match["prefix"]
    if any(word in prefix for word in CROWD_SUBJECTS | PRONOUN_STOPWORDS) or any(
        char in prefix for char in "对向朝跟问和与叫让把被见着的请"
    ):
        return None
    return prefix + match["title"]


def _preceding_actor(cue: AttributionCue, narration: Segment) -> str | None:
    """Recover an omitted subject only from the adjacent intransitive reaction."""
    if cue.type != "pre" or cue.mention_text:
        return None
    prefix = narration.text[: cue.char_end - narration.char_start - len(cue.verb)]
    sentence = _SENTENCE_BREAK.split(prefix)[-1]
    if not cue.is_inner_monologue:
        # The matcher may consume either 道 or the whole 禀报道.
        role = _ARRIVING_ROLE.search(sentence) or _REPORTING_ROLE.fullmatch(
            sentence + (cue.verb[:-1] if cue.verb.endswith("报道") else "")
        )
        if role and role[1] in EPISODIC_TITLES:
            return role[1]
    clauses = re.split(r"[，,]", sentence)
    if len(clauses) < 2 or not reporting_modifier(clauses[-1]):
        return None
    match = _REACTION_SUBJECT.fullmatch(clauses[-2])
    if not match:
        return None
    actor = reporting_subject_name(match[1], cue.verb)
    if actor in CROWD_SUBJECTS | PRONOUN_STOPWORDS or re.search(
        r"[他她我你它被让请与和的了着们]", actor
    ):
        return None
    return actor or None


def extract_open_speech_subjects(
    document: SourceDocument, *, excluded: set[str] | None = None
) -> dict[str, set[str]]:
    """Collect attested speaking subjects, preserving their distinguishing modifiers."""
    segments = {s.id: s for s in document.segments}
    chapters = {p.id: p.chapter_id for p in document.paragraphs}
    called = {
        (chapters[s.paragraph_id], m[1])
        for s in document.segments
        if s.kind == "quote"
        and not (excluded and s.id in excluded)
        and (m := re.fullmatch(r"[“「『‘]?([一-龥]{2,4})[！!][”」』’]?", s.text))
    }
    subjects: dict[str, set[str]] = {}
    long_names: dict[str, set[str]] = {}
    readings: list[tuple[str, str]] = []
    for quote in document.segments:
        if excluded and quote.id in excluded:
            continue
        if quote.kind == "quote" and (call := ROLL_CALL.fullmatch(quote.text)):
            name = call[1]
            if name not in CROWD_SUBJECTS | PRONOUN_STOPWORDS and 2 <= len(name) <= 4:
                roster = next(
                    (
                        p
                        for p in document.segments
                        if p.kind == "narration"
                        and "、" in p.text
                        and p.char_end <= quote.char_start
                        and name in re.split(r"[、，。；：]", p.text)
                        and chapters[p.paragraph_id] == chapters[quote.paragraph_id]
                    ),
                    None,
                )
                if roster:
                    subjects.setdefault(name, set()).update(
                        (roster.paragraph_id, quote.paragraph_id)
                    )
        for cue in quote.attribution_cues:
            narration = segments.get(cue.narration_segment_id)
            if not narration:
                continue
            name = individual_speech_subject(cue, narration) or _preceding_actor(cue, narration)
            if (
                not name
                and cue.type == "pre"
                and cue.is_inner_monologue
                and cue.mention_source == "pronoun"
            ):
                # A separately called name corroborates the owner of a physical reaction.
                owner = re.fullmatch(
                    r"([一-龥]{2,4})的(?:手|手指|目光|脚步|动作|视线)[^，。！？]{1,14}[。！？][他她](?:心里|心中|暗)?想[：:]",
                    narration.text,
                )
                if (
                    owner
                    and (chapters[narration.paragraph_id], owner[1]) in called
                    and owner[1] not in CROWD_SUBJECTS | PRONOUN_STOPWORDS
                ):
                    name = reporting_subject_name(owner[1], cue.verb)
            if name and cue.verb == "念道" and cue.mention_source != "known_name":
                readings.append((name, narration.paragraph_id))
            elif name:
                subjects.setdefault(name, set()).add(narration.paragraph_id)
            elif not cue.is_inner_monologue and cue.verb in {
                "说",
                "说道",
                "问",
                "问道",
                "答道",
                "道",
            }:
                clause = reporting_base(speech_subject_clause(cue, narration))
                if (
                    _LONG_NAME.fullmatch(clause)
                    and not _NON_PERSON.search(clause)
                    and not re.search(r"[地得说]|[声头手脸嘴]$", clause)
                    and reporting_subject_name(clause, cue.verb)
                ):
                    long_names.setdefault(clause, set()).add(narration.paragraph_id)
    for name, pid in readings:
        if name + "念" in subjects and name not in subjects:
            name += "念"
        subjects.setdefault(name, set()).add(pid)
    for name, pids in long_names.items():
        if len(pids) > 1 or name.endswith(DESCRIPTIONS):
            subjects.setdefault(name, set()).update(pids)
    return subjects
