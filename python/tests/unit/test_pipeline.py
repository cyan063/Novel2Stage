import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from typer.testing import CliRunner

from n2s.cli.main import app
from n2s.ingest import IngestError, ingest, ingest_text
from n2s.ingest.config import IngestConfig

TEXT = "\ufeff第一章\r\n\r\n　　他说：“很长的叙述后面，还有一句。”\r\n天黑了。我们走吧。\r\n"


@pytest.mark.parametrize("work", ["guxiang", "kongyiji", "zhufu"])
def test_ingest_keeps_published_gold_offsets_and_ids(work):
    folder = Path(__file__).resolve().parents[3] / "eval/gold" / work
    original = json.loads((folder / "00_source.json").read_bytes())
    gold = json.loads((folder / "gold.json").read_bytes())
    doc = ingest(folder / "source.txt")
    assert doc.normalized_sha256 == gold["normalized_sha256"] == original["normalized_sha256"]
    assert [s.id for s in doc.segments] == [s["segment_id"] for s in gold["segments"]]
    fields = "id paragraph_id kind quote_style char_start char_end text continues_from".split()
    for seg, old in zip(doc.segments, original["segments"], strict=True):
        assert {k: getattr(seg, k) for k in fields} == {k: old.get(k) for k in fields}


def test_ingest_text_builds_full_document() -> None:
    document = ingest_text(TEXT, IngestConfig(sentence_max_chars=4))
    assert document.text == "第一章\n\n他说：“很长的叙述后面，还有一句。”\n天黑了。我们走吧。"
    assert [p.id for p in document.paragraphs] == ["p_000001", "p_000002", "p_000003"]
    assert document.chapters[0].title == "第一章"
    quote = next(segment for segment in document.segments if segment.kind == "quote")
    assert quote.attribution_cues[0].mention_text == "他"
    assert quote.sentences == []
    last = document.segments[-1]
    assert [sentence.text for sentence in last.sentences] == ["天黑了。", "我们走", "吧。"]
    for segment in document.segments:
        for sentence in segment.sentences:
            assert document.text[sentence.char_start : sentence.char_end] == sentence.text


def test_empty_text_is_rejected() -> None:
    with pytest.raises(IngestError) as error:
        ingest_text(" \n\u3000\n")
    assert error.value.code == "ING_EMPTY"


def test_long_text_needs_opt_in() -> None:
    with pytest.raises(IngestError) as error:
        ingest_text("甲" * 11, IngestConfig(max_chars=10))
    assert error.value.code == "ING_TOO_LONG"
    document = ingest_text("甲" * 11, IngestConfig(max_chars=10, allow_long=True))
    assert [issue.code for issue in document.issues] == ["ING_TOO_LONG"]


def test_ingest_file_with_explicit_and_auto_encoding(tmp_path) -> None:
    path = tmp_path / "story.txt"
    path.write_bytes(("他说：“你好。”\n" * 5).encode("gb18030"))
    assert ingest(path, IngestConfig(encoding="gb18030")).encoding == "gb18030"
    assert ingest(path).encoding == "gb18030"


def test_wrong_explicit_encoding(tmp_path) -> None:
    path = tmp_path / "story.txt"
    path.write_bytes("你好".encode("gb18030"))
    with pytest.raises(IngestError) as error:
        ingest(path, IngestConfig(encoding="utf-8"))
    assert error.value.code == "ING_DECODE_FAILED"


def test_html_and_docx_keep_headings_and_inline_text(tmp_path) -> None:
    html = tmp_path / "story.HTML"
    html.write_bytes(
        "<head><title>书名</title></head><nav>目录</nav><h2>渡口</h2>"
        "<p>他<b>说</b>：&ldquo;走吧。&rdquo;<br>天亮了。</p>"
        "<script>skip()</script><style>p{}</style>".encode("gb18030")
    )
    docx = tmp_path / "story.docx"
    with ZipFile(docx, "w") as book:
        book.writestr(
            "word/document.xml",
            '<w:document xmlns:w="urn:word"><w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/>'
            "</w:pPr><w:r><w:t>渡口</w:t></w:r></w:p><w:p><w:r><w:t>他说</w:t></w:r>"
            "<w:r><w:t>：“走吧。”</w:t><w:br/><w:t>天亮了。</w:t></w:r></w:p></w:body></w:document>",
        )
    for source in (html, docx):
        doc = ingest(source)
        assert [c.title for c in doc.chapters] == ["渡口"]
        assert [p.text for p in doc.paragraphs] == ["# 渡口", "他说：“走吧。”", "天亮了。"]


def test_epub3_navigation_supplies_titles_without_importing_links(tmp_path) -> None:
    source = tmp_path / "novel.epub"
    with ZipFile(source, "w") as book:
        book.writestr(
            "META-INF/container.xml", '<container><rootfile full-path="book.opf"/></container>'
        )
        book.writestr(
            "book.opf",
            '<package><manifest><item id="nav" properties="nav" href="menu/nav.xhtml"/>'
            '<item id="c" href="story.xhtml"/></manifest><spine><itemref idref="nav"/>'
            '<itemref idref="c"/></spine></package>',
        )
        book.writestr(
            "menu/nav.xhtml",
            '<html xmlns:epub="http://www.idpf.org/2007/ops"><nav epub:type="toc">'
            '<a href="../story.xhtml#s"><span>初遇</span></a></nav></html>',
        )
        book.writestr("story.xhtml", "<p>雨停了。</p>")
    assert ingest(source).text == "# 初遇\n\n雨停了。"


def test_document_size_limit_and_invalid_file(tmp_path, monkeypatch) -> None:
    from n2s.ingest import documents

    path = tmp_path / "story.docx"
    path.write_bytes(b"bad archive")
    with pytest.raises(IngestError, match="DOCX"):
        ingest(path)
    with ZipFile(path, "w") as book:
        book.writestr("word/document.xml", "<document/>")
    with pytest.raises(IngestError, match="正文"):
        ingest(path)
    monkeypatch.setattr(documents, "_MAX_DOCUMENT_BYTES", 8)
    with pytest.raises(IngestError, match="分卷"):
        ingest(path)


def test_cli_ingest_writes_json(tmp_path) -> None:
    source = tmp_path / "story.md"
    source.write_text("# 第一章\n\n“好。”他说。\n", encoding="utf-8")
    output = tmp_path / "out" / "00_source.json"
    result = CliRunner().invoke(app, ["ingest", str(source), "-o", str(output)])
    assert result.exit_code == 0, result.output
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["chapters"][0]["title"] == "第一章"
    assert data["segments"][1]["attribution_cues"][0]["mention_text"] == "他"


def test_cli_reports_ingest_errors(tmp_path) -> None:
    source = tmp_path / "empty.txt"
    source.write_text("   \n", encoding="utf-8")
    result = CliRunner().invoke(app, ["ingest", str(source)])
    assert result.exit_code == 2
    assert "ING_EMPTY" in result.output


def test_workspace_vocab_extension_mod_overrides_d_and_prompts_overlay(tmp_path) -> None:
    import json

    from n2s.llm.prompts import load_prompt
    from n2s.pipeline.runner import build_workspace, init_workspace, load_workspace

    src = tmp_path / "wuxia.txt"
    src.write_text(
        "赵活对夏侯兰说：“师父！”\n夏侯兰点头道：“好。”\n",
        encoding="utf-8",
    )
    ws_dir = tmp_path / "wuxia.n2s"
    init_workspace(src, ws_dir, title="武侠测试")

    # 1. 写入工程级 vocab.json 扩展自定义表情与动作
    (ws_dir / "vocab.json").write_text(
        json.dumps({"expressions": ["smirk"], "actions": ["draw_sword"]}, ensure_ascii=False),
        encoding="utf-8",
    )

    # 2. 在 overrides.d/ 下放置 Mod 补丁包（使用自定义表情 smirk 与动作 draw_sword）
    mod_dir = ws_dir / "overrides.d"
    mod_dir.mkdir(parents=True, exist_ok=True)
    (mod_dir / "01_wuxia_mod.json").write_text(
        json.dumps(
            {
                "overrides_version": 1,
                "entries": [
                    {
                        "id": "mod_001",
                        "op": "set_block_field",
                        "anchor": {"segment": "p_000001.s02"},
                        "field": "expression",
                        "value": "smirk",
                    },
                    {
                        "id": "mod_002",
                        "op": "set_block_field",
                        "anchor": {"segment": "p_000001.s02"},
                        "field": "action",
                        "value": "draw_sword",
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # 3. 工程级 prompts/ 覆盖测试
    custom_p_dir = ws_dir / "prompts" / "s1_entities" / "v1"
    custom_p_dir.mkdir(parents=True, exist_ok=True)
    (custom_p_dir / "system.md").write_text("自定义武侠实体抽取器", encoding="utf-8")
    (custom_p_dir / "user.md.j2").write_text("<source>{{ text }}</source>", encoding="utf-8")

    ws = load_workspace(ws_dir)
    pkg, report = build_workspace(ws, force=True)
    assert pkg is not None and report is not None
    assert report.ok is True, report.issues

    rendered = load_prompt("s1_entities", "v1", prompts_dir=ws_dir / "prompts", text="测试")
    assert rendered.system == "自定义武侠实体抽取器"
