"""Build a relocatable Windows x64 Studio from a clean set of tracked resources."""

import argparse
import configparser
import hashlib
import importlib.metadata
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from pathlib import Path

from packaging.requirements import Requirement
from PIL import Image

from n2s import __version__
from n2s.core.loader import load_package
from n2s.core.models import StoryPackage
from n2s.player.archive import check_playback_package

ROOT = Path(__file__).resolve().parents[1]
GODOT = Path("runtimes/godot-player")
# https://www.python.org/downloads/release/python-3146/ (Windows embeddable, x64).
PYTHON_SHA256 = "df901e84a896ff1ee720ad03377e0c8d8c2244fda79808aeeaff6316df1cb75c"
NAME = "Novel2StageStudio"
DEMO_GROUPS = (("fourth-key",), ("qiyun-rain",), ("wenjiu",))


def copy_runtime(engine: Path, python_zip: Path) -> None:
    if sys.version_info[:2] != (3, 14) or sys.maxsize <= 2**32 or sys.platform != "win32":
        raise RuntimeError("请使用 Windows x64 Python 3.14 并安装项目开发依赖")
    if hashlib.sha256(python_zip.read_bytes()).hexdigest() != PYTHON_SHA256:
        raise ValueError("请提供官网原版 python-3.14.6-embed-amd64.zip")
    with zipfile.ZipFile(python_zip) as archive:
        archive.extractall(engine)
    (engine / "python314._pth").write_text(
        "python314.zip\n.\n../python\nLib/site-packages\n", encoding="ascii"
    )
    # Only runtime dependencies and their recorded files. Never copy an entire developer venv.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    pending = list(project["dependencies"])
    copied = set()
    while pending:
        req = Requirement(pending.pop())
        if req.marker and not req.marker.evaluate({"extra": ""}):
            continue
        dist = importlib.metadata.distribution(req.name)
        if dist.version not in req.specifier or not dist.files:
            raise ValueError(f"构建环境依赖不匹配：{req}")
        if dist.name in copied:
            continue
        copied.add(dist.name)
        pending.extend(dist.requires or [])
        for item in dist.files:
            if ".." in item.parts or item.is_absolute() or "__pycache__" in item.parts:
                continue
            if item.name in {"direct_url.json", "RECORD"} or item.suffix in {
                ".pyc",
                ".pth",
                ".exe",
            }:
                continue
            source = Path(item.locate())
            if not source.resolve().is_relative_to(Path(dist.locate_file("")).resolve()):
                raise ValueError(f"依赖中存在外部链接：{item}")
            dest = engine / "Lib/site-packages" / item
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)


def stage_files(out: Path, project: Path) -> None:
    paths = [
        "LICENSE",
        str(GODOT),
        "python/n2s",
        "python/prompts",
        "spec/vocab",
        "plugins/presets",
        "plugins/styles",
        "plugins/libraries/cc0_fx_foley",
        "plugins/libraries/n2s_story_backgrounds",
        "plugins/libraries/n2s_story_music",
    ]
    names = subprocess.check_output(["git", "ls-files", "-z", "--", *paths], cwd=ROOT)
    for name in names.decode("utf-8").strip("\0").split("\0"):
        path = Path(name)
        if path.name.startswith(".env") or path.suffix.lower() in {".epub", ".key"}:
            raise ValueError(f"发现非发行文件：{name}")
        source = ROOT / path
        if not source.is_file() or not source.resolve().is_relative_to(ROOT):
            raise ValueError(f"缺少构建文件或含外部链接：{name}")
        if path.is_relative_to(GODOT):
            dest = project / path.relative_to(GODOT)
        else:
            dest = out / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    shutil.copytree(project / "themes", out / GODOT / "themes")
    shutil.copyfile(project / "fonts/OFL.txt", out / "Fonts-OFL.txt")
    shutil.copyfile(project / "ui/icons/LICENSE", out / "Icons-LICENSE.txt")


def _story_content(pkg: StoryPackage) -> tuple:
    # 不同画风可以重新安排镜头和站位，正文、跳转和音乐切换点必须一致。
    scenes = {}
    for key, scene in pkg.scenes.items():
        blocks = []
        for block in scene.blocks:
            if block.type == "command":
                if block.command == "music":
                    blocks.append((block.action, block.asset, block.fade))
            elif block.type != "effect":
                blocks.append(
                    block.model_dump(exclude={"action", "expression", "layout", "extensions"})
                )
        scenes[key] = (scene.chapter_id, scene.next, blocks)
    music = {a.id: a.sha256 for a in pkg.assets if a.kind == "bgm"}
    return pkg.manifest.entry_scene, pkg.chapters, scenes, music


def _stage_demo(source: Path, examples: Path, edition: str) -> StoryPackage:
    story = examples / f"{edition}.storypack"
    poster = examples / f"{edition}.webp"
    for target in (story, poster):
        path = source / target.name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"缺少示例文件或文件是符号链接：{path}")
        shutil.copyfile(path, target)
    with Image.open(poster, formats=["WEBP"]) as image:
        image.load()
    pkg = load_package(story)
    check_playback_package(pkg, public=True)
    return pkg


def stage_demos(source: Path, examples: Path) -> None:
    examples.mkdir(parents=True, exist_ok=True)
    ids = set()
    for editions in DEMO_GROUPS:
        reference = None
        for edition in editions:
            pkg = _stage_demo(source, examples, edition)
            if pkg.manifest.package_id in ids:
                raise ValueError(f"{edition} 与其他示例共用存档编号")
            ids.add(pkg.manifest.package_id)
            if len(editions) == 1:
                continue
            content = _story_content(pkg)
            if reference is not None and content != reference:
                raise ValueError(f"{edition} 与 {editions[0]} 的剧情或配乐不一致")
            reference = content


def build(godot: Path, template: Path, python_zip: Path, target: Path) -> None:
    if target.exists():
        raise FileExistsError(f"请为本次构建选择新文件名：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="n2s-win-", dir=target.parent) as scratch:
        temp = Path(scratch)
        out = temp / NAME
        project = temp / "godot"
        stage_demos(ROOT / "examples", out / "examples")
        stage_files(out, project)
        copy_runtime(out / "engine", python_zip)
        env = {
            **os.environ,
            "APPDATA": str(temp / "profile"),
            "LOCALAPPDATA": str(temp / "profile"),
        }
        command = [str(godot.resolve()), "--headless", "--path", str(project)]
        # Let Godot embed the project icon in the EXE, keeping Studio's PCK separate.
        preset_file = project / "export_presets.cfg"
        presets = configparser.ConfigParser(interpolation=None)
        presets.read(preset_file, encoding="utf-8")
        windows = next(s for s in presets.values() if s.get("name") == '"Windows Desktop"')
        options = presets[f"{windows.name}.options"]
        options["custom_template/release"] = f'"{template.resolve(strict=True).as_posix()}"'
        options["binary_format/embed_pck"] = "false"
        with preset_file.open("w", encoding="utf-8") as stream:
            presets.write(stream)
        subprocess.run([*command, "--import"], check=True, env=env, timeout=240)
        subprocess.run(
            [*command, "--export-release", "Windows Desktop", str(out / f"{NAME}.exe")],
            check=True,
            env=env,
            timeout=240,
        )
        if not (out / f"{NAME}.pck").is_file():
            raise RuntimeError("便携版缺少独立的 PCK 文件")
        subprocess.run(
            [
                str(out / "engine/python.exe"),
                "-B",
                "-m",
                "n2s.cli.main",
                "validate",
                str(out / "plugins"),
                "--strict",
            ],
            check=True,
            cwd=temp,
            env=env,
            timeout=90,
        )
        (out / "使用说明.txt").write_text(
            f"Novel2Stage {__version__} · Windows x64\n\n"
            "1. 把压缩包完整解压到可写文件夹，双击 Novel2StageStudio.exe。\n"
            "2. 在书架上选《废部前夜的第四把钥匙》《栖云峰夜雨》或《温酒斩华雄》卡通版。"
            "三个案例分别存档。\n"
            "3. 想做自己的游戏，点「导入小说」。手边没文件可以点「试试示例小说」。\n"
            "4. 在「概览」点「快速试玩」看开头约 3000 字。试玩不会保存到正式作品。\n"
            "5. 在「章节」勾选要做的章节，点「完整生成」，完成后点「桌面试玩」。\n\n"
            "空格翻页，V 切换阅读模式，Shift + V 对照原文。可在设置里调整对话框高度。\n"
            "从工坊试玩正式作品时，停在分错人的台词上按 E 可以改说话人。\n"
            "收到 .storypack 文件，回书架点「导入故事包」即可打开。\n\n"
            "打不开时先检查是否完整解压，确认同目录有 .pck 文件和 engine 文件夹。\n"
            "升级前退出工坊，备份 workspaces 文件夹，再把它复制到新版本的程序旁。\n"
            "这里有你的原文和设置。请只分享导出的作品，先确认正文和素材的分发权。\n"
            "帮助与常见问题 https://github.com/cyan063/Novel2Stage#readme\n"
            "Godot 许可 https://godotengine.org/license/\n",
            encoding="utf-8-sig",
        )
        staged = temp / "studio.zip"
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(out.rglob("*")):
                if file.is_file() and "__pycache__" not in file.parts:
                    archive.write(file, file.relative_to(temp))
        # Run the actual exported executable in an empty working directory after sealing the ZIP.
        env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        for key in ("PYTHONPATH", "PYTHONHOME", "N2S_PYTHON", "N2S_GODOT_BIN"):
            env.pop(key, None)
        env["TEMP"] = env["TMP"] = str(temp)
        for probe in ("--smoke-test", "--workshop-roundtrip"):
            subprocess.run(
                [str(out / f"{NAME}.exe"), "--headless", "--", probe],
                check=True,
                cwd=temp,
                env=env,
                timeout=120,
            )
            # 等待托管引擎正常退出并释放映像，防止清理暂存目录时仍有 DLL 被占用。
            deadline = time.monotonic() + 10
            while True:
                try:
                    (out / "engine/python.exe").open("r+b").close()
                    break
                except PermissionError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.1)
        if any(temp.glob("n2s-*/trial-*.n2s")):
            raise RuntimeError("退出工坊后仍有临时试玩工程")
        if not any((out / "workspaces").glob("*.n2s/build/*/manifest.json")):
            raise RuntimeError("便携版未在独立目录完成离线生成")
        staged.rename(target)
    print(f"Windows Studio: {target} ({target.stat().st_size / 1024**2:.1f} MiB)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--godot", required=True, type=Path)
    parser.add_argument("--template", required=True, type=Path)
    parser.add_argument("--python-zip", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "dist/Novel2StageStudio-x64.zip")
    args = parser.parse_args()
    build(args.godot, args.template, args.python_zip, args.output.resolve())
