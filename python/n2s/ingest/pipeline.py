"""`ingest` 总入口（设计文档 6.3 节）。

把编码识别、规范化、段落切分、章节识别、引号片段切分、说话线索抽取和长叙述分句
串成一条确定性流水线。不可恢复的错误统一抛出 ``IngestError``。
"""

from collections.abc import Iterable
from pathlib import Path

from n2s.core.models_internal import Issue, Sentence, SourceDocument
from n2s.ingest.chapters import split_chapters
from n2s.ingest.config import IngestConfig
from n2s.ingest.cues import extract_attribution_cues
from n2s.ingest.documents import DOCUMENT_SUFFIXES, HTML_SUFFIXES, archive_text, html_text
from n2s.ingest.encoding import detect_encoding
from n2s.ingest.normalize import normalize
from n2s.ingest.paragraphs import split_paragraphs
from n2s.ingest.segments import SEGMENTER_VERSION, split_segments
from n2s.ingest.sentences import split_sentences

MIN_ENCODING_CONFIDENCE = 0.8


class IngestError(Exception):
    """接入无法继续时抛出，``code`` 为稳定的错误码，CLI 据此给出提示。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def decode(raw: bytes, encoding: str = "auto") -> tuple[str, str]:
    """解码原始字节，返回 ``(文本, 实际使用的编码)``。

    ``encoding="auto"`` 时自动识别，置信度低于 0.8 视为失败，要求用户显式指定。
    """
    if encoding != "auto":
        try:
            return raw.decode(encoding), encoding
        except (LookupError, UnicodeDecodeError) as error:
            raise IngestError(
                "ING_DECODE_FAILED", f"cannot decode as {encoding}: {error}"
            ) from error

    guess = detect_encoding(raw)
    if guess is None or guess.confidence < MIN_ENCODING_CONFIDENCE:
        raise IngestError(
            "ING_ENCODING_UNCERTAIN",
            "cannot detect the text encoding reliably; specify it with --encoding",
        )
    return raw.decode(guess.encoding), guess.encoding


def ingest_text(
    text: str,
    cfg: IngestConfig | None = None,
    *,
    source_name: str = "<memory>",
    encoding: str = "utf-8",
    known_names: Iterable[str] = (),
) -> SourceDocument:
    """对已解码的文本执行全部结构化步骤。"""
    cfg = cfg or IngestConfig()
    normalized = normalize(text)
    if not normalized.text:
        raise IngestError("ING_EMPTY", "the source text is empty")

    issues: list[Issue] = []
    if len(normalized.text) > cfg.max_chars:
        if not cfg.allow_long:
            raise IngestError(
                "ING_TOO_LONG",
                f"text has {len(normalized.text)} characters, more than {cfg.max_chars}; "
                "use --allow-long to continue without quality guarantees",
            )
        issues.append(
            Issue(
                level="warning",
                code="ING_TOO_LONG",
                message=f"text exceeds {cfg.max_chars} characters; quality is not guaranteed",
            )
        )

    paragraphs = split_paragraphs(normalized.text)
    chapters = split_chapters(paragraphs, cfg.chapters)
    segments, segment_issues = split_segments(paragraphs, cfg.quotes)
    issues.extend(segment_issues)
    extract_attribution_cues(segments, cfg.cues, known_names=known_names)

    for segment in segments:
        if segment.kind == "narration":
            segment.sentences = [
                Sentence(
                    char_start=segment.char_start + start,
                    char_end=segment.char_start + end,
                    text=segment.text[start:end],
                )
                for start, end in split_sentences(segment.text, cfg.sentence_max_chars)
            ]

    return SourceDocument(
        source_name=source_name,
        encoding=encoding,
        normalizer_version=normalized.normalizer_version,
        segmenter_version=SEGMENTER_VERSION,
        normalized_sha256=normalized.sha256,
        char_count=len(normalized.text),
        text=normalized.text,
        offset_map=normalized.offset_map,
        chapters=chapters,
        paragraphs=paragraphs,
        segments=segments,
        issues=issues,
    )


def read_source(path: Path, encoding: str) -> tuple[str, str]:
    """文档的原文偏移以提取出的 UTF-8 正文为准。"""
    suffix = path.suffix.lower()
    if suffix not in DOCUMENT_SUFFIXES:
        raw = path.read_bytes()
        if not raw.strip():
            raise IngestError("ING_EMPTY", f"{path} is empty")
        return decode(raw, encoding)
    try:
        if suffix in HTML_SUFFIXES:
            text = html_text(decode(path.read_bytes(), encoding)[0])
        else:
            text = archive_text(path)
    except ValueError as error:
        raise IngestError("ING_INVALID_DOCUMENT", str(error)) from error
    if not text.strip():
        raise IngestError("ING_EMPTY", "未找到可导入的正文，请检查文件是否只有图片。")
    return text, "utf-8"


def ingest(
    path: Path,
    cfg: IngestConfig | None = None,
    *,
    known_names: Iterable[str] = (),
) -> SourceDocument:
    """读取小说文件并结构化。

    Markdown 不做额外解析：``#`` 标题由默认章节规则识别，其余标记原样保留。
    """
    cfg = cfg or IngestConfig()
    text, encoding = read_source(path, cfg.encoding)
    return ingest_text(text, cfg, source_name=path.name, encoding=encoding, known_names=known_names)
