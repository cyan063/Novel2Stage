import pytest

from n2s.core.models_internal import EntitiesRawDocument, RawCharacterCandidate
from n2s.ingest import ingest_text
from n2s.stages.ai.s2_merge import merge_entities


@pytest.mark.parametrize("name,cover", [("顾宁", "顾宁远"), ("青禾", "西青禾")])
@pytest.mark.parametrize("separator", ["", "\n第二章\n"])
@pytest.mark.parametrize("early", [True, False])
def test_a_name_inside_a_cover_is_not_a_public_mention(name, cover, separator, early):
    prefix = f"{name}到场。" if early else ""
    doc = ingest_text(f"{prefix}{cover}说：“早。”{separator}名牌上印着{name}。")
    raw = RawCharacterCandidate(
        name=name,
        aliases=[cover],
        default_anonymous_label=cover,
        mention_count=2,
        mention_paragraphs=[p.id for p in doc.paragraphs if not p.is_heading],
    )
    snapshot = doc.model_dump()
    cast = merge_entities(EntitiesRawDocument(characters=[raw]), doc)
    owner = next(c for c in cast.characters if c.display_name == name)
    anchor = doc.segments[0 if early else -1]
    assert (owner.first_named_paragraph, owner.first_named_segment_id) == (
        anchor.paragraph_id,
        anchor.id,
    )
    assert owner.default_anonymous_label == cover
    assert doc.model_dump() == snapshot and raw.name == name


@pytest.mark.parametrize("name,cover", [("叶航", "叶航舟"), ("南风", "小南风")])
@pytest.mark.parametrize("heading", [False, True])
def test_without_a_reveal_the_selected_text_only_supports_the_cover(name, cover, heading):
    prefix = f"第一章 {name}\n" if heading else ""
    doc = ingest_text(f"{prefix}{cover}说：“请进。”")
    raw = RawCharacterCandidate(
        name=name,
        aliases=[cover],
        default_anonymous_label=cover,
        persona=f"{name}的身份",
        mention_count=1,
        mention_paragraphs=[doc.paragraphs[-1].id],
    )
    cast = merge_entities(EntitiesRawDocument(characters=[raw]), doc)
    assert name not in cast.id_registry
    owner = next(c for c in cast.characters if c.display_name == cover)
    assert not owner.persona and name not in owner.aliases
    assert raw.name == name and raw.aliases == [cover]


@pytest.mark.parametrize("reverse", [True, False])
def test_a_cover_in_an_earlier_window_cannot_veto_a_later_verified_introduction(reverse):
    doc = ingest_text("第一章\n陆遥川说：“请进。”\n第二章\n名单上有陆遥。\n“我是陆遥。”")
    early = RawCharacterCandidate(
        name="陆遥",
        aliases=["陆遥川"],
        default_anonymous_label="陆遥川",
        mention_count=1,
        mention_paragraphs=[doc.paragraphs[1].id],
    )
    late = RawCharacterCandidate(
        name="陆遥",
        first_named_quote="我是陆遥",
        mention_count=2,
        mention_paragraphs=[p.id for p in doc.paragraphs[-2:]],
    )
    rows = [late, early] if reverse else [early, late]
    cast = merge_entities(EntitiesRawDocument(characters=rows), doc)
    owner = next(c for c in cast.characters if c.display_name == "陆遥")
    assert owner.first_named_segment_id == doc.segments[-1].id
    assert owner.default_anonymous_label == "陆遥川"


@pytest.mark.parametrize(
    "name,quote",
    [
        ("陶宁博士", "来客说：“我是陶宁博士。”"),
        ("余泽", "“这位是余泽。”主持人介绍道。"),
    ],
)
def test_reveal_uses_the_name_offset_inside_a_cross_segment_excerpt(name, quote):
    doc = ingest_text(f"名单里有{name}。\n一位来客到了。\n{quote}")
    candidate = RawCharacterCandidate(
        name=name,
        first_named_quote=quote,
        mention_count=2,
        mention_paragraphs=[doc.paragraphs[0].id, doc.paragraphs[2].id],
    )
    cast = merge_entities(EntitiesRawDocument(characters=[candidate]), doc)
    owner = next(c for c in cast.characters if c.display_name == name)
    intro = next(s for s in doc.segments if s.kind == "quote" and name in s.text)
    assert owner.first_named_segment_id == intro.id


@pytest.mark.parametrize("reverse", [False, True])
def test_later_window_cannot_postpone_an_established_name(reverse):
    doc = ingest_text("第一章\n顾青走上讲台。\n顾青说：“稍等。”\n第二章\n“我叫顾青。”")
    early = RawCharacterCandidate(
        name="顾青", mention_count=2, mention_paragraphs=[p.id for p in doc.paragraphs[1:3]]
    )
    late = RawCharacterCandidate(
        name="顾青",
        mention_count=1,
        mention_paragraphs=[doc.paragraphs[-1].id],
        first_named_quote="我叫顾青",
    )
    rows = [late, early] if reverse else [early, late]
    cast = merge_entities(EntitiesRawDocument(characters=rows), doc)
    owner = next(c for c in cast.characters if c.display_name == "顾青")
    assert owner.first_named_segment_id == doc.segments[1].id


def test_nonunique_quote_cannot_delay_a_direct_entrance():
    doc = ingest_text("周灵登台。\n“我是周灵。”\n“我是周灵。”")
    candidate = RawCharacterCandidate(
        name="周灵",
        mention_count=3,
        mention_paragraphs=[p.id for p in doc.paragraphs],
        first_named_quote="我是周灵",
    )
    cast = merge_entities(EntitiesRawDocument(characters=[candidate]), doc)
    owner = next(c for c in cast.characters if c.display_name == "周灵")
    assert owner.first_named_segment_id == doc.segments[0].id
