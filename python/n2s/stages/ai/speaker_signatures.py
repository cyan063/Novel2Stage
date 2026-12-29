"""Local grammatical signatures, independent of inferred speaker IDs."""

import re
from dataclasses import dataclass

from n2s.core.models_internal import Segment
from n2s.ingest.cues import DEFAULT_SPEECH_VERBS, EPISODIC_TITLES, PRONOUN_STOPWORDS
from n2s.ingest.reporting import collective_report, reporting_modifier, unison_subject
from n2s.stages.ai.cast_refs import CharacterRefs

FALLBACKS = frozenset(("char_unknown", "char_crowd", "char_narrator_self"))
_VERBS = set(DEFAULT_SPEECH_VERBS) | {
    "答",
    "应",
    "问曰",
    "曰",
    "云",
    "说",
    "道",
    "喊",
    "叫",
    "应道",
    "报道",
    "叫声",
    "道声",
    "奏",
    "启",
    "禀",
    "回道",
    "言",
    "言道",
    "答曰",
    "对曰",
    "叫喊",
    "喊着说",
    "高叫道",
    "大喝道",
    "问道",
    "骂道",
    "唱道",
}
REPORT = re.compile(
    "(?:" + "|".join(map(re.escape, sorted(_VERBS, key=lambda v: (-len(v), v)))) + r")[：:]\s*$"
)
BREAK = re.compile(r"[。！？；!?;\n]")
INTERRUPT = re.compile(r"插(?:嘴|话|口)|抢(?:着|先|答|话)|打断|打岔|截(?:断|住)|突然冒出")
EXCHANGE_BREAK = re.compile(
    r"次日|翌日|后来|(?:天|年|小时)后|另(?:一边|一处)|离开|走进|进来|回来|进入|插嘴|加入"
)
# A beat is a speaker cue only in a complete, adjacent delivery. In particular
# there is no wildcard object, second subject or unparsed trailing clause.
_BEAT = re.compile(
    r"(?:又|也|忽然|突然|轻轻|微微|连忙|赶紧|不由得?)?"
    r"(?:(?P<head>[点摇抬低回转])(?:了?(?P=head)|了|着)?头|"
    r"(?P<hand>[抬摆挥举摊])(?:了?(?P=hand)|了|着)?手|(?P<adjust>[扶推])了?(?P=adjust)眼镜|"
    r"(?:把|将)(?:眼镜|帽檐|衣领|围巾|袖口|话筒)(?:[往向][上下前后])?"
    r"(?P<move>[推扶拉提理挪压拢])了(?P=move)|"
    r"(?:深吸|长出|松|叹)(?:了)?一口气|(?:咳|叹|轻哼|冷哼|笑|愣|顿)了(?:一声|一下)|"
    r"(?:坐|站)(?:起身来?|起来)|坐下|仰(?:起|着)脸|抬手一挥|吸了吸鼻子|"
    r"(?:抬起|低下|转过|回过|偏过)了?头来?|凑(?:近|过来|上前)了?|"
    r"(?:冷笑|苦笑|微笑|笑|皱眉|点头|摇头|开口|起身|站起身|叩头|鞠躬)(?:了|着)?|"
    r"压低(?:了)?声音|提高(?:了)?嗓门|清了清嗓子|(?:一把)?捂[着住](?:嘴|胸口|心口)|"
    r"(?:拿起|接过|抢过|捡起)了?"
    r"(?:[桌台架墙手身][上下边旁里]的)?(?:话筒|听筒|对讲机|通话器|麦克风))"
)
_MANNER = re.compile(r"(?:又|才|忙|便|也|轻声|低声|大声|小声|冷冷|连忙|笑着|开口|接着|急忙){0,3}")
_HANDLING = re.compile(
    r"(?:(?:拿起|拿出|接过|收起|放下|捡起|递出|翻开|合上|推开|关上|打开|举起|摘下)了?|接了)"
    r"(?P<object>[\u4e00-\u9fff]{1,6})[，,]?"
)
_SWITCH = re.compile(r"[他她它你我谁把被让向对跟和与及朝问叫喊说答道又才便却后时]|有人|一人|众人")


def delivery_kind(tail: str, names: set[str] | None = None) -> str | None:
    """Classify the entire text between a literal subject and this quotation."""
    verb = REPORT.search(tail)
    if verb:
        lead = tail[: verb.start()]
        if _MANNER.fullmatch(lead):
            return "signature"
        beat = _BEAT.match(lead)
        if beat and _MANNER.fullmatch(lead[beat.end() :].lstrip("，,")):
            return "signature"
        # Handling an object only counts with an actual reporting verb and
        # no competing person in the object slot (including an unmarked switch).
        if names is not None and (action := _HANDLING.fullmatch(lead)):
            obj = action["object"]
            if not _SWITCH.search(obj) and not any(n and n in obj for n in names):
                return "signature"
    if tail.endswith(("。", "，", ",", "：", ":")):
        if _BEAT.fullmatch(tail[:-1]):
            return "delivery_beat"
        if first := _BEAT.match(tail):
            second = tail[first.end() : -1].lstrip("，,")
            if _BEAT.fullmatch(second):
                return "voice_beat" if second.startswith(("压低", "提高")) else "paired_beat"
    return None


def signed_head(
    turn: Segment, nearby: list[Segment], names: set[str], excerpt: str | None = None
) -> str | None:
    """Match one literal subject of this quote, never a subject from an earlier turn."""
    pos = next((i for i, s in enumerate(nearby) if s.id == turn.id), 0)
    if not pos or turn.continues_from:
        return None
    tag = nearby[pos - 1]
    if (
        tag.kind != "narration"
        or tag.paragraph_id != turn.paragraph_id
        or any(c.type != "pre" or c.is_inner_monologue for c in turn.attribution_cues)
    ):
        return None
    clause = BREAK.split(tag.text.strip())[-1].strip()
    if excerpt is not None and clause not in excerpt:
        return None
    candidates = {
        name
        for name in names
        if len(name) >= 2
        and clause.startswith(name)
        and delivery_kind(clause[len(name) :], names if excerpt is not None else None)
        == "signature"
    }
    return next(iter(candidates)) if len(candidates) == 1 else None


_INTRO = re.compile(
    r"^(?:(?:只见|忽见|却见|只听得|只听|忽听|随即|又见|又有|有那|有|那位|这位|那名|这名|那|这))?"
)
_UNISON = re.compile(
    r"(?:都|同时|齐声|齐齐|一齐|一同|纷纷|同声|异口同声|不约而同|齐)(?:高声|大声|开口|上前|大惊|失色|高|一声|笑|点头|跪下|跪倒|回|应|答|惊){0,4}$"
)
_COUNT = re.compile(r"^(?:[二两三四五六七八九十几数]人|众人|大家|大伙儿?|众|诸位|众位)$")
_PLURAL = re.compile(
    r"^(?:众|诸位)[\u4e00-\u9fff]{1,6}$|^[\u4e00-\u9fff]{1,6}们$|^[两二三四五六七八九十几数]+[位个名][\u4e00-\u9fff]{1,6}$"
)
_PATIENT = re.compile(
    r"对|朝|向|跟|一起去|被|让|替|给|请|叫|把|看见|看着|望着|问|听到|听见|吩咐|命令|告诉|除了|其中"
)
_MEMBER_SPLIT = re.compile(r"[、与和及]")
_RECIPIENTS = re.compile(r"(?:对着?|向着?|朝着?|冲着?|跟)(.+?)(?:低声|大声|高声|轻声|开口)?$")
_ENTRANCE = re.compile(r"^(?:后面|身后|门外|前面)?(?:闪过|走出|走来|站出|来了|涌出)了?")
_SHARED_ACTION = re.compile(
    r"(?:一同|一起|同时)?(?:合掌|近前|上前|行礼|礼毕|躬身|拱手|跪下|跪倒){1,4}"
)
_COUNTED = re.compile(r"[二两三四五六七八九十百千万数几]{1,5}[位名个]?[\u4e00-\u9fff]{1,6}")
_LABEL = re.compile(r"^(?:齐声|一齐|一同|异口同声|同时|都|同声)$")
_TITLES = "|".join(sorted(EPISODIC_TITLES))
_PLURAL_ROLE = re.compile(
    rf"([那这]些(?:{_TITLES}))(?:(?:一?见了|闻言|听罢|听说)[，,]"
    r"(?:(?:无不|[吓諕]得)[一-龥]{1,5}[，,])?)?都(?:跪下|跪倒|爬在地[上下]|上前|点头|摇头)?"
    rf"|(?:其[中间])?有([两二三四五六七八九几数][位个名](?:[一-龥]{{1,5}}的)?(?:{_TITLES}))"
)


@dataclass(frozen=True)
class Chorus:
    label: str | None
    members: tuple[str, ...] = ()


def named_list(text: str, refs: CharacterRefs, pid: str) -> tuple[str, ...]:
    """Accept a complete list of distinct resolved names in the order given."""
    if not refs.mention_pattern:
        return ()
    ids = []
    pos = 0
    while len(ids) < 8 and (m := refs.mention_pattern.match(text, pos)):
        cid = refs.at_paragraph(m[0], pid)
        if not usable_name(m[0], cid) or cid in ids:
            return ()
        ids.append(cid)
        if m.end() == len(text):
            return tuple(ids)
        separator = _MEMBER_SPLIT.match(text, m.end())
        if not separator:
            return ()
        pos = separator.end()
    return ()


def named_recipients(tail: str, refs: CharacterRefs, pid: str) -> tuple[str, ...]:
    directed = _RECIPIENTS.fullmatch(tail)
    return named_list(directed[1], refs, pid) if directed else ()


def chorus(head: str, refs: CharacterRefs, pid: str) -> Chorus | None:
    """Only a whole coordinated subject or an explicit plural can speak together."""
    if len(head) > 64 or not head:
        return None
    if group := _PLURAL_ROLE.fullmatch(head):
        return Chorus(group[1] or group[2])
    if "、" in head:
        parts = re.split(r"[，,]", head.rstrip("，,"))
        last = _INTRO.sub("", parts[-1], count=1)
        entrance = _ENTRANCE.match(last)
        if entrance or len(parts) == 1:
            # A registered name may itself end in 齐 or 同声.
            label = last[entrance.end() :] if entrance else last
            members = named_list(label, refs, pid)
            if entrance and not members:
                label = _UNISON.sub("", label)
                members = named_list(label, refs, pid)
            if len(members) >= 2:
                return Chorus(label, members)
        if len(parts) == 2 and _SHARED_ACTION.fullmatch(parts[1]):
            label = _INTRO.sub("", parts[0], count=1)
            members = named_list(label, refs, pid)
            if len(members) >= 2:
                return Chorus(label, members)
            if not _PATIENT.search(label) and not re.search(r"的|之|代表|带领|率领|中", label):
                if all(_COUNTED.fullmatch(part) for part in label.split("、")):
                    return Chorus(label)
    if re.search(r"[，,]", head):
        return None
    clean = _INTRO.sub("", head, count=1)
    beat = _UNISON.search(clean)
    label = clean[: beat.start()] if beat else clean
    if not label:
        return Chorus(None) if _LABEL.fullmatch(clean) and clean != "都" else None
    if _COUNT.fullmatch(label):
        return Chorus(None)
    members = named_list(label, refs, pid)
    if len(members) >= 2 and ("、" in label or beat):
        return Chorus(label, members)
    if _PATIENT.search(head) or (members and not beat and not label.endswith("们")):
        return None
    # A plural prefix alone gives no right boundary. The rest could include
    # an action, or the group may already have a persistent cast identity.
    if _PLURAL.fullmatch(label) and (
        beat or label.endswith("们") or refs.unique(label) == "char_crowd"
    ):
        if not re.search(
            r"的|中有|之中|之一|带着|领着|之首|推选|派出|中一|代表|之主|[里中]的?", label
        ):
            return Chorus(label)
    if _MEMBER_SPLIT.search(label) and refs.mention_pattern:
        # Unresolved or repeated members are not independent identities.
        hits = [refs.at_paragraph(m[0], pid) for m in refs.mention_pattern.finditer(label)]
        if hits and (len(set(hits)) < len(hits) or refs.unique(label) not in (None, "char_crowd")):
            return None
    if collective_report(head) and (beat or re.fullmatch(r"一?个个|人人", head)):
        return Chorus(unison_subject(head) or None)
    return None


def usable_name(name: str, cid: str | None) -> bool:
    return bool(
        cid
        and cid not in FALLBACKS
        and name not in PRONOUN_STOPWORDS
        and name not in _VERBS
        and not reporting_modifier(name)
    )
