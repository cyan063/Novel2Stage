# Novel2Stage (`n2s`)

**Novel2Stage（n2s）** 将中文小说或剧本转换为可交互播放的视觉小说故事包（`.storypack`）。可以在 Godot 创作工坊里导入、生成、观看和修订，也可以用 Python 命令行批量构建。离线即可开始。

[快速开始](docs/guides/quickstart.md) · [项目流程与伪代码](docs/guides/project_flow.md) · [实施进度与待验收项](SOUL_IMPLEMENTATION_PLAN.md#进度总览) · [人物识别评测](eval/reports/phase1_quality.md) · [双端播放实测](eval/reports/phase1_playback.md)

> **📦 免安装桌面版下载**：普通读者与创作者请前往 **[GitHub Releases](https://github.com/cyan063/Novel2Stage/releases/latest)** 下载 `Novel2StageStudio-0.1.0-win64.zip`，完整解压后双击 `Novel2StageStudio.exe` 即可离线体验（请勿下载仅有源码的 `Source code`）。

---

## 核心特性

- **人物与对白**　按章提取人物，核验别名和局部简称。配角补录后，只复核相关对话中仍未知的应答。追加章节会沿用有依据的身份和揭名进度。
- **舞台与原文**　Godot 和网页都可按 `V` 切换逐字原著、舞台凝练和舞台精简。按 `Shift+V` 或点「原著」在当前页对照，按同一键返回。默认凝练保留正文叙述，精简把已演出的铺垫留给舞台，用原句交代长过场。
- **通用舞台特效库**　Godot 内置 [11 类 120 种特效](docs/guides/quickstart.md#通用舞台特效库)。可按剧情自动编排，也可在演出页搜索、预览并插入。
- **素材与声音**　没有外部素材时可用占位图、内置配乐和[剧情音效](plugins/libraries/cc0_fx_foley/README.md)。工坊可按题材统一[作品画风、参考图和美术预算](docs/guides/quickstart.md#先试一张再批量制作)，支持生成、预览和采纳信物及事件插画。Godot 支持离线合成语气词、录音播放和人声期间自动压低背景音乐。
- **观看与审校**　新作品默认关闭自动探索。可直接观看，在工坊完整预览中按 `E` 快修，或用 `n2s review` 对照原文集中审校。修订保存在 `overrides.json`。
- **交付**　可打包单文件故事包，也可从工坊导出 Windows 独立作品和静态网页目录。

---

## 快速开始

将 Windows x64 便携包完整解压到可写目录，双击 `Novel2StageStudio.exe`。在空书架可以直接体验[《三国演义 · 温酒斩华雄》](examples/wenjiu.md)，也可以导入 TXT 或 EPUB，点「⚡ 快速试玩」先看所选章节的开篇（最多 3,000 字）。无需另装 Python 或 Godot，也可以不配置模型密钥。升级前请备份解压目录中的 `workspaces/`，其中包含原文、创作工程和本机设置。

从源码运行时，在仓库根目录打开 PowerShell。构建需要 Python 3.11 或更高版本，桌面工坊与播放器使用 Godot 4.7。

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
```

### 启动桌面工坊

将 Godot 放入 `.tools/godot/`，或让系统能通过 `godot4`、`godot` 找到它。也可将环境变量 `N2S_GODOT_BIN` 设为可执行文件的完整路径。

```powershell
.\.venv\Scripts\n2s app
```

### 直接试玩《三国演义 · 温酒斩华雄》

无需模型密钥。工坊空书架可直接观看[内置展演本](examples/wenjiu.md)，已有作品时可打开随包的 `examples/wenjiu.storypack`。从源码运行可用以下命令。

```powershell
.\.venv\Scripts\n2s play examples/wenjiu --godot
```

[快速开始指南](docs/guides/quickstart.md)以《孔乙己》为例，演示离线构建、原文对照、审校、校验和打包。

---

## 工坊快修与独立导出

从工坊打开当前作品的完整预览，按 `E` 或点“快修此句”，遇到多句同页，先选要修订的原句。可以改说话人、标为暂不确认，或在对白和心声之间切换。修改写入工程的 `overrides.json`。刷新会清空旧版本的回退记录。独立播放器和其他工程的预览不提供写入入口。

生成可玩章节后，在首页选中作品或进入作品概览，点击“桌面试玩”或“网页试玩”。网页试玩会打开默认浏览器，使用仅本机可访问的地址。试玩期间请保持工坊运行。修改后刷新网页可加载最新生成的故事包。重启工坊后端口可能变化，旧地址的浏览器存档不会迁移到新地址。

在作品概览点“发布游戏”，选择用途、平台和导出位置，然后点“开始导出”。默认“个人试玩”仅供自己使用。对外分享时选择“公开发行”，核实原著和素材授权后勾选确认。每次导出会新建作品文件夹，已有版本会保留。导出只生成本地文件，不会上传。

新导出仅打包播放文件，保留已制作章节的台词与原文回看。旧包可能携带全书原文和生成记录，分享前请重新导出并检查成品。只分发下表对应的文件，勿分享工程和设置目录。许可检查不能代替权利人授权。

| 勾选项 | 交付内容 |
| --- | --- |
| Windows 桌面版 | 分发整个 `windows/` 目录，保留应用程序、配套文件和 `game.storypack` |
| 网页版 | 将整个 `web/` 目录部署到静态 HTTP 服务器。作品页入口是 `index.html`，直接游玩入口是 `play.html` |
| 两端同时勾选 | 作品页同时提供“在线游玩”和“下载桌面版”。`web/windows.zip` 包含完整的桌面版和故事包，玩家解压后运行应用程序 |
| 独立故事包 | 在作品文件夹中另存一份 `game.storypack`，供已有播放器的用户载入 |

本机验收发布页时，在导出的 `web/` 目录运行 `python -m http.server 8080 --bind 127.0.0.1`，再用浏览器打开 `http://127.0.0.1:8080/`。网页和桌面版的存档各自独立。

### 网页游玩

网页版默认静音，点击画面或按空格推进。右上角菜单可切换剧场、轻演出和纯文字，三种模式共享剧情与选择进度。纯文字模式用列表呈现已解锁的探索选项。按 `V` 单独切换舞台文本与原著全文。按 `M` 切换声音，按 `H` 隐藏或恢复画面，切到其他标签页时自动暂停。按 `B` 回看，按 `S` 存读档，按 `Esc` 打开或关闭菜单。

每页和选项处都会自动保存，下次在同一浏览器、同一站点打开同一作品时自动续读。重要分支建议另存到手动槽位。看到事件插画或信物后，菜单会出现相册。清理站点数据会同时删除存档与相册记录，网页与 Godot 的进度各自独立。审校工作台保留场景跳转和原句定位。

安装项目依赖后，工坊导出时会尝试用 Pillow 将较大的静态图片压成 WebP，保留更小的版本，不改原故事包。长篇的首场随 `package.json` 加载，后续按章节分块。发布和更新时请一并部署 `index.html`、`package.json` 和所有资源子目录，避免缓存混用不同版本。

### Windows 独立版

Windows 播放器优先使用已配置的路径。便携版会自动使用随包的 Godot 运行程序。源码版会查找程序旁的 `Novel2StagePlayer.exe` 和仓库预设的产物。源码开发者可在安装与本机 Godot 匹配的导出模板后，于仓库根目录运行一次以下命令。

```powershell
New-Item -ItemType Directory -Force runtimes/godot-player/build/windows
godot --headless --path runtimes/godot-player --export-release "Windows Desktop" build/windows/Novel2StagePlayer.exe
```

之后从工坊导出时无需填写路径。分发时把作品的 exe、同名 pck（如有）和 `game.storypack` 放在同一目录。如果找不到播放器，工坊仍会导出故事包和网页。

## CLI 命令一览

| 命令 | 说明 |
|---|---|
| `n2s ingest <file.txt> -o 00_source.json` | 运行 S0 确定性文本规范化与切分 |
| `n2s init <source.txt> [-o <dir>.n2s]` | 初始化 `.n2s` 工程目录 |
| `n2s build [project] [--offline] [--from S] [--to S] [--scene KEY]` | 运行 S0–S9 流水线，支持按阶段或场景重建 |
| `n2s build [project] --quick-trial 2 --offline` | 从第 2 章开篇取最多 3000 字，在独立临时工程中试玩，输出工程和故事包路径 |
| `n2s import <source.txt> [-o <dir>]` | 一键完成 `init` + `build` + `validate` |
| `n2s review [project] [--port 8765]` | 启动三栏可视化审核工作台与内嵌实时播放器 |
| `n2s app [--godot-bin PATH]` | 启动桌面创作工坊和本地服务 |
| `n2s play <pack\|project> [--godot\|--web\|--autoplay]` | 启动 Godot、浏览器播放器或无头回放，回放可配合 `--trace PATH` |
| `n2s validate <pack> [--strict] [--public]` | 校验故事包 Schema、资产哈希、特效降级链与许可证 |
| `n2s pack <pack-dir> [-o out.storypack] [--public --confirm-rights]` | 默认打包个人试玩版，公开发行需同时确认授权并通过校验 |
| `n2s eval draft\|annotate\|predict\|run` | 金标草稿生成、标注服务、LLM 预测与多维指标评测 |
| `n2s schema export\|check` | 导出或检查 `spec/schema/*.schema.json` 与代码模型同步 |

---

## 仓库目录结构

- [项目设计](docs/PROJECT_DESIGN.md)记录架构约束。[开发计划](SOUL_IMPLEMENTATION_PLAN.md)列出当前优先级和验收顺序。
- `docs/guides/`：快速开始与插件开发指南
- `spec/`：JSON Schema（`spec/schema/`）、受控词表（`spec/vocab/`）与字段参考文档（`spec/docs/README.md`）
- `python/n2s/`：核心 Python 包（`core`、`ingest`、`stages`、`pipeline`、`resolvers`、`review`、`player`、`eval`、`llm`）
- `runtimes/godot-player/`：Godot 4.7 参考播放器工程
- `examples/` 包含可直接运行的 `wenjiu/`、`minimal/`、`effects-showcase/`、`kongyiji/`、`guxiang/`、`zhufu/`。
- `eval/`：公版小说金标评测集（《故乡》《祝福》《孔乙己》）与评测报告

---

## 构建 Windows x64 便携包

在 Windows x64 上用 Python 3.14 安装上述开发依赖。准备匹配的 Godot 4.7 编辑器、Windows x64 发布模板和 [Python 3.14.6 嵌入式 ZIP](https://www.python.org/downloads/release/python-3146/)。脚本校验 Python 压缩包摘要，仅复制选定的 Git 跟踪资源和运行依赖。以下命令中的三个输入路径按实际位置调整。

```powershell
.\.venv\Scripts\python.exe tools\build_windows.py `
  --godot .\.tools\godot\Godot_v4.7.2-stable_win64_console.exe `
  --template .\build\windows_release_x86_64.exe `
  --python-zip .\build\python-3.14.6-embed-amd64.zip `
  --output .\dist\Novel2StageStudio-0.1.0-win64.zip
```

构建会在临时目录无头启动工坊并进行离线生成、试玩和存读档检查。上述命令生成 `dist/Novel2StageStudio-0.1.0-win64.zip`，已有同名文件时用 `--output` 指定新路径。发布前仍需在干净系统中验收。

## 许可证

项目代码采用 [Apache License 2.0](LICENSE)，与[包配置](pyproject.toml)一致。原著和素材保留各自的许可，详见[《温酒斩华雄》展演本说明](examples/wenjiu.md#美术和声音)及各作品的许可表。`eval/gold/` 与 `examples/kongyiji/` 中的原著文本来自进入公有领域的鲁迅作品。
