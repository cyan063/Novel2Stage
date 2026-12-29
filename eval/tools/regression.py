"""Run the offline regression suite from the project root using its development environment."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from dialogue_cases import ROOT, fingerprint


def run(*args):
    subprocess.run([sys.executable, *map(str, args)], cwd=ROOT, check=True)


def package_digest(folder):
    """Compare all playable files. Only the generation log and build time vary per run."""
    digest = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        key = path.relative_to(folder).as_posix()
        if key == "provenance/generation-runs.json":
            continue
        data = path.read_bytes()
        if key == "manifest.json":
            manifest = json.loads(data)
            manifest.pop("created_at", None)
            data = json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()
        digest.update(key.encode() + b"\0" + hashlib.sha256(data).digest())
    return digest.hexdigest()


def playback_digests(long_run):
    """Compare every event and ignore JSON whitespace and line-ending differences."""
    traces = {}
    for mode in ("full", "batch"):
        path = long_run / f"{mode}.trace.jsonl"
        if path.is_file():
            digest = hashlib.sha256()
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    event = json.dumps(json.loads(line), sort_keys=True, ensure_ascii=False)
                    digest.update(event.encode("utf-8") + b"\n")
            traces[mode] = digest.hexdigest()
    return traces


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, help="Earlier summary.json to compare")
    parser.add_argument("--gutenberg", type=Path, help="Include the local 18-chapter benchmark")
    parser.add_argument("--godot", type=Path, help="Play the long benchmark in Godot")
    parser.add_argument("--samples-only", action="store_true", help="Only run the literary cases")
    args = parser.parse_args()
    if args.godot and not args.gutenberg:
        parser.error("--godot requires --gutenberg")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    revision = fingerprint()
    if not args.samples_only:
        run("-m", "ruff", "check", "python")
        run("-m", "ruff", "format", "--check", "python")
        run("-m", "n2s.cli.main", "schema", "check")
        for book in ("minimal", "effects-showcase", "kongyiji", "guxiang", "zhufu"):
            options = ["--public"] if book in ("kongyiji", "guxiang", "zhufu") else []
            run("-m", "n2s.cli.main", "validate", f"examples/{book}", "--strict", *options)
        run("-m", "pytest", "-q", "-rs", "--basetemp", out / "pytest")

    cases = {}
    for split in ("dev", "holdout", "classics"):
        run(
            "eval/tools/dialogue_cases.py",
            "--split",
            split,
            "--out",
            out,
            "--frozen-hash",
            revision,
        )
        for path in sorted((out / split).glob("*/result.json")):
            result = json.loads(path.read_bytes())
            (package,) = (path.parent / "work.n2s/build").glob("*.storypack")
            cases[f"{split}/{result['case']}"] = {
                k: result[k]
                for k in ("correct", "wrong", "unknown", "missing_segments", "requests")
            }
            cases[f"{split}/{result['case']}"]["package"] = package_digest(package)
    if args.gutenberg:
        options = ["--godot", args.godot.resolve()] if args.godot else []
        run(
            "eval/tools/long_dialogue.py",
            "--out",
            out / "long",
            "--gutenberg",
            args.gutenberg.resolve(),
            *options,
        )
        for mode in ("full", "batch"):
            (package,) = (out / f"long/{mode}.n2s/build").glob("*.storypack")
            cases[f"long/{mode}"] = {"package": package_digest(package)}
    playback = playback_digests(out / "long") if args.godot else {}
    (out / "summary.json").write_text(
        json.dumps(
            {"pipeline_hash": revision, "cases": cases, "playback": playback},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    if args.baseline:
        previous = json.loads(args.baseline.read_bytes())
        prior = previous["cases"]
        changed = [
            key for key in sorted(cases.keys() | prior.keys()) if cases.get(key) != prior.get(key)
        ]
        if playback:
            prior_playback = previous.get("playback")
            if prior_playback is None:
                prior_playback = playback_digests(args.baseline.parent / "long")
            if prior_playback and playback != prior_playback:
                changed.append("Godot playback traces")
        if changed:
            raise SystemExit("Changed or missing regression cases: " + ", ".join(changed))
    print(f"Verified {len(cases)} offline builds. Report: {out / 'summary.json'}")


if __name__ == "__main__":
    main()
