"""Project operations for Studio."""

import hashlib
import json
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from n2s.core.ids import _slug
from n2s.core.io import atomic_write_json, atomic_write_text, compact_path_name
from n2s.core.models import OverridesFile
from n2s.core.models_internal import EntityTable, ScenePlanDocument, SourceDocument
from n2s.core.stage_adaptation import ADAPTATION_MODES
from n2s.ingest import ingest
from n2s.ingest.chapters import split_chapters
from n2s.ingest.config import ChapterConfig, IngestConfig
from n2s.ingest.normalize import NORMALIZER_VERSION, normalize
from n2s.ingest.paragraphs import split_paragraphs
from n2s.ingest.pipeline import read_source
from n2s.ingest.segments import SEGMENTER_VERSION
from n2s.pipeline.cache import _load_stage_cache
from n2s.pipeline.context import load_build_overrides
from n2s.pipeline.runner import (
    Workspace,
    build_workspace,
    load_workspace,
    sync_full_source,
)
from n2s.pipeline.source import SourceArtifact
from n2s.pipeline.workspace import _make_ingest_config, _source_input, copy_manuscript
from n2s.studio.models import (
    ImportProjectRequest,
    JobRecord,
    ReingestRequest,
)
from n2s.studio.operations.project_files import (
    _project_phase,
    _sanitize_filename,
    _sync_toml_adaptation_mode,
    _sync_toml_settings,
)
from n2s.studio.operations.runtime import StudioRuntime
from n2s.studio.progress import describe_phase
from n2s.studio.work import WorkConfig, load_work, patch_work

_MAX_PROJECT_SLUG_LENGTH = 48
_POV_THRESHOLDS = {"auto": None, "first_person": 1, "third_person": 999999}
_SPLIT_KEYS = {
    "chapter_mode",
    "chapter_target_chars",
    "custom_chapter_patterns",
    "sentence_max_chars",
    "encoding",
}


@dataclass
class ProjectService:
    state: StudioRuntime
    apply_preset: Callable

    def _project_dir(self, project_id: str) -> Path:
        if not project_id or "/" in project_id or "\\" in project_id or ".." in project_id:
            raise KeyError(f"Invalid project_id: {project_id!r}")
        cand = (self.state.workspace_root / f"{project_id}.n2s").resolve()
        if cand.parent != self.state.workspace_root or not cand.is_dir():
            raise KeyError(f"Project not found: {project_id!r}")
        return cand

    def library_dirs_for_plan(
        self, ws_dir: Path, current: list[Path], chosen: list[str]
    ) -> list[Path]:
        registry = self.state.libraries
        managed = registry.managed_dirs()
        installed = self.state.libraries_root.resolve()
        manual = []
        for path in current:
            resolved = (ws_dir / path).resolve()
            if resolved not in managed and resolved.parent != installed:
                manual.append(path)
        return [*registry.enabled_dirs(chosen), *manual]

    def workspace_for_build(self, ws_dir: Path) -> Workspace:
        ws = load_workspace(ws_dir)
        # 全局停用或移除不会改写各作品已保存的 TOML。
        chosen = load_work(ws_dir).asset_plan.get("libraries")
        ids = [str(key) for key in chosen] if isinstance(chosen, list) else []
        ws.library_dirs = self.library_dirs_for_plan(ws_dir, ws.library_dirs or [], ids)
        return ws

    def summarize_project(
        self,
        ws_dir: Path,
        *,
        initialize_index: bool = False,
        source_artifact: SourceArtifact | None = None,
    ) -> dict[str, Any]:
        ws = load_workspace(ws_dir)
        project_id = ws_dir.name[:-4] if ws_dir.name.endswith(".n2s") else ws_dir.name
        art = ws.artifacts_dir
        s0_file = art / "00_source.json"
        s2_file = art / "20_entities.json"
        s3_file = art / "30_scenes.json"
        pack_manifest = ws.default_pack_dir / "manifest.json"

        source_stats: dict[str, Any] = {}
        if s0_file.is_file():
            doc = (
                source_artifact.read(s0_file)
                if source_artifact is not None
                else SourceDocument.model_validate_json(s0_file.read_bytes())
            )
            if initialize_index:
                self._chapter_index(ws, imported=doc)
            quotes = sum(1 for seg in doc.segments if seg.kind == "quote")
            source_stats = {
                "char_count": doc.char_count,
                "chapters": len(doc.chapters),
                "paragraphs": len(doc.paragraphs),
                "segments": len(doc.segments),
                "quotes": quotes,
                "chapter_titles": [
                    c.title or f"第{i}章" for i, c in enumerate(doc.chapters[:8], 1)
                ],
                "preview_paragraphs": [p.text[:120] for p in doc.paragraphs[:5]],
            }
        char_count = 0
        if s2_file.is_file():
            ent = EntityTable.model_validate_json(s2_file.read_text(encoding="utf-8"))
            char_count = sum(
                1 for c in ent.characters if c.id not in ("char_unknown", "char_crowd")
            )
        scene_count = 0
        if s3_file.is_file():
            sc = ScenePlanDocument.model_validate_json(s3_file.read_text(encoding="utf-8"))
            scene_count = len(sc.scenes)

        phase = _project_phase(ws)

        work = load_work(ws_dir)
        mtime = ws_dir.stat().st_mtime
        for cand_f in (pack_manifest, s3_file, s2_file, s0_file, ws_dir / "n2s.toml"):
            if cand_f.is_file():
                mtime = max(mtime, cand_f.stat().st_mtime)
        return {
            "project_id": project_id,
            "title": ws.title,
            "workspace_dir": str(ws_dir),
            "pack_dir": str(ws.default_pack_dir),
            "playable": pack_manifest.is_file(),
            "has_cover": (ws_dir / "cover.png").is_file(),
            "phase": phase,
            "updated_at": round(mtime, 2),
            "quality_tier": work.quality_tier or "balanced",
            "adaptation_mode": ws.adaptation_mode,
            "genre_preset": work.genre_preset or "",
            "local_only": bool(work.privacy.local_only),
            "source_stats": source_stats,
            "characters_count": char_count,
            "scenes_count": scene_count,
            **describe_phase(phase, source_stats.get("chapters", 0)),
        }

    def list_projects(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for sub in sorted(self.state.workspace_root.glob("*.n2s")):
            if sub.is_dir():
                try:
                    results.append(self.summarize_project(sub))
                except Exception:
                    continue
        return results

    def get_project(self, project_id: str) -> dict[str, Any]:
        return self.summarize_project(self._project_dir(project_id))

    def delete_project(self, project_id: str) -> dict[str, Any]:
        if self.state.jobs.active_job_for_project(project_id) is not None:
            raise ValueError("当前作品正在后台生成中，请等待任务结束后再删除")
        ws_dir = self._project_dir(project_id)
        shutil.rmtree(ws_dir)
        return {"deleted": project_id}

    def update_project_meta(self, project_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        ws_dir = self._project_dir(project_id)
        new_title = str(patch.get("title", "")).strip()
        if new_title:
            _sync_toml_settings(ws_dir, {"project": {"title": new_title}})
        mode_changed = False
        work_patch: dict[str, Any] = {}
        if patch.get("adaptation_mode") in ADAPTATION_MODES:
            new_mode = str(patch["adaptation_mode"])
            work_patch["adaptation_mode"] = new_mode
            mode_changed = _sync_toml_adaptation_mode(ws_dir, new_mode)
        if "quality_tier" in patch and patch["quality_tier"] in ("fast", "balanced", "fine", None):
            work_patch["quality_tier"] = patch["quality_tier"]
        if "genre_preset" in patch:
            work_patch["genre_preset"] = str(patch["genre_preset"] or "") or None
        if "local_only" in patch:
            work_patch["privacy"] = {"local_only": bool(patch["local_only"])}
        if work_patch:
            patch_work(ws_dir, work_patch)
        if mode_changed and self.state.jobs.active_job_for_project(project_id) is None:
            ws_reloaded = self.workspace_for_build(ws_dir)
            if (ws_reloaded.default_pack_dir / "manifest.json").is_file():
                build_workspace(
                    ws_reloaded,
                    from_stage="s8_assemble",
                    to_stage="s9_validate",
                )
        return self.summarize_project(ws_dir)

    def import_settings(self, project_id: str) -> dict[str, Any]:
        ws = load_workspace(self._project_dir(project_id))
        work = load_work(ws.root)
        index = self._chapter_index(ws)
        config = dict(index["ingest_config"])
        config.pop("selected_chapter_indices")
        threshold = (ws.stages_config or {}).get("s2_merge", {}).get("first_person_threshold")
        manual = self.library_dirs_for_plan(ws.root, ws.library_dirs or [], [])
        protected = (
            work.chapters
            or work.characters
            or ws.chapter_selection()
            or index["uses_full_backup"]
            or (ws.default_pack_dir / "manifest.json").is_file()
            or (ws.artifacts_dir / "previews").exists()
            or any(ws.artifacts_dir.glob("[1-9]*.json"))
            or any((ws.root / "generated").glob("*"))
            or (ws.root / "outfits.json").is_file()
            or load_build_overrides(ws)[0].entries
        )
        return {
            **config,
            "title": ws.title,
            "quality_tier": work.quality_tier or "balanced",
            "adaptation_mode": ws.adaptation_mode,
            "encoding": ws.encoding,
            "pov_hint": next((k for k, v in _POV_THRESHOLDS.items() if v == threshold), "auto"),
            "library_dirs": [str(p) for p in manual if p != ws.root / "generated"],
            "copy_required": bool(protected),
        }

    def save_import_settings(self, project_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        if self.state.jobs.active_job_for_project(project_id) is not None:
            raise ValueError("请等待当前作品的任务完成后再修改设置")
        ws = load_workspace(self._project_dir(project_id))
        current = self.import_settings(project_id)
        protected = current.pop("copy_required")
        changes = {k: patch[k] for k in current.keys() & patch.keys() if patch[k] != current[k]}
        split = bool(changes.keys() & _SPLIT_KEYS)
        if split and protected and patch.get("create_copy") is not True:
            raise ValueError("已有生成记录或修订，请重新打开作品设置并确认新建作品")
        req = ImportProjectRequest.model_validate(
            {
                **current,
                **changes,
                "source_path": str(ws.source_file),
                "license_spdx": ws.license_spdx,
                "max_heading_chars": (ws.ingest_config or {}).get("max_heading_chars", 30),
            }
        )
        work = load_work(ws.root)
        if split and patch.get("create_copy") is True:
            if self._chapter_index(ws)["uses_full_backup"]:
                req.source_path = str(sync_full_source(ws))
            if req.title == ws.title:
                req.title = ws.title + "（重新切分）"
            return self.import_project(req, inherit=work)
        if split:
            self._resplit(
                replace(ws, encoding=req.encoding),
                ReingestRequest.model_validate(req.model_dump()),
                ws.source_file,
            )
        updates: dict[str, dict[str, Any]] = {}
        if "pov_hint" in changes:
            updates["stages.s2_merge"] = {"first_person_threshold": _POV_THRESHOLDS[req.pov_hint]}
        if "library_dirs" in changes:
            dirs = self.library_dirs_for_plan(
                ws.root,
                [Path(d).expanduser().resolve() for d in req.library_dirs],
                work.asset_plan.get("libraries", []),
            )
            updates["assets"] = {"library_dirs": [d.as_posix() for d in dirs]}
        if updates:
            _sync_toml_settings(ws.root, updates)
        return self.update_project_meta(project_id, changes)

    @staticmethod
    def preview_import(req: ImportProjectRequest) -> dict[str, int]:
        if req.source_path:
            path = Path(req.source_path).expanduser().resolve()
            if not path.is_file():
                raise FileNotFoundError(f"Source file not found: {path}")
            text, _ = read_source(path, req.encoding)
        else:
            text = req.text_content or ""
        paragraphs = split_paragraphs(normalize(text).text)
        if not paragraphs:
            raise ValueError("未找到可导入的正文")
        cfg = ChapterConfig.from_workspace(
            {**req.chapter_settings(), "max_heading_chars": req.max_heading_chars}
        )
        chapters = split_chapters(paragraphs, cfg)
        return {
            "total_chapters": len(chapters),
            "total_chars": sum(len(p.text) for p in paragraphs),
            "first_chars": sum(len(p.text) for p in paragraphs if p.chapter_id == chapters[0].id),
        }

    def submit_import(self, req: ImportProjectRequest) -> JobRecord:
        def task(on_progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
            return self.import_project(req, on_progress=on_progress)

        return self.state.jobs.submit("", "import_project", task)

    def import_project(
        self,
        req: ImportProjectRequest,
        *,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        inherit: WorkConfig | None = None,
    ) -> dict[str, Any]:
        def report(stage: str) -> None:
            if on_progress is not None:
                on_progress({"stage": stage, "status": "running", "progress_indeterminate": True})

        report("正在准备导入")
        if req.source_path:
            src_origin = Path(req.source_path).expanduser().resolve()
            if not src_origin.is_file():
                raise FileNotFoundError(f"Source file not found: {src_origin}")
            default_title = src_origin.stem
            src_name = _sanitize_filename(src_origin.name)
        else:
            assert req.text_content is not None
            first_line = next(
                (ln.strip() for ln in req.text_content.splitlines() if ln.strip()), ""
            )
            default_title = first_line[:24] if first_line else "未命名作品"
            src_name = _sanitize_filename(req.source_filename or "pasted_novel.txt")
            if not src_name.lower().endswith((".txt", ".md")):
                src_name += ".txt"
            src_origin = None

        work_title = (req.title or default_title).strip() or "未命名作品"
        base_slug = _slug(req.project_slug or work_title) or "project"
        with self.state._import_lock:
            if len(base_slug) > _MAX_PROJECT_SLUG_LENGTH:
                legacy_dir = self.state.workspace_root / f"{base_slug}.n2s"
                if not (req.overwrite and legacy_dir in self.state.workspace_root.glob("*.n2s")):
                    base_slug = compact_path_name(base_slug, _MAX_PROJECT_SLUG_LENGTH)
            project_id = base_slug
            if not req.overwrite:
                seq = 2
                while (self.state.workspace_root / f"{project_id}.n2s").exists():
                    project_id = f"{base_slug}_{seq}"
                    seq += 1
            ws_dir = self.state.workspace_root / f"{project_id}.n2s"
            with tempfile.TemporaryDirectory(
                prefix=".import-", dir=self.state.workspace_root
            ) as temp:
                # 新作品分章成功后才出现在书架，构建失败时由临时目录回收。
                staged = ws_dir if ws_dir.is_dir() else Path(temp) / ws_dir.name
                self._prepare_import(req, staged, src_name, src_origin, work_title, report)
                report("正在保存作品信息")
                if staged != ws_dir:
                    staged.rename(ws_dir)
                try:
                    init_work_patch: dict[str, Any] = {"adaptation_mode": req.adaptation_mode}
                    if inherit is not None:
                        init_work_patch["privacy"] = inherit.privacy.model_dump()
                        init_work_patch["budget"] = inherit.budget.model_dump()
                    if req.quality_tier:
                        init_work_patch["quality_tier"] = req.quality_tier
                    patch_work(ws_dir, init_work_patch)
                    if req.genre_preset:
                        self.apply_preset(project_id, req.genre_preset)
                    return self.summarize_project(ws_dir, initialize_index=staged != ws_dir)
                except Exception:
                    if staged != ws_dir:
                        ws_dir.rename(staged)
                    raise

    @staticmethod
    def _prepare_import(
        req: ImportProjectRequest,
        ws_dir: Path,
        src_name: str,
        src_origin: Path | None,
        work_title: str,
        report: Callable[[str], None],
    ) -> None:
        report("正在复制原文")
        for sub_name in ("source", "artifacts", "cache", "runs", "build"):
            (ws_dir / sub_name).mkdir(parents=True, exist_ok=True)

        copied_src = ws_dir / "source" / src_name
        encoding = req.encoding
        if src_origin is not None:
            copied_src, encoding = copy_manuscript(src_origin, copied_src, encoding)
            src_name = copied_src.name
        else:
            atomic_write_text(copied_src, req.text_content or "")

        resolved_libs = [Path(d).expanduser().resolve().as_posix() for d in req.library_dirs]
        full_backup = ws_dir / "source" / f".full_{src_name}"
        if not full_backup.is_file():
            shutil.copy2(copied_src, full_backup)
        ingest_lines = [
            "[ingest]",
            "allow_long = true",
            f'encoding = "{encoding}"',
            f"sentence_max_chars = {req.sentence_max_chars}",
            f"max_heading_chars = {req.max_heading_chars}",
        ]
        for key, value in req.chapter_settings().items():
            ingest_lines.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")

        stage_lines: list[str] = []
        if threshold := _POV_THRESHOLDS[req.pov_hint]:
            stage_lines.extend(["[stages.s2_merge]", f"first_person_threshold = {threshold}"])

        theme_line = f'ui_theme = "{req.ui_theme}"\n' if req.ui_theme else ""
        toml_body = (
            f"[project]\n"
            f"title = {json.dumps(work_title, ensure_ascii=False)}\n"
            f"source = {json.dumps(f'source/{src_name}', ensure_ascii=False)}\n"
            f'license_spdx = "{req.license_spdx}"\n'
            f'encoding = "{encoding}"\n'
            f'adaptation_mode = "{req.adaptation_mode}"\n'
            f"{theme_line}\n"
            + "\n".join(ingest_lines)
            + "\n\n"
            + ("\n".join(stage_lines) + "\n\n" if stage_lines else "")
            + "[assets]\n"
            + 'chain = ["local_library", "placeholder"]\n'
            + f"library_dirs = {json.dumps(resolved_libs, ensure_ascii=False)}\n"
            + "min_score = 0.5\npin = true\n"
        )
        atomic_write_text(ws_dir / "n2s.toml", toml_body)
        if not (ws_dir / "overrides.json").is_file():
            atomic_write_json(ws_dir / "overrides.json", OverridesFile())

        ws = load_workspace(ws_dir)
        report("正在识别章回并切分正文")
        build_workspace(ws, force=True, to_stage="s0_ingest")

    def set_project_cover(self, project_id: str, source_image_path: str) -> dict[str, Any]:
        ws_dir = self._project_dir(project_id)
        src = Path(source_image_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Cover image not found: {src}")
        shutil.copy2(src, ws_dir / "cover.png")
        return self.summarize_project(ws_dir)

    def read_project_cover(self, project_id: str) -> bytes | None:
        ws_dir = self._project_dir(project_id)
        cov = ws_dir / "cover.png"
        return cov.read_bytes() if cov.is_file() else None

    def _pack_dir_for(self, ws_dir: Path) -> Path:
        return load_workspace(ws_dir).default_pack_dir

    def _ensure_full_source_backup(self, ws_dir: Path, source_file: Path) -> Path:
        return sync_full_source(replace(load_workspace(ws_dir), source_file=source_file))

    def _read_studio_meta(self, ws_dir: Path) -> dict[str, Any]:
        meta_path = ws_dir / ".studio_ingest.json"
        if meta_path.is_file():
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {}

    def _write_studio_meta(self, ws_dir: Path, data: dict[str, Any]) -> None:
        meta_path = ws_dir / ".studio_ingest.json"
        atomic_write_json(meta_path, data)

    def _chapter_index(
        self, ws: Workspace, *, imported: SourceDocument | None = None
    ) -> dict[str, Any]:
        """Small index of the complete source, independent of active chapter selection."""
        ws_dir = ws.root
        meta = self._read_studio_meta(ws_dir)
        icfg = ws.ingest_config or {}
        configured_patterns = icfg.get("chapter_patterns")
        default_mode = (
            ("custom" if configured_patterns else "single")
            if isinstance(configured_patterns, list)
            else "auto"
        )
        if icfg.get("chapter_target_chars"):
            default_mode = "length"
        chapter_mode = str(meta.get("chapter_mode", default_mode))
        custom_pats = list(meta.get("custom_chapter_patterns", configured_patterns or []))
        sent_max = int(meta.get("sentence_max_chars", icfg.get("sentence_max_chars", 120)))

        chapters = ChapterConfig.from_workspace(icfg)
        if chapter_mode == "single":
            chapters.patterns = []
        elif chapter_mode == "custom" and custom_pats:
            chapters.patterns = custom_pats
        full_cfg = IngestConfig(
            encoding=ws.encoding,
            allow_long=True,
            sentence_max_chars=sent_max,
            chapters=chapters,
        )
        selected = meta.get("selected_chapter_indices")
        cache = ws.artifacts_dir / ".studio_chapter_index.json"
        with self.state._chapter_index_lock:
            if not (ws.artifacts_dir / "00_source.json").is_file():
                build_workspace(ws, force=True, to_stage="s0_ingest")
            backup = (
                self._ensure_full_source_backup(ws_dir, ws.source_file)
                if isinstance(selected, list) and selected
                else ws.source_file
            )
            if backup != ws.source_file:
                selected = self._read_studio_meta(ws_dir).get("selected_chapter_indices", selected)
            paths = tuple(dict.fromkeys((ws.source_file, backup)))
            files = [self._source_file_stamp(path) for path in paths]
            revision = {
                "version": 1,
                "normalizer": NORMALIZER_VERSION,
                "segmenter": SEGMENTER_VERSION,
                "files": files,
                "config": full_cfg.model_dump(mode="json"),
                "mode": chapter_mode,
                "custom_patterns": custom_pats,
                "selection": selected,
            }
            try:
                saved = json.loads(cache.read_text(encoding="utf-8"))
                if (
                    isinstance(saved, dict)
                    and saved.get("revision") == revision
                    and isinstance(saved.get("index"), dict)
                ):
                    return saved["index"]
            except (OSError, ValueError):
                pass

            if (
                imported is not None
                and backup == ws.source_file
                and full_cfg == _make_ingest_config(ws)
                and _load_stage_cache(ws.artifacts_dir).get("s0_ingest", {}).get("raw_key")
                == _source_input(ws)[1]
            ):
                full_doc = imported
            else:
                full_doc = ingest(backup, full_cfg)
            uses_full_backup = backup != ws.source_file and (
                len(selected) < len(full_doc.chapters)
                or backup.read_bytes() != ws.source_file.read_bytes()
            )
            if backup != ws.source_file and not uses_full_backup:
                full_doc = ingest(ws.source_file, full_cfg)
            index = self._build_chapter_index(
                full_doc, full_cfg, chapter_mode, custom_pats, selected, uses_full_backup
            )
            try:
                if files == [self._source_file_stamp(path) for path in paths]:
                    atomic_write_json(cache, {"revision": revision, "index": index})
            except OSError:
                # The index is optional for a read-only workspace.
                pass
            return index

    @staticmethod
    def _source_file_stamp(path: Path) -> list[str | int]:
        stat = path.stat()
        return [str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]

    @staticmethod
    def _build_chapter_index(
        doc: SourceDocument,
        cfg: IngestConfig,
        mode: str,
        custom_patterns: list[str],
        selected: Any,
        uses_full_backup: bool,
    ) -> dict[str, Any]:
        selected_indices = (
            [int(i) for i in selected if 0 <= int(i) < len(doc.chapters)]
            if isinstance(selected, list) and selected
            else list(range(len(doc.chapters)))
        )
        selected_set = set(selected_indices)
        char_counts = {p.id: len(p.text) for p in doc.paragraphs}
        quote_counts: dict[str, int] = {}
        for seg in doc.segments:
            if seg.kind == "quote":
                quote_counts[seg.paragraph_id] = quote_counts.get(seg.paragraph_id, 0) + 1
        chapters = [
            {
                "index": i,
                "id": chapter.id,
                "title": chapter.title or f"第 {i + 1} 章（无标题）",
                "paragraph_count": sum(pid in char_counts for pid in chapter.paragraph_ids),
                "char_count": sum(char_counts.get(pid, 0) for pid in chapter.paragraph_ids),
                "quote_count": sum(quote_counts.get(pid, 0) for pid in chapter.paragraph_ids),
                "selected": i in selected_set,
            }
            for i, chapter in enumerate(doc.chapters)
        ]
        key_parts = [
            doc.normalized_sha256,
            doc.segmenter_version,
            cfg.chapters.patterns,
            cfg.sentence_max_chars,
            cfg.chapters.max_heading_chars,
        ]
        if cfg.chapters.target_chars:
            key_parts.append(cfg.chapters.target_chars)
        return {
            "full_source_sha256": doc.normalized_sha256,
            "full_source_key": hashlib.sha256(
                json.dumps(key_parts, ensure_ascii=False).encode("utf-8")
            ).hexdigest(),
            "uses_full_backup": uses_full_backup,
            "full_char_count": doc.char_count,
            "ingest_config": {
                "chapter_mode": mode,
                "custom_chapter_patterns": custom_patterns,
                "chapter_target_chars": cfg.chapters.target_chars or 4000,
                "sentence_max_chars": cfg.sentence_max_chars,
                "selected_chapter_indices": selected_indices,
            },
            "full_chapters": chapters,
        }

    def get_project_source_view(
        self, project_id: str, *, chapter_id: str | None = None
    ) -> dict[str, Any]:
        ws = load_workspace(self._project_dir(project_id))
        index = self._chapter_index(ws)
        s0_file = ws.artifacts_dir / "00_source.json"
        doc = SourceDocument.model_validate_json(s0_file.read_text(encoding="utf-8"))

        segs_by_pid: dict[str, list[dict[str, Any]]] = {}
        for seg in doc.segments:
            segs_by_pid.setdefault(seg.paragraph_id, []).append(
                {
                    "id": seg.id,
                    "kind": seg.kind,
                    "text": seg.text,
                    "cues": [
                        {
                            "type": c.type,
                            "verb": c.verb,
                            "mention": c.mention_text,
                        }
                        for c in seg.attribution_cues
                    ],
                }
            )

        active_chapters_out: list[dict[str, Any]] = []
        for idx, ch in enumerate(doc.chapters):
            active_chapters_out.append(
                {
                    "index": idx,
                    "id": ch.id,
                    "title": ch.title or f"已激活第 {idx + 1} 章",
                    "paragraph_count": len(ch.paragraph_ids),
                }
            )

        target_ch_id = chapter_id or (doc.chapters[0].id if doc.chapters else None)
        target_pids: set[str] | None = None
        for ch in doc.chapters:
            if ch.id == target_ch_id:
                target_pids = set(ch.paragraph_ids)
                break

        filtered_paras = [
            p for p in doc.paragraphs if (target_pids is None or p.id in target_pids)
        ][:120]
        paragraphs_out = [
            {
                "id": p.id,
                "chapter_id": p.chapter_id,
                "is_heading": p.is_heading,
                "text": p.text,
                "segments": segs_by_pid.get(p.id, []),
            }
            for p in filtered_paras
        ]

        quotes_total = sum(1 for s in doc.segments if s.kind == "quote")
        quote_ratio = round(quotes_total / max(1, len(doc.segments)), 3)
        est_scenes = max(1, round(doc.char_count / 900))
        est_llm_calls = 2 + est_scenes * 2
        return {
            "project_id": project_id,
            **index,
            "active_char_count": doc.char_count,
            "active_segment_count": len(doc.segments),
            "active_quote_count": quotes_total,
            "quote_ratio": quote_ratio,
            "estimated_scenes": est_scenes,
            "estimated_llm_calls": est_llm_calls,
            "active_chapters": active_chapters_out,
            "current_chapter_id": target_ch_id,
            "paragraphs": paragraphs_out,
        }

    def reingest_project(self, project_id: str, req: ReingestRequest) -> dict[str, Any]:
        ws_dir = self._project_dir(project_id)
        ws = load_workspace(ws_dir)
        if ws.chapter_selection():
            raise ValueError("作品已按当前分章生成，请在章节页勾选要补充的章节")
        self._resplit(ws, req, self._ensure_full_source_backup(ws_dir, ws.source_file))
        out = self.get_project_source_view(project_id)
        out["project"] = self.summarize_project(ws_dir)
        return out

    def _resplit(self, ws: Workspace, req: ReingestRequest, backup_path: Path) -> None:
        ws_dir = ws.root
        options = req.chapter_settings()
        options["max_heading_chars"] = int((ws.ingest_config or {}).get("max_heading_chars", 30))
        full_cfg = IngestConfig(
            encoding=ws.encoding,
            allow_long=True,
            sentence_max_chars=req.sentence_max_chars,
            chapters=ChapterConfig.from_workspace(options),
        )
        full_doc = ingest(backup_path, full_cfg)

        total_ch = len(full_doc.chapters)
        sel = (
            sorted({int(i) for i in req.selected_chapter_indices if 0 <= int(i) < total_ch})
            if req.selected_chapter_indices
            else list(range(total_ch))
        )
        if not sel:
            sel = list(range(total_ch))

        if len(sel) == total_ch:
            if backup_path != ws.source_file:
                shutil.copy2(backup_path, ws.source_file)
        else:
            para_map = {p.id: p.text for p in full_doc.paragraphs}
            picked_lines: list[str] = []
            for ci in sel:
                ch = full_doc.chapters[ci]
                for pid in ch.paragraph_ids:
                    if pid in para_map:
                        picked_lines.append(para_map[pid])
            atomic_write_text(ws.source_file, "\n\n".join(picked_lines) + "\n")

        _sync_toml_settings(
            ws_dir,
            {
                "project": {"encoding": full_cfg.encoding},
                "ingest": {
                    "allow_long": True,
                    "encoding": full_cfg.encoding,
                    "sentence_max_chars": req.sentence_max_chars,
                    "chapter_patterns": None,
                    "chapter_target_chars": None,
                    "chapter_rules": None,
                    **options,
                },
            },
        )

        if backup_path != ws.source_file or (ws_dir / ".studio_ingest.json").exists():
            self._write_studio_meta(
                ws_dir,
                {
                    **self._read_studio_meta(ws_dir),
                    "chapter_mode": req.chapter_mode,
                    "custom_chapter_patterns": req.custom_chapter_patterns,
                    "sentence_max_chars": req.sentence_max_chars,
                    "selected_chapter_indices": sel if backup_path != ws.source_file else None,
                    "active_source_sha256": hashlib.sha256(ws.source_file.read_bytes()).hexdigest(),
                    "full_source_sha256": hashlib.sha256(backup_path.read_bytes()).hexdigest(),
                },
            )
        ws_reloaded = load_workspace(ws_dir)
        build_workspace(ws_reloaded, force=True, to_stage="s0_ingest")
