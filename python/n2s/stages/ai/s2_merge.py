"""Merge observed characters and locations into a stable entity registry."""

import re
from collections import defaultdict
from collections.abc import Sequence
from itertools import combinations

from n2s.core.ids import character_id
from n2s.core.models_internal import (
    EntitiesRawDocument,
    EntityCharacter,
    EntityLocation,
    EntityTable,
    Issue,
    MergeDecision,
    Paragraph,
    RawCharacterCandidate,
    SourceDocument,
)
from n2s.core.vocab import Vocab, load_vocab
from n2s.ingest.cues import PRONOUN_STOPWORDS
from n2s.ingest.sentences import split_sentences
from n2s.llm import LLMClient
from n2s.stages.ai.cast_disclosures import _UNCERTAIN as _UNCERTAIN_DISCLOSURE
from n2s.stages.ai.cast_disclosures import disclosure_links, disclosure_subjects
from n2s.stages.ai.cast_identity import contextual_links
from n2s.stages.ai.cast_locations import _merge_locations, _nearby_locations, _separate_local_roles
from n2s.stages.ai.cast_locations import _normalize_location_core as _normalize_location_core
from n2s.stages.ai.cast_locations import refine_scene_roles as refine_scene_roles
from n2s.stages.ai.cast_names import (
    LOCAL_TERMS,
    _add_address_terms,
    _direct_signature,
    _find_name_reveals,
    _index_aliases,
    _interacting_names,
    _sanitize_raw_candidates,
    _strip_period,
    _unison_labels,
    canonical_forms,
    disputed_signatures,
)
from n2s.stages.ai.cast_profiles import (
    _find_first_mention,
    _infer_character_group,
    _infer_character_variants_from_document,
    _merge_appearance,
    _merge_persona_and_traits,
    _register_fallback_characters,
    _register_narrator,
)
from n2s.stages.ai.cast_profiles import character_states as character_states
from n2s.stages.ai.cast_review import (
    S2Config,
    _adjacent_reviews,
    _apply_confirmed_links,
    _continuous_selection,
    _review_alias_links,
    apply_name_grants,
    paired_title_links,
)
from n2s.stages.ai.cast_review import S2MergeJudgeResponse as S2MergeJudgeResponse
from n2s.stages.ai.speaker_evidence import vocative_ids

_PALETTE = [
    "#C0803A",
    "#4A7C59",
    "#5B7FA4",
    "#A45B73",
    "#8C6D46",
    "#6B5B95",
    "#3D8585",
]


def _signed_addresses(document: SourceDocument, labels: set[str]) -> dict[str, dict[str, str]]:
    """A signed speaker and a directly addressed person cannot share a global ID."""
    segments = {s.id: s for s in document.segments}
    opposed = defaultdict(dict)
    for turn in document.segments:
        if turn.kind != "quote" or turn.continues_from or len(turn.attribution_cues) != 1:
            continue
        cue = turn.attribution_cues[0]
        tag = segments.get(cue.narration_segment_id)
        if not tag or cue.type == "inner" or cue.is_inner_monologue:
            continue
        actor = _direct_signature(cue, tag, labels)
        if not actor and cue.mention_source == "known_name" and cue.mention_text in labels:
            actor = cue.mention_text
        if not actor:
            continue
        addressed = vocative_ids(turn.text, {n: n for n in labels if n in turn.text})
        if cue.addressee_hint in labels:
            addressed.add(cue.addressee_hint)
        for other in addressed - {actor}:
            opposed[actor].setdefault(other, turn.paragraph_id)
            opposed[other].setdefault(actor, turn.paragraph_id)
    return opposed


def identity_paragraphs(document: SourceDocument) -> dict[str, Paragraph]:
    """Only intact source partitions can establish or corroborate an identity."""
    text = document.text
    ends = {
        p.id: p.char_start
        for p in document.paragraphs
        if 0 <= p.char_start < p.char_end <= len(text) and text[p.char_start : p.char_end] == p.text
    }
    for seg in document.segments:
        pid = seg.paragraph_id
        if (
            ends.get(pid) != seg.char_start
            or seg.char_end <= seg.char_start
            or text[seg.char_start : seg.char_end] != seg.text
        ):
            ends.pop(pid, None)
        else:
            ends[pid] = seg.char_end
    return {p.id: p for p in document.paragraphs if ends.get(p.id) == p.char_end}


def independent_sources(
    ids: list[str], paragraphs: dict[str, Paragraph], names: Sequence[str] = ()
) -> bool:
    if len(ids) < 2:
        return False
    passages = []
    for pid in ids:
        p = paragraphs.get(pid)
        if not p or p.is_heading:
            return False
        text = p.text
        if names:
            # Unrelated sentences around a copied claim do not make a second observation.
            spans = (p.text[i:j] for i, j in split_sentences(p.text, max_chars=len(p.text)))
            text = "".join(span for span in spans if any(name in span for name in names)) or p.text
        passages.append((p, "".join(c for c in text if c.isalnum())))
    # Different paragraph IDs can still refer to overlapping spans or a copied passage.
    return _continuous_selection(ids, paragraphs) and all(
        (a.char_end <= b.char_start or b.char_end <= a.char_start)
        and first not in second
        and second not in first
        for (a, first), (b, second) in combinations(passages, 2)
    )


def _separate_mention(text: str, name: str, longer: Sequence[str]) -> bool:
    if name not in text:
        return False
    for label in longer:
        text = text.replace(label, " ")
    return name in text


def _alias_witness(
    label: str, labels: set[str], claim: str, paragraphs: dict[str, Paragraph]
) -> str | None:
    longer = sorted((n for n in labels if n != label and label in n), key=lambda n: (-len(n), n))
    for pid, p in paragraphs.items():
        if (
            pid != claim
            and _separate_mention(p.text, label, longer)
            and not _UNCERTAIN_DISCLOSURE.search(p.text)
            and independent_sources([claim, pid], paragraphs, [label])
        ):
            return pid
    return None


def _naming_windows(
    candidates: list[RawCharacterCandidate], document: SourceDocument
) -> dict[str, SourceDocument]:
    """A longer cover can contain the entire name without disclosing it."""
    covers = defaultdict(set)
    for c in candidates:
        label = c.default_anonymous_label
        if label and label != c.name and c.name in label:
            covers[c.name].add(label)
    if not covers:
        return {}
    headings = {p.id for p in document.paragraphs if p.is_heading}
    windows = {}
    for name, labels in covers.items():
        ordered = sorted(labels, key=lambda v: (-len(v), v))
        scope = {pid for c in candidates if c.name == name for pid in c.mention_paragraphs}
        parts = [
            s
            for s in document.segments
            if s.paragraph_id not in headings and _separate_mention(s.text, name, ordered)
        ]
        if any(not scope or s.paragraph_id in scope for s in parts):
            windows[name] = document.model_copy(update={"segments": parts})
            continue
        # Only the public label is attested in this selection. Keep S1 untouched.
        candidates[:] = [c for c in candidates if c.name != name]
        for label in ordered:
            mentions = [
                p
                for p in document.paragraphs
                if not p.is_heading and (not scope or p.id in scope) and label in p.text
            ]
            if mentions:
                candidates.append(
                    RawCharacterCandidate(
                        name=label,
                        mention_count=sum(p.text.count(label) for p in mentions),
                        mention_paragraphs=[p.id for p in mentions],
                    )
                )
    return windows


def _unresolved_roles(
    candidates: Sequence[RawCharacterCandidate],
    paragraphs: dict[str, Paragraph],
    narration: list[str],
) -> set[str]:
    """A single roster entry may denote several holders or only a qualified assignment."""
    owners = defaultdict(set)
    affiliations = defaultdict(set)
    for c in candidates:
        if c.group and any(
            (p := paragraphs.get(pid)) and c.name in p.text and c.group in p.text
            for pid in c.mention_paragraphs
        ):
            affiliations[c.name].add(c.group)
        for term in (*c.aliases, c.default_anonymous_label):
            if (
                term
                and term != c.name
                and any(
                    (p := paragraphs.get(pid))
                    and not p.is_heading
                    and term in p.text
                    and c.name in p.text
                    for pid in c.mention_paragraphs
                )
            ):
                owners[term].add(c.name)
    names = {c.name for c in candidates} | set(owners)
    return disputed_signatures(names, narration, owners) | {
        name for name, groups in affiliations.items() if len(groups) > 1
    }


def merge_entities(
    raw_entities: EntitiesRawDocument,
    document: SourceDocument,
    *,
    existing_registry: dict[str, str] | None = None,
    offline_extraction: bool = False,
    prior_locations: Sequence[EntityLocation] = (),
    review_paragraphs: set[str] | None = None,
    prior_decisions: Sequence[MergeDecision] = (),
    cfg: S2Config | None = None,
    vocab: Vocab | None = None,
    llm: LLMClient | None = None,
    work_title: str = "",
    issues: list[Issue] | None = None,
) -> EntityTable:
    """将 ``EntitiesRawDocument`` 归并为正式 ``EntityTable``。"""
    config = cfg or S2Config()
    expressions = (vocab or load_vocab()).expressions
    registry = {
        name: cid
        for name, cid in (existing_registry or {}).items()
        if name not in PRONOUN_STOPWORDS
        or (name, cid) in {("我", "char_narrator_self"), ("众人", "char_crowd")}
    }
    taken_ids: set[str] = set((existing_registry or {}).values()) | {
        "char_narrator_self",
        "char_unknown",
        "char_crowd",
    }

    groups: dict[str, list[RawCharacterCandidate]] = {}
    visible_text = "\n".join(p.text for p in document.paragraphs)
    sentences = re.split(r"[。！？!?；;\n]", visible_text)
    unison_labels = _unison_labels(document)
    clean = _sanitize_raw_candidates(raw_entities, document, sentences, unison_labels)
    naming_windows = _naming_windows(clean, document)
    raw_by_name: dict[str, list[RawCharacterCandidate]] = {}
    for candidate in raw_entities.characters:
        raw_by_name.setdefault(candidate.name, []).append(candidate)
    labels = {n for c in clean for n in (c.name, *c.aliases, c.default_anonymous_label) if n}
    opposed = _signed_addresses(document, labels)
    paragraphs = identity_paragraphs(document)
    appointments = {
        (n.paragraph_id, n.evidence): n
        for n in raw_entities.memories
        if n.title and n.holder and n.grounded()
    }
    offices = defaultdict(dict)
    narration = []
    for seg in document.segments:
        p = paragraphs.get(seg.paragraph_id)
        if seg.kind != "narration" or not p or p.is_heading:
            continue
        narration.append(seg.text)
        if appointments:
            for sentence in seg.sentences:
                if note := appointments.get((p.id, sentence.text.strip())):
                    for label in (note.title, note.subject + note.title):
                        offices[label].setdefault(note.holder, p.id)
    for label in offices.keys() - raw_by_name.keys():
        registry.pop(label, None)

    # Rejecting a permanent alias must not erase evidence that a label has two holders.
    live_names = {c.name for c in clean} - PRONOUN_STOPWORDS
    role_claims = [c for c in raw_entities.characters if c.name in live_names]
    disputed = _unresolved_roles(role_claims, paragraphs, narration) - offices.keys()
    reserved = disputed | offices.keys()
    unresolved = defaultdict(set)
    for c in role_claims:
        unresolved[c.name].update(
            disputed.intersection((c.name, *c.aliases, c.default_anonymous_label))
        )

    def incompatible(name: str, alias: str) -> bool:
        return name in reserved or alias in reserved or alias in opposed.get(name, {})

    alias_mentions: dict[str, set[str]] = {}
    for candidate in clean:
        for alias in candidate.aliases:
            if not incompatible(candidate.name, alias):
                alias_mentions.setdefault(alias, set()).update(candidate.mention_paragraphs)
    claims = _find_name_reveals(clean, document, sentences, disclosure_subjects(document, labels))
    # A narrated link lacks the independent signature of a spoken introduction.
    spoken = {s.id for s in document.segments if s.kind == "quote"}
    witnesses = {}
    for label, proof in claims.items():
        p = paragraphs.get(proof.paragraph_id)
        if not p or p.is_heading or proof.excerpt not in p.text:
            witnesses[label] = None
        elif proof.confirmation:
            witnesses[label] = (
                proof.confirmation
                if independent_sources([p.id, proof.confirmation], paragraphs, [label])
                else None
            )
        elif label in raw_by_name and proof.segment_id not in spoken:
            witnesses[label] = _alias_witness(label, labels | {proof.name}, p.id, paragraphs)
    reveals = {
        label: proof
        for label, proof in claims.items()
        if not incompatible(label, proof.name) and (label not in witnesses or witnesses[label])
    }
    by_revealed_name = {proof.name: proof for proof in reveals.values()}
    forms = canonical_forms(document, {c.name for c in clean})
    redirects = {}
    for cand in clean:
        if cand.name in ("我", "？？？", "众人", "大家") or cand.mention_count <= 0:
            continue
        cand_core = forms[cand.name]
        if cand.name in reveals:
            cand_core = reveals[cand.name].name
        elif cand.name in by_revealed_name:
            cand_core = cand.name
        elif cand_core != cand.name:
            if (
                cand_core not in visible_text
                or incompatible(cand.name, cand_core)
                or _interacting_names(cand.name, cand_core, sentences)
                or (cand_core in LOCAL_TERMS and cand.name not in LOCAL_TERMS)
            ):
                cand_core = cand.name
        if cand_core:
            groups.setdefault(cand_core, []).append(cand)

    characters: list[EntityCharacter] = []
    decisions: list[MergeDecision] = []
    sink = issues if issues is not None else []
    registry_owners: dict[str, str] = {}
    for name in groups:
        known_id = registry.get(name, "")
        if known_id in ("", "char_narrator_self", "char_unknown", "char_crowd"):
            continue
        # Legacy registries may give two primary names the same ID after alias-only merging.
        if known_id not in registry_owners or known_id == character_id(name, set()):
            registry_owners[known_id] = name
    _register_narrator(document, config, raw_entities, characters, registry)

    # 2. 归并普通角色
    by_name: dict[str, EntityCharacter] = {}
    paragraph_text = {p.id: p.text for p in document.paragraphs}
    for idx, (canonical_name, group) in enumerate(groups.items()):
        best = max(group, key=lambda c: (c.mention_count, -len(c.name)))
        cid = registry.get(canonical_name, "")
        if registry_owners.get(cid) != canonical_name:
            cid = character_id(canonical_name, taken_ids)
            taken_ids.add(cid)
            registry[canonical_name] = cid

        all_aliases: list[str] = []
        variants: list[str] = ["default"]
        merged_names: list[str] = []
        mention_paragraphs: set[str] = set()
        desc = best.description
        revealed = by_revealed_name.get(canonical_name)
        anon_label = revealed.label if revealed else best.default_anonymous_label
        explicit_grp = best.group
        merged_height = best.height_cm

        for item in group:
            merged_names.append(item.name)
            mention_paragraphs.update(
                pid for pid in item.mention_paragraphs if pid in paragraph_text
            )
            if not desc and item.description:
                desc = item.description
            if not anon_label and item.default_anonymous_label:
                anon_label = item.default_anonymous_label
            if merged_height is None and item.height_cm is not None:
                merged_height = item.height_cm
            if item.group and (
                not explicit_grp
                or (explicit_grp in ("host", "guest") and item.group not in ("host", "guest"))
            ):
                explicit_grp = item.group
            _, var_tag = _strip_period(item.name)
            if var_tag and var_tag not in variants:
                variants.append(var_tag)
            for v in item.variants:
                if v not in variants:
                    variants.append(v)
            for n in [item.name, *item.aliases]:
                if (
                    n != canonical_name
                    and n not in all_aliases
                    and not incompatible(canonical_name, n)
                ):
                    all_aliases.append(n)

        # A model can supply the earlier role only as an anonymous label.
        # It becomes a usable alias only after the source verifies the link.
        if revealed:
            if revealed.label not in all_aliases:
                all_aliases.append(revealed.label)
            merged_names.append(revealed.label)
            mention_paragraphs.add(revealed.paragraph_id)
        if anon_label and incompatible(canonical_name, anon_label):
            anon_label = None

        names = [canonical_name, *all_aliases]
        total_mentions = (
            sum(paragraph_text[pid].count(name) for pid in mention_paragraphs for name in names)
            if mention_paragraphs
            else sum(item.mention_count for item in group)
        )

        for item in group:
            for vk in item.variant_prompts:
                if vk not in variants:
                    variants.append(vk)
        variants = _infer_character_variants_from_document(
            canonical_name, all_aliases, desc, document, variants
        )
        merged_persona, merged_catchphrases, merged_habits, default_expr = (
            _merge_persona_and_traits(group, desc)
        )
        if default_expr not in expressions:
            default_expr = "proud" if default_expr == "smug" else "neutral"
        style_tags, anchors, variant_prompts = _merge_appearance(
            canonical_name, desc, merged_persona, variants, group
        )
        base_expr_list = ["neutral", "happy", "sad", "angry", "surprised", "awkward", "bitter"]
        if default_expr not in base_expr_list:
            base_expr_list.append(default_expr)
        if revealed:
            named_quote = revealed.excerpt
            first_p, first_s = revealed.prior_signature or (
                revealed.paragraph_id,
                revealed.segment_id,
            )
        else:
            # A later window's introduction cannot delay a name already public in an earlier one.
            scope = mention_paragraphs.union(alias_mentions.get(canonical_name, ()))
            source = naming_windows.get(canonical_name, document)
            first = next(
                (
                    s.paragraph_id
                    for s in source.segments
                    if s.paragraph_id in scope and canonical_name in s.text
                ),
                None,
            )
            witness = next(
                (
                    c
                    for c in group
                    if c.first_named_quote and (not first or first in c.mention_paragraphs)
                ),
                None,
            )
            named_quote = witness.first_named_quote if witness else None
            first_p, first_s = _find_first_mention(
                canonical_name,
                source,
                named_quote,
                # Offline signatures can omit earlier narrative appearances.
                mention_paragraphs=None
                if offline_extraction
                else set(witness.mention_paragraphs)
                if witness
                else scope,
            )
        color = _PALETTE[idx % len(_PALETTE)]
        characters.append(
            EntityCharacter(
                id=cid,
                display_name=canonical_name,
                unresolved_labels=sorted(
                    {label for item in group for label in unresolved[item.name]}
                ),
                aliases=all_aliases,
                address_terms=sorted(
                    {
                        term
                        for item in raw_by_name.get(canonical_name, [])
                        for term in item.aliases
                        if term in LOCAL_TERMS
                        and term in visible_text
                        and not incompatible(canonical_name, term)
                        and not _interacting_names(item.name, term, sentences)
                    }
                ),
                description=desc,
                persona=merged_persona,
                catchphrases=merged_catchphrases,
                habits=merged_habits,
                style_tags=style_tags,
                appearance_anchors=anchors,
                variant_prompts=variant_prompts,
                default_expression=default_expr,
                expressions=base_expr_list,
                variants=variants,
                first_named_paragraph=first_p,
                first_named_segment_id=first_s,
                default_anonymous_label=anon_label,
                group=_infer_character_group(canonical_name, all_aliases, desc, explicit_grp),
                height_cm=merged_height,
                name_color=color,
                is_narrator=False,
                mention_count=total_mentions,
                mention_paragraphs=sorted(mention_paragraphs),
            )
        )
        by_name[canonical_name] = characters[-1]
        if len(set(merged_names)) > 1:
            evidence = [revealed.paragraph_id] if revealed else []
            if revealed and (witness_pid := witnesses.get(revealed.label)):
                evidence.append(witness_pid)
            decisions.append(
                MergeDecision(
                    canonical_id=cid,
                    canonical_name=canonical_name,
                    merged_names=sorted(set(merged_names)),
                    confidence=1.0 if revealed else 0.9,
                    evidence_paragraphs=evidence,
                    evidence_excerpt=named_quote or "",
                    needs_review=not revealed and (0.9 < config.merge_review_threshold),
                    reason="原文明确指认身份" if revealed else "rule_alias_or_period",
                )
            )

    def apply_links(links: list[MergeDecision]) -> None:
        # Check proposed siblings together, before the first redirect removes either card.
        families = defaultdict(set)
        ready = []
        for d in links:
            if not d.candidate_id or d.needs_review:
                continue
            if not reserved.isdisjoint(d.merged_names):
                d.needs_review = True
                d.reason = (
                    "职务称谓仅在任期内有效"
                    if disputed.isdisjoint(d.merged_names)
                    else "称呼归属存在冲突"
                )
                continue
            if not independent_sources(d.evidence_paragraphs, paragraphs, d.merged_names):
                d.needs_review = True
                d.reason = "缺少独立且不重叠的原文证据"
                continue
            ready.append(d)
            families[d.canonical_name].update(d.merged_names)
        for name, family in families.items():
            family.update(n for n in by_name[name].aliases if n not in by_name)
        for d in ready:
            family = families[d.canonical_name]
            if any(
                not family.isdisjoint(opposed.get(alias, {}))
                for alias in d.merged_names
                if alias != d.canonical_name
            ):
                d.needs_review = True
                d.reason = "原文中存在双方互动"
        _apply_confirmed_links(
            links, by_name, characters, sentences, paragraph_text, redirects, document
        )

    contextual = contextual_links(
        document,
        by_name,
        sentences,
        llm,
        sink,
        review_paragraphs,
        prior_decisions,
        config.merge_review_threshold,
        decisions,
    )
    # Each contextual alias has one owner. Several independently checked
    # descriptions may refer to a single person at different points in time.
    apply_links(contextual)

    decisions.extend(
        _review_alias_links(
            by_name,
            groups,
            document,
            sentences,
            config=config,
            llm=llm,
            work_title=work_title,
            issues=sink,
            review_paragraphs=review_paragraphs,
            prior_decisions=prior_decisions,
        )
    )

    disclosures = disclosure_links(
        document, by_name, sentences, llm, sink, review_paragraphs, prior_decisions, decisions
    )
    for d in disclosures:
        if not d.needs_review and (
            witness_pid := _alias_witness(
                d.merged_names[1],
                labels | {d.canonical_name},
                d.evidence_paragraphs[0],
                paragraphs,
            )
        ):
            d.evidence_paragraphs.append(witness_pid)
    decisions.extend(disclosures)
    if llm is None:
        existing = {frozenset(d.merged_names) for d in decisions}
        decisions.extend(
            d
            for d in paired_title_links(document, by_name, sentences)
            if frozenset(d.merged_names) not in existing
        )
    apply_links(decisions)
    handled = {frozenset((d.canonical_id, d.candidate_id)) for d in decisions if d.candidate_id}
    decisions.extend(
        d for d in contextual if frozenset((d.canonical_id, d.candidate_id)) not in handled
    )
    if llm is None:
        adjacent = _adjacent_reviews(document, by_name, decisions, sentences)
        apply_links(adjacent)
        decisions.extend(adjacent)

    # Sanitizing aliases must not silently discard a disputed link between live cards.
    handled = {frozenset(d.merged_names) for d in decisions}
    owners: dict[str, list[str]] = {}
    for name, person in by_name.items():
        for alias in (*person.aliases, *person.unresolved_labels):
            if alias not in by_name:
                owners.setdefault(alias, []).append(name)
        suggestions = [a for item in raw_by_name.get(name, ()) for a in item.aliases]
        if name in claims:
            suggestions.append(claims[name].name)
        for alias in dict.fromkeys(suggestions):
            pair = frozenset((name, alias))
            addressed_at = opposed.get(name, {}).get(alias)
            appointment_at = offices.get(name, {}).get(alias) or offices.get(alias, {}).get(name)
            claim = claims.get(name)
            unsupported = (
                claim and claim.name == alias and name in witnesses and not witnesses[name]
            )
            if (
                alias not in by_name
                or alias == name
                or pair in handled
                or not (
                    addressed_at
                    or appointment_at
                    or not pair.isdisjoint(disputed)
                    or unsupported
                    or _interacting_names(name, alias, sentences)
                )
            ):
                continue
            anchor = addressed_at or appointment_at
            pids = (
                [anchor]
                if anchor
                else [pid for pid, text in paragraph_text.items() if name in text and alias in text]
            )
            decisions.append(
                MergeDecision(
                    canonical_id=person.id,
                    canonical_name=name,
                    candidate_id=by_name[alias].id,
                    merged_names=[name, alias],
                    needs_review=True,
                    confidence=0.5,
                    evidence_paragraphs=pids[:2],
                    evidence_excerpt=paragraph_text[pids[0]][:100] if pids else "",
                    reason="职务称谓仅在任期内有效"
                    if appointment_at
                    else "称呼归属存在冲突"
                    if not pair.isdisjoint(disputed)
                    else "缺少独立且不重叠的原文证据"
                    if unsupported
                    else "原文中存在双方互动",
                )
            )
            handled.add(pair)
    for alias, names in owners.items():
        if len(names) < 2 or alias not in visible_text:
            continue
        first, *rest = sorted(names)
        for other in rest:
            pair = frozenset((first, other))
            if pair in handled:
                continue
            decisions.append(
                MergeDecision(
                    canonical_id=by_name[first].id,
                    canonical_name=first,
                    candidate_id=by_name[other].id,
                    merged_names=[first, other],
                    needs_review=True,
                    confidence=0.5,
                    reason=f"多人共用称呼「{alias}」",
                )
            )
            handled.add(pair)

    # Bare service roles can belong to different people. A distinct, attested
    # location gives them separate identities without duplicating their artwork.
    places = {loc.name for loc in raw_entities.locations if len(loc.name) >= 2}
    nearby = _nearby_locations(document, places) if len(places) >= 2 else {}
    _separate_local_roles(characters, nearby, document, registry, taken_ids)

    _add_address_terms(characters, visible_text, sentences, registry, by_name)

    _register_fallback_characters(
        raw_entities,
        existing_registry,
        visible_text,
        characters,
        registry,
        redirects,
        unison_labels,
    )

    # 4. 归并地点（支持同义别名交集与“人物别名+宅邸/家”归一化）
    char_alias_to_canon = _index_aliases(characters, registry, redirects, by_name)

    locations = _merge_locations(
        raw_entities, char_alias_to_canon, prior_locations, registry, taken_ids
    )

    for label, proof in reveals.items():
        old_id = (existing_registry or {}).get(label)
        new_id = registry.get(proof.name)
        if old_id and new_id and old_id != new_id and old_id not in {c.id for c in characters}:
            redirects[old_id] = new_id
            registry[label] = old_id
    table = EntityTable(
        characters=characters,
        locations=locations,
        merge_decisions=decisions,
        id_registry=registry,
        id_redirects=redirects,
    )
    if llm is None:
        apply_name_grants(table, document, set())
    return table
