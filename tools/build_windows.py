"""Build a relocatable Windows x64 Studio from a clean set of tracked resources."""

import argparse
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

ROOT = Path(__file__).resolve().parents[1]
GODOT = Path("runtimes/godot-player")
# https://www.python.org/downloads/release/python-3146/ (Windows embeddable, x64).
PYTHON_SHA256 = "df901e84a896ff1ee720ad03377e0c8d8c2244fda79808aeeaff6316df1cb75c"
NAME = "Novel2StageStudio"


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


def build(godot: Path, template: Path, python_zip: Path, target: Path) -> None:
    if target.exists():
        raise FileExistsError(f"请为本次构建选择新文件名：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="n2s-win-", dir=target.parent) as scratch:
        temp = Path(scratch)
        out = temp / NAME
        project = temp / "godot"
        stage_files(out, project)
        copy_runtime(out / "engine", python_zip)
        env = {
            **os.environ,
            "APPDATA": str(temp / "profile"),
            "LOCALAPPDATA": str(temp / "profile"),
        }
        command = [str(godot.resolve()), "--headless", "--path", str(project)]
        subprocess.run([*command, "--import"], check=True, env=env, timeout=240)
        subprocess.run(
            [*command, "--export-pack", "Windows Desktop", str(out / f"{NAME}.pck")],
            check=True,
            env=env,
            timeout=240,
        )
        shutil.copyfile(template, out / f"{NAME}.exe")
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
        (out / "examples").mkdir()
        shutil.copyfile(ROOT / "examples/wenjiu.webp", out / "examples/wenjiu.webp")
        subprocess.run(
            [
                str(out / "engine/python.exe"),
                "-B",
                "-m",
                "n2s.cli.main",
                "pack",
                str(ROOT / "examples/wenjiu"),
                "--public",
                "--confirm-rights",
                "-o",
                str(out / "examples/wenjiu.storypack"),
            ],
            check=True,
            cwd=temp,
            env=env,
            timeout=90,
        )
        (out / "使用说明.txt").write_text(
            "完整解压到可写目录，双击 Novel2StageStudio.exe。请勿在压缩包内运行。\n"
            "空书架点「立即观看《温酒斩华雄》」即可离线观看。也可打开 examples/wenjiu.storypack。\n"
            "按 V 切换逐字原著、舞台凝练和舞台精简，Shift+V 原位对照原著。\n"
            "导入 TXT、EPUB 或粘贴原文。快速试玩在临时工程中生成所选章节的开篇约 3,000 字。\n"
            "回到原工程选择「完整生成」。正式作品从工坊试玩时可按 E 快修当前段落。\n"
            "作品和设置保存在 workspaces。升级前请备份此目录，切勿分享工程或设置。\n"
            "个人试玩包仅供自己使用。对外分发前请检查作品全文、回看、素材和封面授权。\n"
            "0.1.0 版本。Godot Engine 许可与署名见 https://godotengine.org/license/ 。\n",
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
