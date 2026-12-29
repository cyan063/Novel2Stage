"""Foley must belong to the current line, even on a window or replay boundary."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.models_internal import (
    EntityTable,
    SceneAnnotationsDocument,
    ScenePlan,
    ScenePlanDocument,
    SegmentAnnotation,
)
from n2s.core.vocab import load_vocab
from n2s.ingest import ingest_text
from n2s.llm import ContextOverflow, LLMClient, LLMTransportError
from n2s.pipeline import build_workspace, init_workspace, runner
from n2s.stages.ai.direction_sfx import pace_foley
from n2s.stages.ai.s6_direction import LLMDirectionResponse, direct_scenes
from n2s.stages.det.s8_assemble import assemble_package


def _plans(doc, timeline="present", split=False):
    return ScenePlanDocument(
        scenes=[
            ScenePlan(
                scene_key=p.id,
                chapter_id=p.chapter_id,
                start_paragraph=p.id,
                end_paragraph=p.id if split else doc.paragraphs[-1].id,
                title="回声",
                timeline=timeline,
                continuity="continuous",
            )
            for p in (doc.paragraphs if split else doc.paragraphs[:1])
        ]
    )


def _reply(*sounds):
    return SimpleNamespace(value=LLMDirectionResponse(sfx=list(sounds)))


def _director(*replies):
    llm = Mock(spec=LLMClient)
    llm.complete_structured.side_effect = replies
    return llm


def test_model_evidence_selects_unfamiliar_source_phrase_and_s8_keeps_the_line(tmp_path):
    doc = ingest_text("接收端沉寂了很久。指示灯泛蓝。短促的双音从耳机里迸出。屏幕有了亮光。")
    seg = doc.segments[0]
    plans = _plans(doc)
    annotations = SceneAnnotationsDocument()
    cue = {"at_segment": seg.id, "tag": "notification", "evidence_text": "双音从耳机里迸出"}
    llm = _director(
        _reply(
            {**cue, "at_sentence": 0},
            {**cue, "at_segment": "foreign"},
            {**cue, "evidence_text": "原文不存在的证据"},
            {**cue, "evidence_text": "。"},
            cue,
        )
    )
    issues = []
    out = direct_scenes(doc, EntityTable(), plans, annotations, llm=llm, issues=issues)
    assert [(s.at_sentence, s.tag) for s in out.scenes[0].sfx] == [(2, "notification")]
    assert sum(i.code == "S6_SFX_ANCHOR" for i in issues) == 4
    assert llm.complete_structured.call_count == 1
    pkg = assemble_package(doc, EntityTable(), plans, annotations, tmp_path, direction_doc=out)
    blocks = next(iter(pkg.scenes.values())).blocks
    i = next(i for i, b in enumerate(blocks) if getattr(b, "command", "") == "sfx")
    assert blocks[i].asset == "sfx.notification"
    assert blocks[i + 1].source_refs[0].char_start == seg.sentences[2].char_start


def test_empty_window_owns_its_silence_and_failure_only_retains_its_own_candidates():
    doc = ingest_text("她放下了茶盏。\n对岸响起了掌声。")
    first, second = doc.segments
    fallback = direct_scenes(doc, EntityTable(), _plans(doc), SceneAnnotationsDocument())
    assert [(s.at_segment, s.tag) for s in fallback.scenes[0].sfx] == [(first.id, "cup_place")]
    llm = _director(ContextOverflow("split"), _reply(), LLMTransportError("offline"))
    issues = []
    scene = direct_scenes(
        doc, EntityTable(), _plans(doc), SceneAnnotationsDocument(), llm=llm, issues=issues
    ).scenes[0]
    assert [(s.at_segment, s.tag) for s in scene.sfx] == [(second.id, "applause")]
    assert [i.code for i in issues] == ["S6_LLM_FALLBACK"]
    assert llm.complete_structured.call_count == 3
    silent = direct_scenes(
        doc, EntityTable(), _plans(doc), SceneAnnotationsDocument(), llm=_director(_reply())
    )
    assert not silent.scenes[0].sfx


@pytest.mark.parametrize(
    "prose, tag",
    [
        ("鼓声停了。守将拔刀。箭矢离弦。城下金铁交鸣。", "sword_draw"),
        ("电话铃响了。她关上了窗。院里传来脚步声。", "phone_ring"),
        ("路口有点堵。她按响了门铃。有人推开院门。", "doorbell"),
        ("指挥舱里响起消息提示音。键盘声不断。远处的燃料罐轰然爆炸。", "notification"),
    ],
)
def test_adjacent_automatic_foley_across_genres(prose, tag):
    doc = ingest_text(prose)
    out = direct_scenes(doc, EntityTable(), _plans(doc), SceneAnnotationsDocument())
    assert [s.tag for s in out.scenes[0].sfx] == [tag]


@pytest.mark.parametrize(
    "timeline,annotation",
    [
        ("imagined", {}),
        ("flashback", {}),
        ("present", {"block_type": "thought"}),
        ("present", {"block_type": "dialogue"}),
        ("present", {"evidence": "quoted_mention"}),
        ("present", {"speaker_basis": "remembered_speech"}),
        ("present", {"speaker_basis": "written_citation"}),
        ("present", {"presentation": "condensed"}),
        ("present", {"edited_text": "四下安静。"}),
    ],
)
def test_nonliteral_or_replaced_text_never_sounds_even_with_a_literal_match(timeline, annotation):
    doc = ingest_text("枪声响起。")
    seg = doc.segments[0]
    cues = _reply({"at_segment": seg.id, "tag": "gunshot", "evidence_text": "枪声响起"})
    ann = SceneAnnotationsDocument(annotations=[SegmentAnnotation(segment_id=seg.id, **annotation)])
    for llm in (None, _director(cues)):
        scene = direct_scenes(doc, EntityTable(), _plans(doc, timeline), ann, llm=llm).scenes[0]
        assert not scene.sfx


@pytest.mark.parametrize("evidence", [None, "叩门"])
def test_ambiguous_segment_never_guesses_first_or_last_sentence(evidence):
    doc = ingest_text("没有人回应。少年叩门。又过了许久。他再次叩门。")
    cue = {"at_segment": doc.segments[0].id, "tag": "door_knock", "evidence_text": evidence}
    for extra, expected in [({}, []), ({"at_sentence": 3}, [3])]:
        scene = direct_scenes(
            doc,
            EntityTable(),
            _plans(doc),
            SceneAnnotationsDocument(),
            llm=_director(_reply({**cue, **extra})),
        ).scenes[0]
        assert [s.at_sentence for s in scene.sfx] == expected


def test_fallback_respects_scope_without_vetoing_model_evidence():
    doc = ingest_text(
        "他心想，拉开车门就能离开。他还记得，那天玻璃碎了。听说掌声响起。"
        "她暗自思忖，翻开书便能找到答案。\n“把钱扔下。”\n窗外传来一声惊雷。"
    )
    out = direct_scenes(doc, EntityTable(), _plans(doc), SceneAnnotationsDocument())
    assert [(s.at_segment, s.tag) for s in out.scenes[0].sfx] == [(doc.segments[-1].id, "thunder")]
    doc = ingest_text("他还记得号码，此刻对讲机嘟地响了一下。")
    seg = doc.segments[0]
    ann = SceneAnnotationsDocument(
        annotations=[SegmentAnnotation(segment_id=seg.id, evidence="llm", presence="offscreen")]
    )
    reply = _reply({"at_segment": seg.id, "tag": "notification", "evidence_text": "嘟地响了"})
    out = direct_scenes(doc, EntityTable(), _plans(doc), ann, llm=_director(reply))
    assert [s.tag for s in out.scenes[0].sfx] == ["notification"]


def test_density_is_in_reading_order_across_windows_and_scene_boundaries():
    doc = ingest_text("\n".join(f"第{i}道信号从远处传来。" for i in range(14)))
    cues = [
        {"at_segment": s.id, "tag": ("wind", "rain", "splash")[i % 3], "evidence_text": "信号"}
        for i, s in enumerate(doc.segments)
    ]
    cuts = [ContextOverflow("split"), _reply(*reversed(cues[:7])), _reply(*reversed(cues[7:]))]
    ann = SceneAnnotationsDocument()
    for split, replies in [(False, cuts), (True, [_reply(cue) for cue in cues])]:
        plans = _plans(doc, split=split)
        out = direct_scenes(doc, EntityTable(), plans, ann, llm=_director(*replies))
        pace_foley(doc, plans.scenes, ann, out, load_vocab())
        assert [s.at_segment for d in out.scenes for s in d.sfx] == [
            doc.segments[i].id for i in (0, 4, 10)
        ]


@pytest.mark.parametrize(
    "prose,first,second",
    [
        ("她搁下茶盏，指了指“上”和“下”两个字，随即合上书。", "cup_place", None),
        (
            "她搁下茶盏，指了指“上”和“下”两个字。众人默读。片刻过去。她合上书。",
            "cup_place",
            "book_close",
        ),
        ("他按下快门（曝光。显影。定格。掌声响起）。", "camera_flash", None),
        ("演示开始了（曝光。显影。定格。掌声响起）。", None, "applause"),
        ("她指了指“上”和“下”两个字，随即合上书。", None, "book_close"),
        (
            "他按下快门（曝光。显影。定格）。银幕亮了。字幕落下。掌声响起。",
            "camera_flash",
            "applause",
        ),
    ],
)
def test_foley_counts_a_continuous_reading_page_once(tmp_path, prose, first, second):
    doc = ingest_text(prose)
    plans = _plans(doc)
    annotations = SceneAnnotationsDocument(
        annotations=[
            SegmentAnnotation(segment_id=s.id, evidence="quoted_mention")
            for s in doc.segments
            if s.kind == "quote"
        ]
    )
    out = direct_scenes(doc, EntityTable(), plans, annotations)
    expected = [t for t in (first, second) if t]
    assert [s.tag for s in out.scenes[0].sfx] == expected
    pkg = assemble_package(doc, EntityTable(), plans, annotations, tmp_path, direction_doc=out)
    blocks = next(iter(pkg.scenes.values())).blocks
    cues = [b for b in blocks if getattr(b, "command", "") == "sfx"]
    assert [b.asset for b in cues] == [f"sfx.{t}" for t in expected]
    joined = [b.extensions.get("n2s.direction", {}).get("sentence_join", {}) for b in blocks]
    during_page = [c.id for c in cues for seam in joined if c.id in seam.get("commands", [])]
    assert during_page == ([] if first else [cues[0].id])


def test_quick_semantic_replay_mutes_thought_without_mutating_cached_direction(tmp_path):
    source = tmp_path / "signal.txt"
    source.write_text("钟楼下传来脚步声。", encoding="utf-8")
    ws = init_workspace(source, tmp_path / "signal.n2s")
    original, report = build_workspace(ws)
    assert report.ok and any(a.kind == "sfx" for a in original.assets)
    raw = ws.artifacts_dir / "60_direction.raw.json"
    cached = raw.read_bytes()
    change = {
        "id": "inner",
        "op": "set_block_type",
        "anchor": {"segment": "p_000001.s01"},
        "value": "thought",
    }
    with patch.object(runner, "direct_scenes", side_effect=AssertionError):
        for entries in ([change], []):
            atomic_write_json(ws.overrides_path, {"entries": entries})
            pkg, report = build_workspace(ws, from_stage="s4", replay_semantics=True)
            assert report.ok and raw.read_bytes() == cached
            assert any(a.kind == "sfx" for a in pkg.assets) == (not entries)
