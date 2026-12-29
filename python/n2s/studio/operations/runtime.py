"""Shared Studio settings, registries, locks and job lifetime."""

import json
import os
import secrets
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from n2s.env import load_env
from n2s.llm import LLMClient
from n2s.pipeline.workspace import workspace_path
from n2s.studio.backends import BackendRegistry
from n2s.studio.budget import Ledger
from n2s.studio.content_packs import ContentPackRegistry
from n2s.studio.image_gen import ImageBackend
from n2s.studio.jobs import StudioJobRunner
from n2s.studio.library import LibraryRegistry
from n2s.studio.models import StudioSettings
from n2s.studio.plugins import PluginRegistry
from n2s.studio.portrait_cases import PortraitCaseStore
from n2s.studio.workshop import InboxProvider


class StudioRuntime:
    def __init__(
        self,
        workspace_root: Path,
        *,
        settings_path: Path | None = None,
        plugins_dir: Path | None = None,
        token: str | None = None,
        llm_factory: Callable[[StudioSettings, Path | None, bool], LLMClient] | None = None,
    ) -> None:
        load_env()
        self.workspace_root = workspace_path(workspace_root.resolve())
        if (self.workspace_root.parent / ".env").is_file():
            load_env(self.workspace_root.parent / ".env")
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self._use_default_settings_path = settings_path is None
        self.settings_path = (
            settings_path or (self.workspace_root / ".studio_settings.json")
        ).resolve()
        self.portrait_cases = PortraitCaseStore(
            self.settings_path.with_name(self.settings_path.stem + "_portrait_cases")
        )
        self.plugins_registry = PluginRegistry(plugins_dir.resolve() if plugins_dir else None)
        self.content_packs = ContentPackRegistry(plugins_dir.resolve() if plugins_dir else None)
        self.token = token or secrets.token_urlsafe(24)
        self.jobs = StudioJobRunner()
        self._trials: tempfile.TemporaryDirectory[str] | None = None
        self._import_lock = threading.Lock()
        self._work_update_lock = threading.Lock()
        self._chapter_index_lock = threading.Lock()
        self._llm_factory = llm_factory
        self._settings = self._load_settings()
        self.backends = BackendRegistry()
        self.inbox_providers: dict[str, InboxProvider] = {}
        self._image_backend_factory: Callable[[dict[str, Any]], ImageBackend | None] | None = None
        self.ledger_path = self.settings_path.with_name(self.settings_path.stem + "_ledger.json")
        self.ledger = self._load_ledger()
        self.libraries_root = self.settings_path.with_name(self.settings_path.stem + "_libraries")
        self.libraries = LibraryRegistry(
            self.settings_path.with_name(self.settings_path.stem + "_libraries.json")
        )

    def close(self) -> None:
        self.jobs.shutdown()
        if self._trials is not None:
            self._trials.cleanup()

    def trial_parent(self) -> Path:
        if self._trials is None:
            self._trials = tempfile.TemporaryDirectory(prefix="n2s-", ignore_cleanup_errors=True)
        return Path(self._trials.name)

    def _load_ledger(self) -> Ledger:
        if self.ledger_path.is_file():
            try:
                return Ledger.from_dict(json.loads(self.ledger_path.read_text(encoding="utf-8")))
            except Exception:
                return Ledger()
        return Ledger()

    def _load_settings(self) -> StudioSettings:
        s = StudioSettings()
        if self.settings_path.is_file():
            try:
                s = StudioSettings.model_validate_json(
                    self.settings_path.read_text(encoding="utf-8")
                )
            except Exception:
                s = StudioSettings()
        s.active_theme = self.plugins_registry.resolve_saved_theme_id(s.active_theme)
        if self._use_default_settings_path and not os.environ.get("PYTEST_CURRENT_TEST"):
            env_base = os.environ.get("BASE_URL", "").strip()
            env_key = os.environ.get("API_KEY", "").strip()
            env_model = (os.environ.get("N2S_MODEL") or os.environ.get("MODEL") or "").strip()
            if env_base and not s.api_key and s.base_url == "https://api.deepseek.com/v1":
                s.base_url = env_base
                s.api_key_env = "API_KEY"
                if env_model:
                    s.model = env_model
            if "mioffice.cn" in s.base_url and "/" not in s.model:
                s.model = "xiaomi/deepseek-v3.1"
            if env_key and s.api_key_env == "N2S_API_KEY" and not os.environ.get("N2S_API_KEY"):
                s.api_key_env = "API_KEY"
        return s
