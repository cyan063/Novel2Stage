"""Project layout, manuscript and workspace configuration."""

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from n2s.core.ids import sha256_text
from n2s.core.io import atomic_write_json, atomic_write_text, dump_canonical_json
from n2s.core.models import OverridesFile
from n2s.core.models_internal import SourceDocument
from n2s.core.sentences import sentence_spans
from n2s.core.stage_adaptation import AdaptationMode, normalize_adaptation_mode
from n2s.ingest import ingest
from n2s.ingest.config import ChapterConfig, IngestConfig
from n2s.ingest.documents import DOCUMENT_SUFFIXES
from n2s.ingest.normalize import NORMALIZER_VERSION
from n2s.ingest.pipeline import read_source
from n2s.ingest.segments import SEGMENTER_VERSION
from n2s.pipeline.chapter_cache import chapter_snapshot, raw_chapters

GENERATED_LIBRARY_DIRNAME = "generated"
"""工程内的“生成素材库”目录：存在即自动加入 ``library_dirs``，与手工导入的素材同路径解析。"""
CHAPTER_SELECTION_FILE = "chapter_selection.json"
TRIAL_CHARS = 3000
MAX_DEFAULT_PACK_PATH = 180  # Leave room for nested asset paths within the Windows path limit.


def portrait_revision(item: dict[str, Any]) -> str:
    # Old snapshots store plain image digests and implicitly face right.
    digest = item["sha256"]
    return f"{digest}:left" if item.get("portrait_facing") == "left" else digest


def generated_portraits(workspace_dir: Path) -> dict[tuple[str, str, str], dict[str, Any]]:
    """Index only the expressions bound to each character's current outfit master."""
    path = workspace_dir / GENERATED_LIBRARY_DIRNAME / "library.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for a in manifest.get("assets", []) if isinstance(manifest, dict) else []:
        if isinstance(a, dict) and a.get("character") and a.get("expression"):
            out[(str(a["character"]), str(a.get("variant") or "default"), str(a["expression"]))] = a
    return {
        key: item
        for key, item in out.items()
        if key[2] == "neutral"
        or (
            item.get("reference_sha256")
            and item["reference_sha256"] == out.get((*key[:2], "neutral"), {}).get("sha256")
        )
    }


def workspace_path(path: Path) -> Path:
    """Reserve room for nested chapter, candidate and package files on Windows."""
    if os.name != "nt":
        return path
    absolute = os.path.abspath(path)
    if len(absolute) < 125 or absolute.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


@dataclass
class Workspace:
    """工程目录（``<name>.n2s/``）路径视图。"""

    root: Path
    source_file: Path
    title: str
    license_spdx: str = "LicenseRef-Private"
    encoding: str = "auto"
    library_dirs: list[Path] | None = None
    resolver_chain: list[str] | None = None
    min_score: float = 0.5
    pin: bool = True
    stages_config: dict[str, dict[str, Any]] | None = None
    extra_vocab: dict[str, Any] | None = None
    ingest_config: dict[str, Any] | None = None
    scratch: Path | None = None
    bundled_music: bool = True
    adaptation_mode: AdaptationMode = "stage_condensed"

    @property
    def artifacts_dir(self) -> Path:
        return (self.scratch or self.root) / "artifacts"

    @property
    def cache_dir(self) -> Path:
        return self.root / "cache"

    @property
    def runs_dir(self) -> Path:
        return (self.scratch or self.root) / "runs"

    @property
    def build_dir(self) -> Path:
        return (self.scratch or self.root) / "build"

    @property
    def overrides_path(self) -> Path:
        return (self.scratch or self.root) / "overrides.json"

    @property
    def default_pack_dir(self) -> Path:
        name = f"{self.source_file.stem}.storypack"
        build_root = self.root / "build"
        existing = build_root / name
        short_pack = build_root / "story.storypack"
        prefer_short = (short_pack / "manifest.json").is_file() or (
            len(str(existing.absolute())) > MAX_DEFAULT_PACK_PATH
        )
        if prefer_short and not (existing / "manifest.json").is_file():
            name = "story.storypack"
        return self.build_dir / name

    def chapter_preview_dir(self, chapter_ids: list[str]) -> Path:
        return self.build_dir / "previews" / f"{_chapter_scope_key(chapter_ids)}.storypack"

    def chapter_preview_artifacts(self, chapter_ids: list[str]) -> Path:
        return self.artifacts_dir / "previews" / _chapter_scope_key(chapter_ids)

    def chapter_selection(self) -> dict[str, Any]:
        path = self.artifacts_dir / CHAPTER_SELECTION_FILE
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _chapter_scope_key(chapter_ids: list[str]) -> str:
    return sha256_text(dump_canonical_json(sorted(set(chapter_ids))))[:16]


def copy_manuscript(source: Path, target: Path, encoding: str) -> tuple[Path, str]:
    # 重新分章会编辑原文副本，因此文档在入库时只转一次文本。
    if source.suffix.lower() in DOCUMENT_SUFFIXES:
        text, encoding = read_source(source, encoding)
        target = target.with_suffix(".txt")
        atomic_write_text(target, text)
    elif source.resolve() != target.resolve():
        shutil.copy2(source, target)
    return target, encoding


def init_workspace(
    source: Path,
    out_dir: Path | None = None,
    *,
    title: str | None = None,
    license_spdx: str = "LicenseRef-Private",
    encoding: str = "auto",
    library_dirs: list[Path] | None = None,
    adaptation_mode: AdaptationMode = "stage_condensed",
) -> Workspace:
    """创建 ``<name>.n2s/`` 工程目录，复制原文，写出 ``n2s.toml`` 与空的 ``overrides.json``。"""
    if not source.is_file():
        raise FileNotFoundError(f"Source file not found: {source}")
    ws_root = workspace_path(out_dir or Path(f"{source.stem}.n2s"))
    src_dir = ws_root / "source"
    src_dir.mkdir(parents=True, exist_ok=True)
    (ws_root / "artifacts").mkdir(parents=True, exist_ok=True)
    (ws_root / "cache").mkdir(parents=True, exist_ok=True)
    (ws_root / "runs").mkdir(parents=True, exist_ok=True)
    (ws_root / "build").mkdir(parents=True, exist_ok=True)

    copied_source, encoding = copy_manuscript(source, src_dir / source.name, encoding)

    resolved_lib_dirs = [Path(d).resolve() for d in (library_dirs or [])]
    work_title = title or source.stem
    eff_adaptation = normalize_adaptation_mode(adaptation_mode)
    toml_path = ws_root / "n2s.toml"
    new_project = not toml_path.exists()
    if new_project:
        lib_list_str = json.dumps([d.as_posix() for d in resolved_lib_dirs], ensure_ascii=False)
        toml_content = (
            f"[project]\n"
            f'title = "{work_title}"\n'
            f'source = "source/{copied_source.name}"\n'
            f'license_spdx = "{license_spdx}"\n'
            f'encoding = "{encoding}"\n'
            f'adaptation_mode = "{eff_adaptation}"\n\n'
            f"[privacy]\n"
            f"allow_remote = false\n\n"
            f"[ingest]\n"
            f"chapter_rules = 2\n\n"
            f"[assets]\n"
            f'chain = ["local_library", "placeholder"]\n'
            f"library_dirs = {lib_list_str}\n"
            f"min_score = 0.5\n"
            f"pin = true\n"
        )
        toml_path.write_text(toml_content, encoding="utf-8", newline="\n")

    overrides_path = ws_root / "overrides.json"
    if not overrides_path.exists():
        atomic_write_json(overrides_path, OverridesFile())

    return Workspace(
        root=ws_root,
        source_file=copied_source,
        title=work_title,
        license_spdx=license_spdx,
        encoding=encoding,
        library_dirs=resolved_lib_dirs,
        adaptation_mode=eff_adaptation,
        ingest_config={"chapter_rules": 2}
        if new_project
        else load_workspace(ws_root).ingest_config,
    )


def trial_excerpt(document: SourceDocument, chapter_index: int) -> str:
    if not 0 <= chapter_index < len(document.chapters):
        raise ValueError("请选择有效的试玩起始章")
    chapter = document.chapters[chapter_index]
    continued = {s.continues_from for s in document.segments if s.continues_from}
    open_ends = {s.char_end for s in document.segments if s.id in continued}
    start = end = None
    for paragraph in document.paragraphs:
        if paragraph.chapter_id != chapter.id:
            continue
        if start is None:
            start = paragraph.char_start
        if paragraph.is_heading:
            continue
        if paragraph.char_end <= start + TRIAL_CHARS:
            if paragraph.char_end not in open_ends:
                end = paragraph.char_end
            continue
        if (
            end is None or len(paragraph.text) > TRIAL_CHARS
        ) and paragraph.char_start < start + TRIAL_CHARS:
            # 超长段只取同时落在 S0 切分点和自然句界的前缀，排除强制折行。
            boundaries = {paragraph.char_start + stop for _, stop in sentence_spans(paragraph.text)}
            for segment in document.segments:
                if (
                    segment.paragraph_id == paragraph.id
                    and segment.char_end in boundaries
                    and segment.char_end <= start + TRIAL_CHARS
                    and segment.char_end not in open_ends
                ):
                    end = segment.char_end
        break
    if start is None or end is None:
        raise ValueError("本章开篇 3000 字内没有可完整试玩的段落或切分段，请选择完整生成")
    return document.text[start:end]


def init_quick_trial(ws: Workspace, chapter_index: int, *, parent: Path | None = None) -> Workspace:
    """Read the original only for S0. The returned workspace owns a new source and IDs."""
    source = ws.source_file
    meta_path = ws.root / ".studio_ingest.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("selected_chapter_indices"):
            backup = source.with_name(f".full_{source.name}")
            if (
                not backup.is_file()
                or hashlib.sha256(source.read_bytes()).hexdigest()
                != meta.get("active_source_sha256")
                or hashlib.sha256(backup.read_bytes()).hexdigest() != meta.get("full_source_sha256")
            ):
                raise ValueError("选章后原文已变化，请先重新切分再试玩")
            source = backup
    excerpt = trial_excerpt(ingest(source, _make_ingest_config(ws)), chapter_index)
    root = Path(tempfile.mkdtemp(prefix="trial-", suffix=".n2s", dir=parent))
    manuscript = root / "source" / "trial.txt"
    manuscript.parent.mkdir()
    manuscript.write_text(excerpt, encoding="utf-8", newline="\n")
    return init_workspace(
        manuscript, root, title="快速试玩", encoding="utf-8", adaptation_mode=ws.adaptation_mode
    )


def load_workspace(project_dir: Path) -> Workspace:
    """从已有工程目录读取 ``Workspace`` 元信息。"""
    import tomllib

    project_dir = workspace_path(project_dir)
    toml_path = project_dir / "n2s.toml"
    if toml_path.is_file():
        data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        proj = data.get("project", {})
        assets_cfg = data.get("assets", {})
        raw_ingest = data.get("ingest")
        ingest_cfg_dict = dict(raw_ingest) if isinstance(raw_ingest, dict) else None
        rel_src = proj.get("source", "")
        src_path = project_dir / rel_src if rel_src else next((project_dir / "source").glob("*"))
        raw_libs = assets_cfg.get("library_dirs") or []
        lib_dirs = [
            Path(str(d)) if Path(str(d)).is_absolute() else (project_dir / str(d)) for d in raw_libs
        ]
        generated_lib = project_dir / GENERATED_LIBRARY_DIRNAME
        if generated_lib.is_dir() and generated_lib not in lib_dirs:
            lib_dirs.append(generated_lib)
        raw_stages = data.get("stages")
        stages_cfg = (
            {str(k): dict(v) for k, v in raw_stages.items() if isinstance(v, dict)}
            if isinstance(raw_stages, dict)
            else None
        )
        raw_vocab = data.get("vocab")
        ext_vocab: dict[str, Any] = dict(raw_vocab) if isinstance(raw_vocab, dict) else {}
        vocab_json_path = project_dir / "vocab.json"
        if vocab_json_path.is_file():
            file_voc = json.loads(vocab_json_path.read_text(encoding="utf-8"))
            if isinstance(file_voc, dict):
                for vk, vv in file_voc.items():
                    if isinstance(vv, list) and isinstance(ext_vocab.get(vk), list):
                        ext_vocab[vk] = [*ext_vocab[vk], *vv]
                    else:
                        ext_vocab[vk] = vv
        return Workspace(
            root=project_dir,
            source_file=src_path,
            title=str(proj.get("title") or src_path.stem),
            license_spdx=str(proj.get("license_spdx") or "LicenseRef-Private"),
            encoding=str(proj.get("encoding") or "auto"),
            library_dirs=lib_dirs,
            resolver_chain=list(assets_cfg.get("chain") or ["local_library", "placeholder"]),
            min_score=float(assets_cfg.get("min_score", 0.5)),
            pin=bool(assets_cfg.get("pin", True)),
            bundled_music=bool(assets_cfg.get("bundled_music", True)),
            stages_config=stages_cfg,
            extra_vocab=ext_vocab or None,
            ingest_config=ingest_cfg_dict,
            adaptation_mode=normalize_adaptation_mode(
                str(proj["adaptation_mode"]) if proj.get("adaptation_mode") is not None else None
            ),
        )
    src_candidates = list((project_dir / "source").glob("*"))
    if not src_candidates:
        raise FileNotFoundError(f"No source file found in {project_dir}/source")
    src = src_candidates[0]
    return Workspace(root=project_dir, source_file=src, title=src.stem)


def _source_input(
    ws: Workspace, *, use_full_source: bool = False, replay_key: str | None = None
) -> tuple[Path, str]:
    source = ws.source_file
    if use_full_source:
        source = source.with_name(f".full_{source.name}")
    ingest_settings = dump_canonical_json(ws.ingest_config) if ws.ingest_config else ""
    suffix = f":{ingest_settings}" if ingest_settings else ""
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    inputs = f"{digest}:{ws.encoding}{suffix}"
    # Replay keeps legacy anchors only for identical source bytes and settings.
    if replay_key and replay_key == sha256_text(f"s0:v3:{inputs}"):
        return source, replay_key
    return source, sha256_text(f"s0:v4:{NORMALIZER_VERSION}:{SEGMENTER_VERSION}:{inputs}")


def sync_full_source(ws: Workspace) -> Path:
    """Keep the complete Studio manuscript when the editable TXT is a chapter selection."""
    source = ws.source_file
    backup = source.with_name(f".full_{source.name}")
    if not backup.exists():
        shutil.copy2(source, backup)
        return backup
    active = source.read_bytes()
    full = backup.read_bytes()
    meta_path = ws.root / ".studio_ingest.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    digest = hashlib.sha256(active).hexdigest()
    if active == full or digest == meta.get("active_source_sha256"):
        return backup
    if meta.get("full_source_sha256") and (
        hashlib.sha256(full).hexdigest() != meta["full_source_sha256"]
    ):
        raise ValueError("完整备份与当前原文均有独立修改，请先合并两份原文再续跑")
    cfg = _make_ingest_config(ws)
    old_doc, new_doc = ingest(backup, cfg), ingest(source, cfg)
    old_titles = [c.title for c in old_doc.chapters]
    new_titles = [c.title for c in new_doc.chapters]
    selected = meta.get("selected_chapter_indices") or list(range(len(old_titles)))
    if new_titles[: len(old_titles)] == old_titles or (
        selected == list(range(len(old_titles)))
        and meta.get("active_source_sha256")
        and len(new_titles) >= len(old_titles)
    ):
        payload = active
        selected = list(range(len(new_titles)))
    elif (
        selected
        and all(0 <= i < len(old_titles) for i in selected)
        and new_titles[: len(selected)] == [old_titles[i] for i in selected]
    ):
        old, edited = raw_chapters(full, old_doc), raw_chapters(active, new_doc)
        if any(t in old_titles for t in new_titles[len(selected) :]):
            raise ValueError("追加章节与完整备份的已有章节重名，请核对分章")
        old_hashes = chapter_snapshot(old_doc)["chapter_hashes"]
        new_hashes = chapter_snapshot(new_doc)["chapter_hashes"]
        for j, i in enumerate(selected):
            if old_hashes[old_doc.chapters[i].id] != new_hashes[new_doc.chapters[j].id]:
                old[i] = edited[j]
        tail = edited[len(selected) :]
        selected = [*selected, *range(len(old), len(old) + len(tail))]
        combined = [*old, *tail]
        payload = "".join(
            part if part.endswith(("\r", "\n")) or i == len(combined) - 1 else part + "\n"
            for i, part in enumerate(combined)
        ).encode(old_doc.encoding)
    else:
        if meta.get("active_source_sha256"):
            raise ValueError("当前原文的章节与完整备份无法对齐，请核对分章后再续跑")
        return backup
    with tempfile.NamedTemporaryFile(dir=backup.parent, delete=False) as temp:
        temp.write(payload)
    Path(temp.name).replace(backup)
    if meta_path.exists():
        meta["active_source_sha256"] = digest
        meta["full_source_sha256"] = hashlib.sha256(payload).hexdigest()
        meta["selected_chapter_indices"] = selected
        atomic_write_json(meta_path, meta)
    return backup


def _make_ingest_config(ws: Workspace) -> IngestConfig:
    raw = ws.ingest_config or {}
    enc = str(raw.get("encoding") or ws.encoding or "auto")
    sent_max = int(raw.get("sentence_max_chars", 120))
    return IngestConfig(
        encoding=enc,
        allow_long=True,
        sentence_max_chars=sent_max,
        chapters=ChapterConfig.from_workspace(raw),
    )
