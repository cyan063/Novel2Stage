"""Naming clauses, honorifics, address terms and attestations in the source."""

import re
from collections.abc import Container, Iterable
from dataclasses import dataclass, replace
from itertools import pairwise

from n2s.core.models_internal import (
    AttributionCue,
    EntitiesRawDocument,
    EntityCharacter,
    Paragraph,
    RawCharacterCandidate,
    Segment,
    SourceDocument,
)
from n2s.ingest.cues import (
    CROWD_SUBJECTS,
    DESCRIPTIONS,
    PRONOUN_STOPWORDS,
    extract_open_speech_subjects,
    speech_subject_clause,
)
from n2s.ingest.reporting import reporting_base, reporting_modifier, unison_subject
from n2s.stages.ai.cast_locations import LOCAL_ROLES
from n2s.stages.ai.quote_roles import quote_contexts
from n2s.stages.ai.speaker_signatures import delivery_kind

_PERIOD_PREFIXES: dict[str, str] = {
    "少年": "youth",
    "青年": "youth",
    "幼年": "youth",
    "中年": "middle_aged",
    "老年": "elder",
    "晚年": "elder",
}


_FEMALE_RANK_RE = re.compile(r"^([一二三四五六七八九十大老])(?:婶|嫂|太太|奶奶)$")


# In 三老爷 the rank is 三. Only consume a surname if the whole title needs one.
_MALE_RANK_RE = re.compile(r"^[一-龥]??([一二三四五六七八九十大老])(?:叔|伯|老爷|爷)$")


def _ambiguous_ranks(names: set[str]) -> set[str]:
    families: dict[str, set[str]] = {}
    for name in names:
        if (rank := _MALE_RANK_RE.fullmatch(name)) and rank.start(1):
            families.setdefault(rank[1] + "叔", set()).add(name[0])
    return {title for title, owners in families.items() if len(owners) > 1}


def _strip_period(name: str) -> tuple[str, str | None]:
    core = name.strip()
    for prefix, var_tag in _PERIOD_PREFIXES.items():
        if core.startswith(prefix) and len(core) - len(prefix) >= 2:
            return core[len(prefix) :], var_tag
    return core, None


def _canonical_name(name: str, names: Container[str]) -> str:
    core, _ = _strip_period(name)
    if rank := _FEMALE_RANK_RE.match(core):
        return f"{rank[1]}婶"
    if rank := _MALE_RANK_RE.match(core):
        return f"{rank[1]}叔"
    for suffix in ("哥儿", "哥", "姐", "先生", "老爷", "太太", "小姐", "大爷"):
        short = core.removesuffix(suffix)
        if short != core and len(short) >= 2 and short in names:
            return short
    return core


def canonical_forms(document: SourceDocument, names: set[str]) -> dict[str, str]:
    forms = {name: _canonical_name(name, names) for name in names}
    if all(name == core for name, core in forms.items()):
        return forms
    shared = _ambiguous_ranks(names)
    opposed = _question_answer_pairs(
        document, {s.id: s for s in document.segments}, names | set(forms.values())
    )
    for pair in opposed:
        cores = {forms.get(n, n) for n in pair}
        if len(pair) == 2 and len(cores) == 1:
            shared.update(cores)
    for name, core in forms.items():
        if core in shared:
            forms[name] = name
    return forms


LOCAL_TERMS = frozenset(
    "爸爸 妈妈 父亲 母亲 老师 师父 太太 夫人 大人 先生 小姐 哥哥 姐姐 老者 村长 老板".split()
)


_SELF_NAMING = r'[“‘「『"]\s*我(?:叫|名叫|的名字是|的?(?:本名|真名)(?:叫|是))'
_NAMING = re.compile(
    r"(?:名叫|[叫唤][作做]|[也又]叫|[亦又也]称|人称|外号|绰号|即[为是]?|就是|都叫[她他伊]|"
    r"(?:法名|法号|道号)[，,]?[叫唤][作做]?[一-龥]|"
    rf"(?:自今|从今(?:以后)?|从此(?:以后)?|从今日起|今后|以后)[，,]?[你我]?(?:就|便)叫[做作]?[一-龥]?|"
    rf"{_SELF_NAMING})[“‘「『\s]*$"
)


_INTERACTION = re.compile(
    r"^.{0,35}(?:提起|说起|拜访|会见|寻找|指着|雇|留|问|叫|喊|骂|看|望|对(?!此)|向|同|和|与).{0,15}$"
)
_ACTION = re.compile(
    r"(?:却|则|又|也|正|已|还)?(?:拔剑|起身|点头|摇头|转身|退后|上前|走[近开]|推门|挥手)"
)


def _interacting_names(a: str, b: str, sentences: list[str]) -> bool:
    if a == b:
        return False
    pair = re.compile("|".join(map(re.escape, sorted((a, b), key=len, reverse=True))))
    for sentence in sentences:
        if a not in sentence or b not in sentence:
            continue
        for left, right in pairwise(pair.finditer(sentence)):
            between = sentence[left.end() : right.start()]
            if left[0] == right[0]:
                continue
            if (
                _ACTION.match(between)
                and between.endswith(("，", ","))
                and _ACTION.match(sentence[right.end() :])
            ):
                return True
            if re.search(r'[说答道喊叫问][：:]?[“‘「『"]\s*$', between) and re.match(
                r"[，,、：:]|$|你|您", sentence[right.end() :]
            ):
                return True
            if _INTERACTION.match(between) and not _NAMING.search(between):
                return True
    return False


def _multiple_holders(label: str, sentences: list[str]) -> bool:
    plural = re.compile(
        r"(?:另(?:外)?一|又(?:来(?:了)?)?一|[两二三四五六七八九十几数])[个位名]" + re.escape(label)
    )
    return any(plural.search(s) for s in sentences if label in s)


_DETAIL = re.compile(
    r"(?:的|一[只双对张条]|那[只双对张条])(?:手指?|手掌|手臂|胳膊|眼睛?|脸|脸庞|"
    r"嘴唇?|指尖|拳头|脚|肩膀|脑袋|头颅|背影|声音)$"
)
_VOICE = re.compile(
    r"(?:忽然|突然|竟然|竟|又|也|轻声|低声|开口|大声|高声|竟会|真的)*"
    r"(?:说话|说|问|答|喊|叫|道|喝|开口|出声|自言自语)(?:道|了)?[：:，,。！？“「]"
)
_BEFORE_SPEECH = re.compile(r"(?:[惊怒喜笑急忙大冷]|转身|低声|高声|上前)$")
_NAMED = re.compile(
    r"(?:名叫做?|名为|叫作|我叫|姓[一-龥]名|(?:本名|真名|名字)是)[“「]?"
    r"([一-龥]{2,12})(?=[”」。，,！!；;]|$)"
)


def unusual_names(text: str) -> set[str]:
    return {
        name
        for name in _NAMED.findall(text)
        if reporting_modifier(name) or reporting_base(name) != name
    }


def unsupported_labels(names: set[str], paragraphs: dict[str, str]) -> set[str]:
    """Check suspect spans against visible source only, including newly appended chapters."""
    rejected = set()
    for name in names:
        detail = _DETAIL.search(name)
        base = _BEFORE_SPEECH.sub("", name)
        clipped = len(base) >= 2 and base != name and (base in names or reporting_modifier(base))
        question = name.startswith("问") and name[1:] in names
        reaction = reporting_base(name) != name or reporting_modifier(name)
        if not (detail or clipped or question or reaction):
            continue
        # Independent naming, or a speaking body part in fantasy, outweighs a
        # surface match. Mere proximity to an unsigned quote never does.
        token = re.compile(re.escape(name))
        address = re.compile(r'[“「『"]' + re.escape(name) + r"(?:[，,][你您]|[！!][”」』])")
        if any(
            any(m[1] == name for m in _NAMED.finditer(text))
            or address.search(text)
            or any(
                (detail and _VOICE.match(text, hit.end()))
                or (
                    question
                    and not (
                        hit.start() > 0
                        and text[hit.start() - 1] in "，,"
                        and text.startswith(("道", "说", "曰"), hit.end())
                    )
                )
                or (
                    clipped
                    and not reaction
                    and re.match(
                        r"(?:走[进出到]|站在|推开|拿起|转身|抬头|点头|摇头)", text[hit.end() :]
                    )
                )
                for hit in token.finditer(text)
            )
            for text in paragraphs.values()
            if name in text
        ):
            continue
        rejected.add(name)
    return rejected


def _sanitize_raw_candidates(
    raw_entities: EntitiesRawDocument,
    document: SourceDocument,
    sentences: list[str] | None = None,
    groups: frozenset[str] = frozenset(),
) -> list[RawCharacterCandidate]:
    paragraphs = {p.id: p.text for p in document.paragraphs}
    if sentences is None:
        sentences = re.split(r"[。！？!?；;\n]", "\n".join(paragraphs.values()))
    conflicts: dict[tuple[str, str], bool] = {}
    names = {n for c in raw_entities.characters for n in (c.name, *c.aliases) if n}
    rejected = unsupported_labels(names, paragraphs)
    clean = []
    for c in raw_entities.characters:
        if c.name != "我" and (
            c.name in PRONOUN_STOPWORDS | CROWD_SUBJECTS | groups
            or c.name in rejected
            or c.name.endswith("们")
        ):
            continue
        aliases = []
        for alias in c.aliases:
            if (
                not alias
                or alias in rejected
                or alias in LOCAL_TERMS
                or alias in PRONOUN_STOPWORDS | CROWD_SUBJECTS | groups
                or alias.endswith("们")
            ):
                continue
            key = tuple(sorted((alias, c.name)))
            if key not in conflicts:
                conflicts[key] = _interacting_names(c.name, alias, sentences)
            if not conflicts[key]:
                aliases.append(alias)
        if aliases != c.aliases:
            names = [c.name, *aliases]
            pids = [
                pid
                for pid in c.mention_paragraphs
                if any(n in paragraphs.get(pid, "") for n in names)
            ]
            count = sum(paragraphs[pid].count(n) for pid in pids for n in names)
            c = c.model_copy(
                update={
                    "aliases": aliases,
                    "mention_paragraphs": pids,
                    "mention_count": count if c.mention_paragraphs else c.mention_count,
                }
            )
        clean.append(c)
    return clean


def _unison_labels(document: SourceDocument) -> frozenset[str]:
    return frozenset(
        subject
        for seg in document.segments
        for cue in seg.attribution_cues
        if cue.mention_source == "pronoun"
        and cue.strength == "strong"
        and (subject := unison_subject(cue.mention_text or ""))
    )


@dataclass(frozen=True)
class _NameReveal:
    label: str
    name: str
    paragraph_id: str
    segment_id: str
    excerpt: str
    full_name: str | None = None
    confirmation: str | None = None
    prior_signature: tuple[str, str] | None = None


ROLE_NAMING = re.compile(
    r"^(?P<pointing>[这那]位)?(?:[\u4e00-\u9fff]{1,6}的)?(?P<label>[\u4e00-\u9fff]{2,5}?)"
    r"(?:就是|正是|是|名叫)(?P<name>[\u4e00-\u9fff]{2,8})$"
)
_NARRATED_NAME = re.compile(
    r"(?:^|[，。！；])(?:这位|那位|那个|这个|原来)?"
    r"(?P<label>[\u4e00-\u9fff]{2,12}?)(?:原来|其实|也)?"
    r"(?:名叫|叫作|就是|正是|真名是|本名是|本名为|真名叫)"
    r"(?P<name>[\u4e00-\u9fff]{2,12})(?=[，。！；]|$)"
)
_INTRODUCTION = re.compile(
    rf"^{_SELF_NAMING}"
    r'(?P<name>[一-龥]{2,8}(?:·[一-龥]{1,6})?)(?=[。！!，,；;”’」』"])'
)
_ROLE_INTRO = re.compile(
    r'^[“‘「『"]\s*我是(?:考官|记者|教授|医生|老师|主任|警官|队长|经理)'
    r'(?P<name>[一-龥]{2,6})(?=[。！!，,；;”’」』"])'
)
_PLAIN_INTRO = re.compile(r'^[“‘「『"]\s*我就?是(?P<name>[一-龥]{2,8})(?=[。！!，,；;”’」』"])')
_UNRELIABLE = re.compile(
    r"假装|假扮|冒充|假冒|撒谎|谎称|谎报|说谎|复述|转述|照读|写着|如果|假如|假设|据说|传闻|听说|或许|可能"
)
_NON_NAME = re.compile(
    r"^[这那]|[你他她您我的了着们吗呢吧]|过来|出去|回来|帮忙|去找|来接|叫做|"
    r"^(?:哥哥|姐姐|弟弟|妹妹|朋友|人|大家)|(?:来|去|开门|回去|帮忙|进来|离开)$"
)
_SPEAKING_ACTION = re.compile(
    r"(?:轻声|低声|大声|笑着|缓缓|又|才|开口|点头|摇头|抬头|低头|"
    r"指(?:着|了指)[^，。！？问答叫喊让说]{1,8})?"
)
_DECLARATIVE_VERBS = frozenset(
    "说 道 答 说道 答道 回答 回答道 笑道 笑着说 开口道 低声道 解释道 回应".split()
)
_ROLE = re.compile(
    r"(?:队长|班长|组长|校长|站长|院长|船长|团长|部长|主任|经理|"
    r"教练|老板|总监|老师|教授|医生|大夫|警官|师傅|师父|先生|女士|前辈|师兄|师姐)"
)
_DESCRIPTIONS = frozenset(DESCRIPTIONS)
_GENERIC_TERMS = (
    LOCAL_TERMS
    | LOCAL_ROLES
    | PRONOUN_STOPWORDS
    | CROWD_SUBJECTS
    | _DESCRIPTIONS
    | set("医生 经理 主任 师傅 警官 教授 考官".split())
)


# Without an explicit giver, only the passive form 被赐名 identifies the recipient.
_GRANT = re.compile(
    r"(?:^|[。！；])(?P<giver>[一-龥]{1,6}?[给为](?:那位|这位|那|这)?)?"
    r"(?P<label>[一-龥]{2,8}?)(?:(?:从此|自此)?(?:改名|改称)|"
    r"(?(giver)|被)(?:赐名|取名|起名)|的?(?:法号|法名|道号))"
    r"(?:为|是|叫做?|曰)?[“「『‘]?(?P<name>[一-龥]{2,6})[”」』’]?(?=[。！；，,]|$)"
)
_GRANT_TO_YOU = re.compile(
    r"^[“「『](?:从今以后|从此以后|从今日起|今后|以后)[，,]?你(?:就|便)叫(?:做|作)?([一-龥]{2,6})[。！!][”」』]$"
)
_RECIPIENT = re.compile(
    r"(?:^|[。！；])[一-龥]{1,6}?(?:对着?|向|看了看|望着)(?:那位|这位|那|这)?"
    r"([一-龥]{2,8}?)[，,]?(?:说|道|说道|笑道)[：:]$"
)
_OFFER = re.compile(
    r"[与给为替]你[起取赐]个?(?:法名|法号|道号)(?:叫[做作]?|为)?[‘「『]?([一-龥]{3,6})"
)
_ACCEPT = re.compile(
    r"^[“「『](?:好[！!，,])*(?:自今|从今(?:以后)?|从此)[，,]?我?(?:就|便)叫[做作]?"
    r"([一-龥]{3,6}?)也?[。！!][”」』]$"
)
_SIGNATURE = re.compile(
    r"^[“「『]我(?:今|本)?姓([一-龥])[，,](?:法名|法号|道号)([一-龥]{2,5})[。！!][”」』]$"
)


def role_declarations(text: str) -> Iterable[re.Match[str]]:
    for clause in re.split(r"[。！？；，,!?;\n]", text):
        if match := ROLE_NAMING.fullmatch(clause.strip()):
            yield match


def disputed_signatures(
    names: set[str], narration: list[str], owners: dict[str, set[str]]
) -> set[str]:
    disputed = {
        name
        for name in names
        if len(owners.get(name, ())) > 1 or _multiple_holders(name, narration)
    }
    for match in (m for text in narration for m in role_declarations(text)):
        label, holder = match["label"], match["name"]
        if label not in names or holder == label:
            continue
        owners.setdefault(label, set()).add(holder)
        if len(owners[label]) > 1 or (
            match.start("label") > len(match["pointing"] or "") and holder not in names
        ):
            disputed.add(label)
    return disputed


def name_grants(document: SourceDocument) -> list[_NameReveal]:
    """Require the recipient in the naming clause or in its immediately preceding tag."""
    found = []
    contexts = None
    accepted: dict[str, list[_NameReveal]] = {}
    for i, seg in enumerate(document.segments):
        if seg.kind == "narration":
            if not re.search("改名|改称|赐名|取名|起名|法号|法名|道号", seg.text):
                continue
            text = seg.text
            end = seg
            if i + 1 < len(document.segments):
                nxt = document.segments[i + 1]
                if nxt.paragraph_id == seg.paragraph_id and re.fullmatch(
                    r"[“「『][一-龥]{2,6}[”」』]", nxt.text
                ):
                    text += nxt.text
                    end = nxt
            for match in _GRANT.finditer(text):
                if not _UNRELIABLE.search(match[0]):
                    sid = end.id if match.end() > len(seg.text) else seg.id
                    found.append(
                        _NameReveal(match["label"], match["name"], seg.paragraph_id, sid, match[0])
                    )
            continue
        if not i or seg.kind != "quote" or seg.continues_from:
            continue
        match = (
            _GRANT_TO_YOU.match(seg.text) or _ACCEPT.match(seg.text) or _SIGNATURE.match(seg.text)
        )
        if not match:
            continue
        if contexts is None:
            contexts = quote_contexts(document)
        tag = document.segments[i - 1]
        if (
            tag.kind != "narration"
            or tag.paragraph_id != seg.paragraph_id
            or seg.id in contexts
            or _UNRELIABLE.search(tag.text)
        ):
            continue
        if match.re is _GRANT_TO_YOU:
            recipient = _RECIPIENT.search(tag.text)
            if recipient and not re.search("和|与|及|们|让|给", recipient[1]):
                found.append(
                    _NameReveal(
                        recipient[1], match[1], seg.paragraph_id, seg.id, recipient[0] + seg.text
                    )
                )
            continue
        if len(seg.attribution_cues) != 1:
            continue
        cue = seg.attribution_cues[0]
        if (
            cue.narration_segment_id != tag.id
            or cue.verb not in _DECLARATIVE_VERBS
            or cue.is_inner_monologue
        ):
            continue
        label = speech_subject_clause(cue, tag)
        if match.re is _SIGNATURE:
            # The recipient must sign the short name and supply the matching surname.
            if label == match[2]:
                full = match[1] + label
                found.extend(
                    replace(claim, name=label, full_name=full, confirmation=seg.paragraph_id)
                    for claim in accepted.get(full, ())
                )
        elif i >= 2:
            offer = document.segments[i - 2]
            if (
                offer.kind == "quote"
                and offer.paragraph_id == seg.paragraph_id
                and offer.id not in contexts
                and _OFFER.findall(offer.text) == [match[1]]
                and not any(
                    _UNRELIABLE.search(s.text)
                    for s in document.segments[max(0, i - 3) : i - 1]
                    if s.paragraph_id == seg.paragraph_id
                )
            ):
                accepted.setdefault(match[1], []).append(
                    _NameReveal(
                        label,
                        match[1],
                        seg.paragraph_id,
                        offer.id,
                        offer.text + tag.text + seg.text,
                    )
                )
    return [
        proof
        for proof in found
        if proof.label != proof.name
        and proof.label not in PRONOUN_STOPWORDS
        and proof.name not in _GENERIC_TERMS
        and not (_NON_NAME.search(proof.name) or _ROLE.fullmatch(proof.name))
    ]


def continuing_speaker(
    subject: str,
    pids: set[str],
    candidates: Iterable[RawCharacterCandidate | EntityCharacter],
    paragraphs: list[Paragraph],
    order: dict[str, int],
) -> RawCharacterCandidate | EntityCharacter | None:
    """A short reprise of one locally signed description need not create a new actor."""
    if len(subject) < 2 or not pids or not pids <= order.keys():
        return None
    reprise = re.compile(
        r"^(?:这|那)?" + re.escape(subject) + r"(?:又|再|继续|接着)(?:说|道|问|答|喊)"
    )
    if not all(reprise.match(paragraphs[order[pid]].text) for pid in pids):
        return None
    owners = []
    for c in candidates:
        names = {c.name} if isinstance(c, RawCharacterCandidate) else {c.display_name, *c.aliases}
        owners.extend((name, c) for name in names if name.endswith("的" + subject))
    if len(owners) != 1:
        return None
    name, owner = owners[0]
    longer = re.compile(r"(?:^|[。！？；，])" + re.escape(name) + r"(?:说|道|问|答|喊|叫)")
    for pid in pids:
        i = order[pid]
        for p in reversed(paragraphs[max(i - 4, 0) : i]):
            if p.is_heading or p.chapter_id != paragraphs[i].chapter_id:
                return None
            if subject in p.text:
                if (
                    p.id in owner.mention_paragraphs
                    and longer.search(p.text)
                    and p.text.count(subject) == 1
                ):
                    break
                return None
        else:
            return None
    return owner


def introduced_names(document: SourceDocument) -> dict[str, str]:
    """A literal self-report names its speaker, but cannot by itself merge two people."""
    names = {}
    plain = {}
    for i, seg in enumerate(document.segments):
        if seg.kind != "quote" or seg.continues_from:
            continue
        match = (
            _INTRODUCTION.match(seg.text)
            or _ROLE_INTRO.match(seg.text)
            or _PLAIN_INTRO.match(seg.text)
        )
        if not match or any(c.is_inner_monologue for c in seg.attribution_cues):
            continue
        name = match["name"]
        if (
            name in _GENERIC_TERMS
            or _NON_NAME.search(name)
            or re.match(r"^[^。！!]*[？?]", seg.text)
            or any(
                _UNRELIABLE.search(s.text)
                for s in document.segments[max(0, i - 1) : i + 2]
                if s.paragraph_id == seg.paragraph_id
            )
        ):
            continue
        if match.re is _PLAIN_INTRO:
            if not _ROLE.fullmatch(name):
                plain[seg.id] = (name, seg.paragraph_id)
        else:
            names[seg.id] = name
    contexts = quote_contexts(document) if plain or names else {}
    if plain:
        # “我是…” may simply describe a job. Require an independent signed line.
        signed = extract_open_speech_subjects(document, excluded=set(contexts))
        chapters = {p.id: p.chapter_id for p in document.paragraphs}
        for sid, (name, pid) in plain.items():
            if any(chapters[p] == chapters[pid] for p in signed.get(name, set()) - {pid}):
                names[sid] = name
    for sid in contexts:
        names.pop(sid, None)
    return names


def _direct_signature(cue: AttributionCue, tag: Segment, labels: set[str]) -> str | None:
    clause = speech_subject_clause(cue, tag)
    possible = [
        clause[:i]
        for i in range(2, min(12, len(clause)) + 1)
        if clause[:i] in labels and _SPEAKING_ACTION.fullmatch(clause[i:])
    ]
    return possible[0] if len(possible) == 1 else None


def _question_answer_pairs(
    document: SourceDocument, segments: dict[str, Segment], labels: set[str]
) -> set[frozenset[str]]:
    """An explicitly signed question and answer are evidence of two people."""
    pairs = set()
    question = None
    quoted_tag = {}
    order = {p.id: i for i, p in enumerate(document.paragraphs)}
    for i, seg in enumerate(document.segments):
        if seg.kind != "quote":
            continue
        # A quoted name can sign the next turn without interrupting the exchange.
        if not seg.attribution_cues and seg.text[1:-1] in labels and i + 2 < len(document.segments):
            tag, turn = document.segments[i + 1 : i + 3]
            if tag.paragraph_id == seg.paragraph_id and any(
                c.type == "pre"
                and c.narration_segment_id == tag.id
                and tag.text.rstrip("：:，,") == c.verb
                for c in turn.attribution_cues
            ):
                quoted_tag[tag.id] = seg.text[1:-1]
                continue
        previous, question = question, None
        if len(seg.attribution_cues) != 1:
            continue
        cue = seg.attribution_cues[0]
        tag = segments.get(cue.narration_segment_id or "")
        if not tag or cue.is_inner_monologue or cue.type == "inner":
            continue
        if not (actor := quoted_tag.get(tag.id) or _direct_signature(cue, tag, labels)):
            continue
        if "问" in cue.verb:
            question = (actor, order[seg.paragraph_id])
        elif (
            previous
            and order[seg.paragraph_id] - previous[1] <= 1
            and ("答" in cue.verb or cue.verb == "回应")
        ):
            pairs.add(frozenset((previous[0], actor)))
    return pairs


def _self_introduction(
    quote: Segment,
    segments: dict[str, Segment],
    labels: set[str],
    previous: Segment | None,
    name: str,
) -> _NameReveal | None:
    """Require a single adjacent signature with a directly identifiable speaker."""
    if not quote.attribution_cues:
        if (
            not previous
            or previous.kind != "narration"
            or previous.paragraph_id != quote.paragraph_id
            or not previous.text.endswith(("：", ":"))
        ):
            return None
        text = previous.text
        subjects = [
            text[:i]
            for i in range(2, min(12, len(text)) + 1)
            if text[:i] in labels and delivery_kind(text[i:]) == "delivery_beat"
        ]
        if len(subjects) != 1:
            return None
        return _NameReveal(subjects[0], name, quote.paragraph_id, quote.id, text + quote.text)
    if len(quote.attribution_cues) != 1:
        return None
    cue = quote.attribution_cues[0]
    tag = segments.get(cue.narration_segment_id or "")
    if (
        not tag
        or cue.type not in {"pre", "post"}
        or cue.is_inner_monologue
        or cue.verb not in _DECLARATIVE_VERBS
        or tag.text[cue.char_end - tag.char_start :].strip("，。：！,.:! \n")
        or _UNRELIABLE.search(tag.text)
        or re.match(r"^[^。！!]*[？?]", quote.text)
    ):
        return None
    label = _direct_signature(cue, tag, labels)
    if not label:
        return None
    excerpt = tag.text + quote.text if cue.type == "pre" else quote.text + tag.text
    return _NameReveal(label, name, quote.paragraph_id, quote.id, excerpt)


def _intro_only_description(label: str, pid: str, paragraphs: list[Paragraph]) -> bool:
    """A bare description may cover the introduction and a single preceding entrance only."""
    uses = [(i, p) for i, p in enumerate(paragraphs) if label in p.text]
    if not uses or len(uses) > 2:
        return False
    index, intro = uses[-1]
    if intro.id != pid or not intro.text.startswith(label) or intro.text.count(label) != 1:
        return False
    if len(uses) == 1:
        return True
    earlier, entry = uses[0]
    return bool(
        earlier + 1 == index
        and entry.chapter_id == intro.chapter_id
        and entry.text.count(label) == 1
        and (
            re.search(
                r"(?<![另又每])一[个位名](?:[一-龥]{1,8}的)?" + label + r"[。！!]$", entry.text
            )
            or re.fullmatch(
                r"另?一[个位名]" + label + r"(?:从[一-龥]{1,6})?[走跑赶]来[。！!]", entry.text
            )
        )
    )


def quoted_nicknames(
    document: SourceDocument, names: set[str]
) -> list[tuple[_NameReveal, set[str]]]:
    """An unsigned quoted epithet must recur and directly precede an attested name."""
    uses: dict[str, set[str]] = {}
    claims = []
    for i, (term, tail) in enumerate(pairwise(document.segments)):
        if (
            term.kind != "quote"
            or term.attribution_cues
            or term.continues_from
            or tail.kind != "narration"
            or term.paragraph_id != tail.paragraph_id
            or not (word := re.fullmatch(r'[“‘「『"]([一-龥]{2,6})[”’」』"]', term.text))
            or word[1] in _GENERIC_TERMS
        ):
            continue
        label = word[1]
        uses.setdefault(label, set()).add(term.paragraph_id)
        match = re.match(r"([一-龥]{2,8})(?=[，,。；！？]|$)", tail.text)
        if match and match[1] in names and label != match[1]:
            if i and document.segments[i - 1].paragraph_id == term.paragraph_id:
                lead = re.split("[。！？；]", document.segments[i - 1].text)[-1]
                if _UNRELIABLE.search(lead) or lead.endswith(("：", ":")):
                    continue
            claims.append(
                _NameReveal(label, match[1], tail.paragraph_id, tail.id, term.text + match[1])
            )
    return [(c, uses[c.label]) for c in claims if len(uses[c.label]) > 1]


def _find_name_reveals(
    clean: list[RawCharacterCandidate],
    document: SourceDocument,
    sentences: list[str],
    disclosure_subjects: dict[str, str],
) -> dict[str, _NameReveal]:
    """Promote only a one-to-one, source-attested link between cast members."""
    names = {c.name for c in clean if c.mention_count > 0}
    labels = names | {c.default_anonymous_label for c in clean if c.default_anonymous_label}
    segments = {s.id: s for s in document.segments}
    claims: dict[str, dict[str, _NameReveal]] = {}
    owners: dict[str, set[str]] = {}
    introductions = introduced_names(document)
    nicknames = {proof.segment_id: proof for proof, _ in quoted_nicknames(document, names)}
    signed = {}
    for i, seg in enumerate(document.segments):
        if (nicknames or disclosure_subjects) and len(seg.attribution_cues) == 1:
            cue = seg.attribution_cues[0]
            tag = segments.get(cue.narration_segment_id or "")
            if (
                tag
                and cue.type in {"pre", "post"}
                and not cue.is_inner_monologue
                and not _UNRELIABLE.search(tag.text)
                and (actor := _direct_signature(cue, tag, labels))
            ):
                signed.setdefault(actor, (tag.paragraph_id, tag.id))
        if seg.kind == "narration":
            proofs = [
                _NameReveal(m["label"], m["name"], seg.paragraph_id, seg.id, m[0])
                for m in _NARRATED_NAME.finditer(seg.text)
            ]
            if nickname := nicknames.get(seg.id):
                proofs.append(replace(nickname, prior_signature=signed.get(nickname.name)))
        elif seg.id in introductions and seg.id in disclosure_subjects:
            name = introductions[seg.id]
            label = disclosure_subjects[seg.id]
            if label not in signed or name in signed:
                continue
            proofs = [
                _NameReveal(
                    label,
                    name,
                    seg.paragraph_id,
                    seg.id,
                    document.segments[i - 1].text + seg.text,
                    confirmation=signed[label][0],
                )
            ]
        elif seg.id in introductions and (
            proof := _self_introduction(
                seg,
                segments,
                labels,
                document.segments[i - 1] if i else None,
                introductions[seg.id],
            )
        ):
            proofs = [proof]
        else:
            continue
        for proof in proofs:
            if proof.label in labels and proof.label != proof.name:
                claims.setdefault(proof.label, {}).setdefault(proof.name, proof)
                owners.setdefault(proof.name, set()).add(proof.label)
    # A short signature needs an independent full name in the same chapter.
    chapters = {p.id: p.chapter_id for p in document.paragraphs}
    for sid, name in introductions.items():
        if name not in names or name in owners:
            continue
        intro = segments[sid]
        titles = [name + t for t in ("教授", "医生", "老师", "主任", "经理") if name + t in names]
        if len(titles) == 1 and titles[0] not in introductions.values():
            label = titles[0]
            claims.setdefault(label, {})[name] = _NameReveal(
                label, name, intro.paragraph_id, sid, intro.text
            )
            owners.setdefault(name, set()).add(label)
            continue
        short = name[-2:]
        if (
            len(name) < 4
            or short not in names
            or short in introductions.values()
            or any(n not in (name, short) and n.endswith(short) for n in labels)
        ):
            continue
        full_in = set()
        signatures = set()
        for s in document.segments:
            chapter = chapters[s.paragraph_id]
            if name in s.text and s.kind == "narration" and s.char_start >= intro.char_end:
                full_in.add(chapter)
            rest = s.text.replace(name, "")
            if short not in rest:
                continue
            if s.char_start < intro.char_start or re.search(
                r"[一-龥]{2,}" + re.escape(short), rest
            ):
                signatures.clear()
                break
            if s.kind == "narration" and re.match(
                re.escape(short) + r"(?:忽然|又|便)?(?:说|道|问|答|喊|出声)", s.text
            ):
                signatures.add(chapter)
        if signatures and signatures <= full_in:
            proof = _NameReveal(short, name, intro.paragraph_id, sid, intro.text)
            claims.setdefault(short, {})[name] = proof
            owners.setdefault(name, set()).add(short)
    if not claims:
        return {}
    distinct = _question_answer_pairs(document, segments, labels)
    result = {}
    for label, options in claims.items():
        if len(options) != 1 or label in owners or _ROLE.fullmatch(label):
            continue
        name, proof = next(iter(options.items()))
        if label in _GENERIC_TERMS and not (
            label in _DESCRIPTIONS
            and proof.segment_id in introductions
            and _intro_only_description(label, proof.paragraph_id, document.paragraphs)
        ):
            continue
        if (
            name in names
            and name not in claims
            and name not in _GENERIC_TERMS
            and not _ROLE.fullmatch(name)
            and len(owners[name]) == 1
            and not _multiple_holders(label, sentences)
            and frozenset((label, name)) not in distinct
            and not any(
                c.name not in (name, label)
                and (label in c.aliases or label == c.default_anonymous_label)
                for c in clean
            )
            and not _interacting_names(label, name, sentences)
        ):
            result[label] = proof
    return result


def _add_address_terms(
    characters: list[EntityCharacter],
    visible_text: str,
    sentences: list[str],
    registry: dict[str, str],
    by_name: dict[str, EntityCharacter],
) -> None:
    ranks = (
        (_FEMALE_RANK_RE, ("婶", "嫂", "太太", "奶奶", "夫人")),
        (_MALE_RANK_RE, ("叔", "伯", "老爷", "爷")),
    )
    all_known_names = {name for ch in characters for name in (ch.display_name, *ch.aliases) if name}
    shared = _ambiguous_ranks(all_known_names)
    for ch in characters:
        for name in (ch.display_name, *ch.aliases):
            for pattern, suffixes in ranks:
                match = pattern.match(name)
                if match is None or (pattern is _MALE_RANK_RE and match[1] + "叔" in shared):
                    continue
                for suffix in suffixes:
                    alias = match.group(1) + suffix
                    if (
                        alias in all_known_names
                        or alias not in visible_text
                        or _interacting_names(name, alias, sentences)
                    ):
                        continue
                    ch.aliases.append(alias)
                    all_known_names.add(alias)
                    registry[alias] = ch.id

    for term in sorted(LOCAL_TERMS):
        owners = [
            ch
            for ch in characters
            if any(n.endswith(term) and n != term for n in (ch.display_name, *ch.aliases))
        ]
        if len(owners) == 1 and term not in by_name and term not in owners[0].address_terms:
            owners[0].address_terms.append(term)
        if term not in by_name:
            registry.pop(term, None)


def _index_aliases(characters, registry, redirects, by_name) -> dict[str, str]:
    alias_owners: dict[str, list[EntityCharacter]] = {}
    for ch in characters:
        if ch.id in ("char_crowd", "char_unknown"):
            continue
        # An unresolved suggestion must not shadow another character's primary name.
        ch.aliases = [alias for alias in ch.aliases if alias not in by_name]
        for name in dict.fromkeys([ch.display_name, *ch.aliases]):
            alias_owners.setdefault(name, []).append(ch)
    char_alias_to_canon: dict[str, str] = {}
    for alias, owners in alias_owners.items():
        if len(owners) == 1:
            owner = owners[0]
            char_alias_to_canon[alias] = owner.display_name
            if registry.get(alias) not in redirects:
                registry[alias] = owner.id
        elif alias not in by_name or len({c.id for c in owners if c.display_name == alias}) > 1:
            registry.pop(alias, None)
    return char_alias_to_canon
