"""Independent type and identity checks for interleaved quotations."""

import json
from types import SimpleNamespace

import pytest
from eval.tools import dialogue_cases
from eval.tools.cast_quality import package
from eval.tools.dialogue_cases import case_folders, corpus_state, score
from eval.tools.long_dialogue import benchmark

from n2s.core.io import atomic_write_json
from n2s.core.models import (
    CharacterSpec,
    CommandBlock,
    DialogueBlock,
    NarrationBlock,
    SourceRef,
    ThoughtBlock,
)
from n2s.ingest import ingest


@pytest.mark.parametrize("swap", [False, True])
def test_same_words_as_label_document_thought_and_speech(tmp_path, swap):
    ws = SimpleNamespace(source_file=tmp_path / "source.txt", artifacts_dir=tmp_path)
    ws.source_file.write_text(
        "票上印着“留座”二字。卡片写着“请别走。”\n明芷默念：“请别走。”\n明芷喊道：“请别走。”",
        encoding="utf-8",
    )
    labels = [
        ["narration", None, "留座"],
        ["thought", None, "请别走。"],
        ["thought", "明芷", "请别走。"],
        ["dialogue", "明芷", "请别走。"],
    ]
    atomic_write_json(tmp_path / "expected.json", {"reviewed": False, "quotes": labels})
    atomic_write_json(tmp_path / "issues.json", {"issues": []})
    quotes = [s for s in ingest(ws.source_file).segments if s.kind == "quote"]
    kinds = [NarrationBlock, ThoughtBlock, ThoughtBlock, DialogueBlock]
    if swap:
        kinds[0], kinds[1] = kinds[1], kinds[0]
        kinds[2], kinds[3] = kinds[3], kinds[2]
    blocks = []
    for i, (seg, kind) in enumerate(zip(quotes, kinds, strict=True)):
        ref = SourceRef(segment=seg.id, char_start=seg.char_start, char_end=seg.char_end)
        speaker = "char_ming" if i >= 2 else "char_unknown"
        blocks.append(
            kind(
                id=f"b_{i}",
                text=seg.text,
                source_refs=[ref],
                **({} if kind is NarrationBlock else {"speaker": speaker}),
            )
        )
    pack = SimpleNamespace(
        characters=[CharacterSpec(id="char_ming", display_name="明芷")],
        scenes={"sc_1": SimpleNamespace(blocks=blocks)},
    )
    row = score(tmp_path, ws, pack)
    assert row["thoughts"] == 1
    assert row["thought_type_correct"] == row["thought_correct"] == int(not swap)
    assert row["false_dialogue"] == row["missing_dialogue"] == int(swap)
    expected = (
        ["type_error"] * 3 + ["unknown"] if swap else ["narration", "thought", "thought", "correct"]
    )
    assert [r["outcome"] for r in row["diagnostics"]] == expected


@pytest.mark.parametrize(
    ("kind", "speaker"),
    [("quote", None), ("narration", "路金"), ("dialogue", None), ("thought", "  ")],
)
def test_invalid_role_is_not_scored_as_non_dialogue(tmp_path, kind, speaker):
    ws = SimpleNamespace(source_file=tmp_path / "source.txt", artifacts_dir=tmp_path)
    ws.source_file.write_text("路金说：“再试一次。”", encoding="utf-8")
    atomic_write_json(
        tmp_path / "expected.json", {"reviewed": False, "quotes": [[kind, speaker, "再试一次。"]]}
    )
    with pytest.raises(ValueError, match="引语类型或署名无效"):
        score(tmp_path, ws, SimpleNamespace(characters=[], scenes={}))


def test_merged_narration_covers_only_complete_quotes_in_its_paragraph(tmp_path):
    ws = SimpleNamespace(source_file=tmp_path / "source.txt", artifacts_dir=tmp_path)
    ws.source_file.write_text("甲刻“东”，乙刻“西”，丙刻“南”。\n丁刻“北”。", encoding="utf-8")
    labels = [["narration", None, word] for word in "东西南北"]
    atomic_write_json(tmp_path / "expected.json", {"reviewed": False, "quotes": labels})
    atomic_write_json(tmp_path / "issues.json", {"issues": []})
    doc = ingest(ws.source_file)
    quotes = [s for s in doc.segments if s.kind == "quote"]
    ref = SourceRef(segment=doc.segments[0].id, char_start=0, char_end=quotes[2].char_end - 1)
    block = NarrationBlock(id="b_1", text=doc.text[: ref.char_end], source_refs=[ref])
    pack = SimpleNamespace(characters=[], scenes={"sc_1": SimpleNamespace(blocks=[block])})
    rows = score(tmp_path, ws, pack)["diagnostics"]
    assert [r["actual_type"] for r in rows] == ["narration", "narration", "missing", "missing"]
    ref.char_end = len(doc.text)
    assert score(tmp_path, ws, pack)["diagnostics"][-1]["actual_type"] == "missing"


def test_sources_are_disjoint_across_cohorts_and_new_labels_are_pinned():
    seen = set()
    for split in ("dev", "holdout"):
        folders = case_folders(split).values()
        assert any(folder.parent.name == "hard" for folder in folders)
        for folder in folders:
            doc = ingest(folder / "source.txt")
            assert doc.normalized_sha256 not in seen
            seen.add(doc.normalized_sha256)
            if folder.parent.name != "hard":
                continue
            labels = json.loads((folder / "expected.json").read_bytes())
            assert labels["normalized_sha256"] == doc.normalized_sha256
            assert [s.text[1:-1] for s in doc.segments if s.kind == "quote"] == [
                q[2] for q in labels["quotes"]
            ]


def test_hard_cases_share_the_split_fingerprint_and_output_namespace(tmp_path, monkeypatch):
    monkeypatch.setattr(dialogue_cases, "CASES", tmp_path)
    for path in ("dev/first", "holdout/second", "holdout/hard/third"):
        folder = tmp_path / path
        folder.mkdir(parents=True)
        (folder / "source.txt").write_text(path, encoding="utf-8")
        atomic_write_json(folder / "expected.json", {"reviewed": True})
    assert set(case_folders("holdout")) == {"second", "third"}
    original, pending = corpus_state("dev")
    assert not pending and corpus_state("holdout")[0] == original
    atomic_write_json(tmp_path / "holdout/hard/third/expected.json", {"reviewed": False})
    changed, pending = corpus_state("dev")
    assert changed != original and pending == ["holdout/hard/third"]
    (tmp_path / "holdout/hard/second").mkdir()
    with pytest.raises(ValueError, match="重名"):
        corpus_state("holdout")


def test_s4_replay_preserves_missing_requests_and_packages_offline(tmp_path, monkeypatch):
    folder = case_folders("dev")["family"]
    cache = tmp_path / "empty"
    cache.mkdir()
    monkeypatch.setenv("BASE_URL", "https://offline.invalid")
    real_build = dialogue_cases.build_workspace
    calls = []

    def build(ws, *, llm=None, **options):
        calls.append((llm is not None, options))
        return real_build(ws, llm=llm, **options)

    monkeypatch.setattr(dialogue_cases, "build_workspace", build)
    args = SimpleNamespace(
        split="dev",
        model="mock",
        effort=None,
        allow_remote=False,
        formal=False,
        replay_cache=cache,
        request_cache=None,
        llm_through_s4=True,
        corpus_hash=corpus_state()[0],
    )
    valid, requests = dialogue_cases.run_case(folder, tmp_path, args, dialogue_cases.fingerprint())
    assert valid and requests == 0 and not list(cache.iterdir())
    assert calls == [(True, {"to_stage": "s4"}), (False, {"from_stage": "s5"})]
    result = json.loads((tmp_path / "result.json").read_bytes())
    assert result["model_scope"] == "s1_s4"
    early = json.loads((tmp_path / "s4_issues.json").read_bytes())["issues"]
    assert result["issue_counts"]["S1_CHUNK_FALLBACK"] > 0 and result["request_issues"] > 0
    assert result["missing_segments"] == sum(i["code"] == "S4_SEGMENT_MISSING" for i in early)


def test_append_audits_the_actual_split_and_preserves_early_aliases(tmp_path):
    case = case_folders("dev")["glass_negative"]
    assert benchmark(case / "source.txt", tmp_path, case=case)
    result = json.loads((tmp_path / "result.json").read_bytes())
    assert result["split"] == "dev"
    assert result["corpus_hash"] == corpus_state("dev")[0]
    assert result["retained"] == [result["prefix"]["segments"]] * 2
    for append in (False, True):
        checked = package(tmp_path, append=append)
        assert checked["reveal_check"] and checked["early_nameplates"] == 0
        assert checked["dialogue"] == len(checked["diagnostics"]) > 0


@pytest.mark.parametrize("presence", ["together", "backstage", "hidden", "new_scene"])
def test_split_alias_cards_only_overlap_if_visible_together(tmp_path, presence):
    ws = SimpleNamespace(source_file=tmp_path / "source.txt", artifacts_dir=tmp_path)
    ws.source_file.write_text("“听得到吗？”", encoding="utf-8")
    (seg,) = ingest(ws.source_file).segments
    labels = {
        "reviewed": False,
        "aliases": {"叶茵": ["小九"]},
        "quotes": [["dialogue", "叶茵", "听得到吗？"]],
    }
    atomic_write_json(tmp_path / "expected.json", labels)
    atomic_write_json(tmp_path / "issues.json", {"issues": []})
    first = CommandBlock(
        id="b_1", command="show", character="char_a", extensions={"n2s.anonymous": True}
    )
    second = CommandBlock(
        id="b_2", command="show", character="char_b", backstage=presence == "backstage"
    )
    line = DialogueBlock(
        id="b_3",
        speaker="char_b",
        text=seg.text,
        source_refs=[SourceRef(segment=seg.id, char_start=seg.char_start, char_end=seg.char_end)],
    )
    scenes = {"sc_1": SimpleNamespace(blocks=[first])}
    if presence == "new_scene":
        scenes["sc_2"] = SimpleNamespace(blocks=[second, line])
    else:
        if presence == "hidden":
            scenes["sc_1"].blocks.append(CommandBlock(id="b_4", command="hide", character="char_a"))
        scenes["sc_1"].blocks.extend([second, line])
    pack = SimpleNamespace(
        characters=[
            CharacterSpec(id="char_a", display_name="小九"),
            CharacterSpec(id="char_b", display_name="叶茵"),
        ],
        scenes=scenes,
    )
    result = score(tmp_path, ws, pack)
    assert result["wrong"] == result["alias_conflicts"] == 1
    overlap = dict(scene="sc_1", block="b_3", expected="叶茵", cards=["char_a", "char_b"])
    assert result["alias_overlaps"] == ([overlap] if presence == "together" else [])
