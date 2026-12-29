"""UI 主题协议 v2（``n2s.core.theme``）单元测试：校验、对比度、继承解析与 Schema 导出。"""

import json
from pathlib import Path

from n2s.core.loader import load_package, save_package
from n2s.core.schema import all_schema_targets, build_model_schema
from n2s.core.theme import (
    MAX_EXTENDS_DEPTH,
    ThemeSpec,
    contrast_ratio,
    parse_color,
    resolve_theme,
    theme_asset_refs,
    validate_theme,
)
from n2s.studio.plugins import BUILTIN_THEMES_DIR, PluginRegistry
from n2s.studio.service import StudioService


def _minimal(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {"id": "demo_theme", "name": "Demo"}
    base.update(overrides)
    return base


def test_v1_theme_is_valid_without_changes() -> None:
    v1 = {
        "id": "xuanzhi_light",
        "name": "宣纸雅白",
        "scope": "both",
        "colors": {"bg_panel": "#FAF7F0", "text_primary": "#2B2623", "text_muted": "#6E655F"},
        "metrics": {"corner_radius": 6, "dialogue_opacity": 0.92, "font_size_body": 22},
        "assets": {},
    }
    report = validate_theme(v1)
    assert report.ok
    assert not any("colors.text" in w for w in report.warnings)


def test_unknown_fields_and_enum_values_only_warn() -> None:
    data = _minimal(
        future_field={"x": 1},
        layout={"name_plate_style": "hologram", "mystery": 1},
        colors={"accent": "red", "unknown_token": "#112233"},
        motion={"easing": "bounce"},
        schema_version=99,
        requires={"ui_api": 99},
    )
    report = validate_theme(data)
    assert report.ok
    joined = "\n".join(report.warnings)
    for needle in (
        "name_plate_style",
        "layout.mystery",
        "colors.accent",
        "colors.unknown_token",
        "motion.easing",
        "schema_version",
        "requires.ui_api",
    ):
        assert needle in joined


def test_security_violations_are_hard_errors(tmp_path: Path) -> None:
    (tmp_path / "ok.png").write_bytes(b"png")
    (tmp_path / "hack.gd").write_text("extends Node\n", encoding="utf-8")
    data = _minimal(
        assets={"a": "../escape.png", "b": "hack.gd", "c": "missing.png", "d": "ok.png"},
        fonts={"body": "C:/Windows/Fonts/x.ttf", "title": "builtin:serif"},
        icons={"play": "ok.png", "bad": "icon.svg"},
    )
    report = validate_theme(data, tmp_path)
    assert not report.ok
    text = "\n".join(report.errors)
    assert "assets.a" in text and "assets.b" in text and "assets.c" in text
    assert "fonts.body" in text and "icons.bad" in text
    assert "assets.d" not in text and "fonts.title" not in text and "icons.play" not in text


def test_invalid_id_and_extends_rules() -> None:
    assert not validate_theme({"id": "Bad-Id", "name": "x"}).ok
    assert not validate_theme(_minimal(extends="demo_theme")).ok
    missing = validate_theme(_minimal(extends="nobody"), known_ids={"demo_theme"})
    assert missing.ok and any("nobody" in w for w in missing.warnings)


def test_contrast_warnings_and_helpers() -> None:
    assert parse_color("#FFFFFF") == (1.0, 1.0, 1.0, 1.0)
    assert parse_color("#00000080") is not None and parse_color("nope") is None
    assert contrast_ratio("#000000", "#FFFFFF") is not None
    assert round(contrast_ratio("#000000", "#FFFFFF") or 0, 1) == 21.0
    low = validate_theme(
        _minimal(colors={"bg_panel": "#222222", "text_primary": "#333333", "text_muted": "#2A2A2A"})
    )
    assert sum("contrast" in w for w in low.warnings) == 2
    good = validate_theme(
        _minimal(colors={"bg_panel": "#0D121B", "text_primary": "#F1F5F9", "text_muted": "#94A3B8"})
    )
    assert not any("contrast" in w for w in good.warnings)


def test_license_warning_only_when_shipping_files(tmp_path: Path) -> None:
    assert not any("license" in w for w in validate_theme(_minimal()).warnings)
    (tmp_path / "f.ttf").write_bytes(b"ttf")
    shipping = validate_theme(_minimal(fonts={"body": "f.ttf"}), tmp_path)
    assert any("license" in w for w in shipping.warnings)
    declared = validate_theme(_minimal(fonts={"body": "f.ttf"}, license="OFL-1.1"), tmp_path)
    assert not any("license" in w for w in declared.warnings)


def test_component_overrides_validation() -> None:
    report = validate_theme(
        _minimal(
            components={
                "button.primary": {"bg": "#112233", "radius": 4, "sparkle": 1},
                "panel.card:hover": {"border": "bad"},
                "chip": "not-an-object",
            }
        )
    )
    joined = "\n".join(report.warnings)
    assert "sparkle" in joined and "border" in joined and "chip" in joined


def test_resolve_theme_merges_chain_and_rewrites_paths(tmp_path: Path) -> None:
    root = tmp_path / "base_dir"
    child = tmp_path / "child_dir"
    root.mkdir()
    child.mkdir()
    parent = {
        "id": "parent_theme",
        "name": "Parent",
        "colors": {"accent": "#111111", "bg_panel": "#222222"},
        "layout": {"choice_layout": "cards", "grain": 0.2},
        "assets": {"dialogue_box": "box.png"},
        "components": {"button.primary": {"bg": "#AAAAAA", "radius": 2}},
    }
    mine = {
        "id": "child_theme",
        "name": "Child",
        "extends": "parent_theme",
        "colors": {"accent": "#333333"},
        "layout": {"grain": 0.5},
        "assets": {"name_plate": "plate.png"},
        "components": {"button.primary": {"radius": 9}, "chip.accent": {"bg": "#010203"}},
    }

    def lookup(theme_id: str):
        return (parent, root) if theme_id == "parent_theme" else None

    merged, warnings = resolve_theme(mine, lookup, child)
    assert warnings == []
    assert merged["id"] == "child_theme" and merged["name"] == "Child"
    assert merged["colors"] == {"accent": "#333333", "bg_panel": "#222222"}
    assert merged["layout"] == {"choice_layout": "cards", "grain": 0.5}
    assert merged["components"]["button.primary"] == {"bg": "#AAAAAA", "radius": 9}
    assert merged["components"]["chip.accent"] == {"bg": "#010203"}
    assert merged["assets"]["dialogue_box"] == (root / "box.png").as_posix()
    assert merged["assets"]["name_plate"] == (child / "plate.png").as_posix()
    assert merged["extends_chain"] == ["child_theme", "parent_theme"]
    assert "extends" not in merged
    refs = {(s, k) for s, k, _ in theme_asset_refs(merged)}
    assert refs == {("assets", "dialogue_box"), ("assets", "name_plate")}


def test_resolve_theme_handles_cycles_missing_and_depth() -> None:
    a = {"id": "aa", "name": "A", "extends": "bb"}
    b = {"id": "bb", "name": "B", "extends": "aa"}

    def cyc(theme_id: str):
        return {"aa": (a, None), "bb": (b, None)}.get(theme_id)

    _, warnings = resolve_theme(a, cyc)
    assert any("cycle" in w for w in warnings)

    orphan, warnings = resolve_theme({"id": "x1", "name": "X", "extends": "gone"}, lambda _id: None)
    assert any("gone" in w for w in warnings) and orphan["id"] == "x1"

    chain = {f"t{i}": {"id": f"t{i}", "name": f"T{i}", "extends": f"t{i + 1}"} for i in range(12)}

    def deep(theme_id: str):
        return (chain[theme_id], None) if theme_id in chain else None

    merged, warnings = resolve_theme(chain["t0"], deep)
    assert any("truncated" in w for w in warnings)
    assert len(merged["extends_chain"]) <= MAX_EXTENDS_DEPTH + 1


def test_theme_schema_is_exported_and_in_sync() -> None:
    assert "theme.schema.json" in all_schema_targets()
    schema = build_model_schema("theme.schema.json", ThemeSpec)
    props = schema["properties"]
    for key in ("extends", "layout", "components", "fonts", "icons", "motion", "license"):
        assert key in props
    layout_props = schema["$defs"]["ThemeLayout"]["properties"]
    name_plate = layout_props["name_plate_style"]
    assert "attached" in json.dumps(name_plate)
    assert ThemeSpec.model_validate(_minimal(future="ok")).id == "demo_theme"


def test_builtin_themes_are_valid_and_listed() -> None:
    manifests = sorted(BUILTIN_THEMES_DIR.glob("*/theme.json"))
    ids = {path.parent.name for path in manifests}
    assert {"default_ink_dark", "xuanzhi_light", "liuli_glass"} <= ids
    for manifest in manifests:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        report = validate_theme(data, manifest.parent, known_ids=ids)
        assert report.ok and report.warnings == [], (manifest.parent.name, report)
    listed = {t["id"]: t for t in PluginRegistry(None).scan()["themes"]}
    assert "pixel_retro" not in listed
    assert listed["liuli_glass"]["builtin"] and listed["liuli_glass"]["valid"]
    assert listed["liuli_glass"]["extends"] == "default_ink_dark"


def test_retired_theme_in_settings_and_project_export(tmp_path: Path) -> None:
    settings = tmp_path / "settings.json"
    settings.write_text('{"active_theme":"pixel_retro"}', encoding="utf-8")
    plugins = tmp_path / "plugins"
    svc = StudioService(tmp_path / "ws", settings_path=settings, plugins_dir=plugins)
    try:
        assert svc.get_settings()["active_theme"] == "default_ink_dark"
        active = [t["id"] for t in svc.list_content_packs()["theme"] if t["in_plan"]]
        assert active == ["default_ink_dark"]
        pack = tmp_path / "pack"
        example = Path(__file__).resolve().parents[3] / "examples" / "minimal"
        save_package(load_package(example), pack)
        registry = svc.plugins_registry
        assert registry.bundle_theme_into_pack_dir("pixel_retro", pack)["id"] == "default_ink_dark"

        community = plugins / "themes" / "custom_folder"
        community.mkdir(parents=True)
        (community / "theme.json").write_text(
            '{"id":"pixel_retro","name":"Community edition"}', encoding="utf-8"
        )
        assert svc.update_settings({"active_theme": "pixel_retro"})["active_theme"] == "pixel_retro"
        bundled = registry.bundle_theme_into_pack_dir("pixel_retro", pack)
        assert bundled["name"] == "Community edition"
    finally:
        svc.close()


def test_community_theme_overrides_builtin_and_bundles_inherited_files(tmp_path: Path) -> None:
    plugins = tmp_path / "plugins"
    base = plugins / "themes" / "ink_base"
    mod = plugins / "themes" / "ink_mod"
    (base / "ui").mkdir(parents=True)
    (mod / "ui").mkdir(parents=True)
    (base / "ui" / "box.png").write_bytes(b"\x89PNG-base")
    (mod / "ui" / "plate.png").write_bytes(b"\x89PNG-mod")
    (base / "theme.json").write_text(
        json.dumps(
            {
                "id": "ink_base",
                "name": "Base",
                "license": "CC0-1.0",
                "assets": {"dialogue_box": "ui/box.png"},
                "layout": {"choice_layout": "cards"},
            }
        ),
        encoding="utf-8",
    )
    (mod / "theme.json").write_text(
        json.dumps(
            {
                "id": "ink_mod",
                "name": "Mod",
                "license": "CC0-1.0",
                "extends": "ink_base",
                "assets": {"name_plate": "ui/plate.png"},
                "layout": {"grain": 0.3},
            }
        ),
        encoding="utf-8",
    )
    override = plugins / "themes" / "liuli_glass"
    override.mkdir(parents=True)
    (override / "theme.json").write_text(
        json.dumps({"id": "liuli_glass", "name": "社区琉璃"}), encoding="utf-8"
    )

    listed = {t["id"]: t for t in PluginRegistry(plugins).scan()["themes"]}
    assert listed["liuli_glass"]["name"] == "社区琉璃" and listed["liuli_glass"]["builtin"] is False
    assert listed["ink_mod"]["valid"] and listed["ink_mod"]["extends"] == "ink_base"

    from n2s.core.models import Manifest

    pack = tmp_path / "pack"
    example = Path(__file__).resolve().parents[3] / "examples" / "minimal"
    save_package(load_package(example), pack)
    payload = PluginRegistry(plugins).bundle_theme_into_pack_dir("ink_mod", pack)
    assert payload["layout"] == {"choice_layout": "cards", "grain": 0.3}
    assert payload["assets"]["dialogue_box"].endswith("ui/box.png")
    assert payload["assets"]["name_plate"].endswith("ui/plate.png")
    for rel in payload["assets"].values():
        assert (pack / rel).is_file() and rel.startswith("assets/ui_theme/ink_mod/")
    loaded = load_package(pack)
    assert isinstance(loaded.manifest, Manifest)
    assert loaded.manifest.extensions["ui_theme"]["id"] == "ink_mod"
