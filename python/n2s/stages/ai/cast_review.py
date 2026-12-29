"""Review identity links and merge independently verified aliases."""

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations, pairwise

from pydantic import BaseModel, Field

from n2s.core.ids import paragraph_id
from n2s.core.models_internal import (
    EntityCharacter,
    EntityTable,
    Issue,
    MergeDecision,
    Paragraph,
    RawCharacterCandidate,
    Segment,
    SourceDocument,
)
from n2s.core.story_brief import UNCERTAIN_NARRATION
from n2s.llm import ContextOverflow, LLMClient, LLMOutputInvalid, LLMTransportError, PrivacyBlocked
from n2s.llm.prompts import load_prompt
from n2s.stages.ai.cast_names import (
    _DESCRIPTIONS,
    _GENERIC_TERMS,
    _ROLE,
    LOCAL_TERMS,
    _canonical_name,
    _interacting_names,
    _multiple_holders,
    _question_answer_pairs,
    canonical_forms,
    name_grants,
)


class S2MergeJudgeResponse(BaseModel):
    same_entity: bool = False
    confidence: float = Field(ge=0.0, le=1.0)
    canonical_name: str = ""
    variant_tag: str | None = None
    default_anonymous_label: str | None = None
    first_named_quote: str | None = None
    corroborating_quote: str | None = None


@dataclass
class S2Config:
    first_person_threshold: int = 1
    merge_review_threshold: float = 0.7
    prompt_version: str = "v1"


def _unique_title(name: str, alias: str, people: dict[str, EntityCharacter]) -> bool:
    return bool(
        2 <= len(name) <= 4
        and alias.startswith(name[0])
        and re.fullmatch(
            r"医生|大夫|老师|教授|主任|经理|警官|律师|师傅|护士|队长|先生|女士", alias[1:]
        )
        and not any(n not in (name, alias) and n.startswith(name[0]) for n in people)
    )


def paired_title_links(
    document: SourceDocument, people: dict[str, EntityCharacter], sentences: list[str]
) -> list[MergeDecision]:
    """Two named people alone, then one signed question and the other's immediate reply."""
    links = []
    paragraphs = document.paragraphs
    for i, p in enumerate(paragraphs[:-2]):
        if "只有" not in p.text:
            continue
        question, reply = paragraphs[i + 1 : i + 3]
        pair = re.match(
            r"^[一-龥]{1,8}(?:里|内|中)只有([一-龥]{2,4})[和与]([一-龥]{2,4})。", p.text
        )
        tag = re.match(
            r"^([一-龥]{2,4}?)(?:问道?|说道?|道)[：:][“「『].+[？?][”」』]$", question.text
        )
        if not pair or not tag or not (p.chapter_id == question.chapter_id == reply.chapter_id):
            continue
        alias = tag[1]
        if alias not in people or not all(n in people for n in pair.groups()):
            continue
        name, other = pair.groups()
        if not name.startswith(alias[0]):
            name, other = other, name
        if (
            name == other
            or alias in pair.groups()
            or name in _GENERIC_TERMS
            or _ROLE.fullmatch(name)
            or not _unique_title(name, alias, people)
            or not re.match(
                re.escape(other) + r"[^。！？：，、和与的被让]{0,12}[：:][“「『]", reply.text
            )
            or name in reply.text.split("：")[0]
            or re.search(
                r"电话|通话|传来|门外|进来|走进|离开|推门|屏幕|耳机|广播|音箱|视频|录音",
                p.text + question.text + reply.text,
            )
            or _interacting_names(name, alias, sentences)
            or _multiple_holders(alias, sentences)
            or sum(s.text.count(alias) for s in document.segments if s.kind == "narration") != 1
        ):
            continue
        links.append(
            MergeDecision(
                canonical_id=people[name].id,
                canonical_name=name,
                candidate_id=people[alias].id,
                merged_names=[name, alias],
                confidence=0.95,
                needs_review=False,
                evidence_paragraphs=[p.id, question.id, reply.id],
                evidence_excerpt=(p.text + question.text + reply.text)[:140],
                reason="原文限定在场两人，职称提问后另一人立即回答",
            )
        )
    return links


def _family_exchange(
    paragraphs: list[Paragraph], answer: int, caption: int, label: str, parent: str, child: str
) -> list[str]:
    """Tie the anonymous parent's answer to a caption naming the same child."""
    photo, title = paragraphs[caption - 1 : caption + 1]
    family = re.search(
        re.escape(parent) + r"(?:和|与|及)(女儿|儿子)" + re.escape(child), title.text
    )
    if not family or label not in {"男人", "男子", "女人", "女子"}:
        return []
    kin = "女儿|闺女" if family[1] == "女儿" else "儿子"
    kid = "姑娘|女孩|女童" if family[1] == "女儿" else "男孩|男童|小子"
    prior = [p for p in paragraphs[max(0, answer - 3) : answer] if not p.is_heading]
    if (
        len(prior) < 2
        or photo.text.count(label) != 1
        or paragraphs[answer].text.count(label) != 1
        or re.search(r"并非|不是|认错|写错|误认|弄错", title.text)
        or not re.fullmatch(
            r'[“「『"][^”」』"]*(?:我|俺)的?(?:' + kin + r')[^”」』"]*[？?][”」』"]', prior[-2].text
        )
        or not re.fullmatch(
            r'[“「『"](?:多大|几岁)(?:了|啦)?[？?][”」』"](?:我(?:问道?|脱口而出|追问道?)。)?',
            prior[-1].text,
        )
        or not re.search(
            label + r'(?:答道?|回答道?|说道?)[:：][“「『"][零一二两三四五六七八九十\d]+岁',
            paragraphs[answer].text,
        )
        or not re.search(r"照片|合照|相片", photo.text)
        or not re.search(
            label + r"[^。！？]{0,16}(?:肩上|抱着|背着|牵着)[^。！？]{0,12}(?:" + kid + ")",
            photo.text,
        )
        or not re.search(r"照片|合照|相片|背面|题字", title.text)
    ):
        return []
    # A later, unrelated use of the generic label would also inherit the redirect.
    for i, p in enumerate(paragraphs[: caption - 1]):
        if (
            label in p.text
            and i != answer
            and not (
                answer < i <= answer + 4
                and p.chapter_id == paragraphs[answer].chapter_id
                and p.text.count(label) == 1
                and re.match(label + r"又(?:问|说|答)", p.text)
            )
        ):
            return []
    return [prior[-2].id, prior[-1].id]


def _adjacent_reviews(
    document: SourceDocument,
    people: dict[str, EntityCharacter],
    decisions: list[MergeDecision],
    sentences: list[str],
) -> list[MergeDecision]:
    """Keep isolated forms of address or a shared acquaintance pending without corroboration."""
    facts = [
        d
        for d in decisions
        if not d.needs_review
        and d.confidence == 1
        and d.evidence_paragraphs
        and len(d.merged_names) == 2
        and d.canonical_name in people
    ]
    if not facts:
        return []
    paragraphs = document.paragraphs
    positions = {p.id: i for i, p in enumerate(paragraphs)}
    handled = {frozenset(d.merged_names) for d in decisions}
    opposed = _question_answer_pairs(document, {s.id: s for s in document.segments}, set(people))
    descriptions = people.keys() & _DESCRIPTIONS
    reviews = []
    # Candidate recall needs the first textual occurrence, even before a public introduction.
    for new in people:
        i = next((idx for idx, p in enumerate(paragraphs) if new in p.text), None)
        if not i or len(new) < 2 or new in _GENERIC_TERMS or _ROLE.fullmatch(new):
            continue
        previous, current = paragraphs[i - 1], paragraphs[i]
        if previous.chapter_id != current.chapter_id or new not in current.text:
            continue
        candidates = {}
        for fact in facts:
            known = fact.canonical_name
            if known in new or new in known:
                continue
            if (
                previous.text.startswith(known)
                and positions.get(people[known].first_named_paragraph or "", i) < i
                and _unique_title(known, new, people)
                and re.search(r'[：:][“‘「『"]', previous.text)
                and re.search(r'[“‘「『"]' + re.escape(new) + r"[，,！!]", current.text)
                and sum(p.text.count(new) for p in paragraphs) == 1
            ):
                # A directed gesture must have only one possible antecedent.
                gesture = re.fullmatch(
                    r"([一-龥]{2,4}?)(?:赶紧|连忙|急忙|轻轻)?(?:拉|推|拽|扯|拍|碰)了?[他她](?:一把|一下|的手|的肩膀)?",
                    re.split(r"[：:]", current.text, maxsplit=1)[0],
                )
                direct = bool(
                    gesture
                    and gesture[1] in people
                    and gesture[1] not in (known, new)
                    and not any(n != known and n in previous.text for n in people)
                    and not re.search(
                        r"电话|通话|录音|广播|屏幕|耳机|视频|喇叭|传来|离开", previous.text
                    )
                    and not re.search(r"不是|认错|叫错", current.text)
                    and re.search(r'[：:][“‘「『"]' + re.escape(new) + r"[，,！!]", current.text)
                )
                candidates[known, new] = (
                    "上一位发言人被拉住或触碰，紧接着用唯一同姓职称称呼"
                    if direct
                    else "相邻对白中以同姓职称称呼",
                    [previous.id, current.id],
                    direct,
                )
            if known not in current.text:
                continue
            for label in descriptions:
                if label not in previous.text or label in fact.merged_names:
                    continue
                j = positions.get(people[label].first_named_paragraph or "")
                if j is None or j >= i - 1:
                    continue
                earlier = paragraphs[j]
                if (
                    label in earlier.text
                    and any(n != known and n in earlier.text for n in fact.merged_names)
                    and not any(n in current.text for n in people if n not in (new, known))
                    and not any(label in p.text for p in paragraphs[i:])
                    and not _multiple_holders(label, sentences)
                ):
                    evidence = [previous.id, current.id, earlier.id, *fact.evidence_paragraphs]
                    reason = f"前后两处分别提及{'、'.join(fact.merged_names)}"
                    exchange = []
                    if positions.get(fact.evidence_paragraphs[0]) == i + 1 and re.search(
                        r'[“「『"]我(?:叫|名叫|是)' + re.escape(known), paragraphs[i + 1].text
                    ):
                        exchange = _family_exchange(paragraphs, j, i, label, new, known)
                    if exchange:
                        reason = "寻亲问答、合照题字与孩子的自我介绍互相印证"
                    candidates[new, label] = (reason, evidence + exchange, bool(exchange))
        if len(candidates) != 1:
            continue
        (name, alias), (reason, evidence, confirmed) = next(iter(candidates.items()))
        if frozenset((name, alias)) in handled | opposed or _interacting_names(
            name, alias, sentences
        ):
            continue
        reviews.append(
            MergeDecision(
                canonical_id=people[name].id,
                canonical_name=name,
                candidate_id=people[alias].id,
                merged_names=[name, alias],
                confidence=0.95 if confirmed else 0.5,
                needs_review=not confirmed,
                reason=reason,
                evidence_paragraphs=list(dict.fromkeys(evidence)),
                evidence_excerpt=current.text[:100],
            )
        )
    return reviews


def apply_name_grants(table: EntityTable, document: SourceDocument, edited: set[str]) -> None:
    grants = name_grants(document)
    if not grants:
        return
    people = {
        c.display_name: c for c in table.characters if table.id_registry.get(c.display_name) == c.id
    }
    texts = {p.id: p.text for p in document.paragraphs}
    sentences = re.split(r"[。！？!?；;\n]", "\n".join(texts.values()))
    labels = set(people) | {g.full_name for g in grants if g.full_name}
    opposed = _question_answer_pairs(document, {s.id: s for s in document.segments}, labels)
    handled = {frozenset(d.merged_names) for d in table.merge_decisions if not d.needs_review}
    for proof in grants:
        label, name = proof.label, proof.name
        pair = frozenset((label, name))
        if pair in handled or label not in people or name not in people:
            continue
        old, new = people[label], people[name]
        names = [name, label]
        if proof.full_name and proof.full_name != label:
            names.append(proof.full_name)
        members = [people[n] for n in names if n in people]
        if any(table.id_registry.get(n) in edited for n in names):
            continue
        handled.add(pair)
        # Only a signed acceptance can link a separately extracted full name.
        unique = (
            all(
                frozenset((a, b)) not in opposed and not _interacting_names(a, b, sentences)
                for a, b in combinations(names, 2)
            )
            and not any(_multiple_holders(n, sentences) for n in names)
            and (
                label not in _GENERIC_TERMS
                or (label in _DESCRIPTIONS and sum(t.count(label) for t in texts.values()) == 1)
            )
            and not _ROLE.fullmatch(label)
            and not any(
                set(names).intersection((g.label, g.name, g.full_name))
                and (g.label, g.name, g.full_name) != (label, name, proof.full_name)
                for g in grants
            )
            and all(
                c.display_name in people and people[c.display_name] is c
                for c in table.characters
                if c.display_name in names
            )
            and not any(
                c.display_name not in names
                and set(names).intersection(c.aliases)
                and not (proof.full_name and any(c.display_name in m.aliases for m in members))
                for c in table.characters
            )
        )
        if not unique and any(pair <= set(d.merged_names) for d in table.merge_decisions):
            continue
        table.merge_decisions.append(
            MergeDecision(
                canonical_id=new.id,
                canonical_name=name,
                candidate_id=old.id,
                merged_names=names,
                needs_review=not unique,
                confidence=1.0 if unique else 0.5,
                evidence_paragraphs=[proof.paragraph_id]
                + ([proof.confirmation] if proof.confirmation else []),
                evidence_excerpt=proof.excerpt,
                reason="原文赐名或改称" if unique else "赐名或改称存在身份冲突，请核对",
            )
        )
        if not unique:
            continue
        for other in members[1:]:
            _merge_character(new, other, people, table.characters, texts, table.id_redirects)
        # Keep one review per remaining pair, including claims against a former name.
        pending = set()
        kept = []
        member_ids = {c.id for c in members}
        for d in table.merge_decisions:
            if (
                d.needs_review
                and d.candidate_id
                and member_ids.intersection((d.canonical_id, d.candidate_id))
            ):
                if d.canonical_id in member_ids:
                    d.canonical_id, d.canonical_name = new.id, name
                if d.candidate_id in member_ids:
                    d.candidate_id = new.id
                ids = frozenset((d.canonical_id, d.candidate_id))
                if len(ids) == 1 or ids in pending:
                    continue
                pending.add(ids)
                d.merged_names = [name if n in names else n for n in d.merged_names]
            kept.append(d)
        table.merge_decisions = kept
        if proof.full_name:
            if proof.full_name not in new.aliases:
                new.aliases.append(proof.full_name)
            table.id_registry.setdefault(proof.full_name, new.id)
        new.default_anonymous_label = proof.label
        new.first_named_paragraph = proof.paragraph_id
        new.first_named_segment_id = proof.segment_id


def refresh_pending_links(table: EntityTable, document: SourceDocument, edited: set[str]) -> None:
    """Recheck existing suggestions on the effective cast without rewriting cached S2."""
    apply_name_grants(table, document, edited)
    pending = {
        (d.canonical_id, d.candidate_id): i
        for i, d in enumerate(table.merge_decisions)
        if d.needs_review
        and d.confidence == 0.5
        and d.candidate_id
        and d.evidence_paragraphs
        and not edited.intersection((d.canonical_id, d.candidate_id))
    }
    people = {
        c.display_name: c for c in table.characters if table.id_registry.get(c.display_name) == c.id
    }
    # Older tables parsed the rank in 三老爷 as a surname. Keep their ID for undo.
    titles = {n for n in people if len(n) == 3 and n.endswith("老爷")}
    confirmed = []
    if titles:
        forms = canonical_forms(
            document, {n for c in people.values() for n in (c.display_name, *c.aliases)}
        )
        for alias in sorted(titles):
            name = forms[alias]
            if name == alias or name not in people:
                continue
            old, new = people[alias], people[name]
            if edited.intersection((old.id, new.id)) or any(
                {old.id, new.id} == {d.canonical_id, d.candidate_id} for d in table.merge_decisions
            ):
                continue
            confirmed.append(
                MergeDecision(
                    canonical_id=new.id,
                    canonical_name=name,
                    candidate_id=old.id,
                    merged_names=[name, alias],
                    confidence=0.9,
                    needs_review=False,
                    reason="rule_alias_or_period",
                )
            )
    if not pending and not confirmed:
        return
    texts = {p.id: p.text for p in document.paragraphs}
    sentences = re.split(r"[。！？!?；;\n]", "\n".join(texts.values()))
    prior = [d for d in table.merge_decisions if (d.canonical_id, d.candidate_id) not in pending]
    for d in _adjacent_reviews(document, people, prior, sentences) if pending else ():
        index = pending.get((d.canonical_id, d.candidate_id))
        if d.needs_review or index is None:
            continue
        old = table.merge_decisions[index]
        if old.merged_names == d.merged_names and set(old.evidence_paragraphs) <= set(
            d.evidence_paragraphs
        ):
            confirmed.append(d)
    _apply_confirmed_links(
        confirmed, people, table.characters, sentences, texts, table.id_redirects, document
    )
    for d in confirmed:
        if not d.needs_review:
            if (d.canonical_id, d.candidate_id) in pending:
                table.merge_decisions[pending[d.canonical_id, d.candidate_id]] = d
            else:
                table.merge_decisions.append(d)


_RECIPROCAL = "独立片段互证并经身份复核"
_DISCLOSURE = "原文明确指认身份"
_SEPARATE = "分段引文核验称谓归属"


def _distinct_mentions(text: str, a: str, b: str) -> bool:
    full, short = sorted((a, b), key=len, reverse=True)
    return full in text and short in text.replace(full, " ")


def disclosure_segment(document: SourceDocument, decision: MergeDecision) -> Segment | None:
    """Locate the disclosed name even when its evidence spans narration and quoted text."""
    quote = decision.evidence_excerpt
    name = decision.canonical_name
    others = set(decision.merged_names) - {name}
    if not quote or not name or len(others) != 1:
        return None
    other = others.pop()
    if not other or not _distinct_mentions(quote, name, other):
        return None
    matches = [
        p
        for p in document.paragraphs
        if p.id in decision.evidence_paragraphs and quote in p.text and not p.is_heading
    ]
    if len(matches) != 1 or matches[0].text.count(quote) != 1:
        return None
    paragraph = matches[0]
    names = re.compile("|".join(map(re.escape, sorted((name, other), key=len, reverse=True))))
    index = next((m.start() for m in names.finditer(quote) if m[0] == name), None)
    if index is None:
        return None
    offset = paragraph.char_start + paragraph.text.index(quote) + index
    return next(
        (
            s
            for s in document.segments
            if s.paragraph_id == paragraph.id
            and s.char_start <= offset
            and offset + len(name) <= s.char_end
        ),
        None,
    )


def _competing_owner(a, b, groups, by_name) -> bool:
    pair = {a, b}
    short, full = sorted(pair, key=len)
    for name, person in by_name.items():
        if name not in pair and (
            (full.endswith(short) and name.endswith(short))
            or (full.startswith(short) and name.startswith(short))
        ):
            return True
        if name in pair or not pair.intersection(person.aliases):
            continue
        # A third card listing both forms together does not distinguish the two names.
        if (
            _ROLE.fullmatch(short)
            or not full.endswith(short)
            or not any(pair.issubset(c.aliases) for c in groups.get(name, ()))
        ):
            return True
    return False


def _continuous_selection(ids, paragraphs) -> bool:
    # A gap in selected chapters can hide a change of identity.
    if not ids or not all(re.fullmatch(r"p_\d+", pid) for pid in ids):
        return False
    numbers = [int(pid[2:]) for pid in ids]
    return all(paragraph_id(i) in paragraphs for i in range(min(numbers), max(numbers) + 1))


def _alias_passages(a, b, by_name, paragraphs, ids):
    labels = {a, b, *(n for n in by_name if a in n or b in n)}
    token = re.compile("|".join(map(re.escape, sorted(labels, key=len, reverse=True))))
    excerpts, mentions = {}, {}
    for pid in ids:
        text = paragraphs[pid].text
        hits = [m for m in token.finditer(text) if m[0] in (a, b)]
        if not hits:
            continue
        # Keep the name in view even when a long paragraph opens with unrelated text.
        anchor = max(hits, key=lambda m: len(m[0]))
        start = max(0, min(anchor.start() - 120, len(text) - 360))
        excerpts[pid] = text[start : start + 360]
        if not UNCERTAIN_NARRATION.search(excerpts[pid]):
            mentions[pid] = [
                (m[0], m.start() - start)
                for m in hits
                if start <= m.start() and m.end() <= start + 360
            ]
    return excerpts, mentions


def _independent_evidence(a, b, groups, paragraphs, mentions) -> list[str]:
    """Each of two disjoint S1 observations must anchor both names in the reviewed text."""
    pair = {a, b}

    def passages(name, alias):
        for c in groups[name]:
            if c.name != name or alias not in c.aliases:
                continue
            hits = {}
            for pid in sorted(c.mention_paragraphs):
                for hit, _ in mentions.get(pid, ()):
                    hits.setdefault(hit, pid)
            if hits.keys() == pair:
                yield (
                    min(c.mention_paragraphs),
                    max(c.mention_paragraphs),
                    sorted(set(hits.values())),
                )

    # Replaying the same chunks in a different order must retain the same evidence.
    a, b = sorted(pair)
    observations = sorted([*passages(a, b), *passages(b, a)])
    for (_, left_end, first), (right_start, _, second) in combinations(observations, 2):
        if left_end >= right_start:
            continue
        if {paragraphs[p].text for p in first}.intersection(paragraphs[p].text for p in second):
            continue
        support = sorted(first + second)
        if _continuous_selection(support, paragraphs):
            return support
    return []


def _quote_paragraph(excerpt, required, evidence, excerpts, mentions) -> str | None:
    if not excerpt:
        return None
    matches = [pid for pid in evidence if excerpt in excerpts[pid]]
    if len(matches) != 1 or excerpts[matches[0]].count(excerpt) != 1:
        return None
    pid = matches[0]
    start = excerpts[pid].index(excerpt)
    found = {
        name
        for name, pos in mentions.get(pid, ())
        if start <= pos and pos + len(name) <= start + len(excerpt)
    }
    return pid if required <= found else None


def _review_alias_links(
    by_name: dict[str, EntityCharacter],
    groups: dict[str, list[RawCharacterCandidate]],
    document: SourceDocument,
    sentences: list[str],
    *,
    config: S2Config,
    llm: LLMClient | None,
    work_title: str,
    issues: list[Issue],
    review_paragraphs: set[str] | None,
    prior_decisions: Sequence[MergeDecision],
) -> list[MergeDecision]:
    """Verify explicit naming or independently corroborated cross-chunk aliases."""
    paragraph_by_id = {p.id: p for p in document.paragraphs}
    template = load_prompt("s2_merge", config.prompt_version) if llm is not None else None
    reviewed_pairs: set[frozenset[str]] = set()
    threshold = max(config.merge_review_threshold, 0.9)
    proposals: list[MergeDecision] = []
    for name, character in by_name.items():
        for alias in character.aliases:
            other = by_name.get(alias) or by_name.get(_canonical_name(alias, by_name))
            if other is None or other.id == character.id:
                continue
            alias_core = other.display_name
            pair = frozenset((character.id, other.id))
            if pair in reviewed_pairs:
                continue
            reviewed_pairs.add(pair)
            evidence_pids = sorted(
                {
                    pid
                    for label in (name, alias_core)
                    for cand in groups[label]
                    for pid in cand.mention_paragraphs
                    if pid in paragraph_by_id and not paragraph_by_id[pid].is_heading
                }
            )
            excerpts, mentions = _alias_passages(
                name, alias, by_name, paragraph_by_id, evidence_pids
            )
            forms = {pid: {n for n, _ in hits} for pid, hits in mentions.items()}
            joint = [pid for pid, labels in forms.items() if len(labels) == 2]
            full, short = sorted((name, alias), key=len, reverse=True)
            blocked = (
                bool({name, alias_core} & (_GENERIC_TERMS | LOCAL_TERMS))
                or any(len(n) < 2 or _multiple_holders(n, sentences) for n in (name, alias_core))
                or _competing_owner(name, alias_core, groups, by_name)
                or (
                    len(evidence_pids) > 1
                    and not _continuous_selection(evidence_pids, paragraph_by_id)
                )
            )
            support = (
                _independent_evidence(name, alias, groups, paragraph_by_id, mentions)
                if not blocked and alias == alias_core
                else []
            )
            title = _ROLE.fullmatch(name) or _ROLE.fullmatch(alias_core)
            if title:
                # A bare title needs two independent observations of the same named holder.
                affiliations = {c.group for n in (name, alias_core) for c in groups[n] if c.group}
                blocked |= len(affiliations) > 1 or not (
                    support and full.endswith(short) and _ROLE.fullmatch(short)
                )
            evidence = support or joint[:3]
            separate = (
                not blocked
                and alias == alias_core
                and len(joint) < 2
                and (full.startswith(short) or full.endswith(short))
            )
            if separate and not support:
                # A full form may occur just once. Require an independent use of its short form.
                ids = [p for p in forms if forms[p]]
                nearby = min(
                    ((a, b) for a, b in pairwise(ids) if len(forms[a] | forms[b]) == 2),
                    key=lambda pair: abs(int(pair[0][2:]) - int(pair[1][2:])),
                    default=None,
                )
                if nearby:
                    # Keep the first independent references alongside the closest pair.
                    first = (next(p for p in ids if n in forms[p]) for n in (full, short))
                    evidence = sorted({*first, *nearby})
            corroboration = ""
            canonical = ""
            confidence = 0.5
            same = False
            quote = ""
            if review_paragraphs is not None and review_paragraphs.isdisjoint(evidence):
                # A verified old relationship can survive an append, subject to
                # the same source, competing owners and interaction checks below.
                for prior in prior_decisions:
                    if (
                        prior.needs_review
                        or prior.confidence < threshold
                        or {prior.canonical_id, prior.candidate_id} != pair
                        or set(prior.merged_names) != {name, alias_core}
                        or not prior.evidence_excerpt
                    ):
                        continue
                    if prior.reason == _RECIPROCAL and support == prior.evidence_paragraphs:
                        if not any(prior.evidence_excerpt in excerpts[pid] for pid in support):
                            continue
                        if _distinct_mentions(prior.evidence_excerpt, name, alias):
                            quote = prior.evidence_excerpt
                    elif (
                        prior.reason == (_SEPARATE if separate else _DISCLOSURE)
                        and len(prior.evidence_paragraphs) == 2
                        and set(prior.evidence_paragraphs)
                        <= (forms.keys() if separate else set(evidence))
                        and review_paragraphs.isdisjoint(prior.evidence_paragraphs)
                    ):
                        evidence = prior.evidence_paragraphs
                        quote = prior.evidence_excerpt
                        corroboration = excerpts[prior.evidence_paragraphs[1]]
                    else:
                        continue
                    canonical = prior.canonical_name
                    same = True
                    confidence = prior.confidence
                    break
            # A former alias may only become a separate candidate in the appended chunk.
            review_ids = evidence
            if title and not blocked:
                standalone = sorted(
                    {
                        p
                        for c in groups[short]
                        for p in c.mention_paragraphs
                        if short in forms.get(p, ())
                    }
                )
                review_ids = list(dict.fromkeys([*evidence, *standalone[:1]]))
            if review_paragraphs is not None and review_paragraphs.isdisjoint(evidence):
                current = next((pid for pid in forms if pid in review_paragraphs), None)
                if current and not same:
                    review_ids = list(dict.fromkeys([*review_ids, current]))
            if (
                llm is not None
                and template is not None
                and not blocked
                and not same
                and len(evidence) >= 2
                and (review_paragraphs is None or not review_paragraphs.isdisjoint(review_ids))
            ):
                # The most frequent profile can predate the window that identified this alias.
                description = next(
                    (
                        c.description
                        for c in groups[name]
                        if alias in c.aliases
                        and c.description
                        and not set(review_ids).isdisjoint(c.mention_paragraphs)
                    ),
                    character.description,
                )
                prompt = template.render(
                    work_title=work_title or document.source_name,
                    cand_a={"name": name, "aliases": [alias], "description": description},
                    cand_b={"name": alias_core, "aliases": [], "description": other.description},
                    evidence=[{"id": pid, "text": excerpts[pid]} for pid in review_ids],
                    separate=separate,
                    forms=forms,
                    full=full,
                    short=short,
                )
                try:
                    result = llm.complete_structured(
                        stage="s2_merge", prompt=prompt, output_model=S2MergeJudgeResponse
                    ).value
                    same = result.same_entity
                    quote = result.first_named_quote or ""
                    corroboration = result.corroborating_quote or ""
                    canonical = result.canonical_name
                    confidence = (
                        result.confidence if result.same_entity else 1.0 - result.confidence
                    )
                except (
                    LLMTransportError,
                    LLMOutputInvalid,
                    ContextOverflow,
                    PrivacyBlocked,
                ) as error:
                    issues.append(
                        Issue(
                            level="warning",
                            code="S2_LLM_FALLBACK",
                            message=f"S2 实体消歧 ({name}/{alias_core}) 待人工确认：{error}",
                            location=evidence[0],
                        )
                    )
            primary, secondary = name, alias_core
            reason = ""

            quote_ids = review_ids if separate else evidence
            proof = _quote_paragraph(
                quote, {full} if separate else {name, alias}, quote_ids, excerpts, mentions
            )
            confirmation = _quote_paragraph(
                corroboration, {short} if separate else {name, alias}, quote_ids, excerpts, mentions
            )
            if (
                not blocked
                and same
                and confidence >= threshold
                and canonical in (name, alias_core)
                and not _ROLE.fullmatch(canonical)
                and (not quote or proof)
                and (not corroboration or (confirmation and confirmation != proof))
            ):
                if support:
                    reason = _RECIPROCAL
                elif (
                    proof
                    and confirmation
                    and _continuous_selection([proof, confirmation], paragraph_by_id)
                ):
                    evidence = [proof, confirmation]
                    reason = _SEPARATE if separate else _DISCLOSURE
                if reason and canonical == alias_core:
                    primary, secondary = alias_core, name
            proposals.append(
                MergeDecision(
                    canonical_id=by_name[primary].id,
                    canonical_name=primary,
                    candidate_id=by_name[secondary].id,
                    evidence_paragraphs=evidence,
                    evidence_excerpt=quote
                    if proof
                    else (excerpts[evidence[0]][:100] if evidence else ""),
                    merged_names=[primary, secondary],
                    confidence=confidence,
                    needs_review=not reason,
                    reason=reason or ("称呼存在竞争或歧义" if blocked else "称呼关联待确认"),
                )
            )
    return proposals


def _apply_confirmed_links(
    decisions, by_name, characters, sentences, paragraph_text, redirects, document
) -> None:
    ready = [d for d in decisions if d.candidate_id and not d.needs_review]
    if not ready:
        return
    # Check competing owners, chains and interactions before mutating either identity.
    candidates = Counter(d.candidate_id for d in ready)
    people = {c.id: c for c in characters}
    groups = defaultdict(list)
    for d in ready:
        if d.candidate_id in people:
            groups[d.canonical_id].append(people[d.candidate_id])
    conflicts = set()
    opposed = _question_answer_pairs(document, {s.id: s for s in document.segments}, set(by_name))
    for owner, aliases in groups.items():
        for a, b in combinations([people[owner], *aliases], 2):
            pair = frozenset((a.display_name, b.display_name))
            if pair in opposed or _interacting_names(a.display_name, b.display_name, sentences):
                conflicts.update((a.id, b.id))
    disclosed = {}
    for d in ready:
        target = by_name[d.canonical_name]
        other = people.get(d.candidate_id)
        if (
            not other
            or target.id in candidates
            or other.id in groups
            or candidates[other.id] != 1
            or other.id in conflicts
            or _multiple_holders(other.display_name, sentences)
            or (
                _ROLE.fullmatch(other.display_name[1:])
                and other.display_name.startswith(target.display_name[0])
                and any(
                    n not in (target.display_name, other.display_name)
                    and n.startswith(other.display_name[0])
                    for n in by_name
                )
            )
            or (
                d.reason != _RECIPROCAL
                and any(c.id != target.id and other.display_name in c.aliases for c in characters)
            )
        ):
            d.needs_review = True
            d.reason = "称呼归属存在冲突"
            continue
        if d.reason in {_DISCLOSURE, _RECIPROCAL, "实名与别称互证"}:
            reveal = disclosure_segment(document, d)
            if (
                reveal
                and (target.id not in disclosed or reveal.char_start < disclosed[target.id])
                and (
                    other.first_named_paragraph
                    and other.first_named_paragraph <= reveal.paragraph_id
                )
            ):
                target.first_named_paragraph = reveal.paragraph_id
                target.first_named_segment_id = reveal.id
                target.default_anonymous_label = (
                    target.default_anonymous_label or other.display_name
                )
                disclosed[target.id] = reveal.char_start
        _merge_character(target, other, by_name, characters, paragraph_text, redirects)


def _merge_character(target, other, by_name, characters, paragraph_text, redirects) -> None:
    target.aliases = list(dict.fromkeys([*target.aliases, other.display_name, *other.aliases]))
    target.aliases = [a for a in target.aliases if a != target.display_name]
    target.unresolved_labels = sorted(set(target.unresolved_labels + other.unresolved_labels))
    target.mention_paragraphs = sorted(set(target.mention_paragraphs + other.mention_paragraphs))
    target.mention_count = sum(
        paragraph_text[pid].count(n)
        for pid in target.mention_paragraphs
        for n in [target.display_name, *target.aliases]
    )
    target.merge_looks(other)
    if not target.default_anonymous_label and (other.first_named_paragraph or "") < (
        target.first_named_paragraph or ""
    ):
        target.default_anonymous_label = other.display_name
    redirects[other.id] = target.id
    characters.remove(other)
    by_name.pop(other.display_name)
