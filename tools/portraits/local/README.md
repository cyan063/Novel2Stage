# 画师立绘选用指南

这里的清单仅用于从画师原包建立自己的本机素材库。不要把转换后的目录、原包、预览图或库里的单张图片当作素材包提供给其他人。作品公开前，请按各自条款核对使用场景和打包方式。

## 本地可选角色

在「大厅 → 素材库 → 导入素材包 → 选择文件夹」选择含有 `library.json` 的单个目录。核对作者和许可后导入。在「人物立绘 → 从库选用」搜索表中示例，每套有 5 张同一画师的原生表情图。

| 素材目录 | 人物 | 可以搜什么 | 来源 |
| --- | ---: | --- | --- |
| [wata_city](wata_city.json) | 10 | 红挑染、开衫、领航员 | わたおび |
| [wata_campus](wata_campus.json) | 7 | 红领结、水手服、黑发学长 | わたおび |
| [wata_festival](wata_festival.json) | 7 | 浴衣、雪女、白发 | わたおび |
| [wata_quest](wata_quest.json) | 9 | 轻甲、精灵、学徒 | わたおび |
| [tokudaya_city](tokudaya_city.json) | 19 | 都市男士、都市女士、近景 | 柘植 |

[わたおきば原作目录](https://wataokiba.net/%E7%B4%A0%E6%9D%90%E4%B8%80%E8%A6%A7/)提供全身透明图。四个目录按表情共用的裁切框缩放、贴底，保留原图朝向。加入作品的素材方案后可以按标签自动匹配。作者允许在自制游戏里使用及裁切，禁止素材再分发和销售。[查看使用条款](https://wataokiba.net/%E5%88%A9%E7%94%A8%E8%A6%8F%E7%B4%84/)

[とくだ屋原作目录](https://tokudaya.net/sozai.html)的 13 名男性和 6 名女性为半身近景。保留原始 PNG 字节，使用独立编号供手选。**不要将该组用作生成式 AI 输入、扩图、生成表情或与 AI 生成图合成**，也不要转发素材。作品中请使用符合条款的背景和其他美术。工坊不会代替使用者审查这些场景。[作者条款](https://tokudaya.net/index.html#k) · [加工与使用问答](https://tokudaya.net/q-a.html)

## 从原包重建

每个 JSON 条目中的 `page` 对应画师发布页，`download_url` 是作者的原包链接。阅读作者许可后，将相应 ZIP 以 `source_file` 为名原样放到 `build/portrait-cache/`。在仓库根目录运行，需安装本项目和 Pillow。脚本离线检查原包 SHA-256、表情文件和尺寸，拒绝覆盖现有目录，也不生成分发 ZIP。

```powershell
$previous = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Resolve-Path .\.tools\matting\Lib\site-packages).Path
    .\.venv\Scripts\python.exe -X utf8 tools\build_local_portraits.py build\portraits-local
} finally {
    $env:PYTHONPATH = $previous
}
```

## 更多原画入口

下列是原作者的发布页，未计入本机的 52 人。使用前核对对应下载档的许可证、署名和修改要求。

| 题材 | 原作者与可选素材 | 挑选提示 |
| --- | --- | --- |
| 国风文官 | LinXueLian [官帽文官](https://linxuelian.itch.io/charres-xxwx-jgyrefurbished2026) | 720 像素高，有三套配色 |
| 武侠仙侠 | LinXueLian [侠客 SAM](https://linxuelian.itch.io/charres-xxwx-sam-xianxia) · [少年 AVD](https://linxuelian.itch.io/charres-xxwx-avd-xianxia) | 各有五种配色，选角色原包，换色补丁单独使用不完整 |
| 仙门江湖 | LinXueLian [慕容](https://linxuelian.itch.io/charres-xxwx-murongyi) · [游侠](https://linxuelian.itch.io/charres-xxwx-yangertian) | 有竹林、游侠、天宫等装束 |
| 角色配套 | LinXueLian [仙侠武侠原作合集](https://itch.io/c/8138670/vn-assets-xianxia-wuxia-ancient-china) | 含配角、庭院、客栈等背景，逐项看许可 |
| 韩漫都市 | dynamygames [Visual Novel Character](https://dynamygames.itch.io/visual-novel-character) | 付费，两人各五种表情，先看包内 LICENSE.txt |
| 现代校园 | onboroo [校服四人组](https://onboroo.itch.io/visual-novel-sprite-pack) | 两男两女，五种表情，PNG 和 PSD |
| 现代换装 | sutemo [女角色](https://sutemo.itch.io/female-character) · [男角色](https://sutemo.itch.io/male-character-sprite-for-visual-novel) | 有分层素材，挑选需要的服饰和发型 |
| 日常配角 | Cyanea [第一组](https://iam-cyanea.itch.io/set1-vnsprites) · [第四组](https://iam-cyanea.itch.io/set4-vnsprites) · [第五组](https://iam-cyanea.itch.io/set5-vnsprites) | 先按同画师选角，再核对各套使用说明 |
| 现代职业与和装 | 平梅すゆり [素材目录](https://umecr.wordpress.com/tatie/) · [作者条款](https://umecr.wordpress.com/kiyaku/) | 有西装、眼镜、巫女、和服等造型 |
| 现代群像 | 笹葉まとい [发布页](https://studiosasanoha.fc2.net/) · [作者条款](https://studiosasanoha.fc2.net/blog-entry-2.html) | 免费游戏可参考，付费作品需另询作者 |
