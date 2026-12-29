"""阶段二：人物立绘库（CharacterSpriteBank）、表情回退链、VLM 批次契约与 PNG 边界测量单元测试。"""

import json
from pathlib import Path
from unittest.mock import patch

from n2s.core.models import AssetEntry, AssetRequest, AssetsFile, LicenseEntry, LicensesFile
from n2s.core.models_internal import RawCharacterCandidate
from n2s.resolvers import (
    CharacterGenerationTask,
    LocalLibraryResolver,
    PlaceholderResolver,
    ResolverChain,
    build_character_generation_tasks,
    make_solid_png,
    measure_png_sprite_metrics,
    resolve_expression_fallback,
    score_candidate,
)
from n2s.resolvers.local_library import LibraryAssetItem
from n2s.resolvers.placeholder import _encode_rgba_png, _portrait_and_metrics
from n2s.stages.ai.cast_profiles import _merge_appearance


def test_placeholder_portraits_share_pixels_but_not_asset_records(tmp_path):
    resolver = PlaceholderResolver()

    def portrait(who, expression="neutral", color="#AB5127"):
        req = AssetRequest(kind="portrait", character=who, expression=expression)
        return resolver.resolve(f"ch.{who}.{expression}", req, tmp_path, color_hex=color)

    a = portrait("char_a")
    hits = _portrait_and_metrics.cache_info().hits
    b = portrait("char_b")
    assert _portrait_and_metrics.cache_info().hits == hits + 1
    assert a.file != b.file and a.sha256 == b.sha256
    assert (tmp_path / a.file).read_bytes() == (tmp_path / b.file).read_bytes()
    assert a.extensions == b.extensions
    assert a.extensions["sprite_metrics"] is not b.extensions["sprite_metrics"]
    assert portrait("char_c", "sad").sha256 != a.sha256
    assert portrait("char_d", color="#257391").sha256 != a.sha256


def test_expression_fallback_chain_prevents_missing_sprite_drop() -> None:
    """当立绘包只有基础表情（neutral/sad/happy）时，请求细分表情（bitter/gloomy/proud）应平滑回退而非丢图。"""
    avail = ["neutral", "sad", "happy"]
    assert resolve_expression_fallback("bitter", avail) == "sad"
    assert resolve_expression_fallback("gloomy", avail) == "sad"
    assert resolve_expression_fallback("proud", avail) == "happy"
    assert resolve_expression_fallback("awkward", avail) == "sad"

    sad_item = LibraryAssetItem(
        file="ch/runtu/sad.png",
        kind="portrait",
        character="char_runtu",
        expression="sad",
    )
    req_bitter = AssetRequest(
        kind="portrait",
        character="char_runtu",
        expression="bitter",
    )
    score = score_candidate("ch.char_runtu.bitter", req_bitter, sad_item)
    assert score >= 0.75


def test_sparse_action_bonus_without_cartesian_penalty() -> None:
    """立绘库存在专属动作图时优先加分选用，不存在时不扣分。"""
    base_item = LibraryAssetItem(
        file="ch/hero/serious.png",
        kind="portrait",
        character="char_hero",
        expression="serious",
    )
    bow_item = LibraryAssetItem(
        file="ch/hero/serious_bow.png",
        kind="portrait",
        character="char_hero",
        expression="serious",
        action="bow",
    )
    req_bow = AssetRequest(
        kind="portrait",
        character="char_hero",
        expression="serious",
        action="bow",
    )
    req_nod = AssetRequest(
        kind="portrait",
        character="char_hero",
        expression="serious",
        action="nod",
    )
    s_base_on_bow = score_candidate("ch.char_hero.serious", req_bow, base_item)
    s_bow_on_bow = score_candidate("ch.char_hero.serious", req_bow, bow_item)
    assert s_bow_on_bow > s_base_on_bow
    assert s_base_on_bow >= 0.90

    # 请求 nod（无专属图）时，base_item 依然得满分 0.90+，绝不因未标 nod 扣分
    s_base_on_nod = score_candidate("ch.char_hero.serious", req_nod, base_item)
    assert s_base_on_nod >= 0.90


def test_two_phase_bank_locking_by_style_tags_and_no_collision(tmp_path: Path) -> None:
    """通用立绘库（无角色名绑定，仅标特征 tags）按 style_tags 为不同角色锁定独占立绘包。"""
    lib_dir = tmp_path / "lib"
    (lib_dir / "ch" / "bank_01").mkdir(parents=True)
    (lib_dir / "ch" / "bank_02").mkdir(parents=True)

    png_bytes = make_solid_png(32, 48, (180, 120, 90, 255))
    (lib_dir / "ch" / "bank_01" / "neutral.png").write_bytes(png_bytes)
    (lib_dir / "ch" / "bank_01" / "sad.png").write_bytes(png_bytes)
    (lib_dir / "ch" / "bank_02" / "neutral.png").write_bytes(png_bytes)

    manifest = {
        "default_license": {"spdx": "CC0-1.0", "confirmed_by_user": True},
        "assets": [
            {
                "file": "ch/bank_01/neutral.png",
                "kind": "portrait",
                "bank_id": "bank_youth_hat",
                "character": "generic",
                "expression": "neutral",
                "tags": ["youth", "felt_hat", "silver_collar"],
            },
            {
                "file": "ch/bank_01/sad.png",
                "kind": "portrait",
                "bank_id": "bank_youth_hat",
                "character": "generic",
                "expression": "sad",
                "tags": ["youth", "felt_hat", "silver_collar"],
            },
            {
                "file": "ch/bank_02/neutral.png",
                "kind": "portrait",
                "bank_id": "bank_scholar",
                "character": "generic",
                "expression": "neutral",
                "tags": ["middle_aged", "scholar", "beard"],
            },
        ],
    }
    (lib_dir / "library.json").write_text(json.dumps(manifest), encoding="utf-8")

    reqs = {
        "ch.char_runtu.neutral": (
            AssetRequest(
                kind="portrait",
                character="char_runtu",
                expression="neutral",
                tags=["youth", "felt_hat", "silver_collar"],
            ),
            "#C0803A",
        ),
        "ch.char_runtu.bitter": (
            AssetRequest(
                kind="portrait",
                character="char_runtu",
                expression="bitter",
                tags=["youth", "felt_hat", "silver_collar"],
            ),
            "#C0803A",
        ),
        "ch.char_kong.neutral": (
            AssetRequest(
                kind="portrait",
                character="char_kong",
                expression="neutral",
                tags=["middle_aged", "scholar", "beard"],
            ),
            "#4A7C59",
        ),
    }

    resolver = LocalLibraryResolver([lib_dir])
    locked = resolver.lock_character_banks(reqs)
    assert locked["char_runtu"] == "bank_youth_hat"
    assert locked["char_kong"] == "bank_scholar"

    # char_runtu 请求 bitter 时，在锁定的 bank_youth_hat 内通过回退链命中 ch/bank_01/sad.png
    matched = resolver.match("ch.char_runtu.bitter", reqs["ch.char_runtu.bitter"][0])
    assert matched is not None
    assert matched[0].rel_file == "ch/bank_01/sad.png"


def test_bank_allocation_reserves_rare_faces_and_uses_requested_expressions(tmp_path: Path) -> None:
    rows = []
    for bank, expr, tags in (
        ("a", "neutral", ["男", "眼镜"]),
        ("b", "neutral", ["男"]),
        ("c", "neutral", ["男"]),
        ("c", "sad", ["男"]),
    ):
        filename = f"{bank}_{expr}.png"
        (tmp_path / filename).touch()
        rows.append(
            dict(
                file=filename,
                kind="portrait",
                character="generic",
                bank_id=bank,
                expression=expr,
                tags=tags,
            )
        )
    (tmp_path / "library.json").write_text(json.dumps({"assets": rows}), encoding="utf-8")
    resolver = LocalLibraryResolver([tmp_path])
    requests = {
        f"ch.{cid}.{expr}": (
            AssetRequest(kind="portrait", character=cid, tags=[tag], expression=expr),
            "",
        )
        for cid, expr, tag in (
            ("char_a", "neutral", "male"),
            ("char_a", "sad", "male"),
            ("char_b", "neutral", "glasses"),
        )
    }
    assert resolver.lock_character_banks(requests) == {"char_a": "c", "char_b": "a"}


def test_semantic_portrait_keeps_one_face_and_respects_hard_filters(tmp_path: Path) -> None:
    from n2s.resolvers import AssetMatchContext

    rows = []
    for bank, tags in (
        ("usable", ["名称:校服男生", "男"]),
        ("manual", ["名称:手选男生", "仅手选"]),
        ("wrong", ["名称:校服女生", "女"]),
    ):
        for expr in ("neutral", "happy"):
            file = f"{bank}_{expr}.png"
            (tmp_path / file).touch()
            rows.append(
                dict(
                    file=file,
                    kind="portrait",
                    character="generic",
                    bank_id=bank,
                    expression=expr,
                    tags=tags,
                )
            )
    (tmp_path / "library.json").write_text(json.dumps({"assets": rows}), encoding="utf-8")
    ctx = AssetMatchContext(portrait_queries={"char_a": ("高中学长",)})
    resolver = LocalLibraryResolver([tmp_path], context=ctx)
    req = AssetRequest(kind="portrait", character="char_a", tags=["student"])
    requests = {"ch.char_a.neutral": (req, "")}
    with patch("n2s.resolvers.local_vectors.similarities") as compare:
        compare.return_value = {"校服男生": 0.84, "校服女生": 0.71}
        assert resolver.lock_character_banks(requests) == {"char_a": "usable"}
        happy = req.model_copy(update={"expression": "happy"})
        match = resolver.match("ch.char_a.happy", happy)
        assert match and match[0].rel_file == "usable_happy.png"
        assert "手选男生" not in compare.call_args.args[1]
        compare.return_value = {"校服女生": 0.97, "校服男生": 0.76}
        req.tags = ["male", "elder"]
        assert resolver.lock_character_banks(requests) == {"char_a": "usable"}
        compare.return_value = {"校服男生": 0.6}
        req.tags = ["student"]
        assert resolver.lock_character_banks(requests) == {}
        assert resolver.match("ch.char_a.happy", happy) is None
        compare.return_value = {"校服男生": 0.84, "校服女生": 0.83}
        assert resolver.lock_character_banks(requests) == {}


def test_generic_portraits_respect_traits_and_exhaustion(tmp_path: Path) -> None:
    tags, _, _ = _merge_appearance(
        "周老师",
        "穿西装的青年，带着女儿",
        "",
        ["default"],
        [RawCharacterCandidate(name="周老师", gender="男")],
    )
    assert {"teacher", "male", "young_adult", "suit"} <= set(tags)
    assert not {"elder", "female"}.intersection(tags)
    rows = []
    for key, gender, age in (
        ("a", "female", "young_adult"),
        ("b", "male", "elder"),
        ("c", "male", "young_adult"),
    ):
        (tmp_path / f"{key}.png").write_bytes(make_solid_png(32, 48, (100, 80, 50, 255)))
        rows.append(
            dict(
                kind="portrait",
                file=f"{key}.png",
                character="generic",
                bank_id=key,
                portrait_facing="left",
                tags=["西装", "suit", gender, age],
            )
        )
    (tmp_path / "library.json").write_text(json.dumps({"assets": rows}), encoding="utf-8")
    requests = {
        f"ch.{cid}.neutral": (AssetRequest(kind="portrait", character=cid, tags=tags), "#000000")
        for cid in ["char_a", "char_b"]
    }
    chain = ResolverChain(library_dirs=[tmp_path], min_score=0)
    (first, second), _, _ = chain.resolve_all(requests, tmp_path / "story")
    assert first.extensions["bank_id"] == "c"
    assert first.extensions["portrait_facing"] == "left"
    assert second.resolver == "placeholder"
    with patch("n2s.resolvers.local_library.measure_png_sprite_metrics") as measure:
        request = first.request.model_copy(update={"expression": "sad"})
        fallback = chain.local_library.resolve("ch.char_a.sad", request, tmp_path / "story")
        measure.assert_not_called()
    assert fallback.extensions["sprite_metrics"] == first.extensions["sprite_metrics"]
    assert fallback.extensions["sprite_metrics"] is not first.extensions["sprite_metrics"]
    # Rebuilding the second character alone must respect faces outside the batch.
    del requests[first.id]
    (second,), _, _ = chain.resolve_all(requests, tmp_path / "story", preserved=[first])
    assert second.resolver == "placeholder"


def test_manual_portrait_releases_old_pin_and_reserves_new_face(tmp_path: Path) -> None:
    library = tmp_path / "library"
    library.mkdir()
    rows = []
    for bank in ("a", "b"):
        (library / f"{bank}.png").write_bytes(make_solid_png(32, 48, (100, 80, 50, 255)))
        rows.append(
            dict(
                kind="portrait",
                file=f"{bank}.png",
                character="generic",
                bank_id=bank,
                expression="neutral",
                tags=["student"],
            )
        )
    manifest = library / "library.json"
    manifest.write_text(json.dumps({"assets": rows}), encoding="utf-8")
    story = tmp_path / "storypack"
    requests = {
        f"ch.{cid}.neutral": (AssetRequest(kind="portrait", character=cid, tags=["student"]), "")
        for cid in ("char_a", "char_b")
    }
    assets, licenses, _ = ResolverChain(library_dirs=[library]).resolve_all(requests, story)
    assert [a.extensions["bank_id"] for a in assets] == ["a", "b"]
    for folder, model in [
        ("story", AssetsFile(assets=assets)),
        ("licenses", LicensesFile(licenses=licenses)),
    ]:
        (story / folder).mkdir()
        (story / folder / "assets.json").write_text(model.model_dump_json(), encoding="utf-8")
    rows[1].update(id="ch.char_a.neutral", selected=True, character="char_a")
    manifest.write_text(json.dumps({"assets": rows}), encoding="utf-8")
    assets, _, _ = ResolverChain(library_dirs=[library]).resolve_all(requests, story)
    assert [a.extensions["bank_id"] for a in assets] == ["b", "a"]


def test_vlm_character_generation_tasks_and_batch_resolver_hook(tmp_path: Path) -> None:
    """验证三级生成任务树及批次 VLM Resolver 挂钩。"""
    reqs = {
        "ch.char_runtu.youth.neutral": (
            AssetRequest(
                kind="portrait",
                character="char_runtu",
                variant="youth",
                expression="neutral",
                tags=["youth", "felt_hat"],
                prompt_hint="十一二岁少年，紫圆脸，戴小毡帽",
                base_asset_id=None,
            ),
            "#C0803A",
        ),
        "ch.char_runtu.youth.happy": (
            AssetRequest(
                kind="portrait",
                character="char_runtu",
                variant="youth",
                expression="happy",
                tags=["youth", "felt_hat"],
                prompt_hint="十一二岁少年，紫圆脸，戴小毡帽",
                base_asset_id="ch.char_runtu.youth.neutral",
            ),
            "#C0803A",
        ),
    }

    tasks = build_character_generation_tasks(reqs)
    assert "char_runtu" in tasks
    t = tasks["char_runtu"]
    assert "youth" in t.variants
    v_spec = t.variants["youth"]
    assert v_spec.base_asset_id == "ch.char_runtu.youth.neutral"
    assert set(v_spec.expression_requests.keys()) == {"neutral", "happy"}

    # 模拟一个实现 resolve_character_bank 的 VLM 批量生图 Resolver
    class MockVlmBatchResolver:
        name = "mock_vlm_bank"

        def license_entry(self) -> LicenseEntry:
            return LicenseEntry(spdx="CC0-1.0", confirmed_by_user=True)

        def resolve_character_bank(
            self, task: CharacterGenerationTask, pack_root: Path
        ) -> dict[str, AssetEntry]:
            out: dict[str, AssetEntry] = {}
            ph = PlaceholderResolver()
            for v_s in task.variants.values():
                for _expr, (aid, req) in v_s.expression_requests.items():
                    entry = ph.resolve(aid, req, pack_root, color_hex=task.color_hex)
                    entry.resolver = self.name
                    out[aid] = entry
            return out

    chain = ResolverChain(custom_resolvers=[MockVlmBatchResolver()])
    assets, _lics, issues = chain.resolve_all(reqs, tmp_path / "pack")
    assert not issues
    assert len(assets) == 2
    assert all(a.resolver == "mock_vlm_bank" for a in assets)
    assert all("sprite_metrics" in a.extensions for a in assets)


def test_measure_png_sprite_metrics_detects_bottom_padding() -> None:
    """验证 PNG Alpha 边界测量能准确测出底部透明留白并给出 bottom_offset_pct 校准值。"""
    w, h = 40, 100
    # 人物像素位于 y ∈ [10, 80)，底部 20 行全透明（即 bottom_offset_pct 约为 20%）
    rows: list[bytearray] = []
    for y in range(h):
        row = bytearray(w * 4)
        if 10 <= y < 80:
            for x in range(10, 30):
                i = x * 4
                row[i : i + 4] = bytes((200, 150, 120, 255))
        rows.append(row)

    png_bytes = _encode_rgba_png(w, h, rows)
    metrics = measure_png_sprite_metrics(png_bytes)
    assert metrics is not None
    assert metrics.canvas_width == 40
    assert metrics.canvas_height == 100
    assert abs(metrics.bbox_top - 0.10) < 1e-4
    assert abs(metrics.bbox_bottom - 0.80) < 1e-4
    assert abs(metrics.bottom_offset_pct - 20.0) < 0.1
