# 独立立绘包

需要画师原有的整套表情时，见[本机立绘库与更多原画入口](local/README.md)。这批目录仅限本机选用，不能按下面的流程分发。

在「大厅 → 素材库 → 导入素材包」选一个 ZIP。核对来源和许可后导入。旁边的同名 PNG 是选角总览，无需导入。

- 手动选图时，进入「人物立绘 → 从库选用」，搜索 `校园 短发` 或 `西装 领带`。列表只显示定妆照，应用时会带上该造型可用的表情。
- 自动选图时，在「作品方案 → 选择素材库」启用对应的包，再到「人物立绘」点「匹配已启用的库」。系统保留手选和已固定的人物，按作品风格和人物标签为其他角色匹配。已知性别或年龄段冲突的通用图会被跳过。合适的脸用完后保留占位图，缺少表情时沿用同一人的可用表情。

| 清单 | 画风 | 人物 / 图片 | 作者与来源 | 许可 |
| --- | --- | ---: | --- | --- |
| [n2s_modern](n2s_modern.json) | 现代黑白手绘 | 15 / 15 | [Pablo Stanley · Open Peeps](https://openpeeps.com/) | CC0 |
| [n2s_fantasy](n2s_fantasy.json) | 西幻水彩 | 11 / 11 | [kaedeasset · KaedeVN](https://github.com/kaedeasset/kaedevn/blob/79db34f3765eed16ff2c90802235ac7a1552ce99/Game/LICENSE-ASSETS.md) | CC0，原作者标注 Midjourney 生成 |
| [n2s_academy](n2s_academy.json) | 学院日常 | 2 / 11 | [Anna · Public Domain sprites](https://lemmasoft.renai.us/forums/viewtopic.php?p=339764) | 作者声明公有领域，分图清单标为 CC0 |
| [n2s_office](n2s_office.json) | 都市彩绘 | 2 / 2 | [DasBilligeAlien · Visual Novel Tutorial Set](https://opengameart.org/content/visual-novel-tutorial-set) | CC0 |
| [n2s_fantasy_trio](n2s_fantasy_trio.json) | 奇幻童话 | 3 / 3 | [Brett Post Script · Visual Novel Character Trio](https://opengameart.org/content/visual-novel-character-trio) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |

每个包使用同一来源的 `default_license`。含 CC BY 素材的作品公开分享时，请在可访问的署名位置保留原作名、作者、来源、许可链接和修改说明，并补充自己的修改。可从 ZIP 内的 `README.md` 或导出故事包的 `licenses/assets.json` 复制相关信息。

## 离线重建

Git 只维护清单和脚本。把清单中 `download_url` 指向的文件按 `source_file` 命名放在 `build/portrait-cache/`。有 `archive` 的包只需下载该原始 ZIP，保持压缩状态。没有 `archive` 的包按各角色的 `images` 逐张准备。可以用 `--cache` 指定其他目录。

在仓库根目录用已安装项目和 Pillow 的 Python 运行。下例用本机抠图环境里的 Pillow，输出目录已有同名文件时会停止。

```powershell
$previous = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Resolve-Path .\.tools\matting\Lib\site-packages).Path
    Get-ChildItem -LiteralPath .\tools\portraits -Filter '*.json' | ForEach-Object {
        .\.venv\Scripts\python.exe -X utf8 tools\build_portrait_pack.py $_.FullName build\portraits
        if ($LASTEXITCODE) { throw "制包失败 $($_.Name)" }
    }
} finally {
    $env:PYTHONPATH = $previous
}
```

工具核对源文件和包内原图的 SHA-256。首批图片均自带透明通道。若新增不透明图，需先准备好项目的本地抠图模型。每套使用 `neutral` 的裁切框和缩放比例，将所有表情贴底对齐到 1100 × 1700 透明画布。`crop` 是从人物可见区域顶部起的保留比例，`height_cm` 只用于舞台构图。制包后看总览图，复核发饰、肩袖、手部和人物相对大小。

## 添加角色

先核对素材原作者及分发、改作条款，保留具体发布页和原始许可。授权冲突、来源不明或仅限成品游戏的图片不放入直发包。制包脚本接受 CC0 1.0、CC BY 3.0 和 CC BY 4.0。

每套填写包内唯一的 `bank_id`、中文名、中文搜索词、角色特征英文标签和至少一张 `neutral` 原图。其他表情必须和定妆照同尺寸且已对齐。原图朝左时填写 `"portrait_facing": "left"`，播放器会根据站位决定是否镜像。

脚本给编号加包名前缀并写入 `character=generic`，工坊从 `名称:` 标签显示中文名，自动匹配沿用角色特征标签。请保留已发布的编号，以便重建时识别同一张脸。
