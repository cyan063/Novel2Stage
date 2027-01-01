# <img src="runtimes/godot-player/ui/icon.png" width="40" align="top" alt=""> Novel2Stage

把中文小说编排成 Galgame 风格的游戏。导入一章小说，工坊会把旁白和对白分开，安排人物出场，再配上背景和声音。你可以边读边改，给角色换立绘、加选项，最后导出一份能独立运行的游戏。

**[下载 Windows 64 位便携版](https://github.com/cyan063/Novel2Stage/releases/download/v0.1.0/Novel2StageStudio-0.1.0-win64.zip)**　·　[版本说明和校验值](https://github.com/cyan063/Novel2Stage/releases/tag/v0.1.0)　·　[从源码运行](.github/CONTRIBUTING.md)

![写实版《温酒斩华雄》实机画面，关羽在帐前请战](.github/playback.webp)

## 先玩一段

把下载的 ZIP **完整解压**到自己的文件夹，双击 `Novel2StageStudio.exe`。离线试玩和制作都不需要 API 密钥，也不用另装 Python 或 Godot。

书架上有三版《温酒斩华雄》。从平原相会到诸侯散帐，都是 25 场戏，用同一套配乐，各自保存进度。点封面下的按钮就能看。

| [写实版](examples/wenjiu-painterly.storypack) | [卡通版](examples/wenjiu.storypack) | [像素版](examples/wenjiu-pixel.storypack) |
| :---: | :---: | :---: |
| ![写实版](examples/wenjiu-painterly.webp) | ![卡通版](examples/wenjiu.webp) | ![像素版](examples/wenjiu-pixel.webp) |

按空格看下一句。按 `V` 在「逐字原著」「舞台凝练」「舞台精简」之间切换。想知道刚才那段在书里怎么写，按 `Shift + V` 看原文，再按一次返回。

> 以前下载过 v0.1.0，书架上只有卡通版？这次更新沿用了版本号。退出工坊，备份旧目录的 `workspaces/`，把新包解压到另一个文件夹，再将备份复制到新程序旁边。

## 把自己的小说做成游戏

1. 点 **「导入小说」**，选择 TXT、EPUB、Markdown、DOCX 或 HTML 文件，也可以粘贴正文。手边没文件，点「试试示例小说」就会填入一段《风雪夜归录》。
2. 点「预览分章」，确认章节划分后点「导入」。在「概览」点 **「快速试玩」**，先看所选首章开头约 3,000 字。试玩用临时工程，退出后回原作品继续。
3. 在「章节」勾选要做的章节，点 **「完整生成」**。完成后点「桌面试玩」。遇到说话人分错的台词，停在那一句按 `E`，选对人物后保存。
4. 在 **「素材」** 里选「人物立绘」「场景背景」或「配乐音效」。换完素材，按页面提示应用到故事包，再回到同一场看看效果。

演示里的分镜、立绘和插画是专门做的。第一次导入自己的小说，角色可能只有占位图，几个人连续说话时也可能有台词待确认。建议先把一章调到满意，再做整本。

### 怎么发给别人

在「概览」点「发布游戏」。自己看选「个人试玩」。要发给别人，请先确认正文、原文回看、封面、主题和素材都允许分发，再选择相应的「公开发行」选项。

| 对方想怎么打开 | 选择 | 发给对方 |
| --- | --- | --- |
| 在 Windows 上直接玩 | Windows 桌面版 | 把导出的 `windows/` 整个文件夹压缩后发送 |
| 已经装了 Novel2Stage | 独立故事包 | 发 `game.storypack`，对方在书架点「导入故事包」 |
| 用浏览器阅读 | 网页版 | 把整个 `web/` 目录部署到静态网站，再分享网址 |

**只分享导出的作品。** 工坊目录里的 `workspaces/` 包含原文、工程和本机设置。

## 常见问题

<details>
<summary>下载后找不到程序，或者双击没反应</summary>

在[发布页](https://github.com/cyan063/Novel2Stage/releases/tag/v0.1.0)下载文件名以 `-win64.zip` 结尾的附件。`Source code` 是源码，`.sha256` 是校验文件。

先把 ZIP 解压到一个可写的新目录。检查 `Novel2StageStudio.exe` 旁边是否有 `Novel2StageStudio.pck`、`engine/python.exe` 和 `examples/`。缺文件就重新解压。若提示「等待本地引擎握手超时」，退出工坊，检查安全软件的拦截记录，并按发布页的校验值核对下载，再重试。

</details>

<details>
<summary>导入后是乱码，或者整本书只有一章</summary>

TXT 乱码时，回到「导入小说 → 高级设置 → 文本编码」，分别试 UTF-8 和 GB18030 / GBK，再点「预览分章」。正文正常但目录不对，可以把「分章方式」改为「按字数分章（保留整段）」。短篇可选「整篇作为单章」。

</details>

<details>
<summary>试玩完找不到作品，或者按 E 没反应</summary>

「快速试玩」只生成临时片段。回书架打开原工程，勾选章节并「完整生成」，然后从工坊点「桌面试玩」。直接打开演示或导出的故事包时，播放器没有可写回的工程。

升级后书架空了，检查新程序旁是否有旧版的 `workspaces/`。播放存档另存在 `%APPDATA%\Godot\app_userdata\Novel2Stage Reference Player\saves`，换电脑时记得一起备份。

</details>

<details>
<summary>角色没有立绘，或者对话框挡住人物</summary>

在「素材 → 人物立绘」选中角色，点「从库选用」。库里没有合适的图时，可以先保留占位图。播放时打开「设置 → 画面与排版」，调低「对话框高度」或「对话框不透明度」。字号较大时，工坊会留出至少两行正文的空间。

</details>

<details>
<summary>小说会上传吗？模型连不上怎么办？</summary>

导入和离线生成在本机完成。开启「允许远程文本分析」后，相关原文会发到你选择的服务。云端生图、音乐和配音要分别授权，可能产生费用。

使用远程分析时，在「设置」核对服务地址、模型名和密钥，点「测试文本模型连接」。连接成功后仍提示未授权，检查是否已保存授权，以及作品是否设为仅本地。只想离线试玩可以跳过模型配置。

</details>

还没解决？可以[提交问题](https://github.com/cyan063/Novel2Stage/issues)，写清系统版本、点了哪个按钮、预期看到什么和实际报错。启动日志在 `%APPDATA%\Godot\app_userdata\Novel2Stage Reference Player\logs\godot.log`。只贴报错附近几行，先隐去密钥、私人路径和小说原文。

## 一段小说是怎么演出来的

工坊先给原文片段编号，记录它在书里的位置，再判断人物、地点和说话人。编排时，一句对白前面可能多出几条指令，比如换背景、让角色入场、把音乐调低。对白仍然能按编号找到原文，所以播放时可以随时对照。

文字、演出指令和用到的素材一起打包成 `.storypack`。Godot 按场景执行这些指令，播放时不用等模型回话。想看看中间发生了什么，可以[用演示原文跑一遍离线生成](.github/CONTRIBUTING.md#跟着一段原文看编排过程)。

## 接下来想改进什么

- 让工坊更准确地认出同一个人的不同称呼，同时避免在身份揭晓前显示真名。
- 减少多人轮流说话时分错台词、切到下一场后人物站位突然变化的情况。
- 缩短长篇作品的修改等待时间，改完一句台词或一张图就能尽快回到原处检查效果。

## 许可与素材来源

代码使用 [Apache 2.0](LICENSE)，故事包格式使用 [CC BY 4.0](spec/LICENSE)。《温酒斩华雄》节选自《三国演义》第五回。卡通版使用原创矢量美术，写实版和像素版插画由 ImageGen 生成，三版的 8 段配乐剪辑自 6 首 CC0 乐曲。

用解压工具打开故事包，在 `manifest.json` 查看原文出处，`licenses/assets.json` 查看素材作者和使用条件。工坊的[立绘](plugins/libraries/n2s_portraits/README.md)、[背景](plugins/libraries/n2s_story_backgrounds/library.json)、[配乐](plugins/libraries/n2s_story_music/README.md)和[音效](plugins/libraries/cc0_fx_foley/README.md)各有自己的许可。
