"""Resolve locations and distinguish people with the same role across scenes."""

import re
from collections.abc import Sequence

from n2s.core.ids import character_id, location_id
from n2s.core.models_internal import (
    EntityCharacter,
    EntityLocation,
    EntityTable,
    RawLocationCandidate,
    ScenePlanDocument,
    SourceDocument,
)
from n2s.ingest.cues import EPISODIC_TITLES

LOCAL_ROLES = EPISODIC_TITLES | frozenset(
    (
        "保安 司机 店员 服务员 店小二 门卫 前台 检票员 护士 值班员 售票员 收银员 柜员 "
        "接待员 售货员 乘务员 站务员 安检员 导购 导购员 门房 守卫 侍者 客服"
    ).split()
)

_RESIDENCE_SUFFIX_RE = re.compile(
    r"^(?P<owner>[一-龥]{2,5}?)(?:的宅子里|的宅子|的家里|家里|的屋里|家|宅)$"
)


def _normalize_location_core(loc_name: str, char_alias_to_canon: dict[str, str]) -> str:
    cleaned = loc_name.strip()
    room = re.fullmatch(r"(?:中国[·・])?(.+?)(?:的)?(房间|卧室|书房|办公室)(?:里)?", cleaned)
    if room and room[1] in char_alias_to_canon:
        return f"{char_alias_to_canon[room[1]]}的{room[2]}"
    m = _RESIDENCE_SUFFIX_RE.match(cleaned)
    if m:
        owner = m.group("owner")
        canon_owner = char_alias_to_canon.get(owner, owner)
        return f"{canon_owner}家"
    return cleaned


def _nearby_locations(
    document: SourceDocument,
    places: set[str],
    *,
    scene_at: dict[str, str] | None = None,
    scene_places: dict[str, dict[str, str]] | None = None,
) -> dict[str, str]:
    """Extend a named setting only inside a matching scene, never across a cut."""
    narration: dict[str, list[str]] = {}
    for seg in document.segments:
        if seg.kind == "narration":
            narration.setdefault(seg.paragraph_id, []).append(seg.text)
    result = {}
    chapter = place = scene = None
    last = -1
    for index, p in enumerate(document.paragraphs):
        line = " ".join(narration.get(p.id, []))
        scope = scene_at.get(p.id) if scene_at is not None else None
        if (
            chapter != p.chapter_id
            or p.is_heading
            or scope != scene
            or (scope is None and index - last > 6)
            or re.search(r"次日|翌日|与此同时|另一边|离开|赶往|动身|转场|(?:天|年|小时)后", line)
        ):
            place = None
        chapter, scene = p.chapter_id, scope
        matches = {loc for loc in places if loc in line}
        if matches:
            matches = {
                loc
                for loc in matches
                if not any(loc != other and loc in other for other in matches)
            }
            place = next(iter(matches)) if len(matches) == 1 else None
            if place and re.search(
                r"(?:离开|去往|提到|谈起|想起|回忆|来自|要去|准备去|打算去|计划去|想去|去过|赶往|前往)了?"
                + re.escape(place),
                line,
            ):
                place = None
            last = index
        if place:
            if scene_places is None:
                result[p.id] = place
            elif scene and place in scene_places.get(scene, {}):
                result[p.id] = scene_places[scene][place]
    return result


def _separate_local_roles(
    characters: list[EntityCharacter],
    nearby: dict[str, str],
    document: SourceDocument,
    registry: dict[str, str],
    taken: set[str],
) -> None:
    by_pid = {p.id: p for p in document.paragraphs}
    chapters = {ch.id: i for i, ch in enumerate(document.chapters)}
    for ch in list(characters):
        if ch.display_name not in LOCAL_ROLES or ch.aliases or ch.portrait_source_id:
            continue
        ch.is_episodic = True
        if len(ch.mention_paragraphs) < 2:
            continue
        # The sentence moving an identified character between settings need
        # not itself be listed among the extractor's speaking paragraphs.
        carried = re.compile(
            r"(?:同一|还是那|仍是那|刚才那|先前那|原来那|又见到).{0,4}"
            + re.escape(ch.display_name)
            + "|"
            + re.escape(ch.display_name)
            + r".{0,5}(?:一路|随行|跟着|跟随|带路)"
        )
        if any(s.kind == "narration" and carried.search(s.text) for s in document.segments):
            continue
        scopes: dict[str, list[str]] = {}
        episode = None
        last_chapter = None
        for pid in ch.mention_paragraphs:
            paragraph = by_pid[pid]
            line = paragraph.text
            place = nearby.get(pid)
            if ch.display_name in EPISODIC_TITLES:
                # A generic title alone cannot bridge a skipped chapter or a new introduction.
                chapter = chapters.get(paragraph.chapter_id)
                if chapter is None:
                    break
                if (
                    last_chapter is None
                    or chapter > last_chapter + 1
                    or (
                        chapter != last_chapter
                        and re.search(r"一[个位名](?:[一-龥]{1,5}的)?" + ch.display_name, line)
                    )
                ):
                    episode = f"chapter:{paragraph.chapter_id}"
                last_chapter = chapter
                place = episode
            elif not place or re.search(
                r"同一|还是那|又见到|原来那|仍是那|先前那|刚才那|跟随|一路|跟着|随行|带路", line
            ):
                break
            scopes.setdefault(place, []).append(pid)
        else:
            if len(scopes) < 2:
                continue
            registry.pop(ch.display_name, None)
            for i, (place, pids) in enumerate(scopes.items()):
                key = f"role:{ch.display_name}@{place}"
                cid = registry.get(key) or (
                    ch.id if i == 0 else character_id(ch.display_name, taken)
                )
                if any(c.id == cid and (i or c is not ch) for c in characters):
                    cid = character_id(ch.display_name, taken)
                # Reusing the first local ID frees the transient ID allocated for the bare name.
                if i == 0 and cid != ch.id and ch.id not in registry.values():
                    taken.discard(ch.id)
                taken.add(cid)
                registry[key] = cid
                local = ch if i == 0 else ch.model_copy(deep=True)
                local.id = cid
                local.portrait_source_id = ch.id
                local.mention_paragraphs = pids
                local.mention_count = sum(by_pid[p].text.count(ch.display_name) for p in pids)
                local.first_named_paragraph = pids[0]
                local.first_named_segment_id = next(
                    (
                        s.id
                        for s in document.segments
                        if s.paragraph_id == pids[0] and ch.display_name in s.text
                    ),
                    None,
                )
                if i:
                    characters.append(local)


def refine_scene_roles(
    document: SourceDocument,
    table: EntityTable,
    plans: ScenePlanDocument,
    locations: Sequence[EntityLocation],
) -> bool:
    """Resolve still-ambiguous service roles once the complete scene plan is available.

    The planner may supply a default location. Require matching narration inside
    the same scene, and keep the same travel and identity guards as the first pass.
    """
    original = {
        ch.display_name: ch.id
        for ch in table.characters
        if ch.is_episodic
        and not ch.portrait_source_id
        and not ch.aliases
        and len(ch.mention_paragraphs) > 1
    }
    if not original or len(locations) < 2:
        return False
    by_location = {
        loc.id: {
            name: loc.display_name for name in (loc.display_name, *loc.aliases) if len(name) >= 2
        }
        for loc in locations
    }
    order = {p.id: i for i, p in enumerate(document.paragraphs)}
    scene_at = {}
    scene_places = {}
    for scene in plans.scenes:
        lo, hi = order.get(scene.start_paragraph), order.get(scene.end_paragraph)
        if lo is None or hi is None or scene.location_id not in by_location:
            continue
        scene_places[scene.scene_key] = by_location[scene.location_id]
        for p in document.paragraphs[lo : hi + 1]:
            if p.chapter_id == scene.chapter_id:
                scene_at[p.id] = scene.scene_key
    places = {name for names in by_location.values() for name in names}
    nearby = _nearby_locations(document, places, scene_at=scene_at, scene_places=scene_places)
    if len(set(nearby.values())) < 2:
        return False
    registry = table.id_registry
    taken = set(registry.values()) | {ch.id for ch in table.characters}
    count = len(table.characters)
    _separate_local_roles(table.characters, nearby, document, registry, taken)
    if len(table.characters) == count:
        return False

    # Keep the cast and the variant keys synchronized with the stable local IDs.
    # Reused chapters may already refer to IDs from a previous split.
    replacements: dict[str, dict[str, str]] = {}
    for ch in table.characters:
        if ch.display_name not in original or not ch.portrait_source_id:
            continue
        old = original[ch.display_name]
        for pid in ch.mention_paragraphs:
            replacements.setdefault(scene_at[pid], {})[old] = ch.id
    for scene in plans.scenes:
        mapping = replacements.get(scene.scene_key)
        if not mapping:
            continue
        scene.characters_present = list(
            dict.fromkeys(mapping.get(cid, cid) for cid in scene.characters_present)
        )
        scene.character_variants = {
            mapping.get(cid, cid): v for cid, v in scene.character_variants.items()
        }
    return True


def _merge_locations(
    raw_entities, char_alias_to_canon, prior_locations, registry, taken_ids
) -> list[EntityLocation]:
    loc_buckets: list[list[RawLocationCandidate]] = []
    for loc in raw_entities.locations:
        loc_core = _normalize_location_core(loc.name, char_alias_to_canon)
        cand_keys = {
            loc.name,
            loc_core,
            *loc.aliases,
            *(_normalize_location_core(a, char_alias_to_canon) for a in loc.aliases),
        }
        matched_bucket: list[RawLocationCandidate] | None = None
        for bucket in loc_buckets:
            b_keys: set[str] = set()
            for item in bucket:
                icore = _normalize_location_core(item.name, char_alias_to_canon)
                b_keys.update(
                    {
                        item.name,
                        icore,
                        *item.aliases,
                        *(_normalize_location_core(a, char_alias_to_canon) for a in item.aliases),
                    }
                )
            if cand_keys & b_keys:
                matched_bucket = bucket
                break
        if matched_bucket is not None:
            matched_bucket.append(loc)
        else:
            loc_buckets.append([loc])

    loc_groups: dict[str, RawLocationCandidate] = {}
    for bucket in loc_buckets:
        best_loc = max(bucket, key=lambda c: (c.mention_count, -len(c.name)))
        canon_loc_name = _normalize_location_core(best_loc.name, char_alias_to_canon)
        if any(item.name == canon_loc_name for item in bucket):
            display_loc_name = canon_loc_name
        else:
            display_loc_name = best_loc.name
        merged_aliases: list[str] = []
        merged_tags: list[str] = []
        total_loc_mentions = 0
        loc_desc = best_loc.description
        for item in bucket:
            total_loc_mentions += item.mention_count
            if not loc_desc and item.description:
                loc_desc = item.description
            for n in [item.name, *item.aliases]:
                if n != display_loc_name and n not in merged_aliases:
                    merged_aliases.append(n)
            for t in item.tags:
                if t not in merged_tags:
                    merged_tags.append(t)
        paths = {tuple(item.regions) for item in bucket if item.regions}
        landmarks = {item.landmark for item in bucket if item.landmark}
        loc_groups[display_loc_name] = RawLocationCandidate(
            name=display_loc_name,
            regions=list(next(iter(paths))) if len(paths) == 1 else [],
            landmark=next(iter(landmarks)) if len(landmarks) == 1 else "",
            aliases=merged_aliases,
            description=loc_desc,
            tags=merged_tags,
            mention_count=total_loc_mentions,
        )

    locations: list[EntityLocation] = []
    for loc_name, loc_cand in loc_groups.items():
        reg_key = f"loc:{loc_name}"
        terms = {loc_name, *loc_cand.aliases}
        prior = [loc for loc in prior_locations if terms & {loc.display_name, *loc.aliases}]
        if reg_key in registry:
            lid = registry[reg_key]
        elif len(prior) == 1 and all(loc.id != prior[0].id for loc in locations):
            lid = prior[0].id
        else:
            lid = location_id(loc_name, taken_ids)
            taken_ids.add(lid)
        registry[reg_key] = lid
        locations.append(
            EntityLocation(
                id=lid,
                display_name=loc_name,
                aliases=loc_cand.aliases,
                regions=loc_cand.regions,
                landmark=loc_cand.landmark,
                description=loc_cand.description,
                tags=loc_cand.tags,
                mention_count=loc_cand.mention_count,
            )
        )
    return locations
