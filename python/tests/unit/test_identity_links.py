import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.loader import load_package
from n2s.core.models import DialogueBlock, OverrideAnchor, OverrideEntry, OverridesFile
from n2s.core.models_internal import (
    EntitiesRawDocument,
    RawCharacterCandidate,
    RawLocationCandidate,
    SourceDocument,
    StoryNote,
)
from n2s.ingest import ingest_text
from n2s.pipeline.overrides import apply_entity_overrides
from n2s.pipeline.runner import load_workspace
from n2s.stages.ai.cast_refs import CharacterRefs
from n2s.stages.ai.s1_entities import S1Config, build_chunks
from n2s.stages.ai.s2_merge import merge_entities
from n2s.studio.models import ImportProjectRequest
from n2s.studio.service import StudioService

NOVEL = """第一章 东门

黑衣客说：“稍候。”

第二章 西门

黑衣客摘下面具，原来他就是陆沉。

陆沉说：“随我来。”
"""


def _identity_candidates(document: SourceDocument, *_args, **_kwargs) -> EntitiesRawDocument:
    return EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name="黑衣客",
                mention_count=2,
                mention_paragraphs=[p.id for p in document.paragraphs if "黑衣客" in p.text],
            ),
            RawCharacterCandidate(
                name="陆沉",
                aliases=["黑衣客"],
                mention_count=2,
                mention_paragraphs=[p.id for p in document.paragraphs if "陆沉" in p.text],
            ),
        ],
        locations=[RawLocationCandidate(name="书中场景", mention_count=1)],
    )


def test_only_two_people_and_a_signed_reply_can_ground_a_unique_title() -> None:
    text = "教室里只有唐明和林雪青。\n林老师问：“准备好了？”\n唐明答：“好了。”"

    def linked(source, extra=()):
        doc = ingest_text(source)
        raw = EntitiesRawDocument(
            characters=[
                RawCharacterCandidate(
                    name=n,
                    mention_count=1,
                    mention_paragraphs=[p.id for p in doc.paragraphs if n in p.text],
                )
                for n in ("唐明", "林雪青", "林老师", *extra)
            ]
        )
        table = merge_entities(raw, doc)
        return any(c.display_name == "林雪青" and "林老师" in c.aliases for c in table.characters)

    assert linked(text)
    assert not linked(text.replace("只有", "有"))
    assert not linked(text.replace("唐明答", "林雪青答"))
    assert not linked(text.replace("林老师问", "第二章\n林老师问"))
    assert not linked(text.replace("林老师问", "电话响了。\n林老师问"))
    assert not linked(text + "\n林老师向林雪青点头。")
    assert not linked(text + "\n林山也来了。", ("林山",))


def test_extraction_windows_preserve_chapter_boundaries() -> None:
    document = ingest_text(NOVEL)
    chunks = build_chunks(document.paragraphs, S1Config())
    assert [[p.id for p in chunk] for chunk in chunks] == [
        chapter.paragraph_ids for chapter in document.chapters
    ]


@pytest.mark.parametrize(
    ("name", "alias"),
    [("沈清和", "清和"), ("阿德里安", "白隼"), ("陈知远", "陈工"), ("K17", "北辰")],
)
def test_cross_chunk_identity_survives_renaming_order_and_append(name, alias):
    doc = ingest_text(
        f"第一章\n{alias}整理好行李。\n旅客签收栏里写着{name}。\n"
        f"第二章\n{name}的工牌翻了过来。\n耳机里传来呼号{alias}。\n"
        f"第三章\n{alias}取走了行李。\n返程票也登记在{name}名下。"
    )
    rows = [
        RawCharacterCandidate(
            name=a, aliases=[b], mention_count=2, mention_paragraphs=ch.paragraph_ids[1:]
        )
        for (a, b), ch in zip(
            [(alias, name), (name, alias), (alias, name)], doc.chapters, strict=True
        )
    ]

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            assert stage == "s2_merge"
            return SimpleNamespace(
                value=output_model(same_entity=True, canonical_name=name, confidence=0.98)
            )

    raw = EntitiesRawDocument(characters=rows)
    for order in [rows, rows[::-1]]:
        table = merge_entities(EntitiesRawDocument(characters=order), doc, llm=Judge())
        assert table.id_redirects == {table.id_registry[alias]: table.id_registry[name]}
        owner = next(c for c in table.characters if c.display_name == name)
        assert owner.default_anonymous_label == alias
        assert owner.first_named_paragraph == doc.paragraphs[2].id
        replay = merge_entities(
            raw,
            doc,
            existing_registry=table.id_registry,
            prior_decisions=table.merge_decisions,
            review_paragraphs=set(),
        )
        assert replay.id_redirects == table.id_redirects


@pytest.mark.parametrize(
    "case",
    [
        "overlap",
        "substring",
        "third_owner",
        "conversation",
        "rejected",
        "weak",
        "one_way",
        "gap",
        "repeated",
        "false_quote",
        "another_name",
        "other_card",
    ],
)
def test_alias_agreement_needs_independent_source_support_and_no_conflict(case):
    line = "苏亦安回到画室。" if case == "substring" else "苏亦安的落款旁印着亦安。"
    next_line = line.replace("画室", "旅馆").replace("落款", "照片")
    if case == "repeated":
        next_line = line
    if case == "other_card":
        next_line = "苏亦安的照片旁印着秦亦安。"
    doc = ingest_text(
        line
        + "\n"
        + next_line
        + ("\n亦安问：“谁？”\n苏亦安答：“我。”" if case == "conversation" else "")
    )
    first, second = doc.paragraphs[:2]
    if case == "gap":
        second.id = "p_000004"
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name="苏亦安", aliases=["亦安"], mention_count=2, mention_paragraphs=[first.id]
            ),
            RawCharacterCandidate(
                name="亦安",
                aliases=[] if case == "one_way" else ["苏亦安"],
                mention_count=2,
                mention_paragraphs=[first.id if case == "overlap" else second.id],
            ),
        ]
    )
    if case == "third_owner":
        raw.characters.append(
            RawCharacterCandidate(name="秦亦安", aliases=["亦安"], mention_count=1)
        )
    if case == "other_card":
        raw.characters.append(RawCharacterCandidate(name="秦亦安", mention_count=1))

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            return SimpleNamespace(
                value=output_model(
                    same_entity=case != "rejected",
                    canonical_name="林安" if case == "another_name" else "苏亦安",
                    first_named_quote="杜撰的证词" if case == "false_quote" else None,
                    confidence=0.7 if case == "weak" else 0.99,
                )
            )

    assert not merge_entities(raw, doc, llm=Judge()).id_redirects


def _pair_observations(doc, name, alias):
    return EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=primary, aliases=[other], mention_count=1, mention_paragraphs=[p.id]
            )
            for (primary, other), p in zip(
                [(name, alias), (alias, name)], doc.paragraphs[:2], strict=True
            )
        ]
    )


class _ConfidentJudge:
    def __init__(self, name):
        self.name = name

    def complete_structured(self, *, stage, prompt, output_model):
        assert stage == "s2_merge"
        return SimpleNamespace(
            value=output_model(same_entity=True, canonical_name=self.name, confidence=1)
        )


@pytest.mark.parametrize("name,alias", [("秦渊", "岚影"), ("肖蓉", "白烛")])
@pytest.mark.parametrize("kind", ["punctuation", "copy", "overlap", "disjoint"])
def test_distinct_ids_are_not_independent_source_evidence(name, alias, kind):
    first = f"{alias}的登记姓名为{name}。"
    other = {
        "punctuation": f"{alias} 的登记姓名为{name}！",
        "copy": f"〔抄件〕{first}",
    }.get(kind, f"签字栏中{name}的工作代号为{alias}。")
    doc = ingest_text(f"{first}\n{other}")
    if kind == "overlap":
        doc.paragraphs[1].char_start = doc.paragraphs[0].char_end - 1
    raw = _pair_observations(doc, name, alias)
    result = merge_entities(raw, doc, llm=_ConfidentJudge(name))
    if kind == "disjoint":
        assert result.id_redirects == {result.id_registry[alias]: result.id_registry[name]}
    else:
        assert not result.id_redirects
        assert any(d.needs_review for d in result.merge_decisions)


@pytest.mark.parametrize("name,alias", [("何旻", "霁月"), ("唐榛", "远帆")])
@pytest.mark.parametrize("narrated", [False, True])
def test_unrelated_sentences_cannot_make_a_repeated_claim_independent(name, alias, narrated):
    claim = f"{alias}正是{name}" if narrated else f"{alias}的登记姓名为{name}"
    first = f"馆藏目录。{claim}。"
    doc = ingest_text(f"{first}\n签收清单。{name}的工作代号为{alias}。")
    raw = _pair_observations(doc, name, alias)
    if narrated:
        for candidate in raw.characters:
            candidate.aliases = []
    verified = merge_entities(raw, doc, llm=_ConfidentJudge(name))
    assert verified.id_redirects or verified.id_registry[alias] == verified.id_registry[name]

    duplicate = ingest_text(f"{first}\n签收清单。{claim}！附录另见。")
    for table in (
        merge_entities(raw, duplicate, llm=_ConfidentJudge(name)),
        merge_entities(
            raw,
            duplicate,
            existing_registry=verified.id_registry,
            prior_decisions=verified.merge_decisions,
            review_paragraphs=set(),
        ),
    ):
        assert not table.id_redirects
        assert table.id_registry[alias] != table.id_registry[name]
        assert any(d.needs_review for d in table.merge_decisions)


@pytest.mark.parametrize(
    "alias,other,name", [("星河", "邹星河", "张沐"), ("青衣", "青衣客", "温斐")]
)
@pytest.mark.parametrize("separate", [False, True])
def test_a_third_name_containing_the_label_cannot_supply_a_witness(alias, other, name, separate):
    first = f"{other}先到。" + (f"{alias}稍候。" if separate else "")
    doc = ingest_text(f"{first}\n{alias}正是{name}。")
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=n,
                mention_count=1,
                mention_paragraphs=[p.id for p in doc.paragraphs if n in p.text],
            )
            for n in (name, alias, other)
        ]
    )
    table = merge_entities(raw, doc)
    assert (table.id_registry[alias] == table.id_registry[name]) == separate
    assert table.id_registry[other] != table.id_registry[name]
    assert (
        next(d for d in table.merge_decisions if alias in d.merged_names).needs_review != separate
    )


@pytest.mark.parametrize("alias,name,post", [("晚星", "张沐", False), ("夏萤", "温斐", True)])
@pytest.mark.parametrize("case", ["original", "overlap", "truncated", "stale", "heading"])
def test_signed_disclosure_requires_two_intact_source_spans(alias, name, post, case):
    quote = f"“我叫{name}。”"
    text = f"{quote}{alias}说。" if post else f"{alias}说：{quote}"
    doc = ingest_text(text, known_names=[name, alias])
    (paragraph,) = doc.paragraphs
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name=n, mention_count=1, mention_paragraphs=[paragraph.id])
            for n in (alias, name)
        ]
    )
    if case == "overlap":
        doc.segments[0].char_end += 1
    elif case == "truncated":
        doc.segments[-1].char_end -= 1
    elif case == "stale":
        doc.text = text.replace(name, "柳音")
    elif case == "heading":
        paragraph.is_heading = True
    table = merge_entities(raw, doc)
    assert (table.id_registry[alias] == table.id_registry[name]) == (case == "original")
    decision = next(d for d in table.merge_decisions if alias in d.merged_names)
    assert decision.needs_review == (case != "original")


@pytest.mark.parametrize("confirmed", [False, True])
def test_a_single_narrated_claim_cannot_join_two_live_cards_by_itself(confirmed):
    text = "紫苏就是柏兰。"
    if confirmed:
        text += "\n柏兰的署名旁还标着紫苏。"
    doc = ingest_text(text)
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=n, mention_count=1, mention_paragraphs=[p.id for p in doc.paragraphs]
            )
            for n in ("紫苏", "柏兰")
        ]
    )
    table = merge_entities(raw, doc)
    assert (table.id_registry["紫苏"] == table.id_registry["柏兰"]) == confirmed
    decision = next(d for d in table.merge_decisions if "柏兰" in d.merged_names)
    assert decision.needs_review != confirmed
    assert set(decision.evidence_paragraphs) == {p.id for p in doc.paragraphs}


@pytest.mark.parametrize(
    "org,role,old,new",
    [("秋山派", "掌门", "方文", "柳辛"), ("西岭帮", "帮主", "莫远", "余桦")],
)
@pytest.mark.parametrize("qualified", [False, True])
def test_an_office_has_tenures_even_when_only_the_first_holder_claimed_it(
    org, role, old, new, qualified
):
    label = org + role if qualified else role
    prefix = f"{org}{role}是{old}。\n{old}的职务登记为{label}。\n{label}说：“收下。”"
    doc = ingest_text(prefix + f"\n第二章\n{new}接任{org}{role}。\n{label}说：“请。”")
    people = [
        RawCharacterCandidate(name=old, aliases=[label], mention_count=1, mention_paragraphs=[p.id])
        for p in doc.paragraphs[:2]
    ]
    people.extend(
        [
            RawCharacterCandidate(
                name=label,
                mention_count=2,
                mention_paragraphs=[doc.paragraphs[i].id for i in (2, 5)],
            ),
            RawCharacterCandidate(
                name=new, mention_count=1, mention_paragraphs=[doc.paragraphs[4].id]
            ),
        ]
    )
    raw = EntitiesRawDocument(
        characters=people,
        memories=[
            StoryNote(
                paragraph_id=p.id,
                kind="organization",
                subject=org,
                title=role,
                holder=holder,
                evidence=p.text,
            )
            for p, holder in [(doc.paragraphs[0], old), (doc.paragraphs[4], new)]
        ],
    )
    table = merge_entities(raw, doc, llm=_ConfidentJudge(old))
    assert not table.id_redirects
    assert len({table.id_registry[n] for n in (old, new, label)}) == 3
    assert not any(label in c.aliases for c in table.characters)
    assert any(d.needs_review and label in d.merged_names for d in table.merge_decisions)
    assert all(row.aliases == [label] for row in raw.characters[:2])


@pytest.mark.parametrize("name,alias", [("唐沅", "灰羽"), ("江映", "朝露")])
@pytest.mark.parametrize("direct", [False, True])
def test_postposed_address_blocks_fresh_and_replayed_links(name, alias, direct):
    prefix = f"档案将{alias}登记为{name}。\n{name}的登记代号是{alias}。"
    raw = _pair_observations(ingest_text(prefix), name, alias)
    first = merge_entities(raw, ingest_text(prefix), llm=_ConfidentJudge(name))
    assert first.id_redirects == {first.id_registry[alias]: first.id_registry[name]}
    line = f"{name}，往这边。" if direct else f"{name}的材料在这里。"
    answer = f"「{alias}，慢点。」{name}说道。" if direct else "一阵静默。"
    doc = ingest_text(f"{prefix}\n“{line}”{alias}说道。\n{answer}")
    for table in (
        merge_entities(raw, doc, llm=_ConfidentJudge(name)),
        merge_entities(
            raw,
            doc,
            existing_registry=first.id_registry,
            prior_decisions=first.merge_decisions,
            review_paragraphs={p.id for p in doc.paragraphs[2:]},
        ),
    ):
        assert table.id_registry[alias] != table.id_registry[name]
        if direct:
            assert not table.id_redirects
            assert any(d.needs_review for d in table.merge_decisions)
            assert all(not c.aliases for c in table.characters if c.display_name in (name, alias))
        else:
            assert table.id_redirects == first.id_redirects


def test_postposed_mutual_address_vetoes_early_identity_grouping():
    doc = ingest_text(
        "冬青说：“我叫萧野。”\n萧野说：“知道了。”\n"
        "“萧野，听到了吗？”冬青说道。\n“冬青，我在。”萧野说。"
    )
    raw = _pair_observations(doc, "萧野", "冬青")
    for candidate in raw.characters:
        candidate.aliases = []
    raw.characters[0].default_anonymous_label = "冬青"
    table = merge_entities(raw, doc)
    assert table.id_registry["冬青"] != table.id_registry["萧野"]
    assert not table.id_redirects
    assert not next(c for c in table.characters if c.display_name == "萧野").default_anonymous_label
    assert any(
        d.needs_review and "p_000003" in d.evidence_paragraphs for d in table.merge_decisions
    )


@pytest.mark.parametrize("third,linked", [("青衣客", True), ("秦亦安", False)])
def test_joint_alias_card_still_requires_a_unique_full_name(third, linked):
    doc = ingest_text(
        f"第一章\n苏亦安的落款旁印着亦安。\n第二章\n亦安的照片签着苏亦安。\n{third}来了。"
    )
    rows = [
        RawCharacterCandidate(name=a, aliases=b, mention_count=2, mention_paragraphs=[p.id])
        for a, b, p in [
            ("苏亦安", ["亦安"], doc.paragraphs[1]),
            ("亦安", ["苏亦安"], doc.paragraphs[3]),
            (third, ["亦安", "苏亦安"], doc.paragraphs[4]),
        ]
    ]

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            return SimpleNamespace(
                value=output_model(same_entity=True, canonical_name="苏亦安", confidence=0.99)
            )

    table = merge_entities(EntitiesRawDocument(characters=rows), doc, llm=Judge())
    assert list(table.id_redirects.values()) == ([table.id_registry["苏亦安"]] if linked else [])
    assert third in {c.display_name for c in table.characters}


def test_shared_alias_does_not_merge_named_roles_or_reuse_the_same_legacy_id() -> None:
    doc = ingest_text("陆沉等在东门。师兄说：“好。”\n\n韩越到了西门。师兄说：“来了。”")
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name="韩越", aliases=["师兄"], mention_count=1),
            RawCharacterCandidate(name="陆沉", aliases=["师兄"], mention_count=1),
        ]
    )
    table = merge_entities(
        raw,
        doc,
        existing_registry={"韩越": "char_luchen", "陆沉": "char_luchen", "师兄": "char_luchen"},
    )
    role_ids = {role.display_name: role.id for role in table.characters if "师兄" in role.aliases}
    assert role_ids == {"陆沉": "char_luchen", "韩越": "char_hanyue"}
    assert "师兄" not in table.id_registry
    rebuilt = merge_entities(raw, doc, existing_registry=table.id_registry)
    assert rebuilt.id_registry == table.id_registry


@pytest.mark.parametrize(
    "alias,quote,extra,merged",
    [
        ("北辰", "“苏亦安。”北辰递上了自己的证件。", "", True),
        ("北辰", "北辰的证件上印着苏亦安。", "", True),
        ("北辰", "“苏亦安。”北辰递上了自己的证件。", "北辰问：“谁？”\n苏亦安答：“我。”", False),
        ("亦安", "“苏亦安。”亦安递上了自己的证件。", "", True),
        ("亦安", "苏亦安递上了自己的证件。", "", False),
    ],
)
def test_reviewed_alias_has_one_scene_reference(alias, quote, extra, merged):
    confirmation = f"档案中苏亦安的联络代号也是{alias}。"
    doc = ingest_text(f"{alias}上车了。\n{quote}\n{confirmation}\n{extra}")
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=name,
                aliases=[alias] if name != alias else [],
                mention_count=1,
                mention_paragraphs=[p.id for p in doc.paragraphs if name in p.text],
            )
            for name in ("苏亦安", alias)
        ]
    )

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            assert stage == "s2_merge" and quote in prompt.user
            return SimpleNamespace(
                value=output_model(
                    same_entity=True,
                    canonical_name="苏亦安",
                    confidence=1,
                    first_named_quote=quote,
                    corroborating_quote=confirmation,
                )
            )

    table = merge_entities(raw, doc, llm=Judge())
    ids = table.id_registry
    refs = CharacterRefs(table.characters, doc.paragraphs, doc.segments)
    assert refs.unique(alias) == (ids["苏亦安"] if merged else ids[alias])
    assert table.id_redirects == ({ids[alias]: ids["苏亦安"]} if merged else {})
    if merged:
        owner = refs.characters[ids["苏亦安"]]
        assert owner.default_anonymous_label == alias
        assert owner.first_named_paragraph == doc.paragraphs[1].id
    else:
        assert any(d.needs_review for d in table.merge_decisions)


def test_honorific_requires_a_separate_name():
    names = ["邮局门口的大爷", "林平一个堂哥", "江南先生", "江南"]
    doc = ingest_text("。".join(names))
    table = merge_entities(
        EntitiesRawDocument(
            characters=[RawCharacterCandidate(name=n, mention_count=1) for n in names]
        ),
        doc,
    )
    refs = CharacterRefs(table.characters, doc.paragraphs)
    for title in names[:2]:
        assert title in {c.display_name for c in table.characters}
    assert refs.unique("江南先生") == refs.unique("江南") == table.id_registry["江南"]


@pytest.mark.parametrize(
    "extra",
    [
        "",
        "\n灰衣客看向老船工。",
        "\n灰衣客问：“谁？”\n老船工答：“我。”",
        "\n“灰衣客，你好。”老船工说道。\n“老船工，早。”灰衣客说道。",
    ],
)
def test_several_verified_roles_share_an_owner_unless_they_interact(extra):
    quotes = ["那位灰衣客正是陆沉。", "老船工就是陆沉。"]
    roles = ["灰衣客", "老船工"]
    confirmations = [f"陆沉也一直以{role}的身份活动。" for role in roles]
    doc = ingest_text("\n".join(quotes + confirmations) + extra)
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=name,
                aliases=[role] if name == "陆沉" else [],
                mention_count=1,
                mention_paragraphs=[p.id, doc.paragraphs[roles.index(role) + 2].id],
                first_named_quote=quote if name == "陆沉" else None,
            )
            for p, role, quote in zip(doc.paragraphs[:2], roles, quotes, strict=True)
            for name in ("陆沉", role)
        ]
    )

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            quote = next(q for q in quotes if q in prompt.user)
            return SimpleNamespace(
                value=output_model(
                    same_entity=True,
                    canonical_name="陆沉",
                    confidence=0.99,
                    first_named_quote=quote,
                    corroborating_quote=confirmations[quotes.index(quote)],
                )
            )

    table = merge_entities(raw, doc, llm=Judge())
    ids = table.id_registry
    for role in roles:
        assert (table.id_redirects.get(ids[role]) == ids["陆沉"]) is (not extra)
    again = merge_entities(
        raw,
        doc,
        existing_registry=ids,
        prior_decisions=table.merge_decisions,
        review_paragraphs=set(),
    )
    assert again.id_redirects == table.id_redirects


@pytest.mark.parametrize("name,alias", [("梁映川", "梁工"), ("塔维尔", "白隼")])
def test_two_independent_observations_with_the_same_primary_name(name, alias):
    doc = ingest_text(
        f"第一章\n{alias}登台。\n{name}的工单用的是{alias}。\n第二章\n名单上{alias}登记为{name}。"
    )
    first, second = doc.paragraphs[2], doc.paragraphs[4]
    rows = [
        RawCharacterCandidate(
            name=name, aliases=[alias], mention_count=1, mention_paragraphs=[p.id]
        )
        for p in (first, second)
    ]
    rows.append(
        RawCharacterCandidate(
            name=alias, mention_count=1, mention_paragraphs=[doc.paragraphs[1].id]
        )
    )

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            assert first.text in prompt.user and second.text in prompt.user
            return SimpleNamespace(
                value=output_model(same_entity=True, canonical_name=name, confidence=0.97)
            )

    for order in (rows, rows[::-1]):
        result = merge_entities(EntitiesRawDocument(characters=order), doc, llm=Judge())
        assert result.id_redirects == {result.id_registry[alias]: result.id_registry[name]}
        assert result.merge_decisions[0].evidence_paragraphs == [first.id, second.id]


@pytest.mark.parametrize(
    "full,short,first,earlier,second",
    [
        ("米娅林恩", "米娅", "本班领航员米娅林恩接班。", "", "领航员米娅核对航线。"),
        ("梁若琪", "若琪", "获奖者梁若琪署名若琪。", "若琪上台。", "若琪收起奖杯。"),
    ],
)
def test_separate_name_quotes_are_grounded_and_replayable(full, short, first, earlier, second):
    doc = ingest_text(f"第一章\n{'记录。' * 160}{first}\n{earlier}\n第二章\n{second}")
    p, q = doc.paragraphs[1], doc.paragraphs[-1]
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=full,
                aliases=[short],
                mention_count=1,
                mention_paragraphs=doc.chapters[0].paragraph_ids[1:],
            ),
            RawCharacterCandidate(name=short, mention_count=1, mention_paragraphs=[q.id]),
        ]
    )
    calls = []

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            assert first in prompt.user and second in prompt.user
            calls.append(stage)
            return SimpleNamespace(
                value=output_model(
                    same_entity=True,
                    canonical_name=full,
                    confidence=0.98,
                    first_named_quote=first,
                    corroborating_quote=second,
                )
            )

    pending = merge_entities(raw, doc)
    assert not pending.id_redirects
    owner, other = pending.id_registry[short], pending.id_registry[full]
    edits = OverridesFile(
        entries=[OverrideEntry(id="manual", op="merge_characters", target=owner, sources=[other])]
    )
    table = merge_entities(raw, doc, llm=Judge(), review_paragraphs={q.id})
    assert table.id_redirects == {table.id_registry[short]: table.id_registry[full]}
    assert table.merge_decisions[0].evidence_paragraphs == [p.id, q.id]
    replay = merge_entities(
        raw,
        doc,
        existing_registry=table.id_registry,
        prior_decisions=table.merge_decisions,
        review_paragraphs=set(),
        llm=Judge(),
    )
    assert replay.id_redirects == table.id_redirects
    assert calls == ["s2_merge"]
    for source in (pending, replay):
        edited = apply_entity_overrides(source, edits, doc)
        assert edited.id_redirects == {other: owner}
        assert next(c.display_name for c in edited.characters if c.id == owner) == short


def test_separate_review_includes_early_and_nearby_evidence_with_the_linking_profile():
    doc = ingest_text(
        "负责人是文清原。\n首日。\n次日。\n文清接过印章。\n文清原宣布交接。\n文清签字。"
    )
    p, _, _, q, r, s = doc.paragraphs
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(name="文清原", mention_count=1, mention_paragraphs=[p.id]),
            RawCharacterCandidate(
                name="文清", description="早期记录", mention_count=5, mention_paragraphs=[q.id]
            ),
            RawCharacterCandidate(
                name="文清",
                aliases=["文清原"],
                description="负责人",
                mention_count=2,
                mention_paragraphs=[r.id, s.id],
            ),
        ]
    )

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            assert "早期记录" not in prompt.user and "描述：负责人" in prompt.user
            assert p.text in prompt.user and q.text in prompt.user and r.text in prompt.user
            assert "confidence" in prompt.system
            assert output_model.model_fields["confidence"].is_required()
            return SimpleNamespace(
                value=output_model(
                    same_entity=True,
                    confidence=0.94,
                    canonical_name="文清原",
                    first_named_quote=r.text,
                    corroborating_quote=q.text,
                )
            )

    table = merge_entities(raw, doc, llm=Judge())
    assert table.id_redirects == {table.id_registry["文清"]: table.id_registry["文清原"]}


@pytest.mark.parametrize(
    "case", ["missing", "forged", "substring", "prefix", "interaction", "gap", "uncertain"]
)
def test_separate_names_require_two_real_independent_quotes_and_one_owner(case):
    first = "船医诺兰维尔值班。"
    second = "诺兰接诊。" if case != "substring" else "诺兰维尔接诊。"
    if case == "uncertain":
        second = "据说诺兰接诊。"
    extra = {"prefix": "诺兰乔伊赶到。", "interaction": "诺兰问：“来吗？”\n诺兰维尔答：“好。”"}
    doc = ingest_text(f"{first}\n{second}\n{extra.get(case, '')}")
    p, q = doc.paragraphs[:2]
    if case == "gap":
        q.id = "p_000005"
    rows = [
        RawCharacterCandidate(
            name="诺兰维尔", aliases=["诺兰"], mention_count=1, mention_paragraphs=[p.id]
        ),
        RawCharacterCandidate(name="诺兰", mention_count=1, mention_paragraphs=[q.id]),
    ]
    if case == "prefix":
        rows.append(RawCharacterCandidate(name="诺兰乔伊", mention_count=1))

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            return SimpleNamespace(
                value=output_model(
                    same_entity=True,
                    canonical_name="诺兰维尔",
                    confidence=1,
                    first_named_quote=first,
                    corroborating_quote={"missing": None, "forged": "诺兰看诊。"}.get(case, second),
                )
            )

    assert not merge_entities(EntitiesRawDocument(characters=rows), doc, llm=Judge()).id_redirects


@pytest.mark.parametrize(
    "name,alias,rival",
    [
        ("秦寒星", "寒星", ""),
        ("余院长", "院长", ""),
        ("余院长", "院长", "徐院长"),
        ("余院长", "院长", "余景川"),
        ("余院长", "院长", "另一机构"),
    ],
)
def test_new_standalone_card_can_trigger_review_of_old_alias_evidence(name, alias, rival):
    first = f"{name}签下申请。\n{alias}收起申请。\n{name}核对日期。\n{alias}给出批示。"
    current = f"{alias}再次出席。"
    doc = ingest_text(f"第一章\n{first}\n第二章\n{current}\n{rival}")
    old = doc.paragraphs[1:5]
    rows = [
        RawCharacterCandidate(
            name=name, aliases=[alias], mention_count=2, mention_paragraphs=[a.id, b.id]
        )
        for a, b in (old[:2], old[2:])
    ]
    previous = merge_entities(EntitiesRawDocument(characters=rows), ingest_text(f"第一章\n{first}"))
    owner = previous.id_registry[name]
    assert previous.id_registry[alias] == owner
    rows.append(
        RawCharacterCandidate(
            name=alias, mention_count=1, mention_paragraphs=[doc.paragraphs[6].id]
        )
    )
    if rival == "另一机构":
        rows[0].group = "甲院"
        rows[-1].group = "乙院"
    elif rival:
        rows.append(
            RawCharacterCandidate(
                name=rival, aliases=[] if rival.endswith(alias) else [alias], mention_count=1
            )
        )
    calls = []

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            assert current in prompt.user and all(p.text in prompt.user for p in old)
            calls.append(stage)
            return SimpleNamespace(
                value=output_model(same_entity=True, canonical_name=name, confidence=0.99)
            )

    table = merge_entities(
        EntitiesRawDocument(characters=rows),
        doc,
        llm=Judge(),
        existing_registry=previous.id_registry,
        prior_decisions=previous.merge_decisions,
        review_paragraphs=set(doc.chapters[1].paragraph_ids),
    )
    assert calls == ([] if rival else ["s2_merge"])
    assert table.id_redirects == ({} if rival else {table.id_registry[alias]: owner})


@pytest.mark.parametrize(
    "case", ["single", "rumor", "interaction", "repeated", "forged", "competing", "valid"]
)
def test_alias_disclosure_requires_independent_quotes_and_keeps_conflicts_in_inbox(case):
    from n2s.core.models_internal import SceneAnnotationsDocument
    from n2s.review.service import ReviewService
    from n2s.studio.workshop import inbox_from_review_issues

    first = "周临的名字出现在公示中。"
    disclosure = "星环说：“我就是周临。”"
    confirmation = "周临的签名旁还写着星环。"
    if case == "rumor":
        disclosure = "传闻星环就是周临。"
    elif case == "interaction":
        disclosure = "周临看向星环。"
    elif case == "repeated":
        confirmation = disclosure
    body = [first, "星环说：“还早。”", disclosure]
    if case != "single":
        body.append(confirmation)
    if case == "competing":
        body.append("郑音也登记为星环。")
    doc = ingest_text("\n".join(body))
    rows = [
        RawCharacterCandidate(
            name=name,
            aliases=[] if name == "星环" else ["星环"],
            mention_count=2,
            mention_paragraphs=[p.id for p in doc.paragraphs if name in p.text],
        )
        for name in (["周临", "星环", "郑音"] if case == "competing" else ["周临", "星环"])
    ]

    class Judge:
        def complete_structured(self, *, stage, prompt, output_model):
            return SimpleNamespace(
                value=output_model(
                    same_entity=True,
                    confidence=1,
                    canonical_name="星环" if case == "competing" else "周临",
                    first_named_quote=disclosure,
                    corroborating_quote="档案中的周临即星环。"
                    if case == "forged"
                    else confirmation,
                )
            )

    table = merge_entities(EntitiesRawDocument(characters=rows), doc, llm=Judge())
    if case == "valid":
        owner = next(c for c in table.characters if c.display_name == "周临")
        assert table.id_redirects[table.id_registry["星环"]] == owner.id
        assert owner.default_anonymous_label == "星环"
        assert owner.first_named_segment_id == next(
            s.id for s in doc.segments if "我就是" in s.text
        )
    else:
        assert not table.id_redirects
        issues = ReviewService._entity_merge_issues(
            SimpleNamespace(chapter_ids=None),
            table,
            {},
            doc,
            SceneAnnotationsDocument(annotations=[]),
        )
        assert any(
            {i["ref"]["candidate_a"], i["ref"]["candidate_b_id"]}
            == {table.id_registry["周临"], table.id_registry["星环"]}
            for i in inbox_from_review_issues(issues)
        )


def test_reviewed_link_uses_the_identity_reveal_and_survives_rebuilding() -> None:
    doc = ingest_text("他们早就提过陆沉。\n\n" + NOVEL)
    raw = _identity_candidates(doc)
    table = merge_entities(raw, doc)
    decision = next(d for d in table.merge_decisions if d.candidate_id)
    reveal = next(seg for seg in doc.segments if "原来他就是陆沉" in seg.text)
    assert reveal.paragraph_id in decision.evidence_paragraphs
    overrides = OverridesFile(
        entries=[
            OverrideEntry(
                id="review_identity",
                op="merge_characters",
                target=decision.canonical_id,
                sources=[decision.candidate_id],
                anchor=OverrideAnchor(segment=reveal.id),
            )
        ]
    )
    edited = apply_entity_overrides(table, overrides, doc)
    protagonist = next(c for c in edited.characters if c.id == decision.canonical_id)
    assert protagonist.first_named_segment_id == reveal.id
    assert protagonist.default_anonymous_label == "黑衣客"
    assert edited.id_registry["黑衣客"] == decision.candidate_id
    rebuilt = merge_entities(raw, doc, existing_registry=edited.id_registry)
    assert apply_entity_overrides(rebuilt, overrides, doc) == edited


def test_preview_keep_separate_clears_only_the_identity_warning(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("n2s.pipeline.runner.extract_entities", _identity_candidates)
    studio = StudioService(tmp_path / "projects", settings_path=tmp_path / "settings.json")
    project = studio.import_project(ImportProjectRequest(text_content=NOVEL))
    pid = project["project_id"]
    job = studio.generate_chapters(pid, [0, 1], offline=True)
    assert studio.jobs.wait(job.job_id, timeout=30).status == "succeeded"
    issue = next(i for i in studio.get_inbox(pid)["items"] if i["ref"].get("candidate_b_id"))
    before = studio.get_chapters(pid)["chapters"]
    studio.resolve_inbox_item(pid, issue["id"], "keep_separate")
    after = studio.get_chapters(pid)["chapters"]
    assert [r["preview_review_count"] for r in after] == [
        before[0]["preview_review_count"],
        before[1]["preview_review_count"] - 1,
    ]
    assert all(r["state"] == "warn" and r["preview_review_count"] for r in after)

    path = Path(project["workspace_dir"]) / "artifacts/previews/index.json"
    index = json.loads(path.read_bytes())
    for entry in index["chapters"].values():
        entry.pop("identity_issue_ids")
    atomic_write_json(path, index)
    assert studio.get_chapters(pid)["chapters"] == after
    studio.close()


def test_studio_can_confirm_identity_from_a_preview_without_rerunning_ai(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("n2s.pipeline.runner.extract_entities", _identity_candidates)
    studio = StudioService(tmp_path / "projects")
    project = studio.import_project(ImportProjectRequest(title="长篇试验", text_content=NOVEL))
    project_id = project["project_id"]
    workspace = load_workspace(Path(project["workspace_dir"]))
    job = studio.generate_chapters(project_id, [0, 1], offline=True)
    result = studio.jobs.wait(job.job_id, timeout=30)
    assert result is not None and result.status == "succeeded"
    scope = ["ch_0001", "ch_0002"]
    s4_raw = workspace.chapter_preview_artifacts(scope) / "40_annotations.raw.json"
    previous_annotations = s4_raw.read_bytes()
    package_path = workspace.chapter_preview_dir(scope)
    pre_merge_speakers = [
        block.speaker
        for scene in load_package(package_path).scenes.values()
        for block in scene.blocks
        if isinstance(block, DialogueBlock)
    ]

    def unexpected_semantic_stage(*_args, **_kwargs) -> None:
        raise AssertionError("identity review should replay cached semantic output")

    for stage in (
        "extract_entities",
        "merge_entities",
        "plan_scenes",
        "annotate_segments",
        "direct_scenes",
    ):
        monkeypatch.setattr(f"n2s.pipeline.runner.{stage}", unexpected_semantic_stage)

    issue = next(
        row for row in studio.get_inbox(project_id)["items"] if row["ref"].get("candidate_b_id")
    )
    assert issue["ref"]["preview_chapter_ids"] == scope
    assert "黑衣客摘下面具" in issue["text"]
    assert len(set(issue["ref"]["affected_segments"])) == 2
    assert "关联 2 句" in issue["text"]
    assert "稍候。" in issue["text"] and "随我来。" in issue["text"]
    previous_review_counts = [
        row["preview_review_count"] for row in studio.get_chapters(project_id)["chapters"]
    ]
    received = studio.resolve_inbox_item(project_id, issue["id"], "merge")
    assert received["applied"]
    assert received["result"]["rebuild"]["ok"]
    assert issue["id"] not in {row["id"] for row in studio.get_inbox(project_id)["items"]}
    assert s4_raw.read_bytes() == previous_annotations
    assert not workspace.default_pack_dir.exists()
    preview = load_package(package_path)
    speech = [
        block
        for scene in preview.scenes.values()
        for block in scene.blocks
        if isinstance(block, DialogueBlock)
    ]
    assert [block.speaker for block in speech] == ["char_luchen", "char_luchen"]
    assert speech[0].display_name_override == "黑衣客"
    assert speech[1].display_name_override is None
    confirmed_review_counts = [
        row["preview_review_count"] for row in studio.get_chapters(project_id)["chapters"]
    ]
    assert sum(confirmed_review_counts) < sum(previous_review_counts)

    deleted = studio.delete_project_override(project_id, received["result"]["override"]["id"])
    assert deleted["rebuild"]["ok"]
    assert not workspace.default_pack_dir.exists()
    assert s4_raw.read_bytes() == previous_annotations
    assert issue["id"] in {row["id"] for row in studio.get_inbox(project_id)["items"]}
    assert [
        row["preview_review_count"] for row in studio.get_chapters(project_id)["chapters"]
    ] == previous_review_counts
    unmerged = load_package(package_path)
    speakers = [
        block.speaker
        for scene in unmerged.scenes.values()
        for block in scene.blocks
        if isinstance(block, DialogueBlock)
    ]
    assert speakers == pre_merge_speakers
