"""Playback archives, provenance, and corrupt inputs at the package boundary."""

import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import pytest
from hypothesis import example, given, seed, settings
from hypothesis import strategies as st

from n2s.core import load_package, save_package, validate_package
from n2s.core.io import dump_canonical_json
from n2s.core.loader import is_safe_relative_posix_path
from n2s.player.archive import pack_storypack

SEED = int(os.environ.get("N2S_FUZZ_SEED", "270401"))
MINIMAL = Path(__file__).resolve().parents[3] / "examples/minimal"
INDEX = "provenance/hashes.json"


def _errors(source, **limits):
    result = validate_package(source, strict=True, **limits)
    errors = {issue.code for issue in result.issues if issue.level == "error"}
    assert result.ok == (not errors)
    return errors


def _write_zip(path, entries, compression=ZIP_STORED):
    with ZipFile(path, "w", compression=compression) as archive:
        for name, raw in entries.items():
            archive.writestr(name, raw)


def _editable_files():
    return {
        p.relative_to(MINIMAL).as_posix(): p.read_bytes() for p in MINIMAL.rglob("*") if p.is_file()
    }


@seed(SEED)
@settings(max_examples=24, deadline=None)
@given(
    title=st.text("北βA .𠀀🎐e\u0301", min_size=1, max_size=15),
    public=st.booleans(),
    asset_index=st.integers(0, 1),
    corruption=st.sampled_from(["content", "omission", "unlisted", "no_index"]),
    extra=st.binary(min_size=1, max_size=64),
)
def test_release_roundtrip_limits_and_asset_integrity(
    title, public, asset_index, corruption, extra
):
    pkg = load_package(MINIMAL)
    pkg.manifest.title = title
    asset = pkg.assets[asset_index]
    asset.request.prompt_hint = "editor-only"
    with TemporaryDirectory() as tmp:
        source = Path(tmp) / "source"
        save_package(pkg, source)
        archive = pack_storypack(source, Path(tmp) / "play.storypack", public=public)
        original = archive.read_bytes()
        loaded = load_package(archive)
        assert loaded.manifest.title == title
        assert loaded.assets[asset_index].request.prompt_hint is None
        assert not loaded.embedded_sources
        with ZipFile(archive) as zf:
            data = {name: zf.read(name) for name in zf.namelist()}
        assert not ({"provenance/sources.json", "provenance/normalized.txt"} & data.keys())
        assert json.loads(data[INDEX])["files"] == {
            name: hashlib.sha256(raw).hexdigest() for name, raw in data.items() if name != INDEX
        }
        total = sum(map(len, data.values()))
        largest = max(map(len, data.values()))
        assert not _errors(archive, max_file_bytes=largest, max_unpacked_bytes=total)
        for limits in ({"max_file_bytes": largest - 1}, {"max_unpacked_bytes": total - 1}):
            assert _errors(archive, **limits) == {"ASSET_SIZE_EXCEEDED"}

        (source / asset.file).write_bytes(data[asset.file] + extra)
        with pytest.raises(ValueError, match="ASSET_HASH_MISMATCH"):
            pack_storypack(source, archive, public=public)
        assert archive.read_bytes() == original
        if corruption == "content":
            data[asset.file] += extra
            expected = {"FILE_HASH_MISMATCH", "ASSET_HASH_MISMATCH"}
        elif corruption == "omission":
            del data[asset.file]
            expected = {"HASH_MANIFEST_INVALID", "ASSET_MISSING"}
        elif corruption == "unlisted":
            data["notes.txt"] = extra
            expected = {"HASH_MANIFEST_INVALID"}
            if public:
                expected.add("PRIVATE_FILE")
        else:
            del data[INDEX]
            expected = {"HASH_MANIFEST_MISSING"} if public else set()
        _write_zip(archive, data)
        assert _errors(archive) == expected


@seed(SEED)
@settings(max_examples=35, deadline=None)
@example(digit="²", field=0, suffix="")
@example(digit="４", field=2, suffix="")
@given(
    digit=st.sampled_from(["²", "Ⅷ", "①", "４", "٠", "¼", "🅰"]),
    field=st.integers(0, 2),
    suffix=st.sampled_from(["", "-preview"]),
)
def test_version_components_are_ascii_decimals(digit, field, suffix):
    parts = ["0", "1", "0"]
    parts[field] = digit
    files = _editable_files()
    manifest = json.loads(files["manifest.json"])
    manifest["spec_version"] = ".".join(parts) + suffix
    files["manifest.json"] = dump_canonical_json(manifest)
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "bad.storypack"
        _write_zip(path, files)
        assert _errors(path) == {"SPEC_INCOMPATIBLE"}


@seed(SEED)
@settings(max_examples=24, deadline=None)
@example(member="provenance/normalized.txt", suffix=b"", compression=ZIP_STORED)
@given(
    member=st.sampled_from(["manifest.json", "provenance/normalized.txt", "story/chapters.json"]),
    suffix=st.binary(max_size=40),
    compression=st.sampled_from([ZIP_STORED, ZIP_DEFLATED]),
)
def test_bad_utf8_yields_a_report_at_the_member(member, suffix, compression):
    files = _editable_files()
    files[member] = b"\xff" + suffix
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "bad.storypack"
        _write_zip(path, files, compression)
        report = validate_package(path, strict=True)
        assert not report.ok
        assert report.issues[0].file == member


@seed(SEED)
@settings(max_examples=24, deadline=None)
@example(filename="q", duplicate=True, compression=ZIP_STORED)
@given(
    filename=st.text("qzβ青𠀀", min_size=1, max_size=8),
    duplicate=st.booleans(),
    compression=st.sampled_from([ZIP_STORED, ZIP_DEFLATED]),
)
def test_distinct_archive_names_do_not_hide_duplicate_scene_ids(filename, duplicate, compression):
    files = _editable_files()
    scene = files["story/scenes/sc_0001.json"]
    if not duplicate:
        del files["story/scenes/sc_0001.json"]
    files[f"story/scenes/{filename}.json"] = scene
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "preview.storypack"
        _write_zip(path, files, compression)
        assert _errors(path) == ({"DUPLICATE_ID"} if duplicate else set())


@seed(SEED)
@settings(max_examples=64, deadline=None)
@example(component="", prefix="assets/", suffix="card.png")
@example(component=".", prefix="assets/", suffix="card.png")
@given(
    component=st.sampled_from(["", ".", "..", "\\", "\0", "D:", "ok", "q.z", "甲", "β γ"]),
    prefix=st.sampled_from(["", "assets/", "assets/cards/"]),
    suffix=st.sampled_from(["card.png", "音频.ogg", "b.data"]),
)
def test_member_paths_are_unambiguous_before_normalization(component, prefix, suffix):
    name = f"{prefix}{component}/{suffix}"
    assert is_safe_relative_posix_path(name) == (component in {"ok", "q.z", "甲", "β γ"})


@seed(SEED)
@settings(max_examples=24, deadline=None)
@example(name="a", case="nul")
@example(name="b", case="double")
@given(
    name=st.text("azQβ图", min_size=1, max_size=6),
    case=st.sampled_from(["directory", "double", "duplicate", "nul", "symlink"]),
)
def test_zip_member_names_cannot_be_silently_normalized(name, case):
    files = _editable_files()
    entry = f"assets/{name}/"
    if case == "double":
        entry += "/"
    elif case == "nul":
        entry += "file!alias"
    elif case == "symlink":
        entry = ZipInfo(entry + "link")
        entry.create_system = 3
        entry.external_attr = stat.S_IFLNK << 16
    files[entry] = b""
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "members.storypack"
        _write_zip(path, files)
        if case == "nul":
            path.write_bytes(path.read_bytes().replace(b"file!alias", b"file\0alias"))
        elif case == "duplicate":
            with ZipFile(path, "a") as zf, pytest.warns(UserWarning, match="Duplicate name"):
                zf.writestr(entry, b"")
        assert _errors(path) == (set() if case == "directory" else {"PATH_UNSAFE"})


@seed(SEED)
@settings(max_examples=60, deadline=None)
@example(presentation="verbatim", start=0, delta=1, reverse=False, embedded=True)
@example(presentation="excerpt", start=0, delta=1, reverse=False, embedded=False)
@example(presentation="condensed", start=0, delta=0, reverse=True, embedded=True)
@given(
    presentation=st.sampled_from(["verbatim", "excerpt", "condensed"]),
    start=st.integers(0, 90),
    delta=st.integers(-3, 5),
    reverse=st.booleans(),
    embedded=st.booleans(),
)
def test_source_bounds_are_checked_before_slicing(presentation, start, delta, reverse, embedded):
    pkg = load_package(MINIMAL)
    text = next(iter(pkg.embedded_sources.values()))
    if not embedded:
        pkg.embedded_sources.clear()
    block = next(b for b in pkg.scenes["sc_0001"].blocks if b.type == "narration")
    ref = block.source_refs[0]
    end = len(text) + delta
    if reverse:
        start, end = end, start
    ref.char_start, ref.char_end = start, end
    ref.match = "derived" if presentation == "condensed" else "exact"
    block.presentation = presentation
    block.text = "摘要" if ref.match == "derived" else text[start:end]
    errors = _errors(pkg)
    assert ("SOURCE_TEXT_MISMATCH" in errors) == (not 0 <= start < end <= len(text))


@seed(SEED)
@settings(deadline=None)
@example(mode="verbatim", match="unaligned")
@given(
    mode=st.sampled_from(["verbatim", "excerpt", "condensed"]),
    match=st.sampled_from(["unaligned", "derived", "fuzzy", "exact"]),
)
def test_exact_modes_require_exact_evidence(mode, match):
    pkg = load_package(MINIMAL)
    block = next(b for b in pkg.scenes["sc_0001"].blocks if b.type == "narration")
    block.presentation = mode
    block.source_refs[0].match = match
    assert ("SOURCE_TEXT_MISMATCH" in _errors(pkg)) == (mode != "condensed" and match != "exact")


@seed(SEED)
@settings(max_examples=24, deadline=None)
@example(case="filename", extra=1)
@example(case="number", extra=1)
@example(case="version", extra=1)
@given(
    case=st.sampled_from(["number", "nesting", "version", "truncated", "filename"]),
    extra=st.integers(1, 10),
)
def test_unreadable_input_is_reported_instead_of_raising(case, extra):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "invalid.storypack"
        size = sys.get_int_max_str_digits() + extra
        if case == "number":
            _write_zip(path, {"manifest.json": b"9" * size + b"!"})
        elif case == "nesting":
            _write_zip(path, {"manifest.json": b"[" * (sys.getrecursionlimit() + extra)})
        elif case == "version":
            version = "9" * size + ".0.0"
            _write_zip(path, {"manifest.json": dump_canonical_json({"spec_version": version})})
        else:
            name = "β" * extra
            _write_zip(path, {name: b""})
            data = path.read_bytes()
            if case == "truncated":
                data = data[:-extra]
            else:
                data = data.replace(name.encode(), b"\xff" * len(name.encode()))
            path.write_bytes(data)
        assert _errors(path)
