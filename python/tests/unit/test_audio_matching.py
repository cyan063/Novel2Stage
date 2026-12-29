"""Exercise the actual built-in indexes, including every selectable recording."""

import json
from pathlib import Path

import pytest

from n2s.core.io import atomic_write_json
from n2s.core.models import AssetRequest
from n2s.core.models_internal import EntityCharacter, EntityLocation, EntityTable
from n2s.core.vocab import load_vocab
from n2s.pipeline import build_workspace, init_workspace
from n2s.resolvers import (
    AssetMatchContext,
    LibraryAssetItem,
    LocalLibraryResolver,
    ResolverChain,
    make_silent_wav,
    score_candidate,
)

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("genre", ["", "古风", "悬疑", "日常", "科幻"])
def test_builtin_audio_covers_every_request_and_rotation_in_each_genre(genre):
    vocab = load_vocab()
    spec = json.loads((ROOT / "spec/vocab/music_tags.json").read_bytes())
    assert spec == json.loads((ROOT / "runtimes/godot-player/vocab/music_tags.json").read_bytes())
    playable = vocab.music_tags - {"silence"}
    assert playable == {
        base + suffix for base in spec["base_themes"] for suffix in ["", *spec["tempo_suffixes"]]
    }
    prefs = [genre] if genre else []
    chain = ResolverChain(bundled_music=True, context=AssetMatchContext(style=tuple(prefs)))
    assert not chain.issues
    for kind, tags in [("bgm", playable), ("sfx", vocab.sfx_tags)]:
        library = chain.bundled[kind]
        for tag in sorted(tags):
            req = AssetRequest(kind=kind, tag=tag, tags=prefs if kind == "bgm" else [])
            matches = library.best_matches(f"{kind}.{tag}", req)
            assert matches, (genre, kind, tag)
            for candidate, score in matches:
                item = candidate.item
                assert candidate.license_entry.spdx == "CC0-1.0"
                if kind == "sfx":
                    assert item.tag == tag and score == 1.0
                    continue
                assert item.tag in playable
                theme = tag.split("_")[0]
                assert theme == item.tag.split("_")[0] or {tag, theme}.intersection(item.tags)
                assert {tag.split("_")[-1], item.tag.split("_")[-1]} != {"slow", "fast"}
    assert not chain.bundled["bgm"].match("bgm.silence", AssetRequest(kind="bgm", tag="silence"))


@pytest.mark.parametrize(
    "genre,tag,track",
    [
        ("", "calm", "forget-me-not"),
        ("", "tense_mid", "unsolved-investigation"),
        ("古风", "ancient", "beautiful-forest-orchestra"),
        ("古风", "tense_mid", "suspense"),
        ("悬疑", "mysterious_mid", "unsolved-investigation"),
        ("日常", "warm_slow", "in-the-middle-of-nowhere"),
        ("日常", "warm_mid", "wintery-loop"),
        ("科幻", "mysterious_slow", "ninja-dream"),
        ("科幻", "tense_mid", "insistent-background-loop"),
    ],
)
def test_genre_choices_resolve_real_cc0_recordings(tmp_path, genre, tag, track):
    prefs = [genre] if genre else []
    chain = ResolverChain(bundled_music=True, context=AssetMatchContext(style=tuple(prefs)))
    req = AssetRequest(kind="bgm", tag=tag, tags=prefs)
    assets, licenses, issues = chain.resolve_all({f"bgm.{tag}": (req, "")}, tmp_path)
    assert not issues
    entry = assets[0]
    assert entry.extensions["bundled_music"] and licenses[entry.license_ref].spdx == "CC0-1.0"
    source = ROOT / "plugins/libraries/n2s_story_music/bgm" / f"{track}.ogg"
    assert (tmp_path / entry.file).read_bytes() == source.read_bytes()


@pytest.mark.parametrize(
    "style,tag,expected",
    [
        ("古风", "ancient", "beautiful-forest-orchestra"),
        ("悬疑", "mysterious_mid", "unsolved-investigation"),
        ("日常", "warm_mid", "wintery-loop"),
        ("科幻", "tense_mid", "insistent-background-loop"),
    ],
)
def test_no_project_preferences_use_only_structured_cast_or_location_tags(style, tag, expected):
    cast = EntityTable(
        characters=[EntityCharacter(id="char_a", display_name="甲", style_tags=[style])],
    )
    place = EntityTable(
        locations=[EntityLocation(id="loc_b", display_name="乙", tags=[style])],
    )
    for table in (cast, place):
        context = AssetMatchContext.from_entities(table)
        library = ResolverChain(bundled_music=True, context=context).bundled["bgm"]
        match = library.match(f"bgm.{tag}", AssetRequest(kind="bgm", tag=tag))
        assert match and match[0].rel_file == f"bgm/{expected}.ogg"


def test_unconfirmed_location_and_user_preferences_do_not_seed_an_unwanted_style():
    place = EntityLocation(id="loc_x", display_name="甲", tags=["科幻"], needs_review=True)
    for review, preferences in [(True, []), (False, ["日常"])]:
        place.needs_review = review
        context = AssetMatchContext.from_entities(EntityTable(locations=[place]))
        library = ResolverChain(bundled_music=True, context=context).bundled["bgm"]
        req = AssetRequest(kind="bgm", tag="calm_slow", tags=preferences)
        assert library.match("bgm.calm_slow", req)[0].rel_file == "bgm/forget-me-not.ogg"


@pytest.mark.parametrize("style", [(), ("现代", "科幻"), ("科幻",)])
def test_music_preference_does_not_depend_on_visual_style_or_call_site(style):
    chain = ResolverChain(bundled_music=True, context=AssetMatchContext(style=style))
    for tag, track in [("mysterious_slow", "ninja-dream"), ("legend_mid", "the-hope")]:
        req = AssetRequest(kind="bgm", tag=tag, tags=["科幻"])
        candidate, _ = chain.bundled["bgm"].match(f"bgm.{tag}", req)
        assert candidate.rel_file == f"bgm/{track}.ogg"


def test_tempo_fallback_keeps_compound_theme_and_never_extends_a_specific_alias(tmp_path):
    req = AssetRequest(kind="bgm", tag="quiet_orbit_fast")
    files = {
        "a": ("quiet_orbit_slow", ["preferred"]),
        "b": ("quiet_orbit_mid", []),
        "c": ("quiet_city_fast", ["preferred"]),
        "d": ("other_mid", ["quiet_orbit_slow"]),
    }
    entries = []
    for name, (primary, tags) in files.items():
        (tmp_path / f"{name}.wav").write_bytes(make_silent_wav(200))
        entries.append({"kind": "bgm", "file": f"{name}.wav", "tag": primary, "tags": tags})
    atomic_write_json(tmp_path / "library.json", {"assets": entries})
    library = LocalLibraryResolver([tmp_path])
    req.tags = ["preferred"]
    [(candidate, score)] = library.best_matches("bgm.quiet_orbit_fast", req)
    assert candidate.item.tag == "quiet_orbit_mid" and score == 0.65
    assert not library.match(
        "bgm.quiet_orbit_custom", AssetRequest(kind="bgm", tag="quiet_orbit_custom")
    )
    assert not LocalLibraryResolver([tmp_path], min_score=0.75).match("bgm.quiet_orbit_fast", req)
    assert library.match("a", req)[0].rel_file == "a.wav"


def test_sfx_search_labels_never_override_an_explicit_recording_identity():
    req = AssetRequest(kind="sfx", tag="wood_hit")
    other = LibraryAssetItem(kind="sfx", file="a.wav", tag="wood_break", tags=["wood_hit"])
    assert score_candidate("sfx.wood_hit", req, other) == 0
    assert (
        score_candidate("sfx.wood_hit", req, other.model_copy(update={"tag": "wood_hit_03"})) == 1
    )
    assert score_candidate("sfx.wood_hit", req, other.model_copy(update={"tag": "wood_hit_x"})) == 0


def test_build_uses_genre_metadata_without_external_libraries_and_rematches(tmp_path):
    source = tmp_path / "relay.txt"
    source.write_text("指示灯亮了。键盘声响起。", encoding="utf-8")
    ws = init_workspace(source, tmp_path / "relay.n2s")
    for genre, title in [("科幻", "contemplation-0"), ("日常", "forget-me-not")]:
        atomic_write_json(ws.root / "work.json", {"asset_plan": {"music_preference": genre}})
        pkg, report = build_workspace(ws)
        assert report.ok
        track = next(a for a in pkg.assets if a.kind == "bgm")
        assert track.extensions["bundled_music"] and track.request.tags == [genre]
        path = ROOT / "plugins/libraries/n2s_story_music/bgm" / f"{title}.ogg"
        assert (pkg.root / track.file).read_bytes() == path.read_bytes()
        cue = next(a for a in pkg.assets if a.kind == "sfx")
        assert cue.request.tag == "keyboard" and cue.extensions["bundled_sfx"]
