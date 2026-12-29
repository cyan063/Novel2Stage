# Novel2Stage 候选主线合流验收

2026-12-28 · Windows x64 · Python 3.14.6 · Godot 4.7.2 · Git 2.56.1.windows.1

**候选代码为 `codex/release-merge` 的 `4d23ff1`。** 本报告另作一次纯文档提交。`main` 保持在 `21ed96d`，根目录的改动仍在原位。未推送、切换主线、删除分支或移除工作树。

## 合流范围与恢复点

起点 `codex/integration-rc`（`3661c38`）已包含 `eval-bench`（`80f3487`）、`ledger-ingest`（`76d6b9d`）、`fuzz-invariants`（`202f575`）、`longnovel-perf`（`950305e`）。逐支核验祖先关系，沿用底座已有的四路合并。原 8 个对照工作树和其他既有检出均保留。

- 基于 `main` 在 `build\worktrees\ux-main` 固化了 `codex/ux-main`（`70d085b`）。快照包含 122 个跟踪改动和 11 个指定新增文件。逐文件复制核验后，用 Git 二进制差异复核跟踪修改，核对新增文件的 Git 对象。提交前后根目录业务文件内容一致。合并命令还会复算文末的 133 文件摘要，防止覆盖后续修改。
- 指定的 `fuzz-invariants-report.md`、`fuzz-invariants-seeds.json`、`persist_notes.md`、`persist_report.md`、`persist_journal.md` 已复制到 `build/merge-archive/`，逐份比对，SHA-256 一致，不入库。
- 两个新工作树都跳过受保护的 IDE 文件。合流、测试和性能抽样都从 `build\worktrees\release-merge` 运行。显式指定根目录虚拟环境和候选目录的 `PYTHONPATH`，首轮和最终均确认 `n2s.__file__` 指向候选目录。测试只用仓库夹具、合成数据和本轮生成的副本，未调用外部模型或图像服务。

## 四步合并

| 顺序 | 输入与合并提交 | 主要消解 | 进入下一步前的验证 |
| --- | --- | --- | --- |
| 1 | `regex-debt-slim` `7c2e613` → `4d07200` | S1 的 `StoryNote` 承载组织、职位空缺、目标和世界设定。S2 核对引用范围，保留多持有人 `unresolved_labels` 和歧义复核。S4 关系与时间变化按证据入账，S5/S8 只消费结构化信息，保留跳时清场与别名归一。 | Schema 14 份，751 项通过。22 篇的逐条结果与底座相同，双端对账通过。 |
| 2 | `audio-leitmotif` `6aa8770` → `0213082` | 只用当前时间线的有效证据建立音乐锚点，屏蔽记录不参与复用。分页按源偏移推进，连读页合并拟音并保留后句定位。素材校验沿用 Studio 注册表。 | 230 项通过，含母题、SFX、音频匹配。插件严格校验通过。Godot 解码 48/48 首音乐、223/223 个音效。 |
| 3 | `cg-wardrobe` `eaf26fa` → `da1683b` | 保留身份歧义、关系与时段字段。分离 `appearance_anchors` 和 `variant_prompts`，CG 只绑定在场且已揭名的人物及当前造型。跨章计额和手工保留的画廊 ID 与音效节流分别处理。 | Schema 再导出及检查 14 份，267 项通过，覆盖造型、CG、覆写、导演和音频。 |
| 4 | `ux-main` `70d085b` → `2c57827` | 逐段解决 18 个冲突文件。保留有界读取、显式栈图校验、历史变量重建、匿名清造型和禁预读姓名。三档阅读共用原文句界，保留空白、改稿原句、静默拍、逐句时段变化、组合走位及打断终态。 | 完整复跑 2,507 项通过，1 项平台跳过。重新导入 Godot，音频逐项解码通过。另验 Windows 白名单与 PCK。 |

各步通过数有重叠。第 1 步在 S1 提供有据可查的记录，S4 提供可执行的事件，保留对提前署名和稍后入场的独立断言。基础离线模式只保证切分、可播和显式署名。第 4 步首轮有 4 个场外位置测试使用包中不存在的场景 ID。夹具改用真实场景，保留禁焦点、禁气泡与存档恢复断言，并新增匿名隐藏造型、揭名恢复默认造型的正反断言。播放器保留对真实场景的依赖。

Studio 选章、报价和朝向校正与单次 S0 索引、单场快修共存。CLI 统一分派交付校验，插件检查保留素材漏列、散列、许可、重复 ID、越界和无效入口。旧的“本地验证没有任何提示”断言改为允许本地许可提示，公开发布仍拦截未确认授权。普通故事包校验按需加载模块。

`tools/build_windows.py` 按跟踪目录收集 Python、提示词、Godot、词表、预设和样式。新增测试逐项验证 6 个 Python 模块和 2 份 Godot 脚本。实跑 `stage_files` 复制 832 个文件，逐字节核对 14 个新增路径（含 4 个新预设和 2 份 UID），6 套预设齐全。隔离导入随包模块及插件严格校验通过。用 Windows Desktop 预设导出 9,793,112 字节 PCK，无头回放 `full-eval-showcase` 正常结束，共 4 场、46 条阅读记录。未组装使用嵌入式 Python 与独立模板的完整 Windows 发行 ZIP。

## 缓存兼容性

不同分支使用过相同编号描述不同字段，单靠输入哈希也无法识别版本标记过期的场景产物。校准提交 `4d23ff1` 对照了 `main`、8 个分支及 `ux-main`。表中列出实际使用过的值，未变的独立协议保留原值。

| 产物或键 | 合流前 | 候选代码 |
| --- | --- | --- |
| S0 `NORMALIZER_VERSION`、`_CUE_REVISION` | `1`、`13` | `1`、`13`，两者规则未变 |
| S0 `SEGMENTER_VERSION` 与原始键 | `1` / `4`，`s0:v3` | `5`，`s0:v4` 同时包含规范化和切分版本 |
| S1 提取键 | `s1:v26` / `v27` / `v28` | `s1:v29` |
| S2 `MERGE_REVISION` | `s2:v37` / `v38` / `v39` | `s2:v40` |
| S3 场景键与生效造型键 | `s3:v17`，`outfits2` / `outfits3` | `s3:v18`，`outfits4` |
| 角色合并与年龄修订键 | `merge:v3`、`age1` | `merge:v3`、`age1`，协议未变 |
| S4 `ANNOTATION_REVISION` | `s4:v46` / `s4:v48`，底座与去正则分支同号 | `s4:v49` |
| S4 `SPEAKER_MEMORY_REVISION` | `v13` / `v14` / `v17` | `v18`，旧版本只迁移复核回执，不沿用旧归属 |
| S4 账本与改稿覆盖键 | 未单列或 `story3`，未单列或 `edit:v2` | `story4`，`edit:v3` |
| S5 `STAGING_REVISION` | `s5:v22` / `v23` / `v27` | `s5:v28` |
| S6 `SCENE_DIRECTION_REVISION` | `stage-effects-sfx-history-v15` / `v16` / `v18`，另有 `subjectless-narration-v18` | `stage-effects-sfx-history-v19` |

- 旧包可直接加载。22 个底座旧包、33 场全部严格校验和播放成功。各取隔离副本逐一重放、升级、热构建，22/22 均通过。显式重放保留原始产物内容，热构建的场景与升级后相同。
- 另以带说话人修订和文本改稿的工程，实测整包重建、整包重放后重建、选章重选、追加章节、选章重放后重建共 5 条路径。两条修订及 `overrides.json` 字节保持一致，`n2s.verbatim_text` 仍是原句。重放保留 5 个原始文件时间戳，常规升级更新 S0 至 S6，热构建不重复写原始产物。
- 旧选章工程在输入失效时从源头更新，避免只刷新 S6。缺少逐章切分指纹时，比对旧 S0 的切分版本。兼容才复用旧章。S4 至 S6 常规命中同时核对阶段版本。真实原文或分段设置变化后强行重放旧标注会在写入前报错，需常规重建以重新定位修订。测试确认旧包完好，重建后的 5 条对白与人工归属均正确。
- 缓存及联动专项 828 项通过。首次常规迁移会重算失效阶段，联网工程切换前应重新查看生成范围和报价。本次只验离线行为。

## 最终门禁

`schema export` 与 `schema check` 的 14 份文件一致，导出后没有额外差异。`spec/vocab` 的 10 份 JSON 与 Godot 对应文件逐份解析一致，Git 对象也相同，工作区行尾分别采用 LF 和 CRLF。Godot 另有 `scene_lighting.json`，由 `scene_lighting.gd` 读取，与 `main` 相同。`ruff check` 和 `ruff format --check` 检查 `python eval/tools eval/tests`，321 个文件无需格式化。

| 项目 | `integration-rc` | 候选实测 |
| --- | --- | --- |
| 全量 `python/tests eval/tests` | [底座报告](integration_rc_benchmark.md) 的 2,268 通过、1 跳过 | 2,513 通过、1 跳过、0 失败，698.68 秒 |
| 导入边界、精简轨、交付校验 | — | 5、30、10 项均通过 |
| Godot 包和 Studio、网页自动化 | — | 3 + 12 项 Godot、14 项网页均通过 |
| 4 个属性测试文件 | 底座另跑过 3 组种子 | `2131806688`、`1575150595`、`1900689063` 各 33 项通过，共 99 次 |
| 严格包校验 | — | 9/9 示例及插件根目录通过，0 错误、0 降级 |

Windows 当前账户无法建立文件符号链接，`test_scan_ignores_symlinks_that_escape_the_folder` 仍按平台条件跳过。模拟符号链接的独立扫描和导入用例通过。3 条测试警告来自一处 pytest 参数迭代器和两处 pypinyin 弃用提示。 所有计数均按项目内真实收集的用例统计，专项与全量不相加。

`minimal`、`full-eval-showcase`、`guxiang`、`kongyiji`、`kongyiji-counter`、`lantern-shift`、`zhufu` 无提示。`effects-showcase` 有 1 条 `EFFECT_DENSITY`，`ferry-lantern` 有 1 条 `GRAPH_CYCLE`，插件根目录有 1 条 `LIBRARY_LICENSE`（`n2s_portraits`）。严格校验通过不代表已取得公开发行授权。

## 跨题材离线对账

在同一工作树分别用合并前的 `3661c38` 和候选代码生成全新工程。两次都先跑 dev，再把该次 dev 的流水线和语料哈希传给 holdout。22 个初始工程的 `overrides.json` 都为空，外部请求、请求失败和规则降级均为 0。全部样本沿用仓库金标，未独立人工复标，保留集在历史报告中已有披露。结果衡量离线回归，不代表线上模型准确率。

| 划分 | 篇数 / 对白 | 底座正确 / 错归 / 未知 | 候选正确 / 错归 / 未知 | 候选待复核 | 静默错归 |
| --- | --- | --- | --- | --- | --- |
| dev | 12 / 302 | 93 / 0 / 209 | 93 / 0 / 209 | 218 | 0 |
| holdout | 10 / 241 | 55 / 3 / 183 | 55 / 3 / 183 | 186 | 3 |
| 合计 | 22 / 543 | 148 / 3 / 392 | 148 / 3 / 392 | 404 | 3 |

逐项比较 560 条引语的判定、实际类型、说话人 ID、名牌、抢先揭名、别名冲突与复核位，差异为 0。正确对白占 27.26%。两版的漏对白均为 0、误作对白均为 10，6 条心声判对 2 条。`alias_overlaps` 和提前揭名均为 0。`bronze_map` 为 1 / 0 / 13，`pearl_feast` 为 2 / 0 / 15，同职衔静默错归为 0。保留集 `ferry_stamp` 原有的 3 条化名错归没有触发复核，不能将“无同框重叠”解读为“所有人物归属正确”。

两版分别用 `reconcile_stages.py --strict --trace` 对照 S0、实体、场景、标注、站位、账本与播放包。Godot 读取逐文件验证过的包副本，Python 读取原包。两版都是 22/22 完播、33 场、883 个内容块，轨迹顺序和可见角色零差异。各有 16 个账本引用、3 个连续切场，账本泄漏、场外误亮、角色同框冲突均为 0。

上述 22 篇未触发 `time_jump`，所以另用 `eval/tests/test_reconcile_stages.py` 的结构化输入组装了 12 个探针包。覆盖回忆和想象、即时返回与跨时返回、有无边界证据、同一人重新进场、左右出入口。Godot 与 Python 严格对账 12/12 通过，36 场、66 个内容块、10 次时间跳转、12 条出入口路径，残影为 0。直接返回保留原舞台，跨时返回清空旧状态，重新出现须有当前锚点。对 8 种返回组合注入旧状态，对账器均检出错误。

| 冻结项 | SHA-256 |
| --- | --- |
| 语料 | `65b16d505bba960eb3293e7ecae05492f81b27a8104c682b4e4a739ba64317a3` |
| 底座流水线 | `77f16e39d95fcf23fd63cdbc5d41f3191ccaa3f9a8d51683d3e84e67b92b85a7` |
| 候选流水线 | `077a04ddf299c8d2c96d36cb9901cfac1b9b3095ca7f1ed8b2446a829d66b85c` |

## 32 章性能抽检

采用相同的 `longnovel_perf.py` 和虚拟环境，各自新建快照，分别重复 5 次。合成原文 2,000,000 字、150 章、50,550 段、84,150 个片段、33,600 条引语，已建 32 章、825 场。下表给出墙钟耗时中位数，内存取各阶段采样峰值的最大值。

| 操作 | 底座（秒） | 候选（秒） | 耗时变化 | 峰值 MiB（底座 → 候选） |
| --- | ---: | ---: | ---: | ---: |
| 单场快修 `fix` | 10.4320 | 12.8799 | +23.47% | 621.98 → 623.48 |
| 加载 `load` | 0.5834 | 0.5568 | −4.56% | 139.16 → 137.11 |
| 进程内严格校验 `validate` | 1.8036 | 1.6503 | −8.50% | 116.43 → 116.70 |
| 含 CLI 启动的严格校验 | 2.0559 | 1.9033 | −7.42% | 未单独采集 |

**复测结论**　快修有可测开销，32 章样本没有显示数量级退化。首轮两版计时相隔较久，单次快照准备中从首章补到 32 章也从 20.4146 秒升至 27.5306 秒。为区分时段波动和版本差异，另在同一工作树隔离载入 `3661c38` 的代码、提示词和词表，与候选交替运行相同的基准 worker，每轮交换先后顺序。复制快照不计时，单次均使用新进程。

| 交替复测 | 每版次数 | 底座（秒） | 候选（秒） | 耗时变化 | 峰值 MiB（底座 → 候选） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 单场快修 | 5 | 12.6427 | 13.1192 | +3.77% | 620.52 → 622.09 |
| 加载 | 5 | 0.5640 | 0.5591 | −0.87% | 139.52 → 136.27 |
| 进程内严格校验 | 5 | 1.8107 | 1.6702 | −7.76% | 115.55 → 115.70 |
| 从首章补到 32 章 | 3 | 26.0199 | 28.1072 | +8.02% | 597.99 → 643.61 |

底座自身的快修中位数两轮相差 2.21 秒。交替复测时，候选快修多用 0.48 秒，补建 31 章多用 2.09 秒。补建波动较大，底座单次最高 43.12 秒。以上为单机抽样，不能据此推断全书耗时或精确归因。合成包有私有作品许可提示，严格校验无错误或降级。

两版的合成输入、章节索引和修订请求分别逐字节相同。每次快修都核对了 `sc_005393` 的 `b_322cdd10` 人物归属，只有这一场的文件被改写。另逐块比对 825 场的 22,006 个块，差异限于 10,783 个原文空白扩展和 611 个音乐素材选择。7,168 条对白归属相同。候选 14,432 个文本块还原出 S0 前 32 章的 426,687 个字符，逐字一致。824 个音乐复用条目均指向更早的场景，实际素材与来源相符。

## 离线复核和 Godot 试玩

以下各节的 PowerShell 命令均从主仓库根目录开始执行。最后一行打开候选工作树的 Godot 桌面试玩窗口。

```powershell
$root = (Get-Location).Path
$wt = Join-Path $root 'build\worktrees\release-merge'
$py = Join-Path $root '.venv\Scripts\python.exe'
Set-Location -LiteralPath $wt
$env:PYTHONPATH = "$wt\python"
$env:PYTHONUTF8 = '1'
$env:PYTHONHASHSEED = '0'
$env:N2S_ALLOW_REMOTE = '0'
$env:N2S_GODOT_BIN = "$wt\.tools\godot\Godot_v4.7.2-stable_win64_console.exe"
& "$wt\.tools\godot\Godot_v4.7.2-stable_win64.exe" --path "$wt\runtimes\godot-player" -- --package "$wt\examples\full-eval-showcase"
```

离线复核沿用上面的变量。`N2S_FUZZ_SEED` 是本仓库 4 个属性文件实际读取的种子。长篇复测使用新快照名，避免覆盖先前的快照。

```powershell
& $py -m n2s.cli.main schema export
if ($LASTEXITCODE) { throw 'Schema 导出失败' }
& $py -m n2s.cli.main schema check
if ($LASTEXITCODE) { throw 'Schema 核验失败' }
foreach ($file in (Get-ChildItem 'spec/vocab/*.json')) {
    $peer = Join-Path 'runtimes/godot-player/vocab' $file.Name
    if ((Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8).Replace("`r`n","`n") -cne
        (Get-Content -LiteralPath $peer -Raw -Encoding UTF8 -ErrorAction Stop).Replace("`r`n","`n")) {
        throw $file.Name
    }
}
& $py -m ruff check python eval/tools eval/tests
if ($LASTEXITCODE) { throw 'Ruff 检查失败' }
& $py -m ruff format --check python eval/tools eval/tests
if ($LASTEXITCODE) { throw '格式检查失败' }
& $py -m pytest -q -rs python/tests eval/tests
if ($LASTEXITCODE) { throw '全量测试失败' }
$oldSeed = $env:N2S_FUZZ_SEED
try {
    foreach ($seed in 2131806688,1575150595,1900689063) {
        $env:N2S_FUZZ_SEED = "$seed"
        & $py -m pytest -q -rs python/tests/integration/test_property_overrides.py python/tests/unit/test_property_stage_state.py python/tests/unit/test_property_storypack.py python/tests/unit/test_property_verbatim.py
        if ($LASTEXITCODE) { throw "属性测试失败 $seed" }
    }
} finally {
    $env:N2S_FUZZ_SEED = $oldSeed
}
$checks = @('examples/minimal', 'plugins')
$checks += @(Get-ChildItem examples -Directory | Where-Object Name -ne 'minimal' | ForEach-Object FullName)
foreach ($path in $checks) {
    & $py -m n2s.cli.main validate $path --strict
    if ($LASTEXITCODE) { throw $path }
}
& $env:N2S_GODOT_BIN --headless --offline --path "$wt\runtimes\godot-player" --script "$wt\eval\tools\check_audio.gd"
if ($LASTEXITCODE) { throw '音频解码失败' }
$tag = Get-Date -Format 'yyyyMMddHHmmss'
$out = "$wt\.n2s\verify-$tag"
& $py eval/tools/dialogue_cases.py --split dev --out $out
if ($LASTEXITCODE) { throw 'dev 未完成' }
$freeze = Get-Content "$out\dev\office\result.json" -Raw -Encoding UTF8 | ConvertFrom-Json
& $py eval/tools/dialogue_cases.py --split holdout --frozen-hash $freeze.pipeline_hash --frozen-corpus $freeze.corpus_hash --out $out
if ($LASTEXITCODE) { throw 'holdout 未完成' }
$cases = @(Get-ChildItem "$out\*\*\work.n2s" -Directory)
if ($cases.Count -ne 22) { throw '样例数量异常' }
foreach ($case in $cases) {
    $pack = @(Get-ChildItem -Path "$($case.FullName)\build\*.storypack")
    if ($pack.Count -ne 1) { throw $case.FullName }
    $trace = Join-Path $case.Parent.FullName 'godot.jsonl'
    & $env:N2S_GODOT_BIN --headless --offline --path "$wt\runtimes\godot-player" --quit-after 600 -- --package $pack[0].FullName --autoplay --trace $trace
    if ($LASTEXITCODE) { throw $case.FullName }
    & $py eval/tools/reconcile_stages.py $case.FullName --strict --trace $trace
    if ($LASTEXITCODE) { throw $case.FullName }
}
& $py eval/tools/longnovel_perf.py prepare --snapshot "r$tag" --built 32
if ($LASTEXITCODE) { throw '快照生成失败' }
& $py eval/tools/longnovel_perf.py bench fix load validate --snapshot "r$tag" --repeat 5
if ($LASTEXITCODE) { throw '长篇抽检失败' }
```

## 用户确认后再快进 main

以下命令未在实际主线执行。先关闭正在修改工程的编辑器和生成任务，在同一个 PowerShell 窗口完整运行第一段。要求 `main` 和两个候选引用仍位于本报告对应的位置，业务索引未暂存，133 个业务文件与取证时逐字节相同，后续新增路径未被占用。任何预检失败都应保留现场重新比对。首次快进以体验快照为目标，第二次快进以已核验的候选提交为目标。只将快照中列出的文件写入索引，不执行全目录暂存、清理或强制重置。

独立模拟仓库已验证二次编辑和新增文件同名冲突都会中止。又按实际 257 个变更路径及 `.gitignore`、`.gitattributes` 重建隔离仓库，核对 505 个 Git 文件对象，采用同一批 133 个未提交文件和模拟报告提交，成功完成两次快进并保留无关文件。实际执行时如果第二次快进被拦截，`main` 已包含体验快照，应保留两棵工作树并核对阻塞原因。

```powershell
$ErrorActionPreference = 'Stop'
$root = (Get-Location).Path
function Invoke-ReleaseGit {
    & git @args
    if ($LASTEXITCODE -ne 0) { throw "Git 失败，停止后续步骤。$args" }
}
$base = '21ed96da3528f3ae6a8d14037761be5d2f3cae6f'
$ux = '70d085b3627f48afeb5b7957e495fa36fa4cb711'
$code = '4d23ff1d55aa54c2e728fd651196a1b1c29255c4'
$tip = Invoke-ReleaseGit rev-parse --verify codex/release-merge
if ((Invoke-ReleaseGit branch --show-current) -ne 'main' -or
    (Invoke-ReleaseGit rev-parse HEAD) -ne $base -or
    (Invoke-ReleaseGit rev-parse codex/ux-main) -ne $ux -or
    (Invoke-ReleaseGit rev-parse "$ux^") -ne $base -or
    (Invoke-ReleaseGit rev-parse "$tip^") -ne $code -or
    ((Invoke-ReleaseGit diff --name-only $code $tip) -join ',') -ne 'eval/reports/final_merge_report.md') {
    throw '分支或报告提交已变化，请重新核对。'
}
Invoke-ReleaseGit merge-base --is-ancestor $ux $tip
foreach ($state in 'MERGE_HEAD','CHERRY_PICK_HEAD','REVERT_HEAD','rebase-merge','rebase-apply','sequencer') {
    if (Test-Path -LiteralPath (Invoke-ReleaseGit rev-parse --git-path $state)) {
        throw '请先完成当前 Git 操作。'
    }
}
$check = @"
import hashlib, os, subprocess, sys
from pathlib import Path
base, ux, tip = sys.argv[1:]
def paths(*args):
    raw = subprocess.check_output(['git','diff','--no-renames','--name-only','-z',*args])
    return [p.decode() for p in raw.split(b'\0') if p]
safe = ['.',':(exclude,icase).idea',':(exclude,icase,glob)**/*.epub',
        ':(exclude,icase,glob)**/.env',':(exclude,icase,glob)**/workspaces/**',
        ':(exclude,icase,glob)**/build/**']
assert not paths('--cached',base,'--',*safe), 'staged changes'
mods = paths('--diff-filter=M',base,ux)
adds = paths('--diff-filter=A',base,ux)
names = mods + adds
assert (len(mods),len(adds)) == (122,11) and set(names) == set(paths(base,ux))
assert set(paths(base,'--',*safe)) == set(mods), 'tracked changes differ'
for p in paths(base,tip) + names:
    assert not (set(p.lower().split('/')) & {'.env','.idea','build','workspaces'})
    assert not p.lower().endswith('.epub')
    assert Path(p).resolve().is_relative_to(Path.cwd()) and not Path(p).is_symlink()
assert not any(os.path.lexists(p) for p in paths('--diff-filter=A',ux,tip)), 'new file collision'
digest = hashlib.sha256()
for p in names:
    digest.update(p.encode() + b'\0' + hashlib.sha256(Path(p).read_bytes()).digest())
assert digest.hexdigest() == '5d23eb6730c1184b43bb738c96e2daaadbeaec6498a1597478fab3de272fbce9', 'newer local edits'
print(*names,sep='\n')
"@
$paths = @($check | & '.\.venv\Scripts\python.exe' -I -X utf8 - $base $ux $tip)
if ($LASTEXITCODE -ne 0 -or $paths.Count -ne 133) { throw '业务现场已变化，未写入。' }
try {
    Invoke-ReleaseGit restore --staged "--source=$ux" '--' @paths
    Invoke-ReleaseGit diff --quiet '--' @paths
    Invoke-ReleaseGit merge --ff-only --no-overwrite-ignore $ux
} catch {
    if ((Invoke-ReleaseGit rev-parse HEAD) -eq $base) {
        Invoke-ReleaseGit restore --staged "--source=$base" '--' @paths
    }
    throw
}
Invoke-ReleaseGit merge --ff-only --no-overwrite-ignore $tip
if ((Invoke-ReleaseGit rev-parse HEAD) -ne $tip) { throw '请保留工作树并核对 HEAD。' }
Invoke-ReleaseGit log -1 --oneline
```

## 确认主线可用后再清理

仅处理本次新建的两棵工作树，保留分支、8 个原工作树、根目录工具和 `build\merge-archive`。移除工作树也会删除其中被忽略的本轮缓存、测试快照、轨迹和日志。如需保留，请先另行备份。关闭占用目录的应用后再单独执行。工具联接只做非递归解除，任一步出错即停止，不追加 `--force`。

```powershell
$ErrorActionPreference = 'Stop'
$root = (Get-Location).Path
$uxDir = Join-Path $root 'build\worktrees\ux-main'
$releaseDir = Join-Path $root 'build\worktrees\release-merge'
$tip = git rev-parse --verify codex/release-merge
if ($LASTEXITCODE -ne 0 -or (git branch --show-current) -ne 'main' -or
    (git rev-parse HEAD) -ne $tip -or (git rev-parse "$tip^") -ne '4d23ff1d55aa54c2e728fd651196a1b1c29255c4') {
    throw '尚未完成本次快进。'
}
foreach ($dir in $uxDir,$releaseDir) {
    $name = Split-Path -Leaf $dir
    $item = Get-Item -Force -LiteralPath $dir
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "目录异常 $dir" }
    $top = git -C $dir rev-parse --show-toplevel
    if ($LASTEXITCODE -ne 0 -or [IO.Path]::GetFullPath($top) -ne $dir -or
        (git -C $dir branch --show-current) -ne "codex/$name") { throw "工作树不匹配 $dir" }
    git merge-base --is-ancestor "codex/$name" HEAD
    if ($LASTEXITCODE -ne 0) { throw "未合入 $name" }
    $dirty = git -C $dir status --porcelain --untracked-files=all
    if ($LASTEXITCODE -ne 0 -or $dirty) { throw "有未保存改动或状态异常 $dir" }
}
$link = Get-Item -LiteralPath (Join-Path $releaseDir '.tools') -Force
if ($link.LinkType -ne 'Junction' -or [string]$link.Target -ne (Join-Path $root '.tools')) {
    throw '工具目录联接不符合预期。'
}
[IO.Directory]::Delete($link.FullName, $false)
git worktree remove "$releaseDir"
if ($LASTEXITCODE -ne 0) { throw '停止清理，请核对 release-merge。' }
git worktree remove "$uxDir"
if ($LASTEXITCODE -ne 0) { throw '停止清理，请核对 ux-main。' }
git worktree list
```
