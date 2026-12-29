"""Phase 1.2 戏剧舞台化双轨文本转译与 100% 原文无损还原测试。"""

from pathlib import Path

from typer.testing import CliRunner

from n2s.cli.main import app
from n2s.core.loader import load_package
from n2s.core.models import DialogueBlock, NarrationBlock, SourceRef, ThoughtBlock
from n2s.core.stage_adaptation import (
    adapt_pre_quote_narration,
    is_pure_post_quote_attribution,
    reconstruct_verbatim_text,
    trim_suggested_tail,
)
from n2s.core.validate import validate_package
from n2s.ingest.normalize import normalize
from n2s.pipeline import import_novel, init_workspace
from n2s.stages.det.reading import anchor_verbatim
from n2s.studio.models import ImportProjectRequest, JobSubmitRequest
from n2s.studio.service import StudioService

SAMPLE_DIALOGUE_HEAVY_NOVEL = (
    "第一章 风雪夜归\n\n"
    "寒雨拍打着破旧的木窗，大堂烛火摇曳不定。\n\n"
    "沈青崖按住剑柄低声道：“师姐，今夜渡口已有金刀门暗桩埋伏。”\n\n"
    "苏映雪凝眉答道：“无妨，断剑残片既已到手，天亮前必出临安。”\n\n"
    "店小二端着热茶走近大堂，陪着笑脸对二人说道：“二位客官，风雪太急，且饮杯热茶暖身。”\n\n"
    "“这茶里怎么有股杏仁味？”沈青崖冷冷道。\n\n"
    "苏映雪对沈青崖说：“莫动，门外有脚步声！”\n"
)


def test_stage_adaptation_primitives() -> None:
    names = ("沈青崖", "苏映雪", "店小二")
    fact = "快马已追到渡口，最后一艘渡船正在江心。"
    assert trim_suggested_tail(fact + "苏映雪答道：", "苏映雪答道：", names) == fact
    assert trim_suggested_tail(fact + "苏映雪没有说：", "说：", names) is None
    assert trim_suggested_tail(fact + "她走了。", "她走了。", names) is None
    assert adapt_pre_quote_narration("沈青崖按住剑柄低声道：", names) == ("absorb", "")
    assert adapt_pre_quote_narration("苏映雪对沈青崖说：", names) == ("absorb", "")

    kind, condensed = adapt_pre_quote_narration(
        "店小二端着热茶走近大堂，陪着笑脸对二人说道：", names
    )
    assert kind == "condense"
    assert condensed == "店小二端着热茶走近大堂。"

    # 否定句与实质环境叙事绝不误吸收
    assert adapt_pre_quote_narration("沈青崖没有说话。", names)[0] == "keep"
    assert adapt_pre_quote_narration("寒雨拍打着破旧的木窗，大堂烛火摇曳不定。", names)[0] == "keep"

    assert is_pure_post_quote_attribution("沈青崖冷冷道。", names) is True
    assert is_pure_post_quote_attribution("沈青崖拔剑斩断了桌角。", names) is False


def test_brevity_cue_requires_short_reply_and_matching_nameplate():
    def check(name, quote):
        return is_pure_post_quote_attribution(
            "那伙计简短地说。", ["伙计"], speaker_name=name, quote=quote
        )

    assert check("伙计", "“没有。”")
    assert not check("掌柜", "“没有。”")
    assert not check("伙计", "“此事说来话长，还得从三年前的一场大雪说起。”")


def test_stage_condensed_reduces_attribution_popups_and_recovers_100_percent_verbatim(
    tmp_path: Path,
) -> None:
    novel_file = tmp_path / "snow_inn.txt"
    novel_file.write_text(SAMPLE_DIALOGUE_HEAVY_NOVEL, encoding="utf-8")

    faithful_dir = tmp_path / "faithful.storypack"
    _, faithful_pkg, faithful_rep = import_novel(
        novel_file, faithful_dir, adaptation_mode="faithful"
    )
    assert faithful_rep.ok

    condensed_dir = tmp_path / "condensed.storypack"
    _, condensed_pkg, condensed_rep = import_novel(novel_file, condensed_dir)
    assert condensed_rep.ok
    assert condensed_pkg.manifest.extensions.get("n2s.adaptation_mode") == "stage_condensed"
    assert validate_package(condensed_dir, strict=True).ok

    def _text_blocks(pkg):
        return [
            blk
            for sc in pkg.scenes.values()
            for blk in sc.blocks
            if isinstance(blk, (DialogueBlock, ThoughtBlock, NarrationBlock))
        ]

    faithful_blocks = _text_blocks(faithful_pkg)
    condensed_blocks = _text_blocks(condensed_pkg)

    faithful_narrations = [b for b in faithful_blocks if isinstance(b, NarrationBlock)]
    condensed_narrations = [b for b in condensed_blocks if isinstance(b, NarrationBlock)]

    # 原文 5 处说话引语中：4 处整句静默吸收（3 前置 + 1 后置），1 处复合句裁去引语尾巴
    # 冗余引语旁白弹窗削减率 >= 60%
    eliminated = len(faithful_narrations) - len(condensed_narrations)
    assert eliminated >= 3
    assert eliminated / max(1, len(faithful_narrations) - 2) >= 0.60

    # 复合叙述句裁去了末尾“陪着笑脸对二人说道：”，并标记 presentation="condensed"
    waiter_narration = next(b for b in condensed_narrations if "店小二端着热茶" in b.text)
    assert waiter_narration.presentation == "condensed"
    assert waiter_narration.text == "店小二端着热茶走近大堂。"
    assert "说道" not in waiter_narration.text
    assert "说道" in waiter_narration.extensions["n2s.verbatim_text"]

    # 双轨无损还原率 == 100%：从 stage_condensed 包逐块还原出的全文与 faithful 包完全一致
    faithful_joined = "".join(map(reconstruct_verbatim_text, faithful_blocks))
    recovered_joined = "".join(reconstruct_verbatim_text(b) for b in condensed_blocks)
    assert recovered_joined == faithful_joined == normalize(SAMPLE_DIALOGUE_HEAVY_NOVEL).text


def test_recovery_keeps_only_adjacent_whitespace_and_ignores_unselected_text():
    source = "序\n\n信号\n未选\n结尾"
    blocks = [
        NarrationBlock(
            id=f"n{i}",
            text="修订" if i == 1 else text,
            source_refs=[
                SourceRef(
                    segment=f"s{i}",
                    char_start=source.index(text),
                    char_end=source.index(text) + len(text),
                    match="derived" if i == 1 else "exact",
                )
            ],
        )
        for i, text in enumerate(("序", "信号", "结尾"))
    ]
    anchor_verbatim(blocks, source, 0)
    assert blocks[1].text == "修订"
    assert "".join(reconstruct_verbatim_text(b.model_dump()) for b in blocks) == "序\n\n信号结尾"
    assert reconstruct_verbatim_text({"text": "旧版"}) == "旧版"


def test_studio_default_stage_condensed_and_zero_llm_track_switch(tmp_path: Path) -> None:
    ws_root = tmp_path / "workspaces"
    svc = StudioService(ws_root, settings_path=tmp_path / "settings.json")
    summary = svc.import_project(
        ImportProjectRequest(title="双轨切换测试", text_content=SAMPLE_DIALOGUE_HEAVY_NOVEL)
    )
    pid = summary["project_id"]
    assert summary["adaptation_mode"] == "stage_condensed"

    ws = init_workspace(
        ws_root / f"{pid}.n2s" / "source" / "pasted_novel.txt",
        tmp_path / "direct_ws.n2s",
    )
    assert ws.adaptation_mode == "stage_condensed"

    # 离线构建故事包后，在工坊切换 adaptation_mode 为 faithful 应秒级重装 S8，零 LLM 调用
    job = svc.submit_job(pid, JobSubmitRequest(kind="full_build", offline=True))
    done = svc.jobs.wait(job.job_id, timeout=15.0)
    assert done is not None and done.status == "succeeded"
    pack_dir = Path(svc.get_project(pid)["pack_dir"])
    pkg_condensed = load_package(pack_dir)
    assert pkg_condensed.manifest.extensions.get("n2s.adaptation_mode") == "stage_condensed"
    ws_dir = ws_root / f"{pid}.n2s"
    old = {path: path.read_bytes() for path in (ws_dir / "artifacts").glob("*.raw.json")}
    old[ws_dir / "overrides.json"] = (ws_dir / "overrides.json").read_bytes()
    assert (
        svc.update_work(pid, {"adaptation_mode": "stage_brief"})["adaptation_mode"] == "stage_brief"
    )
    assert load_package(pack_dir).manifest.extensions["n2s.adaptation_mode"] == "stage_brief"

    updated = svc.update_project_meta(pid, {"adaptation_mode": "faithful"})
    assert updated["adaptation_mode"] == "faithful"
    pkg_faithful = load_package(pack_dir)
    assert pkg_faithful.manifest.extensions.get("n2s.adaptation_mode") == "faithful"

    # 再次切回 stage_condensed
    updated_back = svc.update_project_meta(pid, {"adaptation_mode": "stage_condensed"})
    assert updated_back["adaptation_mode"] == "stage_condensed"
    assert (
        load_package(pack_dir).manifest.extensions.get("n2s.adaptation_mode") == "stage_condensed"
    )
    assert old and all(path.read_bytes() == data for path, data in old.items())
    svc.jobs.shutdown()


def test_cli_reading_mode_applies_to_pack_without_mutating_workspace(tmp_path):
    runner = CliRunner()
    text = tmp_path / "input.txt"
    text.write_text("秋水与长天相接。\n顾笙说：“快看。”", encoding="utf8")
    ws = tmp_path / "demo.n2s"
    out = tmp_path / "play.storypack"
    for command, target in (("init", ws), ("import", out)):
        args = [command, str(text), "-o", str(target), "--adaptation-mode"]
        assert runner.invoke(app, [*args, "invalid"]).exit_code == 2
        assert not target.exists()
        result = runner.invoke(app, [*args, "stage_brief"])
        assert result.exit_code == 0, result.output
    assert load_package(out).manifest.extensions["n2s.adaptation_mode"] == "stage_brief"
    saved = (ws / "n2s.toml").read_bytes()
    assert b"stage_brief" in saved
    args = ["build", str(ws), "-o", str(out), "--offline", "--adaptation-mode", "faithful"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert load_package(out).manifest.extensions["n2s.adaptation_mode"] == "faithful"
    assert (ws / "n2s.toml").read_bytes() == saved
