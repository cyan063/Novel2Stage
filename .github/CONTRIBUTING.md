# 从源码运行 Novel2Stage

想玩演示或导入自己的小说，直接用 [Windows 便携版](https://github.com/cyan063/Novel2Stage/releases/tag/v0.1.0) 就行。下面用 PowerShell 从源码跑一遍工坊，再拿《温酒斩华雄》的原文做一个能检查的工程。

## 启动工坊

需要 Python 3.11 或更高版本、Godot 4.7。把 Godot 编辑器解压到仓库的 `.tools/godot/`。下面的命令用的是 Windows 64 位 4.7.2，如果你的文件名不同，换成实际路径。在仓库根目录运行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
$env:N2S_GODOT_BIN = (Resolve-Path .\.tools\godot\Godot_v4.7.2-stable_win64.exe).Path
& $env:N2S_GODOT_BIN --headless --path .\runtimes\godot-player --import
.\.venv\Scripts\n2s.exe app
```

`--import` 让 Godot 先处理字体、界面和图片资源。首次检出或换了编辑器版本时跑一次。以后在仓库根目录运行 `.\.venv\Scripts\n2s.exe app` 就能启动。Godot 放在别处也可以，重新打开终端时记得把 `N2S_GODOT_BIN` 指向那个可执行文件。

## 跟着一段原文看编排过程

只需要完成上面的 Python 安装。下面三条命令会新建工程、离线生成，然后从头播放到结尾并记录每一步。已经有同名工程时，先换个输出目录，以免混入以前的修正。

```powershell
.\.venv\Scripts\n2s.exe init python/tests/fixtures/wenjiu.txt -o build/demo.n2s --title "温酒斩华雄"
.\.venv\Scripts\n2s.exe build build/demo.n2s --offline
.\.venv\Scripts\n2s.exe play build/demo.n2s --autoplay --trace build/demo.jsonl
```

打开 `build/demo.jsonl`，最后一行的 `playback_ended` 表示走到了结尾。想实际看画面，运行 `.\.venv\Scripts\n2s.exe play build/demo.n2s --godot`。

这份[原文](../python/tests/fixtures/wenjiu.txt)和书架演示取自同一段小说。我们用以上命令生成了 **2 场**，书架里的成品经过人工分镜，编成了 **25 场**。两边回看都有 202 条记录。自动生成能把故事读完，哪些人该提前入场、哪些对白需要补上说话人，还要作者自己核对。

### 一句台词放错了人，怎么查

在工坊里，先用「桌面试玩」停在那句台词上按 `E` 修正。如果你在调试代码，可以在 `build/demo.n2s/build/wenjiu.storypack/story/scenes/` 搜索这句台词，找到它的 `source_refs`。其中的 `segment` 是这段原文的编号，用它往前查。

| 要确认的事 | 打开工程里的文件 |
| --- | --- |
| 原文有没有切错，引用指向哪段文字 | `artifacts/00_source.json` |
| 两个称呼是否指向同一个人，台词属于哪一场 | `artifacts/20_entities.json` 和 `30_scenes.json` |
| 哪一句被当成旁白，哪一句交给了谁 | `artifacts/40_annotations.json` |
| 人物何时出现、站在哪里，何时切换声音或镜头 | `artifacts/50_staging.json` 和 `60_direction.json` |
| 最终播放器收到了什么 | `build/wenjiu.storypack/story/scenes/` 和演出的 `build/demo.jsonl` |

[Python 编排流程](../python/n2s/pipeline/runner.py)把原文、人物、场景和标注依次交给后面的步骤。开启文本模型时，它会参与身份、说话人和场景判断。程序会核对引用的原文与编号。离线时也能生成，对缺少明确署名的连续对白，可能会留下「待确认」。

[Godot 播放器](../runtimes/godot-player/scripts/stage/interactive_player.gd)读取生成好的指令。原文编号和播放顺序可以不同，一句台词前还可能有入场、换背景等多条指令。工坊把人工修正记在 `overrides.json`。直接改生成目录里的 JSON，下次生成时可能被覆盖。

## 运行测试

[测试资料](../python/tests/fixtures/reference.zip)只在跑测试时需要。第一次请在干净的工作目录解压，它会写入 `examples/`、`eval/` 和 `mods/` 下的测试子目录。如果你改过这些文件，先备份。三个正式演示和封面不在这个压缩包内。

```powershell
.\.venv\Scripts\python.exe -m zipfile -e python/tests/fixtures/reference.zip .
.\.venv\Scripts\ruff.exe check python tools/build_windows.py
.\.venv\Scripts\ruff.exe format --check python tools/build_windows.py
.\.venv\Scripts\n2s.exe schema check
.\.venv\Scripts\n2s.exe validate examples/wenjiu-pixel.storypack --strict --public
.\.venv\Scripts\pytest.exe python/tests eval/tests
```

修改故事包模型后先运行 `n2s schema export`。修改[词表](../spec/vocab)时同步 [Godot 的副本](../runtimes/godot-player/vocab)。

## 打包 Windows 版

在 Git 工作区里使用 64 位 Windows 和 Python 3.14。准备同版本的 Godot 编辑器与 Windows x64 发布模板，以及 [Python 3.14.6 的 Windows embeddable package (64-bit)](https://www.python.org/downloads/release/python-3146/)。嵌入式 Python 的 ZIP 保持原样。

```powershell
.\.venv\Scripts\python.exe tools\build_windows.py `
  --godot .\.tools\godot\Godot_v4.7.2-stable_win64_console.exe `
  --template .\build\windows_release_x86_64.exe `
  --python-zip .\build\python-3.14.6-embed-amd64.zip `
  --output .\dist\Novel2StageStudio-0.1.0-win64.zip
```

[构建脚本](../tools/build_windows.py)从 Git 已跟踪的运行文件和 [三套演示](../examples) 打包。它会核对剧情、配乐和独立存档编号，再实际启动导出的程序，打开三版故事并离线生成一部作品。同名 ZIP 已存在时，换个输出文件名即可。

[返回使用说明](../README.md)
