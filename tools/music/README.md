# 剧情配乐制包

内置包在 `plugins/libraries/n2s_story_music`。三个扩展包的清单保存在这里，音频单独分发。大厅里导入对应的 ZIP，再加入作品的素材方案即可参与自动选曲。只想手动换曲时，导入后可在「配乐音效 → 从库选用」中搜索和试听。

| 清单 | 收录方向 |
| --- | --- |
| `n2s_city.json` | 现代都市、校园、Lo-fi、爵士 |
| `n2s_eastern.json` | 东亚风格、筝、笛、弦乐、江湖旅途，含日式和电子编曲 |
| `n2s_suspense.json` | 悬疑、推理、惊悚、科幻氛围 |

## 从已审核的清单重建

在仓库根目录运行，使用带 libvorbis 的 FFmpeg 7.1。若 ffmpeg 不在 PATH，可以设置环境变量 `FFMPEG` 为可执行文件的路径。目标文件夹需尚未创建。

```powershell
.\.venv\Scripts\python.exe tools\build_music_pack.py tools\music\n2s_city.json build\n2s_city
Compress-Archive -Path build\n2s_city\* -DestinationPath build\n2s_city.zip
```

将命令中的 `n2s_city` 换成其他包名即可生成对应曲库。重建内置包时，清单使用 `plugins/libraries/n2s_story_music/library.json`。初版 21 首沿用随库发行的已校验 Ogg。新曲从 OpenGameArt 原文件构建，默认缓存位置为 `build/music-cache`。源文件哈希不符会中止。不同 FFmpeg 版本可能产生不同的编码哈希。

## 核对新曲

逐曲核实发布页的 CC0 声明，保留作者、发布页、下载链接和原文件 SHA-256。制包工具重新测量时长和响度，并写入输出音频哈希。曲名、乐器、年代、场景、速度档、循环说明和 BPM 由清单提供。带「估算」的节拍值可能有倍速或半速误差，环境音乐可省略。仅在来源明确说明时标「无缝循环」。

`tag` 是主标签，`tags` 可放兼用情绪、风格、预设 ID 和检索词。搜索支持多个空格分隔的词，如「现代 钢琴 校园」。同主题主标签优先于副标签，其次才按主题回退。相同匹配等级内比较题材标签。武侠预设使用「古风」「武侠」，文学预设使用「文学」。候选仍并列时按文件名稳定排序，在原章节间轮换。仅按主题回退时不轮换，手动选曲会固定整个主题。
