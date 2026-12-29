"""Grammatical boundaries shared by attribution, cast extraction and speaker recovery."""

import re

# A duration modifies the speech verb. A trailing 才 or 正 alone is not evidence:
# both also occur in perfectly ordinary given names.
_DURATION = re.compile(
    r"(?:过了|隔了|等了|愣了|想了|停了|沉默了?)?"
    r"(?:好?半[晌天日刻夜]|(?:好?一|几|数|两|[三四五六七八九十]+)"
    r"(?:会儿?|阵子?|瞬间?|刻钟?|片刻|秒钟?|分钟|小时|天|日|年)|片刻|许久|良久|好久|须臾|少顷|俄顷)"
    r"(?:以?后|过去)?(?:才|方才|又|才又|终于|方)?"
)
_DIRECTIVE = re.compile(
    r"^(?:便|遂|乃|即|随即|旋即|随|又|复|忙|急|赶紧|连忙|立刻|立即|当即|于是)"
    r"(?:命令?|令|吩咐|让|派|遣|唤|嘱咐|叫来)"
)
_GESTURE = re.compile(
    r"(?:又|便|忙|急|忽|一齐|各自|都|轻轻|暗自)?"
    r"(?:[咬抿舔撇张闭捂掩][着了紧住]?(?:嘴唇?|唇|牙关?|手?指头?|舌头?|口)"
    r"|[抬低点摇侧回扭转垂][着了过]?(?:头|脸|身)|[拍摆挥搓拱抬伸举][了着]?(?:手|掌)|"
    r"[擦抹拭含忍][着了住]?(?:眼泪|泪|汗|笑)|俯伏|俯身|伏地|跪下|跪地|拜倒)"
)
_ADVERB = re.compile(
    r"(?:[他她它您你我伊]们?)?(?:忽然|突然|猛然|只是|只好|不禁|不由|终于|立刻|随即|"
    r"连忙|慌忙|忙又|同时|一齐|一同|齐声|齐齐|赶紧|分明|渐渐|默默|缓缓|轻轻|悄悄|"
    r"急忙|急匆匆|怒气冲冲)(?:地|又|才)?"
)
_REPORTING_BEAT = re.compile(
    r"(?:[他她它我]们?)?(?:[快急忙]?上前来?|[高大疾]呼|放声|厉声|"
    r"害怕|惊讶|心惊|甚喜|闻言|闻声|思量|咬牙|拱手|躬身|伏礼|招手|"
    r"(?:站|坐|挺)起身来?|(?:满脸|神色|表情|一脸)[一-龥]{2,4})"
)
_REACTION = re.compile(
    r"(?:闻言|闻声|听罢|听完|大[惊怒喜]|若有所思|满心[欢欣]喜|"
    r"心[里中](?:暗[想忖喜惊]|一[惊喜])|想了想)(?:地)?$"
)


def reporting_base(text: str) -> str:
    """Separate a complete reaction from the subject preceding it."""
    return _REACTION.sub("", text)


def directive_prefix(clause: str) -> bool:
    """In a command clause the person following the verb is the recipient."""
    return _DIRECTIVE.match(clause) is not None


def reporting_modifier(text: str) -> bool:
    return bool(
        _DURATION.fullmatch(text)
        or _GESTURE.fullmatch(text)
        or _ADVERB.fullmatch(text)
        or _REPORTING_BEAT.fullmatch(text)
        or _REACTION.fullmatch(text)
        or directive_prefix(text)
    )


_UNISON = re.compile(
    r"(?:齐声|异口同声|一齐|齐齐|一同|同时|纷纷)"
    r"(?:高|大|回|应|回声|上前|拥至|上前来|围上来)?$"
)
_PLURAL = re.compile(
    r"^(?:[数几两二三四五六七八九十百千多]+[人个名位员]|[一二三四五六七八九十百千万]+众|众|诸)"
)


def collective_report(clause: str) -> bool:
    """Require a plural subject as well as a shared speaking action."""
    if not clause or re.search(r"[对向朝跟把被给让请问喊叫的]", clause):
        return False
    if clause in {"众", "齐声", "一齐", "异口同声"} or re.match(r"^(?:一?个个|人人)(?!子)", clause):
        return True
    if re.fullmatch(r"(?:一齐|一同|齐声)(?:帅众|率众)(?:挡住|拦住|迎上来?)", clause):
        return True
    unison = _UNISON.search(clause)
    if not unison:
        return False
    subject = clause[: unison.start()]
    return bool(
        subject.endswith("们")
        or _PLURAL.match(subject)
        or re.fullmatch(r".{1,8}[与和及、].{1,8}", subject)
    )


def explicit_unison(clause: str) -> bool:
    """A plural subject plus an explicit unison marker identifies a group."""
    return bool(_UNISON.search(clause) and collective_report(clause))


def unison_subject(clause: str) -> str:
    """Only the complete group label belongs to the shared crowd identity."""
    return _UNISON.sub("", clause) if explicit_unison(clause) else ""
