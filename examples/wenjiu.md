# 《三国演义 · 温酒斩华雄》展演本

## 在 Godot 中观看

从仓库根目录启动。按 V 轮换三轨，Shift + V 在当前段落对照原著。切到「舞台精简」后，注意夜袭前的静景与帐外鼓声。鼓声过后人物归帐，再切酒盏近景。

```powershell
& .\.tools\godot\Godot_v4.7.2-stable_win64.exe --path .\runtimes\godot-player -- --package "$PWD\examples\wenjiu"
```

第 1、7、13、20、21、22 场各有一张剧情插画。想直接看斟酒、出帐和归营这段连续演出，可在命令末尾加上 `--scene sc_0020`。

白天的风声和夜间的虫鸣由 Godot 播放器循环合成。想单独关闭这层声音，在「设置 → 声音与配音」里将「环境声场音量 (Ambient)」调到 0。配乐、战鼓和酒盏声仍会播放。

## 底本和编校

罗贯中原著，毛纶、毛宗岗评改本系统。选第五回连续情节，从公孙瓒赴会至诸侯散帐。依据 [Project Gutenberg 第 23950 号](https://www.gutenberg.org/ebooks/23950) 中文文本转简，参校[维基文库第五回固定版本](https://zh.wikisource.org/w/index.php?title=三國演義/第005回&oldid=7910939)。只采用古典原作正文，本版自定分段、标点与少量异文，未收录现代译注、评点或网站附加文字。

- [切分输入](wenjiu/provenance/normalized.txt) 有 101 个自然段、2,989 个段内字符，含标点和换行共 3,189 个字符。UTF-8、LF，SHA256 为 `129cef20ecb7e813c6f0a62a1de51bc6540f99f7252e9b9494974c3bed0be23c`。
- 采用「小将愿往」「咚咚」「活拿」等校读。逐字还原以本版输入为准。原作按 `LicenseRef-PublicDomain-CN` 记录，保留作者及编校署名。保护期和署名等权利参见[著作权法第二十二、二十三条](https://www.ncac.gov.cn/xxfb/flfg/flfg_532/202103/t20210309_50530.html)。
- Novel2Stage 0.1 管线生成底稿，基于人物、场次和段落锚点修订。保留全部对白，凝练轨将部分署名交给名牌，精简轨另有 15 组 `n2s.brief`，含 8 组原句摘录、6 组表演和 1 组静景。后两类均有定时停留。样例包含人工编排，自动生成其他作品的效果随文本和模型输出变化。
- [生成记录](wenjiu/provenance/generation-runs.json) 仅对应初稿。远程文本模型为 DeepSeek Flash，按实际调用记录标明远程阶段。成本字段没有网关单价，不能据此判断实付金额。最终镜头、表情、站位和选句以 [25 场成品](wenjiu/story/scenes) 为准。

## 美术和声音

[素材清单](wenjiu/story/assets.json) 逐项记录文件、用途、SHA256 和许可引用。[许可表](wenjiu/licenses/assets.json) 对应作者、来源页与使用条件。首页另用[同版海报](wenjiu.webp)，沿用 `wj_art` 授权。图像与战鼓可随本作及 Novel2Stage 公开再分发。

| 内容 | 来源与许可 |
|---|---|
| 27 位人物、69 张立绘、19 张背景、6 张剧情插画、首页海报 | 本版原创矢量美术。立绘沿用原稿，调整脸型、表情与材质光影。插画和海报复用本版人物、场景与道具图层。项目素材 `wj_art` |
| 帐外战鼓 | 本版合成的鼓膜振动和击打音效，无外部采样。项目素材 `wj_drum` |
| 5 首配乐 | 仓库 `n2s_story_music`。Ragnar Random、bojidar-bg、RandomMind、wipics，均选用 [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) |
| 11 个其他音效 | 仓库 `cc0_fx_foley`。作者、来源和用途见许可表与素材清单，均选用 CC0 1.0 |

首次发行复核了 13 个音频来源页的许可选项，并按仓库素材库的 SHA256 核对每个选入文件。桌面故事包保留播放所需的文本引用、媒体、署名及许可，省去底稿和工程记录。公开打包前仍须确认自己的改动已具备发行权。

```powershell
.\.venv\Scripts\n2s validate examples/wenjiu --strict
.\.venv\Scripts\n2s pack examples/wenjiu --public --confirm-rights -o build/wenjiu.storypack
```
