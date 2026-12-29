# 对白回归样本

这里有 12 篇开发样本和 10 篇保留样本。每篇正文 500 至 800 字，合计 543 句对白、6 句心声、6 条书面引文和 5 个嵌引词。正文和预期答案均由编码助手编写，尚未独立人工复核。所有样本的 reviewed 字段均为 false。可用它们定位回归，不能用它们声称已通过人工金标盲测。

每篇的 source.txt 只有原文。expected.json 按原文顺序保存引语类型、预期角色和引语正文。构建只接触原文，评分在故事包生成后进行，逐句核验文本和数量。改动正文时应同步复核预期答案。开发期间只使用 dev。保留集只在冻结后执行，禁止依据其中的专名或错句定制规则。

## 跨题材难例

本轮新增的 12 篇共 242 句对白，按下表配对，原有 10 篇仍按 301 句对白单列。所有新样本都在预测前写定标签，使用 S0 的 `normalized_sha256` 绑定原文。保留集按开发集的 `pipeline_hash` 和 `corpus_hash` 一起冻结。评分脚本本身不在这两项指纹中，复测时还应记录 Git 版本。

原始基准保留在 `dev/<篇名>/` 与 `holdout/<篇名>/`。难例位于同一分仓的 `hard/<篇名>/`，两边各 121 句对白。`--split` 默认包含两层，`--case` 仍只填篇名。两层共用分仓指纹和输出目录，篇名不得重复。

| 观察项 | 开发集 | 保留集 |
|---|---|---|
| 两个组织共用职衔，受话人与发言人切换 | [钟借两家](dev/hard/tide_bell/source.txt) | [一炉春](holdout/hard/ember_relay/source.txt) |
| 同一职衔直接署名，跨章转场与同席轮换 | [两幅山河图](dev/hard/bronze_map/source.txt) | [席间一粒珠](holdout/hard/pearl_feast/source.txt) |
| 潜伏身份、自报或旁人首次揭名 | [底片上的灰](dev/hard/glass_negative/source.txt) | [闲章](holdout/hard/ferry_stamp/source.txt) |
| 四人插话、齐答与单独应答 | [停机的八分钟](dev/hard/night_press/source.txt) | [空出来的一拍](holdout/hard/understudy/source.txt) |
| 告示、家书、嵌引词、心声与当面复述 | [无法投递](dev/hard/dead_letter/source.txt) | [停课那一天](holdout/hard/blackboard/source.txt) |
| 双人长轮次、同人续说 | [第十二圈](dev/hard/last_orbit/source.txt) | [让半目](holdout/hard/half_board/source.txt) |

`quotes` 的三列依次是类型、参考身份和引语文本。群体对白用人物表显示名「众人」对应 `char_crowd`，两人共用的职衔不写成全局别名。按[标注规范](../GUIDELINES.md)，嵌引词记为 `["narration", null, …]`，整句书面引文记为 `["thought", null, …]`，有明确视角的心声保留人物名。非对白均检查是否被编为对白，能归属具体人物的心声才进入 `thoughts` 及其归属分母。检查合并旁白时，同一段中被引用区间完整覆盖的引语才算对齐。多次出现相同文字仍按各自的片段逐条判分。

`alias_overlaps` 按人物与文本块记录同框。只有参考答案明确把多个称呼归到同一身份，且成品为这些称呼保留多张卡时，才沿场景的无条件命令检查同时可见的卡。匿名立绘仍计在场，幕后及画外卡不计。该字段用于定位误演，不重复扣对白分，也不推断可选分支的实际路径。

## 网文连载

[《末班车失物处》](webnovel/last_train/source.txt)是为本项目创作的五章都市悬疑短篇，正文 1,973 个基本汉字，包含 74 句对白和 1 句心声。前两章只出现“黄雨衣”和“窗口里的男人”等称呼，第三章的合照揭示两人是方禾与方师傅，之后还有对讲机隔空问答。另有检修工齐声回答、同人续说、跨章接话和六条方括号提示。该样本单独计算指纹，不改变开发集、保留集和古典小说集的计分。[逐句预期](webnovel/last_train/expected.json)尚未独立人工复核，限诊断使用。

[《五号机的暑期工》](webnovel/summer_league/source.txt)是四章校园电竞短篇，有 31 句对白和 1 句心声。两名队长在不同场景共用同一称呼，女孩自报姓名，另有队友插话、动作和短答。[逐句预期](webnovel/summer_league/expected.json)由编写样本的助手同时给出，供开发诊断。

[《替我回家》](webnovel/empty_link/source.txt)是四章乡村直播短篇，包含 38 句对白和 1 句心声。重点覆盖短答、接连追问、插话、连续发言和列举。原文与[参考答案](webnovel/empty_link/expected.json)在 P0.2.6 开发前一并编写，未独立复核。参见[多轮对白复测](../reports/phase02_turns.md)。

[《去月亮的船》](webnovel/moon_ferry/source.txt)是五章广播剧题材短篇，包含 53 句对白和 1 句心声。前两章有第三人插话和连续追问，后续切换到诊所和录音间，涉及自报姓名、别称和两人齐答。正文和[逐句预期](webnovel/moon_ferry/expected.json)由同一助手在 P0.3.4 改动前写定，尚待独立复标。[新样本单列计分](../reports/phase034_dialogue.md)，旧三篇继续按原分母比较。四篇共享 `webnovel` 分组指纹。

下面的命令默认离线运行。第一条只构建整书。其余命令分别生成整书和分批版，先用前两章生成，再向同一份 TXT 追加后续章节。可给 `long_dialogue.py` 加上 `--godot .tools/godot/Godot_v4.7.2-stable_win64_console.exe` 验证两版完播。每次使用新的输出目录。

~~~powershell
python -X utf8 eval/tools/dialogue_cases.py --split webnovel --case last_train --out build/webnovel-check
python -X utf8 eval/tools/long_dialogue.py --webnovel last_train --out build/webnovel-append
python -X utf8 eval/tools/long_dialogue.py --webnovel summer_league --out build/summer-append
python -X utf8 eval/tools/long_dialogue.py --webnovel empty_link --out build/empty-link-append
python -X utf8 eval/tools/long_dialogue.py --webnovel moon_ferry --out build/moon-ferry-append
~~~

本地已有完整的原始标注时，可以运行 `python -X utf8 eval/tools/recheck_speakers.py <工程的artifacts目录>`。此命令只读已有选章、人物表、场景和 S4 原始标注，离线重算有效对白，跳过人工覆盖与模型请求。比较不同版本时要核对输入摘要。待复核数量和身份变更都不能直接推算准确率。见 [P0.2.4 和 P0.2.5 复测](../reports/phase02_local.md)。

整书与追加指标分别在 `result.json` 的 `full.sample` 和 `after_append.sample` 中。`wrong` 包含 `alias_conflicts`，后者表示某句落在预期名字或别称对应的角色上，但成品把这些称呼分给了多个角色 ID。每句只计一次。`hidden_until_named` 每组以其中最早在原文出现的名称为揭名点。`early_nameplates` 按引语起点检查受保护名称，优先读取名牌覆写。自我介绍时若名牌在句首已经显示句中才出现的姓名，也会计入。零提前揭名仍可能伴随大量未知。

心声总数看 `thoughts`，类型正确数看 `thought_type_correct`，类型和人物均正确数看 `thought_correct`。后者沿用对白的唯一身份要求。逐句 `outcome=thought` 只代表类型正确，人物仍可能未知。可对照 `expected_type`、`actual_type` 和名牌检查，见 [P0.4 复测](../reports/phase04_quotes.md)。

长篇工具的 `sample_comparison` 仅检查有标签的对白。`both_wrong` 列两版都错的片段，`same_wrong_id` 是其中错到同一角色 ID 的子集，`both_unknown` 列两版均未认出的片段，包含漏编为其他类型的对白。顶层的 `both_unknown` 只统计两版均编成对白、身份均未知的句数。全书 ID 一致仍可能有共同错误，见 [P0.5 对照](../reports/phase05_dialogue.md)。

排查别称冲突时，同时核对 `20_entities.json` 的 `merge_decisions`、`40_annotations.json` 中的 `speaker` 与 `actor`、场景的 `show` 命令和逐句名牌。人物表多出一个只用于呼语的称谓，也会触发严格评分。人工确认后的结果单列，见 [P0.3.4 别称复测](../reports/phase034_dialogue.md#第二轮别称与出场人物)。

[P0.5 复测](../reports/phase05_dialogue.md)把自动识别、旧工程刷新和副本模拟确认分开记录。两组别称补足证据后，新建与刷新旧工程的逐句结果相同。检查仍待复核的关系时，可查看工坊身份事项的 `ref.affected_segments`，其中列出当前绑定到候选双方的对白和心声。关联句数表示复核范围，不能直接当作错绑数。新建工程回放请求缓存时，另查请求缺失、规则回退和旧章目标请求。

**2026-12-13 离线基线**（生产代码和提示词指纹 `117bb7cb`，样本指纹 `521acc89`）。两版都通过严格校验并逐字恢复原文，Godot 各播完 7 场、166 条回看。追加保留 62/62 条旧章原始标注。两版各有 13 句唯一匹配、7 句未通过身份核对、54 句未知，提前揭名 0 句。7 句中 6 句涉及“男人”和“方师傅”分属两个角色，另 1 句把“周站长听完，半天才问”中的“半天才”当成了人名。两版已知同名 20/74，包含同样的错误。

**P0.2 离线复测**（生产代码和提示词指纹 `f87e3691`，样本指纹仍为 `521acc89`）。两版各有 20 句唯一匹配、6 句别称冲突、48 句未知，提前揭名 0 句。两版均通过严格校验，逐字恢复原文，Godot 各播完 7 场、165 条回看，追加保留 62/62 条旧章原始标注。6 句冲突都涉及“男人”和“方师傅”。[复测记录](../reports/phase02_dialogue.md)分列自动结果和一次人工合并后的演示结果。

**模型与规则联合复测**（2026-12-13，最终指纹 `f5ae002e`）。整书用 `deepseek-v4.1-flash` 实际返回的结果，在全新工程只读回放，匹配 74/74，含 3 句仍需复核的对白。详见[复测范围、用量与局限](../reports/phase02_dialogue.md)。以下首条命令会产生远程请求，示例上限含重试。第二条命令只读缓存，输出目录需与首轮不同。

~~~powershell
python -X utf8 eval/tools/dialogue_cases.py --split webnovel --case last_train --model deepseek-v4.1-flash --allow-remote --max-requests 110 --out build/webnovel-live
python -X utf8 eval/tools/dialogue_cases.py --split webnovel --case last_train --model deepseek-v4.1-flash --replay-cache build/webnovel-live/webnovel/last_train/work.n2s/cache --out build/webnovel-replay
~~~

## 古典小说与十万字测试

`classics` 独立计算指纹，保留原有 dev 和 holdout 的切分、标签和统计口径。两个节选来自 Project Gutenberg 的[《西游记》第一回](https://www.gutenberg.org/ebooks/23962)和[《红楼梦》第三回](https://www.gutenberg.org/ebooks/24264)，分别包含 11、7 句对白。繁转简并合并排版折行，《红楼梦》另统一了句号和右引号。角色别称只在评分时使用。同一称谓命中多个角色时不计正确。独立人工复核前均为诊断样本。

长篇工具默认离线。用 [PG 23962 纯文本](https://www.gutenberg.org/cache/epub/23962/pg23962.txt) 的前 18 回，按空行分段、拼接段内折行并用 `zhconv` 转简体。工具核对清洗后原文的 SHA-256，版本不同会停止，避免错用标注。正文汉字只统计基本汉字区 U+4E00 至 U+9FFF，排除回目、标点和空白。以下命令使用仓库开发环境和空闲的输出目录。

~~~powershell
python eval/tools/dialogue_cases.py --split classics --out build/classics-check
curl.exe -fL https://www.gutenberg.org/cache/epub/23962/pg23962.txt -o build/pg23962.txt
python eval/tools/long_dialogue.py --gutenberg build/pg23962.txt --out build/long-check --godot .tools/godot/Godot_v4.7.2-stable_win64_console.exe
~~~

不传 `--godot` 时只做构建、严格校验、原文还原和跨批比较。工具先构建完整 18 回，再建独立工程导入前 9 回，向同一 TXT 追加后 9 回并续选。完整包的 `sample` 按 [37 句抽检标签](xiyouji_18.json) 检查第 1、5、9、13、18 回各一个段落。

### 模型与规则联合验证

`long_dialogue.py` 的网文与公版模式共用下列参数。指定模型和缓存后，默认只读回放。只有同时指定 `--allow-remote` 与正数 `--max-requests` 才能联网。联网会把所选正文片段、角色和相应提示发到配置的 `BASE_URL`，只对获准使用的内容和服务开启。三次构建及重试共用请求上限。中断后沿用同一缓存、新建输出目录，并扣除前一次 `http.json` 里的实际请求数。

模型模式下，`old_requests` 记录追加时检测到的首批目标。在线运行会在发送前拦截，回放时检出也会让检查失败。S2 跨章身份复核可以引用新旧章节共同出现的证据，纯旧章窗口仍会被拦截。检查程序同时核对首批原始标注、连续性缺口、漏段、请求错误和规则回退。遇到只有 `S4_SPEAKER_MISSING` 的句子，按身份待核统计。S6 遇到截断后拆窗成功时，回放会查找对应的子窗口缓存，缺失部分仍会报告回退。

下例只对引语类型和说话人使用模型，抽取角色、分场、动作和演出在本地运行。去掉 `--speakers-only` 可使用常规全流程配置。首行会联网，示例额度 460 次只能保证限制用量，实际可能在完成前停止。第二行只读回放，需要完整的匹配缓存。见[连载和长篇实测](../reports/phase02_continuity.md)。

~~~powershell
python eval/tools/long_dialogue.py --gutenberg build/pg23962.txt --speakers-only --model deepseek-v4.1-flash --cache build/long-cache --out build/long-live --allow-remote --max-requests 460
python eval/tools/long_dialogue.py --gutenberg build/pg23962.txt --speakers-only --model deepseek-v4.1-flash --cache build/long-cache --out build/long-replay
~~~

### 只复核身份与对白

在 `--speakers-only` 后加 `--identity-review`，S2 会调用模型复核身份关系，S4 会独立校读有矛盾的引语。其余阶段留在本地。常规全流程开启模型时已经包含这两项。启用身份复核可能改变人物表和后续的模型输入，旧缓存未必覆盖所有请求。

下例只读回放公版长篇。需要事先取得原文并准备同一模型的匹配缓存。更换为本地的 Godot 可执行文件路径即可同时验证完播。

~~~powershell
python eval/tools/long_dialogue.py --gutenberg build/pg23962.txt --speakers-only --identity-review --model deepseek-v4.1-flash --cache build/p023/model-cache --out build/recheck-context --godot .tools/godot/Godot_v4.7.2-stable_win64_console.exe
~~~

在 `result.json` 里分别核对以下指标。

- `speaker_memory` 中的 `audits` 按独立校读返回的引语类型计数，`changes` 只记录实际修正，`conflicts` 按待确认原因计数。一次调用可以读多句，复用旧章证据也会计入校读记录。HTTP 尝试看 `http.json`。详见[身份与对白复测](../reports/phase02_context.md)。

- `known_id_agreement` 以两版成品对白原文片段的并集为分母。分子只包含两版已知且 ID 相同的片段。双方未知、单侧缺失都不算命中。两版也可能共同错绑，准确率需另看标注。
- `both_unknown`、`changed_ids`、`dialogue_set_difference` 分别记录双方未知数量、角色 ID 差异和对白集合差异。后两项可能重叠。
- `known_name_agreement` 比较角色表中的显示名。`changed_nameplates` 比较最终可见名牌，包括别称覆写。`retained` 逐条比较旧章原始 S4 标注。
- 退出码检查工程完整性、旧章保留及模型请求缺失和降级。若某次回放缺缓存，即使可以播放，也应按 `issues` 核对受影响的阶段。退出码为零仍需独立检查准确率、连续性和提前揭名。

## 人物识别对照验收

按[人物识别与配角补录](../../SOUL_IMPLEMENTATION_PLAN.md#人物识别与配角补录)对照修改前后的结果。两版使用相同原文、分块和模型配置，各建空工程。先固定模型返回，单独验证程序如何处理这些结果，再用不同题材和写法的独立样本检验整条流程。模拟、缓存回放、联网和纯离线结果分开统计。

用 [long_dialogue.py](../tools/long_dialogue.py) 回放时指定 `--model` 和 `--cache`，核对 `result.json` 中的 `model_scope=all` 和实际请求记录。上面的 `--speakers-only` 即使加上 `--identity-review` 也不会让模型提取人物。缺缓存或出现 `S1_CHUNK_FALLBACK` 时，标明受影响的块。人物表变化可能使后续请求无法命中旧缓存。联网测试只使用获准的选段和请求额度。

| 要验证的能力 | 判断依据 |
|---|---|
| 区分人物与普通词语 | 改换词语但保留语义关系，判断应保持一致。保留词语但改变其在上下文中的含义，判断应随语义变化。 |
| 控制规则回退范围 | 有效空名单不触发回退。部分请求失败只影响缺少模型结果的范围。重叠段落不重复计为证据。 |
| 找回遗漏的发言人 | 分别检查同段署名、跨段引语和无署名应答。补录须有当前对白的依据，不能把听者或上一句的署名直接当成本句发言人。 |
| 核实局部简称 | 固定模型返回，分别检查完整署名、续说提示和引用范围。插话、同称冲突、时空变化或选段缺口应阻止沿用。核对全书别名和揭名时机。 |
| 复核补录后的应答 | 只在提取结果里移去待测身份，保留原文及其余人物。核对新增身份、复核范围和前后逐句变化。复核失败时保留未知，已确认和人工修正的结果不变。 |
| 防止错误传播 | 推测写入人物表或多次命中同一线索后，仍须有独立依据才能锁定发言人。证据不足时保留未知。 |
| 保持身份和演出一致 | 比较整书与增量结果，核对同人异称、同称异人、群体发言、揭名时机和在场状态。两版一致仍需对照原文确认。 |

依次核对模型原答、S1 提取结果、S2 归并结果、S4 补录和最终对白归属，找出错误最早出现的位置。[S4 会回写人物表](../../python/n2s/pipeline/steps/annotations.py)，构建完成后的 `10_entities_raw.json` 不能单独证明是谁加了人物。

分别统计误认的人物、漏掉的发言人、错绑和未知对白。误认减少时，核对有多少真配角也随之丢失，有多少原本正确的对白变成未知。受控漏人测试与原样本分开计分。每个受影响的批次最多增加一轮复核，分别记录复核轮数、实际请求次数、缓存命中、输入输出量、耗时和可核算的费用。选章、局部重建和旧工程离线刷新还要检查原始标注、人工修改和原文还原，参照 [P0.6 回归报告](../reports/phase06_dialogue.md)。

## 本地验收

在已安装项目的 Python 环境中，从仓库根目录执行。每次选择新的输出目录，避免覆盖已有结果。

~~~powershell
python eval/tools/dialogue_cases.py --out build/dialogue-check
$revision = (Get-Content -Raw build/dialogue-check/dev/office/result.json | ConvertFrom-Json).pipeline_hash
python eval/tools/dialogue_cases.py --split holdout --frozen-hash $revision --out build/dialogue-check
~~~

不指定模型时仅运行离线规则。保留集会比对生产代码和提示词的 SHA-256 指纹。普通诊断模式下，脚本退出码只表示构建及严格校验是否成功，准确率由 result.json 中的逐句结果另行统计。correct、wrong、unknown 三项之和为预期对白总数。缺失对白计入 unknown，并另记 missing_dialogue。非对白被误判为对白计入 false_dialogue。

failed_requests 统计实际请求失败或截断，rule_fallbacks 统计流水线明确报告的规则回退及演出漏段。主动选择纯离线运行不会把每段都计成回退。request_issues 记录对白阶段请求异常，缓存回放缺失也可能产生此项。没有配置价格时，费用保留为空。

## 单篇在线抽检与回放

在线测量时，`--max-requests N` 限制一次命令中全部样本合计最多 N 次实际 HTTP 请求。并发窗口、格式修复、降级和网络重试共用额度。缓存命中不计入。不同命令单独计数，后续命令需扣除已用次数。触及上限后如还需请求，停止并保留部分结果。只在已明确授权的范围内使用 `--allow-remote`。

`http.p50_ms`、`http.p95_ms` 为 HTTP 200 且未截断的请求耗时，按最近秩统计，包含可能未通过 JSON 校验的回复。`http.attempts_per_minute` 使用实际请求总数和端到端时间。无网络请求时这些字段为空。另查 `issue_counts` 和 `continuity_issues`，连续性复核失败或缺段会阻止正式验收通过。

只在本地测试通过后使用 --case 选定一个开发样本。在线模式必须显式指定 --model 和 --allow-remote，会向项目配置的 BASE_URL 发送所选原文及提示词，使用 API_KEY 对应的额度。不指定 --effort 时，已识别的 DeepSeek 混合推理型号会随首个正常请求尝试关闭思考。并行任务共享这次探测。若网关明确拒绝该字段，客户端会移除它并重试，后续请求可能产生推理费用。若网关接受参数却仍报告推理用量，工坊会提醒用户检查。其他未匹配型号默认沿用网关设置。--effort low 请求低思考档，不能保证计费用量。--effort disabled 适用于支持 thinking.type=disabled 的端点。显式选择 disabled 后，若网关拒绝该字段或仍返回非零推理用量，生成会中止，避免违背用户的明确费用限制。网关若未报告推理用量，客户端无法据此确认已经关闭。

使用 --replay-cache 指向历史 work.n2s/cache 目录、保持模型和思考参数一致即可只读回放。回放禁止同时传 --allow-remote。提示词或参数变化会导致缓存未命中，必须检查 cache_hits、request_issues 和回退数。不可把未命中的回放结果计入在线准确率。

多模型正式验收前先核实单篇在线结果、人工复核状态、生产代码和提示词指纹。公版作品使用同目录上一级的 tools/speaker_benchmark.py 单独评测。

用 `--llm-through-s4` 单独测量 S1–S4 时，在线请求并发为 1，发起间隔至少 2 秒，必须指定 `--max-requests`。测量目录的 `s4_issues.json` 记录模型阶段的诊断。随后从 S5 离线出包，评分合并两次构建的问题，避免缓存复用掩盖回退。在线可用 `--request-cache <目录>` 跨工程读写请求缓存。离线复测使用相同的模型、端点和参数，将上述选项改为 `--replay-cache <同一目录>`，去掉 `--allow-remote`。请求缓存包含原文相关内容，应放在本机被 Git 忽略的目录。

## 正式验收

单篇诊断的 result.json 提供 pipeline_hash 和 corpus_hash，分别覆盖生产代码与提示词、两组正文与标注。独立审核人应核对每条引语、说话人和归类，明确处理存在多种合理解读的句子。审核完成后才可更改 reviewed，之后重新生成并冻结两项指纹。

正式测量时，在整组在线命令中加入 `--formal`、`--frozen-hash` 和 `--frozen-corpus`，后两个参数分别使用对应的冻结值。脚本拒绝单篇、回放、未审核标签或指纹不匹配的正式测量。公版评测的 `--frozen-hash` 同样约束断点续跑和主表汇总。

开发集和保留集分别生成 `summary.json`。`dialogue_gate_passed` 和正式模式退出码只反映整组测量、故事包校验和对白完整性检查。样本必须包含对白，误编、漏编、提前揭名、缺段、请求异常、连续性问题或规则回退仍会导致检查失败。检查通过时仍可能有错绑和未知。

评估归属质量时，用相同样本的 `result.json` 按片段逐句比较。先看新增或消除的错绑，检查影响是否沿后文扩散，再看哪些句子转为未知、是否增加了人工复核量。`speaker_accuracy` 保留未知在分母中，供版本对照，不设固定通过线。整书与分批也要核对双方同错。

result.json 与工程 runs 目录中的 metrics 文件包含 request_log。每次实际 HTTP 请求各占一行，stage 和 purpose 标识调用环节，reason 区分首次发送、网络重试、参数兼容、输出格式降级和 JSON 修复。JSON 修复请求的 repair_for 只记录前一次校验的错误类型和数量，例如 string_type:3 表示三个字段需要字符串。一次修复可以同时处理多个字段。response_format 记录实际发送的格式。invalid_fields 只列出模型定义中可识别的字段路径，动态字典键和输入值不会进入该字段。normalized 表示客户端通过本地格式修正或窗口内的唯一原文定位完成了校验。缓存命中单独统计。请求明细不保存原文、完整返回或密钥。推理 Token 已计入输出 Token，合计时不要重复加算。
