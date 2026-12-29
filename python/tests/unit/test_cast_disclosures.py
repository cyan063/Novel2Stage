"""Names and evidence vary independently of plot, spelling and cast order."""

from types import SimpleNamespace

import pytest

from n2s.core.models_internal import EntitiesRawDocument, RawCharacterCandidate
from n2s.ingest import ingest_text
from n2s.llm import BudgetExceeded, PrivacyBlocked
from n2s.stages.ai.s2_merge import merge_entities


class Judge:
    def __init__(self, name, alias, evidence, error=None):
        self.answer = dict(same_person=True, name=name, alias=alias, evidence=evidence)
        self.error = error
        self.requests = []

    def complete_structured(self, **kwargs):
        self.requests.append(kwargs["prompt"].user)
        assert kwargs["stage"] == "s2_name_proof"
        if self.error:
            raise self.error
        return SimpleNamespace(value=kwargs["output_model"].model_validate(self.answer))


def merge(text, names, judge, **kwargs):
    doc = ingest_text(text, known_names=names)
    raw = EntitiesRawDocument(
        characters=[
            RawCharacterCandidate(
                name=n,
                mention_count=text.count(n),
                mention_paragraphs=[p.id for p in doc.paragraphs if n in p.text],
            )
            for n in names
        ]
    )
    return merge_entities(raw, doc, llm=judge, **kwargs)


@pytest.mark.parametrize(
    ("name", "alias", "marker"),
    [
        ("陆桑", "晚潮", "笔名"),
        ("韩云", "松风", "法号"),
        ("祝笛", "小北", "网名"),
        ("秦枫", "蓝鲸", "代号"),
        ("曾佩", "芸歌", "艺名"),
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_signed_self_report_survives_renaming_genre_and_registry_order(
    name, alias, marker, reverse
):
    line = f"我叫{name}，在外地工作，{marker}是{alias}"
    text = f"第一章\n{alias}说：“早。”\n第二章\n{name}介绍：“{line}。”"
    names = [name, alias]
    if reverse:
        names.reverse()
    client = Judge(name, alias, line)
    result = merge(text, names, client)
    assert len(client.requests) == 1
    found = next(c for c in result.characters if c.display_name == name)
    assert alias in found.aliases and found.default_anonymous_label == alias
    assert result.id_redirects[result.id_registry[alias]] == found.id
    assert found.first_named_paragraph == "p_000004"
    assert result.merge_decisions[-1].evidence_excerpt == line
    # The same claim must be checked locally when an unrelated chapter is appended.
    newer = merge(
        text + "\n第三章\n夜色沉沉。",
        names,
        client,
        prior_decisions=result.merge_decisions,
        existing_registry=result.id_registry,
        review_paragraphs={"p_000005", "p_000006"},
    )
    assert len(client.requests) == 1 and newer.id_redirects == result.id_redirects


@pytest.mark.parametrize(
    "extra",
    [
        "蓝鲸和陈风在站台会合。",
        "陈风问：“走吗？”\n蓝鲸答：“等等。”",
        "赵敏，代号蓝鲸。",
    ],
)
def test_competing_assertions_or_distinct_speakers_defeat_model(extra):
    line = "陈风，代号蓝鲸"
    text = f"{line}。\n{extra}"
    client = Judge("陈风", "蓝鲸", line)
    result = merge(text, ["陈风", "蓝鲸", "赵敏"], client)
    assert not result.id_redirects


@pytest.mark.parametrize(
    "support,valid",
    [
        ("春溪说：“随我来。”", True),
        ("书页有些潮。", False),
        ("传闻春溪已离开。", False),
        ("沈春溪走进书店。", False),
        ("沈春溪已到，春溪还在路上。", True),
    ],
)
def test_cached_name_proof_still_needs_a_separate_witness(support, valid):
    line = "我叫杜秋，在校外工作，笔名是春溪"
    tail = f"第二章\n杜秋介绍：“{line}。”"
    client = Judge("杜秋", "春溪", line)
    names = ["杜秋", "春溪", "沈春溪"] if "沈春溪" in support else ["杜秋", "春溪"]
    original = merge(f"第一章\n春溪说：“早。”\n{tail}", names, client)
    assert original.id_redirects
    updated = merge(
        f"第一章\n{support}\n{tail}",
        names,
        client,
        prior_decisions=original.merge_decisions,
        existing_registry=original.id_registry,
        review_paragraphs={"p_000002"},
    )
    assert len(client.requests) == 1
    assert bool(updated.id_redirects) == valid
    decision = updated.merge_decisions[-1]
    assert decision.needs_review != valid
    if valid:
        assert set(decision.evidence_paragraphs) == {"p_000002", "p_000004"}


@pytest.mark.parametrize(
    "text",
    [
        "陈风说：“我是陈风，他的代号是蓝鲸。”",
        "陈风谎称：“我叫陈风，代号是蓝鲸。”",
        "陈风说：“我叫陈风，代号蓝鲸？”",
        "陈风说：“我叫陈风，代号蓝鲸二号。”",
        "杨倩道：“他是陈风，代号蓝鲸。”",
        "陈风，代号不是蓝鲸。",
    ],
)
def test_identifying_another_person_is_not_a_self_report(text):
    client = Judge("陈风", "蓝鲸", "我是陈风，代号蓝鲸")
    result = merge(text, ["陈风", "蓝鲸", "杨倩"], client)
    assert not result.id_redirects and not client.requests


def test_proof_must_match_source_and_respect_budget_and_privacy():
    sentence = "陈风，代号蓝鲸"
    text = sentence + "。"
    names = ["陈风", "蓝鲸"]
    client = Judge(*names, sentence + "。伪造")
    result = merge(text, names, client)
    assert result.merge_decisions[-1].needs_review and not result.id_redirects
    client.error = PrivacyBlocked("not permitted")
    issues = []
    assert not merge(text, names, client, issues=issues).id_redirects
    assert [issue.code for issue in issues] == ["S2_IDENTITY_FALLBACK"]
    client.error = BudgetExceeded("stop")
    with pytest.raises(BudgetExceeded):
        merge(text, names, client)


def test_selected_chapters_opt_in_once_after_speaker_only_build(tmp_path, monkeypatch):
    from n2s.llm import LLMClient, LLMEndpoint, RequestCache
    from n2s.pipeline import runner

    source = tmp_path / "story.txt"
    source.write_text("第一章\n长街尽头空无一人。\n第二章\n远处的钟声停了。", encoding="utf-8")
    workspace = runner.init_workspace(source, tmp_path / "book.n2s", encoding="utf-8")
    doc = runner.ingest(source)
    client = LLMClient(
        LLMEndpoint(name="test", base_url="http://localhost/v1", model="fixture", locality="local"),
        cache=RequestCache(tmp_path / "responses"),
        mode="replay",
        max_requests=0,
    )
    calls = []
    merge = runner.merge_entities

    def record(*args, **kwargs):
        calls.append(kwargs["llm"])
        return merge(*args, **kwargs)

    monkeypatch.setattr(runner, "merge_entities", record)
    try:
        for enabled in (False, True, True):
            pack, report = runner.build_chapter_selection(
                workspace,
                [doc.chapters[0].id],
                expected_source_sha256=doc.normalized_sha256,
                llm=client,
                speakers_only=True,
                identity_review=enabled,
            )
            assert report.ok and pack
        assert calls == [None, client] and client.requests == 0
    finally:
        client.close()
