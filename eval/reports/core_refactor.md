# 核心管线重构验收

本文记录公开快照之前的重构过程。历史提交编号仅用于标识当时的基准，当前源码可按下文步骤运行回归检查。

| Windows 本地验收 | 结果 |
| --- | --- |
| Ruff、Schema 和参考包 | 静态检查与格式检查通过，Schema 同步，5 个参考包通过严格验证 |
| pytest | 793 项通过，1 项因当前环境无法创建符号链接而跳过 |
| 12 个文学短样本 | 每个样本的可播放文件指纹、归属计数和缺失片段数均与重构前一致 |
| 《西游记》18 回，104,871 个正文汉字 | 一次构建、先 9 回再追加 9 回的两套成品分别匹配各自的基准，原文逐字匹配 |
| 追加后保留人工工作所依赖的标注 | 已生成的 1,749 个片段标注全部保留 |
| 旧工程重建 | 复制重构前的两个 18 回工程，通过公开构建入口重建，S0 至 S6 均命中缓存，各自的成品指纹一致 |
| Godot 播放 | 两版各播完 53 个场景，每个播放事件均与对应的基准一致。《故乡》交互探针完成翻页并打开对白回看 |

对比故事包时排除构建时间和生成运行日志。一次构建有 347 句对白的说话人未定，追加构建有 351 句，两者的分母均为 1,691。这些是同一离线基准上已有的归属结果。在线模型的归属质量需要使用独立的评测语料和调用记录验收。

## 复现

在基准检查点和待检版本上分别运行下列命令。两次使用同一份 `pg23962.txt` 和同一版本的 Godot，输出目录各自创建。

```powershell
.\.venv\Scripts\python -X utf8 eval/tools/regression.py --out build/regression-before --gutenberg build/pg23962.txt --godot .tools/godot/Godot_v4.7.2-stable_win64_console.exe
.\.venv\Scripts\python -X utf8 eval/tools/regression.py --out build/regression-after --baseline build/regression-before/summary.json --gutenberg build/pg23962.txt --godot .tools/godot/Godot_v4.7.2-stable_win64_console.exe
```
