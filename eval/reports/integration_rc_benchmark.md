# 四分支集成候选版评测

2026-12-28 · Windows · `codex/integration-rc` · [原盲测](persist_blind_benchmark.md) · [样本说明](../dialogue_cases/README.md) · [评分脚本](../tools/dialogue_cases.py)

**仅合入账本分支时，原有 19 句错归全部保留。** 定向修复后离线剩 3 句。逐句追踪显示，2 句恢复正确，14 句转为未知并标记复核。化名双卡同框从 11 个文本块降至 0。回忆、想象两类时线在同地跳时返回时，旧角色均不再凭暂存帧重现。

**线上只跑了一轮。** 在 543 句中，`deepseek-v4.1-flash` 实测正确 434 句、错归 41 句、未知 68 句。根据开发集进一步修复称谓证据丢失后，固定这批模型输出重算得到 434 / 32 / 77。新增的 9 个未知均标记复核。部分模型输入已改变，修正版未再发起线上测量。

## 结果与计分口径

样本包含 12 篇开发集、10 篇保留集。每个工程只导入原文与篇名，构建后才比对答案。沿用原评测的全部 560 条引语，其中对白 543 句、心声 6 句、书面引文 6 条、嵌引词 5 个。22 篇的 `reviewed` 均为假，且保留集在先前报告中已公开诊断，本次结果仅供工程诊断。开发定位只使用 `dev` 和另造的正反例。各版本冻结程序、提示词与样本后再测 `holdout`。保留集只用于汇总和一致性验证。

原文署名按成品人物卡显示名和别名对齐，唯一匹配且 ID 一致才计正确。无法核实的具体 ID 计错归。未知包含未编成对白的情况，仍在正确率分母中。静默错归指错归且 S4 有效标注的 `needs_review=false`。表中的待复核数按预期对白统计，包含结果正确但置信不足的句子。

| 测量 | 篇 | 对白 | 正确 | 错归 | 未知 | 正确率 | 静默错归 | 待复核 | 同框块 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 合并前 eval-bench · 离线 | 22 | 543 | 146 | 19 | 378 | 26.89% | 19 | 390 | 11 |
| 仅合入账本 · 离线 | 22 | 543 | 146 | 19 | 378 | 26.89% | 19 | 390 | 11 |
| 四分支合并 · 离线 | 22 | 543 | 146 | 19 | 378 | 26.89% | 19 | 390 | 11 |
| 修复后 · 离线 | 22 | 543 | 148 | 3 | 392 | 27.26% | 3 | 404 | 0 |
| 实测版 · 在线 S1–S4 | 22 | 543 | 434 | 41 | 68 | 79.93% | 20 | 110 | 0 |
| 修正版 · 固定模型输出 | 22 | 543 | 434 | 32 | 77 | 79.93% | 11 | 119 | 0 |

| 测量 | 篇 | 对白 | 正确 | 错归 | 未知 | 正确率 | 静默错归 | 待复核 | 同框块 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 开发 · 离线 | 12 | 302 | 93 | 0 | 209 | 30.79% | 0 | 218 | 0 |
| 开发 · 在线 | 12 | 302 | 242 | 23 | 37 | 80.13% | 10 | 65 | 0 |
| 开发 · 固定输出 | 12 | 302 | 242 | 14 | 46 | 80.13% | 1 | 74 | 0 |
| 保留 · 离线 | 10 | 241 | 55 | 3 | 183 | 22.82% | 3 | 186 | 0 |
| 保留 · 在线 | 10 | 241 | 192 | 18 | 31 | 79.67% | 10 | 45 | 0 |
| 保留 · 固定输出 | 10 | 241 | 192 | 18 | 31 | 79.67% | 10 | 45 | 0 |

### 分题材对比

每格依次为**正确 / 错归 / 未知**。后六行把相同题材的开发和保留样本合计，合起来是难例 12 篇。

| 分组 | 合并稿离线 | 修复后离线 | 在线实测 | 固定模型输出重算 |
|---|---:|---:|---:|---:|
| 原始 10 篇 | 118 / 0 / 183 | 118 / 0 / 183 | 270 / 11 / 20 | 270 / 11 / 20 |
| 难例 12 篇 | 28 / 19 / 195 | 30 / 3 / 209 | 164 / 30 / 48 | 164 / 21 / 57 |
| 同称换人 | 6 / 0 / 32 | 6 / 0 / 32 | 37 / 1 / 0 | 37 / 1 / 0 |
| 多组织同职衔 | 3 / 14 / 14 | 3 / 0 / 28 | 15 / 9 / 7 | 15 / 0 / 16 |
| 化名与首次揭名 | 3 / 5 / 31 | 5 / 3 / 31 | 30 / 9 / 0 | 30 / 9 / 0 |
| 群像插话与齐答 | 7 / 0 / 39 | 7 / 0 / 39 | 36 / 8 / 2 | 36 / 8 / 2 |
| 书面引语与心声 | 5 / 0 / 19 | 5 / 0 / 19 | 18 / 3 / 3 | 18 / 3 / 3 |
| 长轮次与续说 | 4 / 0 / 60 | 4 / 0 / 60 | 28 / 0 / 36 | 28 / 0 / 36 |

**在线相对修复后离线多判对 286 句，也多错归 38 句。** 离线未知的 392 句中，287 句在线转为正确，38 句转为错归，67 句仍未知。另有 1 句从正确变成未知，原先 3 句错归在线仍错。只看已作具体判断的对白，离线正确 148/151，在线正确 434/475，固定输出重算正确 434/466。

- 在线原始 41 句错归中有 21 句标记复核。重算后剩 32 句错归，其中 11 句未标复核，含 9 句涉及化名多卡。化名身份拆分仍可能让说话人评分失败，同框块数为 0 只说明未同时显示两张卡。
- 在线 68 句未知中，仍为对白的 65 句全部标记复核，另有 3 句未编成对白。固定输出重算后对应为 74 句和 3 句。非对白被误编为对白的数量从离线 10 降到在线 2，6 句心声的类型和人物均正确的数量从 2 增至 4。所有组的提前揭名数均为 0。

## 离线归属变更与机制定位

逐句检查了说话人 ID、名牌、对白类型、归属判定和复核位，`80f3487`、仅合入账本的版本和四分支合并稿在 543 句上完全一致。定向修复只改变其中 16 句的归属判定，没有原先正确的对白转错或转为未知。

| 四分支合并时的错误 | 句数 | 修复后正确 | 转为未知且复核 | 仍错且未复核 |
|---|---:|---:|---:|---:|
| 共享职衔 | 14 | 0 | 14 | 0 |
| 同人异名 | 5 | 2 | 0 | 3 |

离线待复核数从 390 增至 404。保留集的 3 句化名错归均未触发复核。

### 开发集与独立对照

各版短篇离线测量都从空工程起步。人工覆盖条目、HTTP 请求、请求缓存命中、规则回退均为 0。沿原文、实体、分场、标注、调度、导演、故事包及播放器逐层检查后，最先出错的环节如下。

- 开发样本 `glass_negative` 的 S0 保留了同段相邻的叙述和引语。旧版 **S2 身份合并**未连接此前独立署名与相邻的自报身份，S4 分给两张卡，S5 出现重叠。现在要求同段偏移相接、单一主体、独立署名，排除既有另一署名、相互指称及证据冲突。揭名前仍沿用原称谓。开发篇从 2 / 2 / 16 变为 4 / 0 / 16。
- `bronze_map` 中的一张职衔卡曾被当成全书唯一的人。现在 **S2 和 S4** 根据原文中可核验的组织归属和多个持有人的称谓声明保留冲突信息，拦截把共享称谓补录为新人的路径，仍允许有独立依据的具体 ID。账本按事件发生顺序核对当前任职关系，先校正本轮及续句，再决定这些话能否作为后续证据。明确指定的人工覆盖优先。开发篇从 1 / 8 / 5 变为 1 / 0 / 13。
- 在线处理 `bronze_map` 时，S1 返回两个具名持有人，且两者都声明同一称谓。**S2 清洗**排除不适合作永久别名的候选时，也丢失了冲突证据。现从能由段落核验且主体仍有效的声明中保留争议，归并主卡时继承。即使称谓没有独立卡也不能据此补建唯一持有人。保持 S1、S3、S4 输出不变时，该篇从 5 / 9 / 0 变为 5 / 0 / 9。另测了有独立署名、只有一个持有人、缺少原文依据的组织、候选卡归并和旧标注复用等对照。
- 在相同的结构化 S0–S4 输入下，旧版 **S5** 弹栈后只检查地点，跳时也会恢复现实帧。现在只在连续性允许且地点兼容时恢复。跳时丢弃旧帧，用本场独立证据初始化。S6 和播放器无需猜测原文。

S1、S2、S4、S5 缓存版本分别更新为 v27、v39、v48、v23。新内部字段 `unresolved_labels` 默认为空列表，旧数据可读。改动涉及的阶段文件按语法树对照了 126 处 `re.*` 的首参，正则模式没有增删。原有职务声明匹配逻辑移到身份模块供两处复用。两个播放器 UI 和 `stage_adaptation.py` 均无改动。

## 在线测量与缓存核查

全量离线门禁通过后，使用仓库评测工具已有的轻量模型候选 `deepseek-v4.1-flash`。按授权只读主工作区 `.env`，进程只使用模型地址与密钥。未复制或改写 `.env`，未在日志中输出密钥。通过 `n2s.llm` 隐私检查，使用 `--allow-remote`，仅发送原创短篇构建所需上下文。范围为 S1–S4，S5 起断开模型客户端。先试 1 篇，再完成剩余 21 篇，共用一份请求缓存。逐篇串行，发起请求至少间隔 2 秒，第一篇上限 45 次，整轮上限 660 次，均未触顶。

| 计量项 | 实测 |
|---|---|
| HTTP 请求 | 346 次，均为 200。333 次常规调用、13 次 JSON 修复、0 次传输重试，另有 1 次缓存命中 |
| 各阶段请求数 | S1 取实体 30、S2 身份判定 5、S3 分场与连续性 72、S4 说话人和演出标注 239，后续阶段 0 |
| 计时 | 逐篇计时合计 2,051.71 秒，含限速等待，未计篇间暂停。344 次未截断返回的 P50 为 3,431 ms，P95 为 13,847 ms |
| 用量 | 输入 605,462 tokens，输出 257,392 tokens。网关在 5 次响应中另报推理用量共 22,875 tokens，未与输出相加。有 1 次输出超过请求上限，未推算费用 |
| 异常与完整性 | 2 次 S4 说话人响应截断，客户端计为失败，随后缩小窗口完成。缺段、请求问题、规则回退均为 0。22 个包严格校验通过 |

1 篇有 `S3_CONTINUITY_GAP`。保留这篇的全部 17 句，完整展示 543 句分母。若按 `cast_quality` 的无连续性问题条件筛选，余下 21 篇为 424 / 41 / 61。对 21 篇使用该工具交叉核实复核数，全部 22 篇另逐句关联有效 S4 标注。线上另记 19 条 `S4_SPEAKER_CONFLICT` 和 66 条 `S4_SPEAKER_MISSING`，这些诊断与最终归属分开统计。

### 同一批回答如何复核

- **用实测版从请求缓存回放**时，原来的只读逻辑能逐句复现 20/22 篇。两次被截断的父窗口不会写入缓存，而原有回放遗漏了已通过校验的子窗口。修复只读分窗查找后，保留实测版身份逻辑，重新核对 22/22 篇的 7 类 S0–S6 产物，均与实测逐字节相同。命中 332 次，331 份缓存记录的内容和修改时间均未改变。缺失的子窗口照常报告，未跨键借用响应。
- **固定模型输出重算**时，保留 S1 实体候选、S3 分场和 S4 原始标注，重算 S2 时 5 次身份判定均命中只读缓存。S4 对已失效的发言人及其续句重新校验，S5 起重新出包。先在实测版做对照，543 句的类型、说话人、名牌、归属和复核位均一致。换入称谓修复后仅开发集的 9 句发生变化。复用原始标注不会重新发出先前的 S3 告警，仍按实测记录披露。
- **修正版从头只读回放**时，身份消歧改变部分模型输入。20/22 篇与实测的逐句诊断一致，另 2 篇存在未命中的请求。没有发起补测，含缺失或回退的重建结果不纳入上表。以上三组回放均启用禁止网络连接的审计钩子，HTTP 为 0。

## 离线门禁与舞台验证

- 全量 `python/tests` 和 `eval/tests` 共 2,268 项通过，1 项跳过。当前 Windows 账户无法创建文件符号链接，跳过了 `test_scan_ignores_symlinks_that_escape_the_folder`。单独再跑四个 `test_property_*.py` 和 `eval/tests`，79 项通过，该数字与全量测试有重叠。另用 260127、260628、261228 三个种子独立运行四个属性测试文件，每组 33 项均通过。
- `ruff check`、`ruff format --check`、14 份模式导出和一致性校验通过。三个示例包严格校验通过，`effects-showcase` 有既存的效果密度警告。`kongyiji` 还通过了公开发布检查。
- 离线 22 篇全部通过严格校验和 S0–S5 账本对账，覆盖 33 场。4 篇多章样本另做整书与分批追加对照，83 条对白的类型、发言人、归属结果和名牌逐句相同。部分原始标注有差异，保留集的 3 句错归在两条路径中都存在。
- 复制两份合并稿开发工程后，先在新程序上验证旧包，再升级原缓存。S1–S6 的输入键均已更换，冷、热构建的分布和化名重叠数一致，重复构建的有效 S4 标注一致。手工修正说话人后 S4 原始键不变，覆盖重放两次均生效。
- Godot 4.7.2 的默认自动播放与 Python 逐块对照，离线短篇和追加对照合计 30 包、59 场、1,237 块，均完播无差异。自动化的网页可见性和 Godot 画布测试已通过，未改播放器源文件。另对在线的 22 包、68 场、868 块和固定模型输出重算的 22 包、68 场、872 块完成相同检查，均与 Python 一致。

**跨端回放一致仍可能发生舞台错误。** 在线与固定输出两组各有 19/22 篇通过 [S0–S5 对账](../tools/reconcile_stages.py)。另 3 篇开发样本共 5 个发现，分别是 3 次漏入场、1 次不可见发言、1 次出入口不匹配。把相同的开发集 S0–S4 产物分别交给合并稿和修复后 S5，两组各 12 篇的调度命令均完全相同，这 5 项在跳时修复前后均存在。两组的 `time_jump_leaks`、`ledger_leaks` 和无法映射的账本引用均为 0。

### 同地返回现实

表中数字为第三场首块时 Godot 交互画布的可见角色数。每行分别构造回忆、想象两种时线，两者结果相同。修复前后合计 16 包、48 场、64 块均经过无头回放。两版都与自己生成的包一致，画面是否应当为空另由结构化对照断言检查。

| 返回连续性 | 切镜证据 | 修复前 | 修复后 |
|---|---|---:|---:|
| 时间跳跃 | 无 | 1 | 0 |
| 时间跳跃 | 有 | 0 | 0 |
| 直接返回 | 无 | 1 | 1 |
| 直接返回 | 有 | 0 | 0 |

还验证了跳时后本场独立证据再次指向旧角色的情况，允许依本场证据入场。未在 S5 扫描原文。

### 200 万字符性能复测

固定合成输入为 150 章、50,550 段、84,150 片段和 33,600 处引语。32 章快照 825 场，150 章快照 3,859 场。下表在 `3b4875b` 的全新快照上用独立进程测三次取中位数，单位为秒。严格校验包含 CLI 启动，Godot 恢复包含保存。每次快修均断言只有目标场景文件被重写。机器同时有其他任务，数据用于检查数量级和流程，无法据此判定小幅性能变化。

| 操作 | 32 章 | 150 章 |
|---|---:|---:|
| 单句快修 | 10.3958 | 36.2007 |
| 加载 | 0.5526 | 2.7078 |
| 严格校验 CLI | 2.0910 | 5.0359 |
| 复用末章 | 1.4433 | 5.9192 |
| Godot 快修至回到同一行 | 10.6043 | 36.9769 |
| 其中保存后恢复 | 0.8900 | 4.0883 |

修正版的快修进程最大峰值为 618.93 / 1,474.57 MiB。实测版另测得导入 10.7495 秒，导入到首章可读 22.4631 秒，生成首章 8.7108 秒，1 → 2 章 5.4105 秒，32 → 33 章 22.6811 秒，首次打开新副本 1.0255 秒。合成包有私有许可警告。

受限进程无法读取 Windows 证书库和发送控制台信号，Godot 检查改在同一工作树的普通 Windows 进程完成。用于回放的副本已逐文件校验内容。实测版 150 章恢复首次成组测试中一次异常退出，原始日志被截断，未定位原因。未调整实现，完整复测连续三次通过，分别为 45.0764、42.7992、40.5752 秒。身份修正版三次分别为 36.9769、37.3010、36.8841 秒。

## 版本与复现

从 `codex/eval-bench` 的 `80f3487` 出发，依次合入 `codex/ledger-ingest`（`29fe967`）、`codex/fuzz-invariants`（`633c7d0`）、`codex/longnovel-perf`（`f60e2e0`）。合并时同时保留并发加载的重复场景 ID 校验、条件模拟和原文边界检查。修复分为 S5 `1a92227` 和身份链 `8a87185`，在线测量和 S4 诊断保存见 `2c4c08e`。线上开发样本暴露的称谓证据问题修在 `3b4875b`，`2319f02` 补齐 S4 只读分窗回放。

| 冻结对象 | SHA-256 |
|---|---|
| 合并前 eval-bench | `f7c29af83e0b0c7d1244422ede19997caa3054a3c716e67ee245fa72bb6e98a4` |
| 仅合入账本分支的程序和提示词 | `860273ec83bb6a5e7019f70aa9e4635e294abc66c54e045e1625742e2df43bd5` |
| 四分支合并稿的程序和提示词 | `edfff0f79d1372f8029d4ab8851c66858d6293f5bcdf742af829ce26af3891bc` |
| 在线实测版 | `8c81ee21c6be20290f15c98d81a0bf01f7099ca1026deb48bd119c0567206392` |
| 实测版仅加回放修复 | `2edfc177220c9fe64644f3efd3befdcc567dd96eab2ea543e10e99c5099e0eab` |
| 身份修正版 | `7ca0677afe628d1b05b3e1ca4052f20d1f8659fdcd32091e2adb5e7bdfa63c05` |
| 身份与回放均修复的最终版 | `9895fc472f64077cb55e45cd66d3f897e8e1d31a2ccd27cc168f55b3ceae4832` |
| 开发与保留集正文及标签 | `65b16d505bba960eb3293e7ecae05492f81b27a8104c682b4e4a739ba64317a3` |

指纹按磁盘字节计算。新检出时换行转换会改变指纹，复测前须核对。以下命令从主仓库根目录切换到本次工作树，输出到新目录。本地 `eval/build/rc/` 下的 `online`、`replay_AP`、`final_rc`、`saved_rc` 分别保存实测、对应的只读复现、最终离线和固定标注重算。`request_cache` 和生成物不随 Git 发布。

~~~powershell
$root = (Get-Location).Path
$wt = Join-Path $root 'build\worktrees\integration-rc'
$py = Join-Path $root '.venv\Scripts\python.exe'
Set-Location -LiteralPath $wt
$env:PYTHONPATH = "$wt\python"
$env:PYTHONHASHSEED = "0"
$env:N2S_GODOT_BIN = "$wt\.tools\godot\Godot_v4.7.2-stable_win64_console.exe"
& $py -c "import n2s; print(n2s.__file__)"
& $py -m pytest -q -rs python/tests eval/tests
& $py -m ruff check python eval/tools eval/tests
& $py -m ruff format --check python eval/tools eval/tests
& $py -m n2s.cli.main schema check
& $py -m n2s.cli.main validate examples/minimal --strict
$rev = "9895fc472f64077cb55e45cd66d3f897e8e1d31a2ccd27cc168f55b3ceae4832"
$corpus = "65b16d505bba960eb3293e7ecae05492f81b27a8104c682b4e4a739ba64317a3"
$dest = "$wt\eval\build\rc-repeat-$(Get-Date -Format yyyyMMddHHmmss)"
foreach ($split in @("dev","holdout")) {
    & $py eval/tools/dialogue_cases.py --split $split --out "$dest\offline" --frozen-hash $rev --frozen-corpus $corpus
    if ($LASTEXITCODE) { throw $split }
}
& $py eval/tools/reconcile_stages.py "$dest\offline\dev\glass_negative\work.n2s" --strict
~~~

以下接上面的 PowerShell，在本机的实测版副本上仅替换回放逻辑。`replay-measured` 中 `python/n2s` 与 `python/prompts` 相对实测版仅 `stages/ai/dialogue.py` 不同。只读端点地址用于计算缓存键，无需密钥。缺少本地的缓存和实测产物时，无法仅凭 Git 复现实测。

~~~powershell
@'
import os, sys
from pathlib import Path
snapshot = Path("eval/build/rc/replay-measured").resolve()
sys.path.insert(0, str(snapshot / "python"))
from eval.tools import dialogue_cases as dc
from eval.tools.longnovel_perf import offline
from n2s.env import parse_env

dest, corpus = sys.argv[1:]
dc.ROOT = snapshot
rev = "2edfc177220c9fe64644f3efd3befdcc567dd96eab2ea543e10e99c5099e0eab"
assert dc.fingerprint() == rev and dc.corpus_state()[0] == corpus
sys.addaudithook(offline)
path = Path.cwd().parents[2] / ".env"
os.environ["BASE_URL"] = parse_env(path.read_text("utf-8-sig"))["BASE_URL"]
os.environ.pop("API_KEY", None)
for split in ("dev", "holdout"):
    sys.argv = [
        "dialogue_cases", "--split", split, "--out", dest,
        "--model", "deepseek-v4.1-flash", "--llm-through-s4",
        "--frozen-hash", rev, "--frozen-corpus", corpus,
        "--replay-cache", "eval/build/rc/request_cache",
    ]
    dc.main()
'@ | & $py - "$dest\replay" $corpus
~~~

实测逐篇使用 `--case`、`--allow-remote`、`--request-cache` 和 `--max-requests`。每篇发起前核对两项指纹，扣除已完成篇目的实际请求数并跳过已完成篇目。性能复测按[长篇基准脚本](../tools/longnovel_perf.py)分别指定 `--built 32` 与 `--built 150`，独立快照使用 `--repeat 3`。

固定标注重算时，使用最终版程序，在独立新工程内复用相同的 S1、S3、S4 响应。以下命令只读 `online`，显式阻断网络。保留已有的有效实体表以复用分场发现的地点，只在副本中省略原始 S2 文件，触发重算。重算前后逐篇核对三份原始文件的内容。

~~~powershell
@'
import os, shutil, sys
from collections import Counter
from pathlib import Path
from eval.tools import dialogue_cases as dc
from eval.tools.longnovel_perf import offline
from n2s.env import parse_env
from n2s.llm import CacheMode, LLMClient, LLMEndpoint, RequestCache
from n2s.pipeline import build_workspace

dest, rev, corpus = sys.argv[1:]
sys.addaudithook(offline)
assert dc.fingerprint() == rev and dc.corpus_state()[0] == corpus
os.environ.pop("API_KEY", None)
base = parse_env((Path.cwd().parents[2] / ".env").read_text("utf-8-sig"))["BASE_URL"].rstrip("/")
model = "deepseek-v4.1-flash"
endpoint = LLMEndpoint(name=model, model=model, concurrency=1,
                       base_url=base if base.endswith("/v1") else base + "/v1")
root = Path("eval/build/rc")
cache = RequestCache(root / "request_cache", CacheMode.READ_ONLY)
total = Counter()
for split in ("dev", "holdout"):
    for slug, case in dc.case_folders(split).items():
        rel = Path(split) / slug / "work.n2s"
        ws = dc.case_workspace(case / "source.txt", Path(dest) / rel, case)
        src = root / "online" / rel / "artifacts"
        for p in src.glob("*.json"):
            if p.name != "20_entities.raw.json":
                shutil.copyfile(p, ws.artifacts_dir / p.name)
        with LLMClient(endpoint, mode="replay", cache=cache) as client:
            build_workspace(ws, from_stage="s2", to_stage="s4", llm=client, replay_semantics=True)
            assert client.requests == 0
            total["hits"] += client.cache_hits
        pack, report = build_workspace(ws, from_stage="s5")
        assert report.ok and dc.validate_package(pack.root, strict=True).ok
        for name in ("10_entities_raw.json", "30_scenes.raw.json", "40_annotations.raw.json"):
            assert (src / name).read_bytes() == (ws.artifacts_dir / name).read_bytes()
        scores = dc.score(case, ws, pack)
        total.update({k: scores[k] for k in ("correct", "wrong", "unknown")})
print(total)
'@ | & $py - "$dest\saved" $rev $corpus
~~~
