"""M3 资产解析器（local_library、ResolverChain、pin 锁定与 --public 许可证守门）单元测试。"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from n2s.cli.main import app
from n2s.config import load_config
from n2s.core.models import AssetRequest
from n2s.core.models_internal import (
    EntityCharacter,
    EntityLocation,
    EntityTable,
)
from n2s.core.validate import validate_package
from n2s.player.runner import pack_storypack
from n2s.resolvers import (
    AssetMatchContext,
    LibraryAssetItem,
    LocalLibraryResolver,
    ResolverChain,
    local_vectors,
    make_silent_wav,
    make_solid_png,
    score_candidate,
)

runner = CliRunner()


def _sample_entities() -> EntityTable:
    return EntityTable(
        characters=[
            EntityCharacter(
                id="char_runtu",
                display_name="闰土",
                aliases=["小英雄", "闰土哥"],
                default_expression="neutral",
                expressions=["neutral", "happy", "sad"],
                variants=["default", "youth", "middle_aged"],
                name_color="#C0803A",
            ),
            EntityCharacter(
                id="char_kongyiji",
                display_name="孔乙己",
                aliases=["孔老先生"],
                default_expression="neutral",
                expressions=["neutral", "awkward"],
                name_color="#5B8C5A",
            ),
        ],
        locations=[
            EntityLocation(
                id="loc_luzhen_jiuguan",
                display_name="鲁镇酒店",
                tags=["咸亨酒店", "酒馆", "室内"],
            )
        ],
    )


def test_project_style_is_shared_by_cast_locations_and_sounds(tmp_path: Path) -> None:
    libraries = []
    for key, title in (("city", "现代写实"), ("ink", "江湖水墨")):
        directory = tmp_path / key
        directory.mkdir()
        libraries.append(directory)
        rows = [
            dict(
                file="face.png",
                kind="portrait",
                character="generic",
                bank_id="hero",
                tags=["male", "youth"],
                expression="neutral",
            ),
            dict(
                file="smile.png",
                kind="portrait",
                character="generic",
                bank_id="hero",
                expression="happy",
                tags=["微笑"],
            ),
            dict(file="inn.png", kind="background", location="酒馆"),
            dict(file="theme.wav", kind="bgm", tag="calm_slow"),
            dict(file="rain.wav", kind="ambient", tag="rain"),
            dict(file="hit.wav", kind="sfx", tag="impact"),
        ]
        for row in rows:
            (directory / row["file"]).touch()
        (directory / "library.json").write_text(
            json.dumps({"library": {"name": title}, "assets": rows}), encoding="utf-8"
        )
    context = AssetMatchContext.from_entities(_sample_entities(), style=("古风，水墨",))
    resolver = LocalLibraryResolver(libraries, context=context, min_score=0)
    base = AssetRequest(kind="portrait", character="char_runtu", tags=["male", "youth"])
    requests = {
        "ch.char_runtu.neutral": base,
        "ch.char_runtu.happy": base.model_copy(update={"expression": "happy"}),
        "bg.inn": AssetRequest(kind="background", location="loc_luzhen_jiuguan"),
        "bgm.calm_slow": AssetRequest(kind="bgm", tag="calm_slow"),
        "amb.rain": AssetRequest(kind="ambient", tag="rain"),
        "sfx.impact": AssetRequest(kind="sfx", tag="impact"),
    }
    resolver.lock_character_banks({key: (req, "") for key, req in requests.items()})
    for key, req in requests.items():
        [(candidate, _)] = resolver.best_matches(key, req)
        assert candidate.source_path.parent == libraries[1]
        if key.endswith("happy"):
            assert candidate.item.expression == "happy"
    assert not resolver.match("sfx.sword", AssetRequest(kind="sfx", tag="sword"))
    assert not resolver.match("bg.unrelated", AssetRequest(kind="background", location="山顶"))
    assert not resolver.match("amb.forest", AssetRequest(kind="ambient", tag="forest"))
    assert not LocalLibraryResolver(libraries[:1], context=context).match(
        "ch.char_runtu.neutral", base
    )
    # 没有指定风格时，立绘和声音沿用同一套库的题材，避免跨库轮换。
    automatic = LocalLibraryResolver(libraries)
    for key in ("ch.char_runtu.neutral", "sfx.impact", "amb.rain"):
        [(candidate, _)] = automatic.best_matches(key, requests[key])
        assert candidate.source_path.parent == libraries[0]


def test_score_candidate_portrait_background_and_audio() -> None:
    ctx = AssetMatchContext.from_entities(_sample_entities())

    # 1. 立绘：角色中文名 + 精确表情 => 满分 1.0
    req_portrait = AssetRequest(
        kind="portrait", character="char_runtu", variant="youth", expression="happy"
    )
    cand_exact = LibraryAssetItem(
        file="ch/闰土/youth_happy.png",
        kind="portrait",
        character="闰土",
        variant="youth",
        expression="happy",
    )
    assert score_candidate("ch.char_runtu.youth.happy", req_portrait, cand_exact, ctx) == 1.0

    # 2. 立绘：同一角色默认 neutral 表情兜底 => >= 0.5
    cand_neutral = LibraryAssetItem(
        file="ch/小英雄/neutral.png",
        kind="portrait",
        character="小英雄",
        expression="neutral",
    )
    fallback_score = score_candidate("ch.char_runtu.youth.happy", req_portrait, cand_neutral, ctx)
    assert 0.5 <= fallback_score < 1.0

    # 3. 立绘：不同角色 => 0.0
    cand_other = LibraryAssetItem(
        file="ch/孔乙己/happy.png",
        kind="portrait",
        character="孔乙己",
        expression="happy",
    )
    assert score_candidate("ch.char_runtu.youth.happy", req_portrait, cand_other, ctx) == 0.0

    # 4. 背景：按地点标签 + 时间 + 天气打分
    req_bg = AssetRequest(
        kind="background",
        location="loc_luzhen_jiuguan",
        time_of_day="dusk",
        weather="rain",
    )
    cand_bg_full = LibraryAssetItem(
        file="bg/咸亨酒店_dusk_rain.png",
        kind="background",
        location="咸亨酒店",
        time_of_day="dusk",
        weather="rain",
    )
    cand_bg_wrong_time = LibraryAssetItem(
        file="bg/咸亨酒店_morning.png",
        kind="background",
        location="咸亨酒店",
        time_of_day="morning",
    )
    score_full = score_candidate("bg.loc_luzhen_jiuguan.dusk.rain", req_bg, cand_bg_full, ctx)
    score_wrong_time = score_candidate(
        "bg.loc_luzhen_jiuguan.dusk.rain", req_bg, cand_bg_wrong_time, ctx
    )
    assert score_full == 1.0
    assert 0.5 <= score_wrong_time < score_full

    # 5. 音频：精确标签 1.0，同前缀标签 0.65
    req_bgm = AssetRequest(kind="bgm", tag="melancholy_slow")
    cand_bgm_exact = LibraryAssetItem(
        file="bgm/melancholy_slow.wav", kind="bgm", tag="melancholy_slow"
    )
    cand_bgm_prefix = LibraryAssetItem(
        file="bgm/melancholy_mid.wav", kind="bgm", tag="melancholy_mid"
    )
    assert score_candidate("bgm.melancholy_slow", req_bgm, cand_bgm_exact, ctx) == 1.0
    assert score_candidate("bgm.melancholy_slow", req_bgm, cand_bgm_prefix, ctx) == 0.65


def test_inferred_art_style_does_not_discard_other_libraries(tmp_path: Path) -> None:
    for key, title, assets in (
        ("city", "现代写实", [dict(file="room.png", kind="background", location="教室")]),
        (
            "ink",
            "古风水墨",
            [
                dict(file="inn.png", kind="background", location="酒馆"),
                dict(file="theme.wav", kind="bgm", tag="legend_mid"),
                dict(file="sword.wav", kind="sfx", tag="sword_draw"),
                dict(file="face.png", kind="portrait", character="generic", tags=["male"]),
                dict(file="manual.png", kind="portrait", character="闰土", tags=["索引:手选"]),
            ],
        ),
    ):
        folder = tmp_path / key
        folder.mkdir()
        for item in assets:
            (folder / item["file"]).touch()
        (folder / "library.json").write_text(
            json.dumps({"library": {"name": title}, "assets": assets}), encoding="utf-8"
        )
    ctx = AssetMatchContext.from_entities(_sample_entities())
    resolver = LocalLibraryResolver([tmp_path / "city", tmp_path / "ink"], context=ctx)
    assert resolver.match("bg.inn", AssetRequest(kind="background", location="酒馆"))
    assert resolver.match("bgm.legend_mid", AssetRequest(kind="bgm", tag="legend_mid"))
    assert resolver.match("sfx.sword_draw", AssetRequest(kind="sfx", tag="sword_draw"))
    req = AssetRequest(kind="portrait", character="char_runtu", tags=["male"])
    assert resolver.match("ch.char_runtu.neutral", req)[0].rel_file == "face.png"


def test_portrait_roles_distinguish_students_from_teachers() -> None:
    cast = EntityTable(
        characters=[
            EntityCharacter(id="char_a", display_name="林舟", description="高中学长，带着妹妹"),
            EntityCharacter(id="char_b", display_name="班主任", description="注视着全班，叫住男生"),
            EntityCharacter(id="char_c", display_name="阿青", description="来宾，注视着男生"),
        ]
    )
    ctx = AssetMatchContext.from_entities(cast)
    assert ctx.character_traits["char_a"] == {"student", "male"}
    assert ctx.character_traits["char_b"] == {"teacher"}
    assert not ctx.character_traits["char_c"]
    teacher = LibraryAssetItem(
        file="t.png", kind="portrait", character="generic", tags=["男", "老师", "student"]
    )
    student = AssetRequest(kind="portrait", character="char_a")
    assert score_candidate("ch.char_a.neutral", student, teacher, ctx) == 0
    staff = AssetRequest(kind="portrait", character="char_b")
    assert score_candidate("ch.char_b.neutral", staff, teacher, ctx) >= 0.5
    child = teacher.model_copy(update={"tags": ["男", "儿童"]})
    assert score_candidate("ch.char_a.neutral", student, child, ctx) == 0


def test_background_aliases_survive_packaging() -> None:
    from n2s.core.models import LocationSpec, StoryPackage

    loc = EntityLocation(id="loc_1", display_name="南苑", aliases=["第三教学楼"])
    packed = LocationSpec(
        id=loc.id, display_name=loc.display_name, extensions={"map": {"aliases": loc.aliases}}
    )
    req = AssetRequest(kind="background", location=loc.id)
    item = LibraryAssetItem(file="school.png", kind="background", tags=["第三教学楼"])
    for source in (EntityTable(locations=[loc]), StoryPackage.model_construct(locations=[packed])):
        ctx = AssetMatchContext.from_entities(source)
        assert score_candidate("bg.loc_1", req, item, ctx) >= 0.5


def test_background_synonyms_and_compound_locations() -> None:
    req = AssetRequest(kind="background", location="城东高架路", time_of_day="night")
    road = LibraryAssetItem(file="road.png", kind="background", tags=["高架公路"])
    exact = road.model_copy(update={"tags": ["城东高架路"]})
    assert 0.5 <= score_candidate("bg.a", req, road) < score_candidate("bg.a", req, exact)
    school = req.model_copy(update={"location": "城东高架路旁的学校"})
    assert score_candidate("bg.b", school, road) == 0
    shop = LibraryAssetItem(file="shop.png", kind="background", tags=["便利店"], time_of_day="noon")
    req = req.model_copy(update={"location": "楼下便利店与书摊"})
    assert score_candidate("bg.c", req, shop) >= 0.5


def test_semantic_background_needs_a_clear_winner_and_yields_to_rules(tmp_path, monkeypatch):
    rows = []
    for label, time in (("诊室", "night"), ("诊室", "morning"), ("宿舍", "night")):
        file = f"{label}_{time}.png"
        (tmp_path / file).write_bytes(make_solid_png(8, 8, (len(rows), 0, 0, 255)))
        rows.append(dict(file=file, kind="background", tags=[label], time_of_day=time))
    (tmp_path / "library.json").write_text(json.dumps({"assets": rows}), encoding="utf-8")
    loc = EntityLocation(id="loc_clinic", display_name="医务室")
    ctx = AssetMatchContext.from_entities(EntityTable(locations=[loc]))
    chain = ResolverChain(library_dirs=[tmp_path], context=ctx, pin=False)
    req = AssetRequest(kind="background", location=loc.id, time_of_day="night")
    scores = {"诊室": 0.85, "宿舍": 0.64}
    monkeypatch.setattr(
        local_vectors,
        "similarities",
        lambda q, labels: {label: scores.get(label, 0) for label in labels},
    )

    def resolve():
        assets, _, _ = chain.resolve_all({"bg.clinic": (req, "")}, tmp_path / "out")
        return assets[0]

    assert (tmp_path / "out" / resolve().file).read_bytes() == (
        tmp_path / "诊室_night.png"
    ).read_bytes()
    scores["宿舍"] = 0.84
    assert resolve().resolver == "placeholder"
    scores.update({"诊室": 0.79, "宿舍": 0.1})
    assert resolve().resolver == "placeholder"
    scores["诊室"] = 0.85
    scores["宿舍"] = 0.22
    ctx.location_terms[loc.id].add("林间小径")
    assert resolve().extensions["bundled_background"]


def test_local_model_is_optional_and_rejects_broken_files(tmp_path, monkeypatch):
    monkeypatch.setattr(local_vectors, "_MODEL", tmp_path)
    (tmp_path / "onnx").mkdir()
    (tmp_path / "onnx/model_quantized.onnx").write_bytes(b"broken")
    (tmp_path / "tokenizer.json").write_text("{}")
    local_vectors._encoder.cache_clear()
    try:
        assert local_vectors.similarities(("学校",), ["教室"]) == {}
    finally:
        local_vectors._encoder.cache_clear()


def test_installed_bge_matches_chinese_labels_offline():
    if not local_vectors._MODEL.is_dir():
        pytest.skip("本机未安装可选的中文向量模型")
    scores = local_vectors.similarities(("医务室",), ["诊室", "餐厅"])
    assert scores["诊室"] >= 0.8 and scores["诊室"] > scores["餐厅"] + 0.04
    assert local_vectors.similarities(("报摊",), ["面摊"])["面摊"] < 0.8


def test_background_prefers_full_location_and_ignores_environment_tags() -> None:
    loc = EntityLocation(
        id="loc_luzhendejiudian", display_name="鲁镇的酒店", tags=["indoor", "memory", "night"]
    )
    ctx = AssetMatchContext.from_entities(EntityTable(locations=[loc]))
    req = AssetRequest(kind="background", location=loc.id, time_of_day="night", weather="rain")

    def score(*tags: str, time: str | None = None) -> float:
        item = LibraryAssetItem(
            file="bg/test.webp", kind="background", tags=list(tags), time_of_day=time
        )
        return score_candidate("bg.loc_luzhendejiudian.night.rain", req, item, ctx)

    assert score("教室", "indoor", "night", "memory") == 0
    assert score("酒铺", "鲁镇的酒店") > score("现代酒店", "酒店", time="night")
    assert score("酒店", time="morning") >= 0.5
    assert score("鲁镇的酒店", time="night") > score("酒店", time="morning")


def test_background_extensions_do_not_shadow_bundled_locations() -> None:
    root = Path(__file__).resolve().parents[3]
    stock = root / "plugins/libraries/n2s_story_backgrounds/library.json"
    extensions = [
        LibraryAssetItem(**row)
        for file in (root / "tools/backgrounds").glob("n2s_bg_*.json")
        for row in json.loads(file.read_text("utf-8"))["assets"]
    ]
    for row in json.loads(stock.read_text("utf-8"))["assets"]:
        place = EntityLocation(id="loc_" + row["location"], display_name=row["tags"][0])
        ctx = AssetMatchContext.from_entities(EntityTable(locations=[place]))
        time = row.get("time_of_day", "noon")
        req = AssetRequest(kind="background", location=place.id, time_of_day=time)
        for item in extensions:
            score = score_candidate(f"bg.{place.id}.{time}", req, item, ctx)
            assert score < 0.5, (place.display_name, item.file)


def test_builtin_background_yields_to_project_on_rebuild(tmp_path: Path) -> None:
    from n2s.core.io import atomic_write_json
    from n2s.core.models import AssetsFile, LicensesFile
    from n2s.core.scene_lighting import ART_TIME

    loc = EntityLocation(id="loc_forest", display_name="林间小径")
    ctx = AssetMatchContext.from_entities(EntityTable(locations=[loc]))
    reqs = {
        f"bg.loc_forest.{time}": (
            AssetRequest(kind="background", location=loc.id, time_of_day=time),
            "#000000",
        )
        for time in ("morning", "night")
    }
    pack = tmp_path / "pack"
    assets, licenses, issues = ResolverChain(context=ctx).resolve_all(reqs, pack)
    assert not issues
    day, night = assets
    assert day.sha256 != night.sha256 and night.extensions[ART_TIME] == "night"
    assert all(a.extensions["bundled_background"] for a in assets)
    assert all(lic.spdx == "CC0-1.0" and lic.confirmed_by_user for lic in licenses.values())
    atomic_write_json(pack / "story/assets.json", AssetsFile(assets=assets))
    atomic_write_json(pack / "licenses/assets.json", LicensesFile(licenses=licenses))

    library = tmp_path / "project"
    (library / "bg").mkdir(parents=True)
    (library / "bg/forest.png").write_bytes(make_solid_png(16, 9, (10, 20, 30, 255)))
    rebuilt, _, _ = ResolverChain(context=ctx, library_dirs=[library]).resolve_all(reqs, pack)
    assert all(a.file.endswith(".png") and a.resolver == "local_library" for a in rebuilt)


@pytest.mark.parametrize("native", ["dusk", "unknown", None])
def test_event_cg_uses_artwork_period_instead_of_scene_time(
    tmp_path: Path, native: str | None
) -> None:
    from n2s.core.io import atomic_write_json
    from n2s.core.scene_lighting import ART_TIME

    lib = tmp_path / "library"
    lib.mkdir()
    (lib / "dock.png").write_bytes(make_solid_png(16, 9, (42, 50, 80, 255)))
    item = {"id": "cg.dock", "file": "dock.png", "kind": "cg", "time_of_day": native}
    atomic_write_json(lib / "library.json", {"assets": [item]})
    request = AssetRequest(kind="cg", time_of_day="night")
    asset = LocalLibraryResolver([lib]).resolve("cg.dock", request, tmp_path / "pack")
    assert asset is not None
    if native == "dusk":
        assert asset.extensions[ART_TIME] == native
    else:
        assert ART_TIME not in asset.extensions


def test_local_library_resolver_conventions_and_manifest(tmp_path: Path) -> None:
    lib_dir = tmp_path / "my_assets"
    (lib_dir / "bg").mkdir(parents=True)
    (lib_dir / "ch" / "闰土").mkdir(parents=True)
    (lib_dir / "bgm").mkdir(parents=True)

    bg_bytes = make_solid_png(8, 8, (10, 20, 30, 255))
    ch_bytes = make_solid_png(8, 16, (200, 100, 50, 255))
    bgm_bytes = make_silent_wav(50)

    (lib_dir / "bg" / "咸亨酒店_dusk.png").write_bytes(bg_bytes)
    (lib_dir / "ch" / "闰土" / "happy.png").write_bytes(ch_bytes)
    (lib_dir / "bgm" / "melancholy_slow.wav").write_bytes(bgm_bytes)

    manifest_data = {
        "licenses": {
            "lic_art_cc_by": {
                "spdx": "CC-BY-4.0",
                "author": "Test Artist",
                "confirmed_by_user": True,
            }
        },
        "assets": [
            {
                "file": "bg/咸亨酒店_dusk.png",
                "kind": "background",
                "tags": ["咸亨酒店", "酒馆"],
                "time_of_day": "dusk",
                "license_ref": "lic_art_cc_by",
            }
        ],
    }
    (lib_dir / "library.json").write_text(
        json.dumps(manifest_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    ctx = AssetMatchContext.from_entities(_sample_entities())
    resolver = LocalLibraryResolver([lib_dir], min_score=0.5, context=ctx)
    pack_root = tmp_path / "pack_out"

    # 1. 背景命中 library.json 中的条目，带完整 CC-BY-4.0 许可证
    bg_entry = resolver.resolve(
        "bg.loc_luzhen_jiuguan.dusk",
        AssetRequest(kind="background", location="loc_luzhen_jiuguan", time_of_day="dusk"),
        pack_root,
    )
    assert bg_entry is not None
    assert bg_entry.resolver == "local_library"
    assert bg_entry.license_ref == "lic_art_cc_by"
    assert resolver.licenses["lic_art_cc_by"].spdx == "CC-BY-4.0"
    assert resolver.licenses["lic_art_cc_by"].confirmed_by_user is True

    # 2. 立绘按目录文件名约定命中，但未在 library.json 声明许可证 => spdx="unknown" + warning
    ch_entry = resolver.resolve(
        "ch.char_runtu.happy",
        AssetRequest(kind="portrait", character="char_runtu", expression="happy"),
        pack_root,
    )
    assert ch_entry is not None
    assert ch_entry.resolver == "local_library"
    assert resolver.licenses[ch_entry.license_ref].spdx == "unknown"
    assert resolver.licenses[ch_entry.license_ref].confirmed_by_user is False
    assert any(i.code == "ASSET_LICENSE_UNKNOWN" for i in resolver.issues)


def test_resolver_chain_fallback_exception_and_pinning(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    (lib_dir / "bgm").mkdir(parents=True)
    custom_wav = make_silent_wav(120)
    (lib_dir / "bgm" / "calm_slow.wav").write_bytes(custom_wav)
    (lib_dir / "library.json").write_text(
        json.dumps(
            {
                "default_license": {
                    "spdx": "CC0-1.0",
                    "author": "Local Audio Lib",
                    "confirmed_by_user": True,
                }
            }
        ),
        encoding="utf-8",
    )

    class BrokenResolver:
        name = "broken_custom"

        def resolve(
            self, asset_id: str, req: AssetRequest, pack_root: Path, **kwargs: object
        ) -> None:
            raise RuntimeError("disk read error")

    pack_root = tmp_path / "pack"
    requests = {
        "bgm.calm_slow": (AssetRequest(kind="bgm", tag="calm_slow"), "#000000"),
        "bg.loc_unknown.night": (
            AssetRequest(kind="background", location="loc_unknown", time_of_day="night"),
            "#000000",
        ),
    }

    chain = ResolverChain(
        library_dirs=[lib_dir],
        pin=True,
        custom_resolvers=[BrokenResolver()],
    )
    assets, licenses, issues = chain.resolve_all(requests, pack_root)
    by_id = {a.id: a for a in assets}

    # broken_custom 抛异常后记录 warning，并继续由 local_library 和 placeholder 完成解析
    assert any(i.code == "RESOLVER_FAILED" for i in issues)
    assert by_id["bgm.calm_slow"].resolver == "local_library"
    assert by_id["bg.loc_unknown.night"].resolver == "placeholder"
    assert by_id["bgm.calm_slow"].license_ref in licenses

    # 写入 story/assets.json 与 licenses/assets.json 以测试第二次构建的 pin=True 锁定
    from n2s.core.io import atomic_write_json
    from n2s.core.models import AssetsFile, LicensesFile

    atomic_write_json(pack_root / "story" / "assets.json", AssetsFile(assets=assets))
    atomic_write_json(pack_root / "licenses" / "assets.json", LicensesFile(licenses=licenses))

    # 即使第二次不传 library_dirs，因 pin=True 且文件未变，bgm.calm_slow 仍保留 local_library 结果
    chain_pinned = ResolverChain(library_dirs=[], pin=True)
    assets2, _licenses2, _issues2 = chain_pinned.resolve_all(requests, pack_root)
    by_id2 = {a.id: a for a in assets2}
    assert by_id2["bgm.calm_slow"].resolver == "local_library"
    assert by_id2["bgm.calm_slow"].sha256 == by_id["bgm.calm_slow"].sha256

    # 若通过 overridden_asset_ids 指定重设该资产，则跳过 pin 重新回退到 placeholder
    assets3, _, _ = chain_pinned.resolve_all(
        requests, pack_root, overridden_asset_ids={"bgm.calm_slow"}
    )
    by_id3 = {a.id: a for a in assets3}
    assert by_id3["bgm.calm_slow"].resolver == "placeholder"


def test_import_and_public_license_gate_cli(tmp_path: Path) -> None:
    novel = tmp_path / "story.txt"
    novel.write_text(
        (
            "第一章 酒店\n\n"
            "鲁镇的酒店里，孔乙己看着柜台。\n\n"
            "“温两碗酒，要一碟茴香豆。”孔乙己便排出九文大钱。\n"
        ),
        encoding="utf-8",
    )

    # 创建一个无许可证声明的本地素材库，匹配 sfx.coin_drop
    unlicensed_lib = tmp_path / "unlicensed_lib"
    (unlicensed_lib / "sfx").mkdir(parents=True)
    (unlicensed_lib / "sfx" / "coin_drop.wav").write_bytes(make_silent_wav(60))

    pack_dir = tmp_path / "out_pack"
    res = runner.invoke(
        app,
        [
            "import",
            str(novel),
            "--license",
            "LicenseRef-N2S-Original",
            "-o",
            str(pack_dir),
            "--library-dir",
            str(unlicensed_lib),
            "--offline",
        ],
    )
    assert res.exit_code == 0, res.stdout

    # 私有模式下 validate 通过（仅带 warning[LICENSE_MISSING]）
    priv_report = validate_package(pack_dir, strict=True, public=False)
    assert priv_report.ok is True
    assert any(i.code == "LICENSE_MISSING" and i.level == "warning" for i in priv_report.issues)

    # 公开发布模式（--public）下，spdx='unknown' 且 confirmed_by_user=False 必须报 error 并阻止打包
    pub_report = validate_package(pack_dir, strict=True, public=True)
    assert pub_report.ok is False
    assert any(i.code == "LICENSE_MISSING" and i.level == "error" for i in pub_report.issues)

    res_val_pub = runner.invoke(app, ["validate", str(pack_dir), "--public"])
    assert res_val_pub.exit_code == 1

    with pytest.raises(ValueError, match="LICENSE_MISSING"):
        pack_storypack(pack_dir, tmp_path / "blocked.storypack", public=True)

    # 在 library.json 中补齐已确认的 CC0 许可证并重新构建后，--public 验证与打包均通过
    (unlicensed_lib / "library.json").write_text(
        json.dumps(
            {
                "default_license": {
                    "spdx": "CC0-1.0",
                    "author": "Public Domain SFX",
                    "confirmed_by_user": True,
                }
            }
        ),
        encoding="utf-8",
    )
    ws_dir = tmp_path / ".out_pack.n2s"
    res_rebuild = runner.invoke(
        app,
        [
            "build",
            str(ws_dir),
            "-o",
            str(pack_dir),
            "--library-dir",
            str(unlicensed_lib),
            "--force",
            "--offline",
        ],
    )
    assert res_rebuild.exit_code == 0, res_rebuild.stdout

    res_val_pub_ok = runner.invoke(app, ["validate", str(pack_dir), "--strict", "--public"])
    assert res_val_pub_ok.exit_code == 0, res_val_pub_ok.stdout

    packed_path = pack_storypack(pack_dir, tmp_path / "released.storypack", public=True)
    assert validate_package(packed_path, strict=True, public=True).ok is True


def test_config_loads_assets_section(tmp_path: Path) -> None:
    toml_file = tmp_path / "n2s.toml"
    toml_file.write_text(
        (
            "[assets]\n"
            'chain = ["local_library", "placeholder"]\n'
            'library_dirs = ["my_lib"]\n'
            "min_score = 0.65\n"
            "pin = false\n"
        ),
        encoding="utf-8",
    )
    cfg = load_config(toml_file)
    assert cfg.assets.chain == ["local_library", "placeholder"]
    assert cfg.assets.library_dirs == [tmp_path / "my_lib"]
    assert cfg.assets.min_score == 0.65
    assert cfg.assets.pin is False


def test_long_background_ids_keep_identity_with_short_file_names(tmp_path: Path) -> None:
    from n2s.resolvers.placeholder import PlaceholderResolver

    resolver = PlaceholderResolver()
    locations = ["loc_" + "a" * 96 + ending for ending in ("east", "west")]
    entries = [
        resolver.resolve(
            f"bg.{location}.night",
            AssetRequest(kind="background", location=location),
            tmp_path,
        )
        for location in locations
    ]
    assert entries[0].file != entries[1].file
    for entry, location in zip(entries, locations, strict=True):
        assert entry.id == f"bg.{location}.night"
        assert entry.request.location == location
        assert len(Path(entry.file).stem) <= 40
        assert (tmp_path / entry.file).is_file()


def test_placeholder_resolver_v2_procedural_graphics_and_audio(tmp_path: Path) -> None:
    from n2s.resolvers.placeholder import PlaceholderResolver

    resolver = PlaceholderResolver()
    e_happy = resolver.resolve(
        "ch.char_runtu.youth.happy",
        AssetRequest(kind="portrait", character="char_runtu", variant="youth", expression="happy"),
        tmp_path,
        color_hex="#C0803A",
    )
    e_sad = resolver.resolve(
        "ch.char_runtu.middle_aged.sad",
        AssetRequest(
            kind="portrait", character="char_runtu", variant="middle_aged", expression="sad"
        ),
        tmp_path,
        color_hex="#C0803A",
    )
    # 不同表情与变体生成的立绘哈希不同，且具备 PNG IHDR 96x168 尺寸
    assert e_happy.sha256 != e_sad.sha256
    png_bytes = (tmp_path / e_happy.file).read_bytes()
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    w = int.from_bytes(png_bytes[16:20], "big")
    h = int.from_bytes(png_bytes[20:24], "big")
    assert (w, h) == (96, 168)

    bg_entry = resolver.resolve(
        "bg.loc_laowu.dusk.snow",
        AssetRequest(kind="background", location="loc_laowu", time_of_day="dusk", weather="snow"),
        tmp_path,
    )
    bg_bytes = (tmp_path / bg_entry.file).read_bytes()
    bw = int.from_bytes(bg_bytes[16:20], "big")
    bh = int.from_bytes(bg_bytes[20:24], "big")
    assert (bw, bh) == (1280, 720)
