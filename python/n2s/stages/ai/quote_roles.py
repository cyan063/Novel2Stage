"""Source evidence for words outside the current conversation."""

import re
from typing import NamedTuple

from n2s.core.models_internal import Paragraph, ScenePlan, Segment, SourceDocument
from n2s.ingest.cues import PRIVATE_VERBS
from n2s.stages.ai.cast_refs import CharacterRefs
from n2s.stages.ai.s4_context import AnnotationScope

WRITTEN = re.compile(
    r"(?:《[^《》\n]{1,40}》(?:中|上|里)?(?:写道|记载|曰|云|说)|"
    r"(?:公告|告示牌?|通知|招牌|纸条|字条|碑文|便笺|布告|屏幕|信|书信|书|表|历|门|墙|纸|黑板|牌子)"
    r"(?:上|中|里)?(?:写着|写道|写有|印着|载明|显示|曰|云)|"
    r"(?:上面|上头|背面|正面)(?:写着|写有|印着))[：:，,]?\s*$"
)
_RECALL = re.compile(
    r"(?:想起|记起|记得|回忆起|回想起|耳边又?响起|脑海[里中]?又?(?:浮现|响起))"
    r"[^。！？；，,：:]{0,32}(?:说过|叮嘱过|问过|曾(?:对[一-龥]{1,6})?说|"
    r"说的话|的话|那句话|那句|的声音|的叮嘱)[：:，,]?$"
)
_UNSPOKEN = re.compile(
    r"(?:(?:总不能|哪能|怎么能|差点儿?|险些|本想|原想|很想|真想)"
    r"(?:对[一-龥]{1,6})?(?:说|问|回答|脱口而出)|"
    r"(?:没|未|没有|不曾)(?:能)?(?:说|问|喊)出口(?:的(?:话|一句话))?(?:是)?)[，,：:]?$"
)
_REHEARSAL = re.compile(
    r"(?:(?:脑海|脑子|心里|心中|脑中)[^。！？；，,：:]{0,8}(?:预演|演练|模拟|排练)|"
    r"(?:预想|假想|想象|设想)(?:中|里|着|了)?(?:的)?(?:问答|对话|问题|回答|情景)|"
    r"(?:问题|道题|提问|回答|答案)(?:本来|原本|分明|明明)?(?:应当|应该|本该|本应)是)"
    r"(?:了?(?:一遍|一番)|这样的?)?[：:，,]?$"
)
_NEXT = re.compile(
    r"(?:或(?:者)?|又或(?:者)?|(?:第[一二三四五六七八九十百\d]+(?:道|个)?)?"
    r"(?:题|问题)的答案是|(?:我|[他她]|[一-龥]{2,4})(?:可能|也许|大概)?会"
    r"(?:问|说|回答|反问|答道|问道|说道))[：:，,]?$"
)
_REACTION = re.compile(r"愣|怔|一惊|吃惊|惊讶|出神|发呆|沉思|思索|沉默|低头|转过身|皱眉|心[里中头]")
_REFLECTION = re.compile(r"心思|念头|脑海|思绪|若有所思|暗自|思忖|腹诽|心里|心中|心头")
_QUOTED_SUBJECT = re.compile(r"(?:也是|却是|(?:出来|进来|回去|离开|出现)(?:时|后)[，,])")
_QUOTED_SOUND = re.compile(r"地(?:笑|哭|叫|喊|响|叹|一声)")
REPORTED = {"imagined_exchange", "remembered_speech", "written_citation", "unspoken"}


class QuoteContext(NamedTuple):
    kind: str
    tag: Segment

    @property
    def role(self) -> str:
        return (
            "mention"
            if self.kind in ("written_citation", "remembered_speech", "quoted_term")
            else "inner"
        )


def quote_contexts(
    document: SourceDocument, scenes: dict[str, ScenePlan] | None = None
) -> dict[str, QuoteContext]:
    """Only a marked continuation can extend a rehearsal beyond its opening quote."""
    paragraphs = {p.id: p for p in document.paragraphs}
    segments = document.segments
    result = {}
    rehearsal = None
    lead = None
    for i, s in enumerate(segments):
        if i and s.paragraph_id != segments[i - 1].paragraph_id:
            left, right = paragraphs[segments[i - 1].paragraph_id], paragraphs[s.paragraph_id]
            if (
                left.chapter_id != right.chapter_id
                or left.is_heading
                or right.is_heading
                or (scenes and scenes.get(left.id) != scenes.get(right.id))
                or document.text[left.char_end : right.char_start].strip()
            ):
                lead = rehearsal = None
        if s.kind == "narration":
            if _REHEARSAL.search(s.text):
                rehearsal = QuoteContext("imagined_exchange", s)
            elif (
                rehearsal
                and not _NEXT.fullmatch(s.text)
                and not re.fullmatch(r"[呢啊呀吧嘛]?[，,。！？!?…]+", s.text)
            ):
                rehearsal = None
            lead = s
            continue
        if s.continues_from in result:
            result[s.id] = result[s.continues_from]
            lead = None
            continue
        prefix = lead.text.strip() if lead else ""
        if lead and lead.paragraph_id != s.paragraph_id and not prefix.endswith(("：", ":")):
            prefix = ""
        following = segments[i + 1] if i + 1 < len(segments) else None
        suffix = following.text if following and following.paragraph_id == s.paragraph_id else ""
        context = None
        if prefix and WRITTEN.search(prefix):
            context = QuoteContext("written_citation", lead)
        elif prefix and _RECALL.search(prefix):
            context = QuoteContext("remembered_speech", lead)
        elif rehearsal and (lead is rehearsal.tag or _NEXT.fullmatch(prefix)):
            context = rehearsal
        elif prefix and (
            _UNSPOKEN.search(prefix)
            or (
                re.search(r"想(?:说|问)[：:，,]?$", prefix)
                and re.match(
                    r"[，,。]?(?:却|但|可)?(?:没有|没|未)(?:说出口|问出口|发出声音|出声)", suffix
                )
            )
        ):
            context = QuoteContext("unspoken", lead)
        elif (
            not prefix.endswith(("：", ":"))
            and re.fullmatch(r'[“‘「『"][一-龥]{1,8}[”’」』"]', s.text)
            and (
                _QUOTED_SOUND.match(suffix)
                or (not s.attribution_cues and _QUOTED_SUBJECT.match(suffix))
            )
        ):
            context = QuoteContext("quoted_term", s)
        elif len(s.attribution_cues) == 1 and s.attribution_cues[0].verb in PRIVATE_VERBS:
            cue = s.attribution_cues[0]
            tag = following if cue.type == "post" else lead
            if tag and cue.narration_segment_id == tag.id:
                context = QuoteContext("private_thought", tag)
        if context:
            result[s.id] = context
        rehearsal = context if context and context.kind == "imagined_exchange" else None
        lead = None
    return result


def _neighbor(scope: AnnotationScope, i: int, j: int) -> Paragraph | None:
    paragraphs = scope.document.paragraphs
    if not 0 <= j < len(paragraphs):
        return None
    p, other = paragraphs[i], paragraphs[j]
    if (
        other.is_heading
        or p.is_heading
        or p.chapter_id != other.chapter_id
        or scope.scenes.get(p.id) != scope.scenes.get(other.id)
        or abs(scope.original_order[p.id] - scope.original_order[other.id]) != 1
    ):
        return None
    return other


def uncertain_quotes(scope: AnnotationScope, targets: set[str]) -> dict[str, str]:
    """Nearby reflection merits a reread, but cannot prove that a voice was silent."""

    def narration(i: int, j: int) -> str:
        other = _neighbor(scope, i, j)
        if not other or any(part.kind == "quote" for part in scope.grouped.get(other.id, ())):
            return ""
        return other.text

    result = {}
    for i, p in enumerate(scope.document.paragraphs):
        parts = scope.grouped.get(p.id, ())
        turns = [s for s in parts if s.kind == "quote"]
        if len(turns) != 1 or turns[0].id not in targets:
            continue
        s = turns[0]
        if s.attribution_cues or s.continues_from:
            continue

        before = (narration(i, i - 1) + " " + p.text[: s.char_start - p.char_start])[-100:]
        after = (p.text[s.char_end - p.char_start :] + " " + narration(i, i + 1))[:100]
        if _REFLECTION.search(before) or _REFLECTION.search(after):
            result[s.id] = f"{before}⟦{s.text}⟧{after}"
    return result


def reflective_turn(
    scope: AnnotationScope, refs: CharacterRefs, turn: Segment
) -> QuoteContext | None:
    """A silent aside needs the same viewpoint on both sides of an unsigned turn."""
    i = refs.paragraph_order[turn.paragraph_id]
    prior, following = _neighbor(scope, i, i - 1), _neighbor(scope, i, i + 1)
    parts = scope.grouped[turn.paragraph_id]
    if not prior or not following or len(parts) != 2 or parts[0] != turn:
        return None
    if any(
        len(scope.grouped[p.id]) != 1 or scope.grouped[p.id][0].kind != "narration"
        for p in (prior, following)
    ):
        return None
    tail = parts[1].text
    if not (
        re.search(r"沉思|出神|叹了?口气|思索|若有所思|发呆", prior.text)
        and re.match(r"^[他她](?!们)", tail)
        and re.search(r"打量|端详|凝视|望着|注视|看着", tail)
        and not re.search(
            r"说|问(?!题)|答|喊|叫|听|应声|开口|出声|回应", prior.text + tail + following.text[:100]
        )
        and not re.search(r"[你您？?！!]", turn.text)
    ):
        return None
    names = set(refs.mentions(prior.text))
    if len(names) != 1:
        return None
    name = names.pop()
    reflection = re.search(r"(?:脑海|脑袋|脑子|心)[里中][^。！？]{0,14}念头", following.text[:100])
    if not reflection:
        return None
    lead = following.text[: reflection.start()]
    if name not in lead or any(lead.endswith(n) and n != name for n in refs.mentions(lead)):
        return None
    context = QuoteContext("private_thought", scope.grouped[prior.id][0])
    cid = refs.unique(name)
    return context if cid and thinker(context, scope, refs) == cid else None


def thinker(context: QuoteContext, scope: AnnotationScope, refs: CharacterRefs) -> str | None:
    """The viewpoint belongs to the thinker, even when they imagine somebody else's words."""
    tag = context.tag

    def subject(text: str) -> str | None:
        names = set(refs.mentions(text))
        if text.startswith("我") and not text.startswith(("我们", "我和", "我与", "我、")):
            return refs.unique("我")
        if len(names) != 1:
            return None
        name = names.pop()
        if not text.startswith(name) or text[len(name) :].startswith(("和", "与", "、", "被")):
            return None
        cid = refs.unique(name)
        if cid in refs.characters and not refs.characters[cid].is_episodic:
            return cid
        return None

    clause = re.split(r"[，,。！？；]", tag.text.rstrip("，,：:。！？"))[-1]
    if context.kind == "unspoken" and (modal := _UNSPOKEN.search(clause)):
        clause = clause[: modal.start()]
    if cid := subject(clause) or subject(tag.text):
        return cid
    if any(clause.startswith(name) for name in refs.mentions(clause)):
        return None
    pos = refs.paragraph_order[tag.paragraph_id]
    prev = _neighbor(scope, pos, pos - 1)
    if not prev:
        return None
    parts = scope.grouped[prev.id]
    if context.kind == "unspoken":
        signed = [part for part in parts if part.kind == "quote" and not part.continues_from]
        if len(signed) == 1 and not any(c.is_inner_monologue for c in signed[0].attribution_cues):
            owners = refs.tagged(signed[0], strong_only=True)
            if len(owners) == 1:
                return owners.pop()
    elif len(parts) == 1 and parts[0].kind == "narration" and _REACTION.search(prev.text):
        if not refs.mentions(tag.text):
            return subject(prev.text)
    return None
