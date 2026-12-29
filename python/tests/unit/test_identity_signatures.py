"""Only preceding, contiguous source evidence can enter an S1 window."""

from types import SimpleNamespace

from n2s.ingest import ingest
from n2s.pipeline import runner
from n2s.stages.ai.s1_entities import extract_entities


def test_s1_selection_matches_full_prompts_and_restarts_after_a_gap(tmp_path, monkeypatch):
    path = tmp_path / "voyage.txt"
    path.write_text(
        "第一章 登记\n柳静说：“稍候。”\n“先走。”阿尔维斯说。\n"
        "第二章 交接\n阿尔维斯看见柳静和秦越。\n"
        "第三章 返航\n秦越说：“开始。”\n柳静说：“好。”\n阿尔维斯问：“到家了吗？”\n"
        "第四章 靠岸\n柳静和秦越见面。",
        encoding="utf-8",
    )
    prompts = []

    class Extractor:
        def complete(self, prompt, output_model, **kwargs):
            prompts.append(prompt.user)
            return SimpleNamespace(parsed=output_model(characters=[{"name": "柳静"}]))

    def extract(doc, *, llm, **options):
        return extract_entities(doc, llm=Extractor(), **options)

    monkeypatch.setattr(runner, "extract_entities", extract)
    whole = runner.init_workspace(path, tmp_path / "whole.n2s", encoding="utf-8")
    runner.build_workspace(whole, to_stage="s1")
    first, second, third, fourth = prompts
    assert "前文署名" not in first
    assert "柳静（p_000002）" in second
    assert "阿尔维斯（" not in second and "秦越（" not in second
    assert "柳静（p_000002）" in third and "秦越（p_000007）" in fourth

    def append(ws, selected):
        prompts.clear()
        _, report = runner.build_chapter_selection(
            ws, selected, expected_source_sha256=ingest(ws.source_file).normalized_sha256
        )
        assert report.ok

    serial = runner.init_workspace(path, tmp_path / "serial.n2s", encoding="utf-8")
    append(serial, ["ch_0001"])
    assert prompts == [first]
    append(serial, ["ch_0002"])
    assert prompts == [second]
    append(serial, ["ch_0003", "ch_0004"])
    assert prompts == [third, fourth]

    gap = runner.init_workspace(path, tmp_path / "gap.n2s", encoding="utf-8")
    append(gap, ["ch_0001", "ch_0003"])
    assert len(prompts) == 2 and "前文署名" not in prompts[1]
    append(gap, ["ch_0004"])
    assert len(prompts) == 1
    assert "柳静（p_000008）" in prompts[0] and "柳静（p_000002）" not in prompts[0]
    append(gap, ["ch_0002"])
    assert prompts == [second]
