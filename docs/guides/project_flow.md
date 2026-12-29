# Novel2Stage 项目流程与伪代码

**Python 把小说编成一组可以执行的场景，Godot 按顺序执行场景里的指令。** 两边通过故事包 `.storypack` 交接。包生成以后，玩家每点一次“下一句”，Godot 都在读已经写好的内容。

```text
工坊点「生成所选章节」 ───┐
                         ├→ Python 构建 → 故事包 → Godot 播放
命令行 n2s build ────────┘       ↑                     │
                                └── overrides.json ← 工坊快修
```

第一次读，先跟下面这句对白走一遍，再看[构建主函数](#构建主函数)和[播放循环](#播放循环)。想动手可以[自己跑一遍](#自己跑一遍)，遇到问题再查[排查入口](#排查入口)。文中的 Python 风格伪代码保留关键函数名，省略部分参数和异常处理。末尾的 PowerShell 命令可以直接执行。

## 跟一句对白走完一遍

取仓库里的[《孔乙己》节选](../../eval/gold/kongyiji/source.txt)，在新工程里离线构建。看第三段中的这一小段。

> 他不回答，对柜里说，“温两碗酒，要一碟茴香豆。”便排出九文大钱。

| 到了哪一步 | 这句话变成了什么 | 去哪里看 |
|---|---|---|
| 切原文 | `p_000003.s03` 是第 3 段第 3 个片段，内容是“他不回答，对柜里说，”。`.s04` 是引号里的话，`.s05` 从“便排出九文大钱。”开始 | `artifacts/00_source.json` |
| 建人物表 | 孔乙己有了角色 ID `char_kongyiji`。表里还预留了众人和未知说话人 | `artifacts/20_entities.json` |
| 分场 | 第 1 至 3 段属于同一场，内部用起始段落 `p_000001` 标记这场 | `artifacts/30_scenes.json` |
| 给话署名 | “他”是线索。这次离线判断没能确认身份，`.s04` 被标为 `dialogue`，说话人是 `char_unknown`，`needs_review=true` | `artifacts/40_annotations.json` |
| 编排演出 | 孔乙己在 `.s01` 已经登场，站在 `L1`。`.s05` 安排了 `coin_drop` 音效和“九文大钱”特写 | `artifacts/50_staging.json`、`60_direction.json` |
| 写入故事包 | 先显示点酒的对白，接着执行 `sfx` 和 `item_popup`，再显示“便排出九文大钱。” | 包内 `story/scenes/sc_0001.json` |

**播放块（block）是播放器执行的一条记录。** 一句对白可以是一块，换背景或播放音效也可以各占一块。这次离线构建把 3 个段落切成了 13 个片段，编成了 1 个场景、22 个播放块。其中有 6 句对白，2 句待确认。

```text
原文片段 Segment          p_000003.s04  “温两碗酒，要一碟茴香豆。”
  ↓ 用 segment_id 关联
片段标注 SegmentAnnotation  dialogue，char_unknown，置信度 0.4
  ↓ 组包时把文字、身份和原文位置放在一起
播放块 DialogueBlock      b_71fbecd9，source_refs[0].segment = p_000003.s04
```

紧接着的 `p_000003.s05` 则拆成了两块旁白，前面还多出两条指令。**想从画面追到原文，先在文字块找 `source_refs[].segment`，再用这个编号查标注和原文。** 直接数第几行很容易错位。

## 构建主函数

先打开 [pipeline/runner.py](../../python/n2s/pipeline/runner.py) 的 `build_workspace()`。第一次只看从 `prepare_build` 到 `validate_build` 的几十行。下面按完整构建展开。

```python
def build_workspace(ws, options):
    build = prepare_build(ws, options)                 # 配置、词表、补丁、缓存
    source = prepare_source(build)                     # S0 原文和本次处理范围
    raw = extract_cast(build, source)                  # S1 人物、地点候选
    entities, names = merge_cast(build, source, raw)   # S2 合并别名，分配 ID
    selection = build_scenes(build, source, entities)  # S3 场景边界、地点、在场人物
    ann = build_annotations(build, source, selection, raw, names)  # S4 逐片段标注

    exploration = build_exploration(build, source, selection, ann)
    staging = build_staging(build, source, selection, ann)      # S5 谁何时上下台
    direction = build_direction(build, source, selection, ann)  # S6 何时响、停、切镜

    package, path = assemble(build, source, selection, ann,
                             staging, direction, exploration)   # S7/S8 素材和组包
    stats = record_run(build, source, selection, ann, package, path)
    return validate_build(build, source, package, path, stats)    # S9 严格校验
```

读这段代码时留意三件事。

1. **同一个步骤有两层函数。** [pipeline/steps/](../../python/n2s/pipeline/steps/) 管缓存、选章、补丁和读写文件。[stages/](../../python/n2s/stages/) 做具体判断。例如 `build_annotations()` 决定哪些片段要重算，再调用 `annotate_segments()` 给这些片段做标注。
2. **S5 和 S6 共用 S4 的结果。** S5 先执行，S6 直接读原文、人物、分场、标注和故事上下文。两个结果在组包时合到一起。探索也从 S4 分出，只有本次目标包含组包时才准备。
3. **S7 和 S8 共用一个执行位置。** [context.py](../../python/n2s/pipeline/context.py) 把 `s7` 和 `s8` 都映射到索引 7，`s9` 是索引 8。所以 `--to s4` 只生成中间结果，`--to s7` 和 `--to s8` 都写出包并跳过 S9。

### 中间结果存在哪里

`.n2s` 是可继续编辑的工程目录。以 `source.txt` 建工程后，常用文件如下。

```text
作品.n2s/
  source/source.txt         工程使用的原文副本
  n2s.toml                  原文路径、分章规则、文本模式、素材库等
  work.json                 工坊保存的章节状态、简介、质量档位等
  overrides.json            人工修订，重建时重新应用
  artifacts/                各阶段的 JSON，适合查错
  cache/                    模型请求缓存
  runs/                     各次构建的记录和统计
  generated/                工坊采纳或生成的本地素材库
  build/source.storypack/   生成的目录包，交给播放器
```

命令行新建的工程可以没有 `work.json` 和 `generated/`。包名通常来自原文文件名，深层路径下可能用 `story.storypack`。以 [Workspace.default_pack_dir](../../python/n2s/pipeline/workspace.py) 和构建输出为准。

## 从工坊按钮到 Python

| 入口 | 实际执行到哪里 |
|---|---|
| `n2s app` | 启动 Godot。进入工坊时，Godot 连接已有的 Python 服务或拉起 `n2s studio` |
| 工坊导入文件或粘贴 | [ProjectService.import_project](../../python/n2s/studio/operations/projects.py) 建工程，保存原文和备份，先跑到 S0，供用户选章 |
| `n2s init` | [init_workspace](../../python/n2s/pipeline/workspace.py) 复制原文、初始化配置与目录 |
| `n2s build` | [build_command](../../python/n2s/cli/main.py) 加载已有工程，直接调用 `build_workspace` |
| `n2s build 项目.n2s --quick-trial 1 --offline` | [init_quick_trial](../../python/n2s/pipeline/workspace.py) 取首章开篇，建立私有临时工程，再运行同一条构建链。命令行使用后可删除输出的临时工程 |
| `n2s import` | [import_novel](../../python/n2s/pipeline/runner.py) 把初始化和完整构建连起来，一次执行到校验 |
| `n2s play … --godot` | 把已有包的路径传给 Godot，直接进入播放器 |

在工坊点 **生成所选章节**，可以沿下面的调用顺序设断点。

```text
Godot  studio_view.gd → _on_generate_chapters()
       daemon_client.gd → POST /api/studio/projects/{项目ID}/chapters
Python studio/server.py → StudioService.generate_chapters()
       ChapterService.generate_chapters() → StudioJobRunner.submit() → 返回 job_id
       后台任务 → build_chapter_selection() → 需要构建时调用 build_workspace()
Godot  _poll_job() → GET /api/studio/jobs/{job_id} → 检查状态和校验结果，刷新页面
```

对应源码为 [工坊界面](../../runtimes/godot-player/scripts/studio/studio_view.gd)、[本地连接](../../runtimes/godot-player/scripts/studio/daemon_client.gd)、[HTTP 路由](../../python/n2s/studio/server.py)、[服务分发](../../python/n2s/studio/service.py)、[选章任务](../../python/n2s/studio/operations/chapters.py) 和 [任务队列](../../python/n2s/studio/jobs.py)。拿到 `job_id` 只说明任务已提交。

### 试玩和纳入作品的区别

```python
ids = 把界面下标换成章节ID(去重排序(chapter_indices))
if cumulative:                                  # 将所选章节加入作品
    目标章节 = 已纳入章节 | set(ids)
    if not force and 已有包可复用(目标章节, 原文, 配置, 补丁):
        return 读取并校验已有包()
    临时工程 = 复制可复用的中间结果和旧包()
    包, 报告 = build_workspace(临时工程, selected_chapters=ids, force=force)
    if 报告.ok and 原文与修订等输入没有再次变化():
        提交到正式工程(临时工程)
else:                                           # 独立试玩
    for 连续范围 in 按原文顺序拆成连续章节(ids):
        build_workspace(ws, chapter_ids=连续范围)  # 写入 build/previews/
```

[prepare_source()](../../python/n2s/pipeline/source.py) 为同一份原文准备了三个不同的阅读范围。`doc` 保留原文坐标，`stage_doc` 表示本次作品覆盖的章节，`pending_doc` 在有待处理章节时只取那些章节。已有结果能否复用，还要比较章节内容、切分设置和缓存。

例如先纳入第 1 章，再纳入第 3 章，正式作品包含第 1、3 章，按原文排序。独立试玩第 2 章不会自动把它加入正式作品。累计选章用起始段落生成场景 ID，如 `p_000005 → sc_000005`。普通整本构建按场次编号，如 `sc_0001`。

> **分发前检查原文范围。** [组包代码](../../python/n2s/stages/det/s8_assemble.py) 会筛选可播放场景，同时把传入的 `document.text` 写进 `provenance/normalized.txt`。用三章样本只纳入第 1、3 章后，归档里仍能读到第 2 章。只想分享节选时，用节选单独建工程，并检查最终归档。

## Python 怎样读懂原文

### S0 至 S3，从文本到场景

| 阶段 | 主要判断 | 写入 `artifacts/` |
|---|---|---|
| [S0 ingest_text](../../python/n2s/ingest/pipeline.py) | 解码后规范化，分段、分章、切引号，提取“谁说”的线索，再给长旁白分句，保留字符位置 | `00_source.json` |
| [S1 extract_entities](../../python/n2s/stages/ai/s1_entities.py) | 分块找人物和地点候选，回原文核对提及位置 | `10_entities_raw.json` |
| [S2 merge_entities](../../python/n2s/stages/ai/s2_merge.py) | 判断不同称呼是否指向同一人，合并地点，分配或沿用 ID。拿到人名表后刷新 S0 的说话线索 | `20_entities.json`、`id_registry.json` |
| [S3 plan_scenes](../../python/n2s/stages/ai/s3_scenes.py) | 按章界、地点、时间和回忆切换等确定场景范围，列出在场人物与造型 | `30_scenes.json` |

**章、场、片段是三种不同的范围。** 章来自原文结构，一章可以有多场。场景用起止段落圈出范围。片段是段落中的一小段文字，S4 给它逐条标注。

### S4，先判断谁在说，再决定怎么演

入口是 [build_annotations()](../../python/n2s/pipeline/steps/annotations.py)。其中 [annotate_segments()](../../python/n2s/stages/ai/s4_annotate.py) 产出初步标注。下面按首次计算的顺序展开。

```python
scope = annotation_scope(原文, 场景, 可读范围, 本次要重算的片段)
locked, refs = lock_quotes(scope, 人物表, 说话线索, 已确认的上下文)
# 区分真正的对白、内心独白和仅仅被引号括起来的词语
# 根据署名、前后话轮等证据找人，仍无把握的对白可以保留 char_unknown

suggestions = {}
if 有模型客户端 and not 仅判断说话人:
    suggestions = collect_performance(scope, locked)   # 表情、动作、语气等
raw = assemble_annotations(scope, refs, locked, suggestions, 词表)
保存("40_annotations.raw.json", raw)

ann = apply_annotation_overrides(raw, 人工补丁, 原文)
争议 = prepare_audit(ann, 原文, 人物表, 场景)
memory = reconcile_speakers(ann, 原文, 人物表, 旧记忆, 争议)
audit_speakers(ann, memory, 争议)
rebind_confirmed_speakers(ann, 原文, 人物表)
ledger = project_story(原文, 场景, 人物表, ann, 排除项和保护项)
保存生效标注与两份记录(ann, memory, ledger)
```

- [lock_quotes](../../python/n2s/stages/ai/s4_speakers.py) 和 [assemble_annotations](../../python/n2s/stages/ai/s4_performance.py) 分别处理引语归属和演出。若核出了遗漏的配角，外层还会补写候选、人物表和 ID 登记。因此 S4 之后再看 S1、S2 文件，内容可能已经更新。
- `40_annotations.json` 回答“最后用了哪个判断”。`41_speaker_memory.json` 记录说话人证据和复核结果。[project_story](../../python/n2s/stages/det/story_ledger.py) 按章整理事实、关系和情绪，写入 `story_ledger.json`，给后续站位、编排和探索提供上下文。

### 模型在哪些地方参与

工坊导入时可选「仅导入」「快速试玩」或「完整生成」。快速试玩默认从首章开始，在章节页则从勾选的最早一章开始。仅 S0 读原稿以定位章节，取开篇最多 3000 个规范化字符（含换行），优先取整段，不跨章。超长段只在完整句与 S0 切分段边界重合处收尾，避开跨段连续引语。开篇没有安全切分点时会提示改用完整生成。切片是临时工程的完整原文，偏移以该文件为准。后续阶段不读正式作品的简介、人物资料、缓存或修订。工坊正常关闭时清理临时工程。回到工坊可继续「完整生成」，会重新制作，在线调用另计用量。

S0、S5、组包和校验由程序完成。S1、S2、S3、S4、S6 可以结合模型和本地规则。新工程执行 `n2s build … --offline` 且没有指定模型时，直接走本地规则。配置模型并用离线回放时，[LLMClient](../../python/n2s/llm/client.py) 只读已有响应，缓存缺失时不会向远端补发请求。提示词在 [python/prompts/](../../python/prompts/)。

工坊首次在线生成且尚未设置简介时，S2 后可能调用[简介提炼](../../python/n2s/studio/story_brief.py)。取样范围可能包括未选章节，短篇可能用到全文。

## 从标注到故事包

[performance.py](../../python/n2s/pipeline/steps/performance.py) 组织三份结果。用《孔乙己》的例子区分它们。

- **S5 舞台调度**决定孔乙己什么时候出现在左边。[`stage_all_scenes`](../../python/n2s/stages/det/s5_staging.py) 逐场维护在场状态，处理同地延续、回忆切入和返回，按片段或句子写出 `show`、`move`、`expression`、`hide` 等命令。
- **S6 视听编排**决定何时响起落钱声。[`direct_scenes`](../../python/n2s/stages/ai/s6_direction.py) 先按规则生成建议，可再用模型补充，最后整理音乐、音效、节拍、特写和插画等。
- **可选探索**合并手工的 `exploration.json` 和有效的 `artifacts/45_exploration_auto.json`。新作品默认关闭自动编排。组包时 [attach_exploration](../../python/n2s/stages/det/exploration.py) 把入口写成可选择的播放块。

### S7 和 S8 怎样合起来

打开 [assemble_package()](../../python/n2s/stages/det/s8_assemble.py) 看它如何遍历场景，再看 [compile_scene()](../../python/n2s/stages/det/compile_scene.py) 如何把一场写成 `blocks`。

```python
索引 = index_source(原文, 人物表, 标注)
for 场 in 要发布的场景:
    片段列表 = 索引.按段落取片段(场.start_paragraph, 场.end_paragraph)
    站位 = staging[场.scene_key]
    编排 = direction[场.scene_key]
    blocks = 开场背景与音乐(场, 编排)
    for 组 in 按显示需要整理(片段列表):
        blocks += 句前动作与音效(组, 站位, 编排)
        blocks += 编写文字块(组, 标注, source_refs=对应原文位置)
        blocks += 句后动作和选项(组, 站位, 编排)
    保存场景到内存(blocks, next=下一场)       # 写块的同时收集需要哪些素材

补齐角色素材需求()
素材表, 授权表 = assets.resolve(输出目录)
if 有效探索计划:
    attach_exploration(有效探索计划, 场景表)
save_package(故事包, 输出目录)
```

导入设置的阅读模式只决定作品的默认显示。S6 在已有分窗中给出带段落 ID 和原句证据的 `briefs`。摘要只接受更短的、按原顺序摘取的完整原句。S8 在解析实际素材后，由 [reading.py](../../python/n2s/stages/det/reading.py) 核对连续性、可见性、首次揭名与修订，决定能否折叠。缺少可靠依据时保留叙述。重新应用素材也会复核依赖背景的静默拍。

每块保留 `source_refs`，同一段的 `n2s.brief.group` 指向组首。显示时用 `n2s.condensed_text` 和 `n2s.brief` 切换读法。逐字还原时由 [stage_adaptation.py](../../python/n2s/core/stage_adaptation.py) 合并 `n2s.verbatim_*` 锚点和段落间隔，对账基准是 S0 规范化后的原文。查分块位置看 [scene_text.py](../../python/n2s/stages/det/scene_text.py)。

**素材从哪里来？** [ResolverChain](../../python/n2s/resolvers/local_library.py) 可以保留符合条件的已固定素材，按配置匹配本地库，缺失时有占位素材。工坊[生成或采纳立绘](../../python/n2s/studio/image_jobs.py)会更新工程内的 `generated/` 库。已有包时点“重新应用素材”，`apply_workspace_assets()` 只处理相应素材和清单，临时文件校验通过后再替换，省去重跑人物识别和分场。

### 生图前如何估算费用

在「概览」或「素材」打开「美术制作计划」，可以查看已加入作品的章节需要多少默认定妆照、剧情换装、场景背景和剧情 CG。「一键生成」也会展示这张表。新作品先生成章节，计划才有统计依据。

每个非路人角色算一张默认定妆照，每套出场的换装再算一张。同一地点的昼夜和天气共用一张背景。已选用或锁定的图片计入已有，借用其他造型的立绘仍需补齐。未选用的候选图可以先选用，再打开计划核对费用。

「预计补齐」只计算待补图片，「从零制作」按全部需求估算。默认每项一张，不含表情差分、额外候选、重绘或文本生成。点「设置单价」可填写生图服务的每张价格。实际费用以服务商账单为准。查看计划不会提交任务。

在「概览」点「一键生成」，勾选定妆照、换装、表情、背景或指定 CG。先生成章节时，完成后会重新报价。背景和 CG 每项只生成一张并自动选用。想比较多个候选时，改用单项的「查看 / 生成」。建议先确认主角形象，再批量补图。

默认定位按已制作章节的可见登场场数和对白量排序。仅出现在 CG 的角色也可制作定妆照。未登场的角色默认按路人处理。在场对白没有对应立绘登场时，请核对「分镜」中的出场状态。可在「素材 → 人物立绘」手动更改定位。

在分镜选中片段，设置「此片段开始的剧情 CG」，点击「应用」。可选 1～6 条对白，选「无 CG」可移除。旁白不消耗对白轮数，最多显示所选轮数的两倍加一组文本。换场、分支或下一张 CG 可提前结束。

播放时在显示设置中选择「舞台演出密度」。克制突出强情绪，标准减少相邻页面的重复演出，丰富保留全部已编排的提示。设置随本机保存，不改动文章和素材。

### 如何给同一个角色换装

1. 在「人物」或「素材 → 人物立绘」打开「管理造型」。从「演出」的舞台点角色，还会自动选中所在场景。
2. 新增一套服装，点「编辑定妆照」调整提示词、生成候选或选用已有图片。先选好默认定妆照，支持参考图的后端就能在换装时沿用人物形象。表情差分以本套定妆照为准。
3. 选「仅本场」「从本场延续到下次换装」或「自选多场」并应用。手动选择按原文起始段落写入工程的 `outfits.json`。重新生成同一场时手动选择优先。删掉使用中的造型前，需要选好替代造型。
4. 「一键生成」分开统计默认定妆照、出场造型和表情差分。默认不补表情，可以只补主角与关键人物用到的表情。缺图时播放器可以暂用其他造型，覆盖率会单列替代项。CG 只会引用本场有对应定妆照的角色。
5. 选定新图后点「重新应用素材」，检查演出再导出。播放包保留场景用到的立绘和换装指令，工程里的造型编辑记录留在本机。

一个角色在同一场内使用一套造型。原文明确换装时可另起一场，回忆和时间跳跃不会自动继承上一场服装。调整原文或重新分场导致起始段落变化后，请复核对应场次。

### S9 检查什么

[validate_package()](../../python/n2s/core/validate.py) 检查清单、角色和素材引用、场景跳转、播放块、特效、文件完整性等。**校验成功代表没有阻断性的包错误，仍然可能有待确认的说话人。** 《孔乙己》首次构建的校验问题数为 0，待确认说话人仍有 2 句。后一个数字在 `runs/metrics_run_*.json` 的 `pending_speakers` 字段。

构建到这里已经能播放。需要单文件时，[n2s pack](../../python/n2s/player/archive.py) 会严格校验目录包，写入哈希清单并压缩成同样以 `.storypack` 结尾的文件。指定独立的 `-o` 路径，避免和目录包重名。工坊[导出独立作品](../../python/n2s/studio/operations/catalog.py)会在副本中整理主题和素材方案，生成 `game.storypack` 和静态网页目录，找到 Windows 播放器时一并复制。

## 播放循环

从 [main.gd](../../runtimes/godot-player/scripts/main.gd) 的 `_ready()` 开始。带 `--package` 启动时，普通交互播放走 `_open_interactive_stage()`。在工坊里点播放也能进入同一个函数。

[package_loader.gd](../../runtimes/godot-player/scripts/package_loader.gd) 支持目录和压缩包两种形式。先读 `manifest.json` 找入口场景，再按清单加载 `story/` 下的人物、地点、章节、素材表和 `scenes/*.json`，建立索引，应用启用的 Mod。场景用素材 ID 引用图片和声音，`story/assets.json` 记录 ID 对应的文件路径。

真正控制一次翻页的是 [interactive_player.gd](../../runtimes/godot-player/scripts/stage/interactive_player.gd) 里的 `step_forward()` 和 `_pump_until_pause()`。可以把后者理解为“从当前位置一直往下执行，直到需要停下来”。

```python
pkg = loader.load_package(故事包路径)
进入场景(指定的有效场景 or pkg.manifest.entry_scene)  # 场景的 blocks 放进 exec_queue

def _pump_until_pause():
    while queue_idx < len(exec_queue):
        b = exec_queue[queue_idx]
        queue_idx += 1
        if 条件不成立(b.condition, variables):
            continue
        if b.type == "command":
            _exec_command(b)          # 换背景、让人登场、播放声音等
        elif b.type == "effect":
            执行特效或降级效果(b)
        elif b.type == "set":
            更新变量(b)
        elif b.type in ["dialogue", "thought", "narration"]:
            保存回退快照并显示这一页(b)
            return                   # 等点击或自动推进
        elif b.type == "choice":
            显示选项(b)
            return                   # 等玩家选择
        if 这条命令或特效需要停顿(b):
            return                   # 等计时结束或跳过

    for edge in 当前场景.next:
        if 条件成立(edge.condition, variables) and edge.to in pkg.scenes:
            return 进入场景(edge.to)
    显示结束画面()
```

所以按一次键可能只是让打字立刻完成，也可能连续执行几条指令后才显示下一页。选项会改变量，可插入一小段剧情或跳到另一场。回退靠内存里的快照，跨次读档靠 [save_system.gd](../../runtimes/godot-player/scripts/save_system.gd) 保存的场景、进度、舞台状态和变量。

还有两个自动回放入口。命令行 `n2s play … --autoplay` 走 Python [PlayerRunner](../../python/n2s/player/runner.py)。直接给 Godot 传 `--package … --autoplay` 走 [story_runner.gd](../../runtimes/godot-player/scripts/story_runner.gd)。要查鼠标翻页、打字或选项按钮，优先读交互播放器。

## 快修和重建

回到“温两碗酒”这句。在工坊里打开当前作品的完整预览，按 `E` 改说话人，提交的核心数据如下。独立播放器没有这个写入入口。

```json
{
  "op": "set_speaker",
  "anchor": {"segment": "p_000003.s04"},
  "value": "char_kongyiji"
}
```

```python
# POST /api/studio/projects/{项目ID}/overrides
修改 = review.add_override(请求, auto_rebuild=False)  # 校验锚点，补上原文和哈希，写 overrides.json
结果 = review.rebuild(from_stage=修改["affected_from_stage"], replay_semantics=True)
if 结果["ok"]:
    重新加载故事包()
    位置 = 按播放块ID查找(block_id)
    if 位置 is None:
        位置 = 按原文片段查找(segment_id)
    if 位置可用(位置):
        清空旧版回退记录并重新显示(位置)
    else:
        提示重新进入本场()
```

这条路径在 [ReviewOperations.add_project_override](../../python/n2s/studio/operations/reviews.py) 和 [ReviewService](../../python/n2s/review/service.py)。设定说话人从 S4 开始处理，已有的原始结果可以复用。对上面的离线样例应用这条补丁，实际结果如下。

| 观察点 | 修订前 | 修订后 |
|---|---|---|
| `40_annotations.raw.json` 自动判断 | `char_unknown` | `char_unknown` |
| `40_annotations.json` 生效判断 | `char_unknown` | `char_kongyiji` |
| 故事包中 `b_71fbecd9` 的 `speaker` | `char_unknown` | `char_kongyiji` |
| 待确认对白 | 2 | 1 |

**要保留修订，请通过工坊或 `n2s review` 保存补丁。** 直接改生成的 JSON，下次构建可能被覆盖。原文改动后，[overrides.py](../../python/n2s/pipeline/overrides.py) 会尝试重新定位锚点，无法可靠定位的条目会标记为 `orphaned`。

### 哪些步骤会重算

[StageCache.decide()](../../python/n2s/pipeline/cache.py) 用 `artifacts/.stage_cache.json` 中的 `raw_key` 和 `effective_key` 判断是否需要重算。前者跟踪原文、上游结果、算法设置等输入，后者还考虑相关补丁。以有 `.raw.json` 的步骤为例，常规判断可简化为下面三种情况。

```python
if 自动结果需要重算:
    raw = 运行这一阶段的算法()
    保存原始结果(raw)
elif 只有相关补丁变了 or 需要重放已有结果:
    raw = 读取原始结果()
else:
    return 读取生效结果()
return 应用补丁并完成本阶段检查(raw)
```

显式的 `--from s4` 会尽量沿用前面已有的结果，从 S4 起重跑。`--scene sc_0001` 会把场景换成对应的片段范围，供 S4 至 S6 局部处理，最后仍组装整包。工坊里切换作品默认文本模式时，如果已有完整包且没有正在执行的任务，只需从 S8 重新组装并校验。

## 排查入口

| 你想查什么 | 先看什么 | 再跟哪个文件 |
|---|---|---|
| 章切错了，或引号没切开 | `00_source.json` | [chapters.py](../../python/n2s/ingest/chapters.py)、[segments.py](../../python/n2s/ingest/segments.py) |
| 两个人被合并了 | `10_entities_raw.json` 和 `20_entities.json` 的 `merge_decisions` | [s2_merge.py](../../python/n2s/stages/ai/s2_merge.py) |
| 对白给错人 | 查 `40_annotations.json` 的 `speaker`、`evidence`，再对照原文线索和 `41_speaker_memory.json` | [s4_speakers.py](../../python/n2s/stages/ai/s4_speakers.py) |
| 角色 ID 正确，画面却显示“？？？” | 查是否尚未揭名、`display_name_override`、`n2s.anonymous` | [scene_text.py](../../python/n2s/stages/det/scene_text.py) |
| 角色不该出现或站错地方 | 先对照 `50_staging.json` 与包内 `show/move/hide` 指令 | [stage_tracker.py](../../python/n2s/stages/det/stage_tracker.py)、[stage_canvas.gd](../../runtimes/godot-player/scripts/stage/stage_canvas.gd) |
| 音效时点不对，或没响 | 依次查 `60_direction.json`、场景里的 `sfx`、`story/assets.json` | [scene_cues.py](../../python/n2s/stages/det/scene_cues.py)、[audio_director.gd](../../runtimes/godot-player/scripts/audio_director.gd) |
| 不知道某个字段是谁定义的 | 工程中间数据和最终包分别有模型 | [models_internal.py](../../python/n2s/core/models_internal.py)、[models.py](../../python/n2s/core/models.py)、[字段参考](../../spec/docs/README.md) |
| 想知道效果有没有变好 | 查构建问题用 `artifacts/issues.json`，查耗时和用量用 `runs/`，对照人工答案用 `n2s eval` | [评测代码](../../python/n2s/eval/)、[金标样本](../../eval/gold/) |

## 自己跑一遍

按[快速开始](quickstart.md)安装好依赖后，在仓库根目录用 PowerShell 运行。选一个新的工程目录，避免覆盖已有的原文副本。

```powershell
.\.venv\Scripts\n2s.exe init eval/gold/kongyiji/source.txt -o build/flow-demo.n2s --title "孔乙己"
.\.venv\Scripts\n2s.exe build build/flow-demo.n2s --offline
.\.venv\Scripts\n2s.exe play build/flow-demo.n2s --godot
```

在 `build/flow-demo.n2s/` 下搜索 `p_000003.s04`，按 `artifacts/00_source.json` → `artifacts/40_annotations.json` → `build/source.storypack/story/scenes/sc_0001.json` 的顺序打开。能在三个文件中认出同一句话，就能用同样的方法追其他句子。
