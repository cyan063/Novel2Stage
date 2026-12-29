# Novel2Stage 实现计划与演进边界

> [!IMPORTANT]
> **日常编码必读**：具体开发约束、防补丁/防过拟合红线以 [AGENTS.md](AGENTS.md) 与 [开发准则与验收清单](docs/DEVELOPMENT_PRINCIPLES.md) 为准；全链路数据流见 [项目流程与伪代码](docs/guides/project_flow.md)。本文仅保留当前模块范围、核心边界与待验收目标，历次逐句评测记录统一归档在 [`eval/reports/`](eval/reports/)（近期进展见 [P0–P1 验收](eval/reports/p0_p1.md)、[P1–P4 本地验收](eval/reports/p1_p4.md)、[人物识别评测](eval/reports/phase1_quality.md) 与 [双端播放实测](eval/reports/phase1_playback.md)）。

## 进度总览

| 阶段 | 已落地能力 | 待完成验收与演进边界 |
|---|---|---|
| Phase 0 说话人归属 | 人物发现、身份复核、按阅读进度揭名、心声与引语分类、保留旧章原始标注与人工修正 | 扩充跨题材独立盲标样本，核对隐含心声、多组织同称、群体发言与在线长篇一致性 |
| Phase 1 人物识别 | 模型覆盖核验、超限按段降块、局部简称、配角补录与跨章别名独立双证复核 | 对人物表变化的长篇补齐 S4 在线回放，逐句核对误合、错绑与未知 |
| 1.1 空镜与节奏 | 空台环境铺垫延迟登场、可跳过停顿、同侧进出、跨镜延续与护眼模式位移保留 | 扩充纯景物开场、多人错时走位与跨场门廊连续性样本 |
| 1.2 凝练与原文 | `stage_condensed` / `faithful` / `stage_brief` 三档切换、原位对照、短引语提示吸收、静默拍、原句摘录与逐字还原校验 | 独立盲评不同题材的过场可读性与关键因果保留 |
| 2.1 信物与高潮 CG | 跨章额度控制、工坊候选生成/预览/采纳、分镜指定对白轮数、画廊解锁 | 验收真实生图后端下的服饰、发色与跨场画面一致性 |
| 2.2 跨章叙事记忆 | `story_ledger.json` 隔离回忆/想象、职务交接核验、按进度公开人物志、可选跨章重访 | 补测化名潜伏、复杂阵营变更与工坊内记忆快修 |
| 2.3 声音 | 内置配乐库、离线合成语气词（新用户默认关闭，保留偏好）、重逢母题复用、人声压低 BGM | 长时间循环听测，按需接通外部 TTS 与配乐生成任务 |
| 3.1 观看与编辑 | 新作默认关闭自动探索，工坊完整预览支持 `E` 键查看上下文快修并写入 `overrides.json` | 测量超长篇工程从快修保存到恢复播放的端到端耗时 |
| 4.1 双端交付 | 一键导出单文件 `.storypack`、Windows 独立桌面目录与静态网页目录 | 干净发行系统、实体手机与多浏览器兼容性及跨版本存档验收 |

### 产品方向与工程约束

- **本地创作、双端消费**：保持桌面端本地创作工坊；读者通过 Windows 独立版或自适应网页包游玩，不单独维护原生手机客户端。
- **默认无分支动态舞台剧**：导入后即可观看、切回原著或就地快修；互动分支、心相和探索保持可选扩展。
- **零外部配置可运行**：无生图、TTS 或在线模型密钥时仍能离线生成并用占位美术与内置音库完整播放；远程调用须经显式隐私授权。
- **确定性数据契约**：S0 确定性切分，全文通过 `source_refs` 完整追溯；`StoryPackage` 只含纯数据，永久禁止携带可执行脚本。模型修改后必须运行 `n2s schema export` 与 `n2s schema check`。

---

## Phase 0　全量与增量说话人归属

**核心目标：宁可诚实保留未知并提示复核，绝不静默张冠李戴或反向剧透。** 优先拦截未提示的错绑、会向后传播的身份误合、提前揭名以及把心理活动/嵌引词演成现场对白。先判定是否开口（`quote_roles`），再结合证据判定是谁说或谁在想；心声与转述不为下一轮对白提供署名，也不触发引号内描述的进退场与音效。

### Phase 0 的改动入口与验收

从 [`annotate_segments`](python/n2s/stages/ai/s4_annotate.py) 进入工作区标注（独立评测 `S4Annotator.annotate` 另有评分入口）：

| 要排查的问题 | 先看哪里 | 应保持的行为 |
|---|---|---|
| 局部重跑多发请求、读到未选章节 | [s4_context.py](python/n2s/stages/ai/s4_context.py) | 已纳入上文可只读参考；只请求重跑范围与输出范围的交集，复用其余旧标注。 |
| 错绑、跨段续说、提前揭名 | [s4_speakers.py](python/n2s/stages/ai/s4_speakers.py) 与 [dialogue.py](python/n2s/stages/ai/dialogue.py) | 先确定引语类型、身份和原文证据，再编排演出；证据不足保留 `char_unknown`。 |
| 心声、转述或告示被演成现场对白 | [quote_roles.py](python/n2s/stages/ai/quote_roles.py)、[s4_performance.py](python/n2s/stages/ai/s4_performance.py) 与 [direction_cues.py](python/n2s/stages/ai/direction_cues.py) | 预想问答沿用想象者视角；区分类型不明与人物未知，单独核查舞台命令。 |
| 后文身份污染旧章、同称异人 | [speaker_memory.py](python/n2s/stages/ai/speaker_memory.py) 与 [speaker_crosscheck.py](python/n2s/stages/ai/speaker_crosscheck.py) | 同章独立署名优先；模型复核动作主语，程序核验引文与听者；保留原始标注与人工修改。 |
| 漏标、补标范围、窗口重试 | [s4_annotate.py](python/n2s/stages/ai/s4_annotate.py) | 补标只处理遗漏片段，演出建议不能改写已锁定的发言人。 |
| 动作、表情、进退场组装 | [s4_performance.py](python/n2s/stages/ai/s4_performance.py) | 忠实转换经过原文证据核验的结构化事件，不在下游猜测新剧情。 |

修改后先跑 [test_s4.py](python/tests/unit/test_s4.py)、[test_speaker_accuracy.py](python/tests/unit/test_speaker_accuracy.py) 与 [test_speaker_memory.py](python/tests/unit/test_speaker_memory.py)，再按 [对话评测说明](eval/dialogue_cases/README.md) 对照整书与增量追加结果。

---

## Phase 1　人物识别、舞台节奏与双轨阅读

### 人物识别与配角补录

**先判断一个词是否指人，再判断它指谁，最后判断这句话是谁说的。** 模型负责理解上下文语义，程序负责核验原文依据、维护稳定 ID、隔离揭名进度与重放人工修改；禁止把规则猜出的词当成已确认身份去跳过模型核验。

1. **[S1 人物提取](python/n2s/stages/ai/s1_entities.py)**：逐块采用通过校验的模型结果（有效的空名单也算覆盖成功）；遇到上下文超限时按完整段落拆小重试。普通代词不入稳定别名，第一人称叙述者单独处理。
2. **严格限制规则回退范围**：仅对缺少可用模型结果覆盖的段落启用保守回退，重叠段落只计一次，成功块内的署名不拿去凑回退次数。[增量追加与局部重建](python/n2s/pipeline/steps/entities.py)遵循同一边界。
3. **[S2 身份归并与别名双证](python/n2s/stages/ai/s2_merge.py)**：主名与别名归并需核对独立、不重叠的原文证据；同一句中互为主客体对话、同称多人竞争或仅有传闻/同框时保留区分并留待复核，禁止仅凭置信度强并或提前公开真名。
4. **[S4 名单外配角补录](python/n2s/stages/ai/s4_speakers.py)**：复用 `unlisted_speaker`，先在 [speaker_evidence.py](python/n2s/stages/ai/speaker_evidence.py) 核实称呼确实指向当前发言人（而非受话人或前句说话人），优先匹配已有身份，确有必要才新建角色并同步写入原始实体表与 `id_registry.json`。
5. **[局部简称核验](python/n2s/stages/ai/speaker_review.py)**：仅在附近有唯一完整署名、对话连续且模型引文一致时于当前对话内沿用；换人、时空跳跃或选段缺口即停止，不推广为全书别名，也不改变揭名时点。
6. **补录后单轮定向复核**：新身份登记后，仅对本批次同一段对话中仍为 `char_unknown` 的应答最多复核一轮，不改动已确认归属与人工修订，禁止链式递归补人。回归用例见 [test_hybrid_speakers.py](python/tests/unit/test_hybrid_speakers.py) 与 [test_identity_links.py](python/tests/unit/test_identity_links.py)。

### 空镜、走位与双轨阅读关键边界

- **舞台连续性与可见性**：区分**物理在场可见性**与**读者已知身份**——已入镜的未揭名角色按原文时机正常显示默认立绘与移动轨迹，名牌与人物志保持匿名防剧透；明确在画外（`offscreen`）或幕后的角色不亮室内立绘。连续同地切镜按结构化 `continuity` 延续在场立绘，时间跳跃不误继承旧站位。
- **双轨阅读安全互锁**：[stage_adaptation.py](python/n2s/core/stage_adaptation.py) 与 [scene_text.py](python/n2s/stages/det/scene_text.py) 仅在说话人已知且置信度达标时吸收纯引语提示，始终保留 `source_refs` 供播放器随时切回或用 `reconstruct_verbatim_text` 100% 逐字还原原著。

---

## Phase 2–4　特写记忆、快修与双端发布要点

- **信物、CG 与预算控制**：[direction_pacing.py](python/n2s/stages/ai/direction_pacing.py) 控制每章信物与剧情 CG 密度；只短暂露面的路人默认不计入付费定妆计划，人工定位与剧情 CG 需求优先（见 [projects.py](python/n2s/studio/operations/projects.py) 与 [portraits.py](python/n2s/studio/operations/portraits.py)）。
- **跨章账本隔离**：[story_ledger.py](python/n2s/stages/det/story_ledger.py) 只顺序吸收现实时间线可核验的原文事实，回忆、想象与可选探索支线不污染主线身份与关系账本；结构细节见 [项目设计 · 叙事记忆与玩家选择](docs/PROJECT_DESIGN.md#叙事记忆与玩家选择)。
- **快修与双端一致性**：工坊快修统一落入 `overrides.json` 并按受影响的最早阶段局部重建；涉及舞台状态、停顿、特写、画廊与存读档的改动，需在 Godot 播放器、无头 `story_runner.gd`、Python [stage_state.py](python/n2s/core/stage_state.py) 与静态网页 [player.html](python/n2s/player/static/player.html) 四端保持终态一致。
