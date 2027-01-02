# 开发指南

[项目首页](../README.md) · [编排流程](#编排流程) · [运行测试](#运行测试) · [打包](#打包-windows-版)

## 从源码启动工坊

需要 Python 3.11 或更高版本，以及 Godot 4.7。在仓库根目录打开 PowerShell，运行以下命令。

**安装 Python 依赖**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

**导入资源并启动**

将 Godot 编辑器解压到 `.tools/godot/`。下面以 Godot 4.7.2 为例，其他安装位置请修改第一行的路径。

```powershell
$env:N2S_GODOT_BIN = (Resolve-Path .\.tools\godot\Godot_v4.7.2-stable_win64.exe).Path
& $env:N2S_GODOT_BIN --headless --path .\runtimes\godot-player --import
.\.venv\Scripts\n2s.exe app
```

首次启动或更换 Godot 版本时，运行一次 `--import` 导入字体和图片。之后可直接运行 `.\.venv\Scripts\n2s.exe app`。如果 Godot 安装在其他目录，重新打开终端后需要再次设置 `N2S_GODOT_BIN`。

## 离线编排示例

这一步只需要 Python 环境。下面的命令会导入[示例原文](../python/tests/fixtures/wenjiu.txt)，生成故事包并记录播放过程。如果已有 `build/demo.n2s` 工程，请更换输出路径。

```powershell
.\.venv\Scripts\n2s.exe init python/tests/fixtures/wenjiu.txt -o build/demo.n2s --title "温酒斩华雄"
.\.venv\Scripts\n2s.exe build build/demo.n2s --offline
.\.venv\Scripts\n2s.exe play build/demo.n2s --autoplay --trace build/demo.jsonl
```

如果 `build/demo.jsonl` 的最后一行包含 `playback_ended`，说明已播放至结尾。要在 Godot 中查看画面，请先导入资源，再运行以下命令。

```powershell
.\.venv\Scripts\n2s.exe play build/demo.n2s --godot
```

书架上的[《废部前夜的第四把钥匙》](../examples/fourth-key/)、[《栖云峰夜雨》](../examples/qiyun-rain/)和《温酒斩华雄》卡通版都经过人工分镜。即使使用同一段原文，自动生成的场景划分、立绘和配乐也会有所不同。前两篇另附原文、演出剧本与美术资料。

## 编排流程

[编排程序](../python/n2s/pipeline/runner.py)先切分原文并记录每个片段的位置。启用文本模型后，模型会参与人物识别、场景划分和说话人判断，程序负责核对原文引用和编号。离线生成时，归属不明的对白可能标为「待确认」。

示例工程将中间结果保存在 `build/demo.n2s/artifacts/`。

| 文件 | 记录的内容 |
| --- | --- |
| `00_source.json` | 原文片段、编号和字符位置 |
| `20_entities.json` | 人物及其不同称呼 |
| `30_scenes.json` | 场景范围及其包含的原文片段 |
| `40_annotations.json` | 旁白、对白和对应的说话人 |
| `50_staging.json` | 人物出入场和站位 |
| `60_direction.json` | 镜头、声音等演出安排 |

[Godot 播放器](../runtimes/godot-player/scripts/stage/interactive_player.gd)按场景执行指令。一句台词之前可能有多条入场或换景指令，因此播放顺序和原文编号并不一一对应。

### 排查台词归属错误

1. 在 `build/demo.n2s/build/wenjiu.storypack/story/scenes/` 中找到这句台词，读取 `source_refs` 里的 `segment` 编号。
2. 用编号在 `00_source.json` 中核对原文，在 `40_annotations.json` 中核对说话人。若同一人被拆成了多个角色，再检查 `20_entities.json` 中的称呼。
3. 对照场景指令和 `build/demo.jsonl` 中的播放记录，确认错误最早出现在哪一步。

在工坊的「桌面试玩」中按 <kbd>E</kbd> 修改说话人，修正会保存到工程的 `overrides.json`。如果直接编辑生成目录中的 JSON，下次生成时可能会覆盖这些改动。

## 运行测试

首次测试前，在干净的工作区解压[测试数据](../python/tests/fixtures/reference.zip)。解压会写入 `examples/`、`eval/` 和 `mods/` 下的测试目录。若这些目录中已有本地修改，请先备份。运行工坊和打包都无需解压测试数据。

```powershell
.\.venv\Scripts\python.exe -m zipfile -e python/tests/fixtures/reference.zip .
.\.venv\Scripts\ruff.exe check python tools/build_windows.py
.\.venv\Scripts\ruff.exe format --check python tools/build_windows.py
.\.venv\Scripts\n2s.exe schema check
.\.venv\Scripts\n2s.exe validate examples/fourth-key.storypack --strict --public
.\.venv\Scripts\n2s.exe validate examples/qiyun-rain.storypack --strict --public
.\.venv\Scripts\n2s.exe validate examples/wenjiu.storypack --strict --public
.\.venv\Scripts\pytest.exe python/tests eval/tests
```

修改故事包模型后，先运行 `n2s schema export`，再检查生成的格式文件。修改[词表](../spec/vocab)时，请同步更新 [Godot 使用的副本](../runtimes/godot-player/vocab)。

## 打包 Windows 版

在 64 位 Windows 上使用 Python 3.14 创建虚拟环境，并安装开发依赖。准备版本一致的 Godot 编辑器和 Windows x64 发布模板，以及 [Python 3.14.6 嵌入式发行包](https://www.python.org/downloads/release/python-3146/)（Windows embeddable package，64 位）。保留 Python 压缩包，无需解压。

```powershell
.\.venv\Scripts\python.exe tools\build_windows.py `
  --godot .\.tools\godot\Godot_v4.7.2-stable_win64_console.exe `
  --template .\build\windows_release_x86_64.exe `
  --python-zip .\build\python-3.14.6-embed-amd64.zip `
  --output .\dist\Novel2StageStudio-0.1.0-win64.zip
```

[打包脚本](../tools/build_windows.py)收集 Git 跟踪的程序文件，以及[三个案例](../examples)的故事包和同名封面。构建时会逐个校验公开发行信息和封面，检查存档编号是否互相独立。导出的工坊会依次打开三个案例，再从一段文本离线生成一部作品。如果目标 ZIP 已存在，请更换输出文件名。
