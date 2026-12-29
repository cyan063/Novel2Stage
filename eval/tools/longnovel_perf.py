"""Offline long-book benchmark. Run from the repository root with PYTHONPATH=python.

    python eval/tools/longnovel_perf.py prepare
    python eval/tools/longnovel_perf.py bench --repeat 5 --profile
    python eval/tools/longnovel_perf.py bench resume  # Optional, requires Godot 4
    python eval/tools/longnovel_perf.py prepare --snapshot whole --built 150
    python eval/tools/longnovel_perf.py bench fix load validate --snapshot whole

Preparation creates reusable snapshots in build/longnovel. Use --snapshot NAME
on both commands to compare independent builds. Each sample starts a fresh
interpreter. Setup, copying, and the extra cProfile samples are untimed.
"""

import argparse
import cProfile
import json
import os
import random
import runpy
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "build" / "longnovel"
CHARS, CHAPTERS, BUILT = 2_000_000, 150, 32
SEEDS = {
    "import": None,
    "ready": None,
    "first": "import",
    "append": "first",
    "extend": "book",
    "reuse": "book",
    "fix": "book",
    "resume": "book",
    "load": "book",
    "fresh": "book",
    "validate": "book",
}


def manuscript() -> str:
    """Exactly CHARS normalized code points, including headings and line breaks."""
    rng = random.Random(314159)
    names = "许澄 方林 陆遥 叶舟 陈夏 韩青 林乔 周越".split()
    places = "旧站 河谷 山城 客栈 码头 矿区 林场 灯塔".split()
    things = "账册 矿样 行李 照片 地图 封条 手稿 车票".split()
    chapters = []
    length, extra = divmod(CHARS - CHAPTERS + 1, CHAPTERS)
    for number in range(1, CHAPTERS + 1):
        place = rng.choice(places)
        text = f"第{number}章 {place}来信"
        size = length + (number <= extra)
        while len(text) < size:
            a, b, c = rng.sample(names, 3)
            obj = rng.choice(things)
            town = rng.choice(places)
            hour = rng.randrange(1, 13)
            paragraphs = [
                f"\n\n{place}那条窄巷刚刚清扫过，石阶上还积着一层薄薄的水。"
                f"{a}在墙边摊开随身的笔记，逐行核对从{town}送来的清单，"
                f"直到翻过最后一页，才发现写着{obj}的那栏没有签名。",
                f"\n\n{b}问：“昨天{hour}点以前，来取{obj}的到底有几个人？”",
                f"\n\n{c}说：“我只见过两个。你还记得从{town}调来的那个年轻人吗？”",
                f"\n\n{a}沿着屋檐走了几步，停在那辆空车旁边。"
                f"几只麻雀争着啄食缝隙里的谷粒，远处传来一阵模糊的钟声。",
                f"\n\n{a}说：“再等一刻钟吧，{b}。等送信的人回来，我们就去{town}。”",
                f"\n\n“好，那就按你说的办。”{b}答道。",
            ]
            for paragraph in paragraphs:
                left = size - len(text)
                if left < len(paragraph) + 3:
                    text += ("街角的灯光渐渐暗了下来" * 10)[: left - 1] + "。"
                    break
                text += paragraph
        chapters.append(text)
    result = "\n".join(chapters)
    assert len(result) == CHARS
    return result


def peak_mib() -> float:
    if os.name == "nt":
        import ctypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("faults", ctypes.c_ulong),
                ("peak", ctypes.c_size_t),
                ("rest", ctypes.c_size_t * 7),
            ]

        info = Counters()
        if not ctypes.windll.psapi.GetProcessMemoryInfo(
            ctypes.c_void_p(-1), ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise ctypes.WinError()
        return info.peak / 2**20

    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (
        2**20 if sys.platform == "darwin" else 1024
    )


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise RuntimeError("Benchmark must stay offline")


def save_fix(studio, payload: dict) -> None:
    result = studio.add_project_override("story", payload)
    assert result["rebuild"]["ok"] and len(result["affected_scenes"]) == 1
    assert result["rebuild"]["scenes"] == result["affected_scenes"]


def resume(studio, folder: Path) -> dict[str, float]:
    """Godot measures from the button press through the first frame back on the edited line."""
    from n2s.cli.main import _resolve_godot_bin

    godot = _resolve_godot_bin()
    if not godot:
        raise RuntimeError("Set N2S_GODOT_BIN to a local Godot 4 executable")
    command = [
        str(godot),
        "--headless",
        "--offline",
        "--path",
        str(Path(__file__).resolve().parents[2] / "runtimes/godot-player"),
        "--script",
        str(Path(__file__).with_name("longnovel_resume.gd").resolve()),
        "--",
        folder.as_posix(),
    ]
    local = folder / "local"
    local.mkdir()
    env = {**os.environ, **dict.fromkeys(("APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME"), str(local))}
    log = folder / "godot.log"
    request = folder / "request.json"
    with (
        log.open("wb") as out,
        subprocess.Popen(command, env=env, stdout=out, stderr=subprocess.STDOUT) as process,
    ):
        try:
            deadline = time.monotonic() + 120
            while not request.is_file() and process.poll() is None:
                if time.monotonic() > deadline:
                    raise TimeoutError(log.read_text(encoding="utf-8"))
                time.sleep(0.01)
            if request.is_file():
                save_fix(studio, json.loads(request.read_bytes()))
                (folder / "done").touch()
            process.wait(timeout=120)
        finally:
            if process.poll() is None:
                process.kill()
    output = log.read_text(encoding="utf-8")
    assert process.returncode == 0 and "ERROR:" not in output and "RESUME_OK " in output, output
    return json.loads(output.split("RESUME_OK ", 1)[1].splitlines()[0])


def measure(phase: str, folder: Path, profile: bool) -> None:
    sys.addaudithook(offline)
    root = folder.parent
    timer = cProfile.Profile() if profile else None
    pack = folder / "story.n2s" / "build" / "story.storypack"
    if phase != "validate":
        from n2s.core.loader import load_package
        from n2s.pipeline.runner import build_chapter_selection, load_workspace
        from n2s.studio import StudioService
        from n2s.studio.models import ImportProjectRequest

    if phase == "validate":
        sys.argv = ["n2s", "validate", str(pack), "--strict"]
    elif phase in {"import", "ready"}:
        request = ImportProjectRequest(
            source_path=str(root / "story.txt"), project_slug="story", encoding="utf-8"
        )
    else:
        meta = json.loads((root / "chapters.json").read_bytes())
        built = meta.get("built", BUILT)
        ws = load_workspace(folder / "story.n2s")
        assert ws.default_pack_dir == pack
        if phase in {"fix", "resume"}:
            change = json.loads((root / "change.json").read_bytes())
    if phase in {"import", "ready", "fix", "resume"}:
        studio = StudioService(folder, settings_path=folder / "settings.json")

    readings = {}
    if timer:
        timer.enable()
    start = time.perf_counter()
    if phase in {"import", "ready"}:
        preview = studio.projects.preview_import(request)
        project = studio.import_project(request)
        overview = studio.get_chapters("story")
        assert preview["total_chapters"] == overview["total"] == CHAPTERS
        assert project["source_stats"]["char_count"] == CHARS
        if phase == "ready":
            job = studio.generate_chapters("story", [0], cumulative=True, offline=True)
            done = studio.jobs.wait(job.job_id, timeout=600)
            assert done is not None and done.status == "succeeded", done
            package = load_package(pack)
            assert len(package.chapters) == 1 and package.scenes
    elif phase in {"first", "append", "extend", "reuse", "book"}:
        begin, end = {
            "first": (0, 1),
            "append": (1, 2),
            "extend": (built, built + 1),
            "reuse": (built - 1, built),
            "book": (1, built),
        }[phase]
        package, report = build_chapter_selection(
            ws, meta["ids"][begin:end], expected_source_sha256=meta["sha256"], llm=None
        )
        assert report.ok and len(package.chapters) == end, report
    elif phase == "fix":
        save_fix(studio, change["payload"])
        package = load_package(pack)
        scene = package.scenes[change["scene"]]
        block = next(b for b in scene.blocks if b.id == change["block"])
        assert block.speaker == change["payload"]["value"]
    elif phase == "resume":
        readings = resume(studio, folder)
    elif phase in {"load", "fresh"}:
        package = load_package(pack)
        assert len(package.chapters) == built
    else:
        try:
            runpy.run_module("n2s.cli.main", run_name="__main__")
        except SystemExit as exc:
            if exc.code:
                raise
    elapsed = time.perf_counter() - start
    if timer:
        timer.disable()
    print(json.dumps({"seconds": elapsed, "peak_mib": peak_mib(), **readings}), flush=True)
    if timer:
        timer.dump_stats(str(root / f"{phase}.prof"))
    if phase in {"fix", "resume"}:
        scenes = pack / "story/scenes"
        baseline = root / "book" / scenes.relative_to(folder)
        rewritten = [
            path.stem
            for path in scenes.glob("*.json")
            if path.stat().st_mtime_ns != (baseline / path.name).stat().st_mtime_ns
        ]
        assert rewritten == [change["scene"]], rewritten
    if phase == "import" and folder == root / "import":
        index = studio.projects._chapter_index(load_workspace(folder / "story.n2s"))
        data = {
            "ids": [c["id"] for c in index["full_chapters"]],
            "sha256": index["full_source_sha256"],
        }
        (root / "chapters.json").write_text(json.dumps(data), encoding="utf-8")
        print({k: v for k, v in project["source_stats"].items() if isinstance(v, int)})
    if phase == "book":
        # Keep the edited line identical as later chapters are added.
        scene = package.scenes[package.chapters[min(built, BUILT) // 2].scene_ids[0]]
        lines = [b for b in scene.blocks if b.type == "dialogue" and b.speaker != "char_unknown"]
        line = lines[len(lines) // 2]
        other = next(b.speaker for b in lines if b.speaker != line.speaker)
        change = {
            "scene": scene.id,
            "block": line.id,
            "payload": {
                "op": "set_speaker",
                "created_at": "2000-01-01T00:00:00+00:00",
                "anchor": {"segment": line.source_refs[0].segment},
                "value": other,
            },
        }
        (root / "change.json").write_text(json.dumps(change), encoding="utf-8")
        print(len(package.scenes), "scenes,", len(package.characters), "characters", change)
    if phase in {"import", "ready", "fix", "resume"}:
        studio.close()


def sample(phase: str, folder: Path, profile: bool = False) -> dict:
    seed = "first" if phase == "book" else SEEDS[phase]
    if seed and folder != folder.parent / seed:
        shutil.copytree(folder.parent / seed, folder, dirs_exist_ok=True)
    command = [sys.executable, __file__, "worker", phase, "--folder", str(folder)]
    if profile:
        command.append("--profile")
    output = subprocess.check_output(command, text=True)
    print(phase, "profile" if profile else "sample", output.strip(), flush=True)
    return json.loads(next(line for line in output.splitlines() if line.startswith('{"seconds"')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "bench", "worker"])
    parser.add_argument("phases", nargs="*")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--snapshot", help="Name of a separate snapshot set under build/longnovel")
    parser.add_argument("--built", type=int, help="Chapters in the prepared book (default 32)")
    parser.add_argument("--folder", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.action == "worker":
        if not args.folder or ROOT not in args.folder.resolve().parents:
            parser.error("Worker directory must be inside build/longnovel")
        measure(args.phases[0], args.folder, args.profile)
        return
    if args.snapshot is not None and not args.snapshot.isalnum():
        parser.error("Snapshot name must contain letters and digits only")
    root = ROOT / args.snapshot if args.snapshot else ROOT
    if args.action == "prepare":
        if args.built is not None and not 2 <= args.built <= CHAPTERS:
            parser.error(f"Choose between 2 and {CHAPTERS} chapters for the book snapshot")
        if root.exists():
            parser.error(f"{root} already exists. Use bench to reuse the snapshots.")
        root.mkdir(parents=True)
        (root / "story.txt").write_text(manuscript(), encoding="utf-8", newline="\n")
        sample("import", root / "import")
        if args.built is not None:
            path = root / "chapters.json"
            meta = json.loads(path.read_bytes())
            path.write_text(json.dumps({**meta, "built": args.built}), encoding="utf-8")
        for phase in ("first", "book"):
            sample(phase, root / phase)
        return
    if args.built is not None:
        parser.error("--built sets the book size during prepare")
    if args.repeat < 1 or not (root / "change.json").is_file():
        parser.error("Prepare snapshots before benchmarking and specify at least one repeat")
    phases = args.phases or [p for p in SEEDS if p != "resume"]
    if json.loads((root / "chapters.json").read_bytes()).get("built") == CHAPTERS:
        if "extend" in args.phases:
            parser.error("Cannot append to a complete book")
        if "extend" in phases:
            phases.remove("extend")
    for phase in phases:
        if phase not in SEEDS:
            parser.error(f"Unknown phase {phase}")
        rows = []
        for i in range(args.repeat + int(args.profile)):
            profile = i == args.repeat
            with tempfile.TemporaryDirectory(dir=root) as temp:
                folder = root / "book" if phase in {"load", "validate"} else Path(temp)
                row = sample(phase, folder, profile)
                if phase == "validate" and not profile:
                    pack = folder / "story.n2s/build/story.storypack"
                    start = time.perf_counter()
                    subprocess.run(
                        [sys.executable, "-m", "n2s.cli.main", "validate", str(pack), "--strict"],
                        check=True,
                    )
                    row["cli_seconds"] = time.perf_counter() - start
                if not profile:
                    rows.append(row)
        if rows:
            medians = {k: round(statistics.median(row[k] for row in rows), 4) for k in rows[0]}
            print(
                phase,
                "median",
                medians,
                "max_mib",
                round(max(r["peak_mib"] for r in rows), 2),
                flush=True,
            )


if __name__ == "__main__":
    main()
