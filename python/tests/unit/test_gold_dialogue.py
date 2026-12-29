"""The private gold path scores the story and reads review flags from effective annotations."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.models import CharacterSpec, DialogueBlock, NarrationBlock, SourceRef, ThoughtBlock
from n2s.eval.models import Character, GoldDocument, GoldSegment
from n2s.ingest import ingest


def test_live_append_blocks_old_targets_before_sending(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "eval/tools"))
    from speaker_benchmark import AuditClient

    from n2s.llm import LLMEndpoint

    endpoint = LLMEndpoint(name="dummy", model="dummy", base_url="https://example.invalid")
    with AuditClient(endpoint, mode="live") as client:
        client.old_ids = {"p_000001"}
        prompt = SimpleNamespace(user="待判片段 p_000001.s01")
        with pytest.raises(RuntimeError, match="首批目标"):
            client.complete_structured(stage="s4_speakers", prompt=prompt)
        assert client.requests == 0


def test_append_allows_cross_chapter_evidence_but_blocks_an_old_identity_window(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "eval/tools"))
    from speaker_benchmark import AuditClient

    from n2s.llm import LLMClient, LLMEndpoint

    monkeypatch.setattr(LLMClient, "complete_structured", lambda *a, **kw: True)
    endpoint = LLMEndpoint(name="dummy", model="dummy", base_url="https://example.invalid")
    with AuditClient(endpoint, mode="live") as client:
        client.old_ids = {"p_000001"}
        for stage in ("s2_identity", "s2_identity_check"):
            prompt = SimpleNamespace(user="<source>[p_000001] 车夫\n[p_000002] 沈青</source>")
            assert client.complete_structured(stage=stage, prompt=prompt)
            prompt.user = "<source>[p_000001] 车夫</source>"
            with pytest.raises(RuntimeError, match="首批目标"):
                client.complete_structured(stage=stage, prompt=prompt)
        client.old_text = {"旧叙述", "旧台词"}
        prompt = SimpleNamespace(user="叙述句\n旧叙述\n对白\n新台词")
        assert client.complete_structured(stage="s4_speaker_evidence", prompt=prompt)
        prompt.user = "叙述句\n新叙述\n对白\n旧台词"
        with pytest.raises(RuntimeError, match="首批目标"):
            client.complete_structured(stage="s4_speaker_evidence", prompt=prompt)
        assert client.old_requests == 3 and client.requests == 0


def test_gold_build_and_append_keep_labels_out_of_workspace(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[3]
    monkeypatch.syspath_prepend(str(root / "eval/tools"))
    from long_dialogue import benchmark

    folder = root / "eval/gold/kongyiji"
    assert benchmark(None, tmp_path, gold_dir=folder)
    result = json.loads((tmp_path / "result.json").read_bytes())
    assert result["gold_id_agreement"][1] == 6
    assert result["retained"] == [result["prefix"]["segments"]] * 2
    assert (
        result["full"]["sample"]["diagnostics"] == result["after_append"]["sample"]["diagnostics"]
    )
    for name in ("full.n2s", "batch.n2s"):
        work = tmp_path / name
        assert "LicenseRef-Private" in (work / "n2s.toml").read_text("utf-8")
        assert [p.name for p in (work / "source").iterdir()] == ["source.txt"]
        assert not list(work.rglob("gold*.json"))


def test_postposed_signature_keeps_preceding_dialogue_anonymous(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "eval/tools"))
    from long_dialogue import benchmark

    source = tmp_path / "source.txt"
    source.write_text("“进来。”白川教授说。\n白川教授问：“坐吗？”", encoding="utf-8")
    doc = ingest(source)
    gold = GoldDocument(
        normalized_sha256=doc.normalized_sha256,
        characters=[Character(id="professor", names=["白川教授"])],
        segments=[
            GoldSegment(segment_id=s.id, block_type="dialogue", speaker="professor")
            if s.kind == "quote"
            else GoldSegment(segment_id=s.id, block_type="narration")
            for s in doc.segments
        ],
    )
    atomic_write_json(tmp_path / "gold.json", gold)
    atomic_write_json(tmp_path / "meta.json", {"normalized_sha256": doc.normalized_sha256})
    out = tmp_path / "out"
    out.mkdir()
    assert benchmark(None, out, gold_dir=tmp_path)
    data = json.loads((out / "result.json").read_bytes())
    for mode in ("full", "after_append"):
        assert data[mode]["sample"]["early_nameplates"] == 0
        assert list(data[mode]["nameplates"].values()) == ["？？？", "白川教授"]


def test_private_gold_alignment_and_review(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "eval/tools"))
    import gold_dialogue

    source = tmp_path / "source.txt"
    source.write_text("“早。”\n“走？”\n“好。”\n“来。”\n“真的？”\n“咚”", encoding="utf-8")
    doc = ingest(source)
    a, b, group = "char_a", "char_b", "char_crowd"
    gold = GoldDocument(
        normalized_sha256=doc.normalized_sha256,
        characters=[
            Character(id=a, names=["林云", "小林"]),
            Character(id=b, names=["小王"]),
            Character(id=group, names=["众人"]),
        ],
        segments=[
            GoldSegment(
                segment_id=s.id,
                speaker=who,
                block_type=kind,
                explicitness="implicit" if who else None,
            )
            for s, who, kind in zip(
                doc.segments,
                (a, a, b, group, b, None),
                ["dialogue"] * 4 + ["thought", "narration"],
                strict=True,
            )
        ],
    )
    atomic_write_json(tmp_path / "gold.json", gold)
    meta = {
        "normalized_sha256": doc.normalized_sha256,
        "crowd_scope": {doc.segments[3].id: {"members": [a, b]}},
    }
    atomic_write_json(tmp_path / "meta.json", meta)
    text, pin = gold_dialogue.prepare(tmp_path)
    assert pin["split_after"] == 3 and "小王" not in text
    build = tmp_path / "split.txt"
    build.write_text(text, encoding="utf-8")
    split = ingest(build)
    quotes = [s for s in split.segments if s.kind == "quote"]
    flags = [
        {"segment_id": s.id, "needs_review": s in (quotes[0], quotes[2])} for s in split.segments
    ]
    atomic_write_json(tmp_path / "40_annotations.json", {"annotations": flags})
    blocks = []
    for i, (s, speaker) in enumerate(
        zip(quotes, ("x", "y", "char_unknown", group, "y", None), strict=True)
    ):
        kind = NarrationBlock if i == 5 else ThoughtBlock if i == 4 else DialogueBlock
        blocks.append(
            kind(
                id=f"b_{i}",
                text=s.text,
                source_refs=[SourceRef(segment=s.id, char_start=s.char_start, char_end=s.char_end)],
                **({"speaker": speaker} if speaker else {}),
            )
        )
    blocks[3].extensions["n2s.speaker_members"] = ["y", "x"]
    pack = SimpleNamespace(
        scenes={"one": SimpleNamespace(blocks=blocks)},
        characters=[
            CharacterSpec(id="x", display_name="小林"),
            CharacterSpec(id="y", display_name="小王"),
            CharacterSpec(id=group, display_name="众人"),
        ],
    )

    def score():
        return gold_dialogue.score(tmp_path, SimpleNamespace(artifacts_dir=tmp_path), pack, split)

    result = score()
    assert result["dialogue"] == result["implicit"] == [2, 4]
    assert result["wrong"] == result["silent_wrong"] == result["unknown"] == 1
    assert result["needs_review"] == 2 and result["review_correct"] == 1
    assert result["thought"] == result["narration"] == result["crowd"] == [1, 1]
    assert result["diagnostics"][3]["members_match"] and result["crowd_members"] == [1, 1]
    assert result["diagnostics"][3]["segment"] == doc.segments[3].id
    assert result["early_nameplates"] == 3
    blocks[0].display_name_override = "老人"
    assert score()["early_nameplates"] == 2
    blocks[3].extensions.clear()
    pack.characters.append(CharacterSpec(id="z", display_name="林云"))
    result = score()
    assert not result["diagnostics"][3]["members_match"] and result["crowd_members"] == [0, 1]
    assert result["alias_conflicts"] == 1 and result["silent_wrong"] == 1
    gold.segments.reverse()
    atomic_write_json(tmp_path / "gold.json", gold)
    with pytest.raises(ValueError, match="片段 ID"):
        score()
    source.write_text("“改了。”\n“走？”", encoding="utf-8")
    with pytest.raises(ValueError, match="指纹"):
        gold_dialogue.prepare(tmp_path)
