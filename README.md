<h1 align="center">
  <img src="runtimes/godot-player/ui/icon.png" width="44" alt="" align="absmiddle">
  Novel2Stage
</h1>

<p align="center">把中文小说编排成 Galgame 风格的游戏</p>

<p align="center">
  <strong><a href="https://github.com/cyan063/Novel2Stage/releases/download/v0.1.0/Novel2StageStudio-0.1.0-win64.zip">下载 Windows 版</a></strong>
  · <a href=".github/USAGE.md">使用指南</a>
  · <a href=".github/USAGE.md#常见问题">常见问题</a>
</p>

<p align="center">
  <a href=".github/fourth-key.webp"><img src=".github/fourth-key.webp" width="32%" alt="废部前夜的第四把钥匙，黄昏的天文部"></a>
  <a href=".github/qiyun-rain.webp"><img src=".github/qiyun-rain.webp" width="32%" alt="栖云峰夜雨，师尊踏进竹舍"></a>
  <a href=".github/cartoon.webp"><img src=".github/cartoon.webp" width="32%" alt="卡通版，关羽请战"></a>
  <br>
  <sub>实机画面　·　第四把钥匙 / 栖云峰夜雨 / 三国卡通版</sub>
</p>

Novel2Stage 是一款视觉小说制作工具。导入小说后，工坊会区分旁白和对白，安排人物出场。你可以边试玩边校对台词，为角色选择立绘，再给场景配上背景和音乐。

## 快速开始

将下载的 ZIP 完整解压，双击 `Novel2StageStudio.exe`。Windows 64 位便携版支持离线制作和试玩，无需配置 API 密钥。

当前源码的书架提供三个案例，进度分别保存。已安装便携版时，可点击下方链接下载故事包，在书架选择「导入故事包」。

- [《废部前夜的第四把钥匙》](https://github.com/cyan063/Novel2Stage/raw/refs/heads/main/examples/fourth-key.storypack)　夏至前夜，天文部收到废部通知，文件袋里却多了一把钥匙。四场校园短篇，附[演出剧本和美术资料](examples/fourth-key/)。
- [《栖云峰夜雨》](https://github.com/cyan063/Novel2Stage/raw/refs/heads/main/examples/qiyun-rain.storypack)　退亲的信才写到一半，师妹和师姐就找上了门。离子时还有一刻，炉上那盅甜汤又是替谁熬的？三场仙侠轻喜剧，附[演出剧本和美术资料](examples/qiyun-rain/)。
- [《温酒斩华雄》卡通版](https://github.com/cyan063/Novel2Stage/raw/refs/heads/main/examples/wenjiu.storypack)　从平原相会到诸侯散帐，共 25 场戏，配有原创矢量插画和 8 段配乐。

按 <kbd>空格</kbd> 继续，按 <kbd>Shift</kbd> + <kbd>V</kbd> 对照原文。

## 制作游戏

1. **导入小说**　粘贴正文，或选择 TXT、EPUB、Markdown、DOCX、HTML 文件。
2. **预览开头**　在「概览」点击「快速试玩」，试读所选章节的开头（约 3,000 字）。
3. **生成章节**　在「章节」勾选范围，点击「完整生成」，再进入「桌面试玩」。
4. **校对台词**　按 <kbd>E</kbd> 修正当前台词的说话人。回到「素材」可更换立绘、背景和配乐。
5. **导出游戏**　从「概览 → 发布游戏」导出 Windows 桌面版、网页版或独立故事包。

> 三个案例都采用人工分镜和定制美术。导入自己的小说后，工坊会从素材库匹配立绘，找不到合适的图片时会显示占位图。

## 工作原理

工坊先把原文切分成带编号的片段，识别人物、场景和说话人，再生成控制人物出场、切换背景和播放音乐的指令。台词保留了原文编号，方便在阅读时对照。

文字、指令和素材保存在同一个 `.storypack` 文件中。Godot 读取这些指令，支持离线播放。

[编排流程](.github/CONTRIBUTING.md#编排流程) · [从源码运行](.github/CONTRIBUTING.md) · [版本说明](https://github.com/cyan063/Novel2Stage/releases/tag/v0.1.0)

## 后续计划

- 提高多人对话中说话人的识别准确率。
- 识别同一人物的不同称呼，同时避免提前透露角色身份。
- 让人物在相邻场景中的站位和出入方向保持连贯。
- 缩短长篇作品修改后重新生成的时间。

## 许可与署名

代码采用 [Apache 2.0](LICENSE)，故事包格式采用 [CC BY 4.0](spec/LICENSE)。演示和内置素材的授权信息见[素材来源](.github/USAGE.md#素材来源)。
