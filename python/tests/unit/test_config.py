from pathlib import Path

import pytest

from n2s.config import ProjectConfig, load_config

TOML = """
[privacy]
allow_remote = true

[cache]
dir = ".cache/n2s"

[[llm.endpoints]]
name = "deepseek"
base_url = "https://api.deepseek.com/v1"
model = "deepseek-chat"
api_key_env = "DEEPSEEK_API_KEY"
locality = "remote"

[[llm.endpoints]]
name = "local"
base_url = "http://127.0.0.1:11434/v1"
model = "qwen3.5:9b"
locality = "local"
supports_json_schema = false
"""


def test_missing_file_gives_safe_defaults(tmp_path) -> None:
    config = load_config(tmp_path / "absent.toml")
    assert config == ProjectConfig()
    assert config.allow_remote is False


def test_reads_endpoints_and_privacy(tmp_path) -> None:
    path = tmp_path / "n2s.toml"
    path.write_text(TOML, encoding="utf-8")
    config = load_config(path)
    assert config.allow_remote is True
    assert config.cache_dir == Path(".cache/n2s")
    assert set(config.endpoints) == {"deepseek", "local"}
    assert config.endpoint("local").locality == "local"
    assert config.endpoint("local").supports_json_schema is False


def test_unknown_endpoint_lists_known_names(tmp_path) -> None:
    path = tmp_path / "n2s.toml"
    path.write_text(TOML, encoding="utf-8")
    with pytest.raises(KeyError, match="deepseek"):
        load_config(path).endpoint("missing")


def test_duplicate_names_are_rejected(tmp_path) -> None:
    path = tmp_path / "n2s.toml"
    duplicate = """
[[llm.endpoints]]
name = "same"
base_url = "http://127.0.0.1:1/v1"
model = "a"

[[llm.endpoints]]
name = "same"
base_url = "http://127.0.0.1:2/v1"
model = "b"
"""
    path.write_text(duplicate, encoding="utf-8")
    with pytest.raises(SystemExit, match="duplicate"):
        load_config(path)


def test_example_config_parses() -> None:
    config = load_config(Path("n2s.toml.example"))
    assert {"deepseek", "qwen", "local"} <= set(config.endpoints)
    assert config.allow_remote is False
