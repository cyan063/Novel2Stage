# 贡献指南（Contributing to Novel2Stage）

感谢你关注并参与 Novel2Stage (`n2s`) 的开发！在提交 Pull Request 前，请阅读并遵循以下约定。

动手前先读 [AGENTS.md](AGENTS.md) 与[开发准则与验收清单](docs/DEVELOPMENT_PRINCIPLES.md)，建立全局数据流心智模型可读[项目流程与伪代码](docs/guides/project_flow.md)，定位问题最早出现的环节后再按改动范围选择成品验收项。

## 1. 开发环境设置

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
```

## 2. 核心架构红线

1. **禁止 LLM 改写原文或自造片段 ID**：切分与字符偏移在 `n2s.ingest`（S0）中确定性完成；AI 阶段只对已有 `segment_id` / `paragraph_id` 做结构化标注。
2. **Schema 与受限词表单一事实来源**：
   - 修改 `python/n2s/core/models.py` 或 `models_internal.py` 后，必须运行：
     ```powershell
     .\.venv\Scripts\n2s schema export
     .\.venv\Scripts\n2s schema check
     ```
   - 新增表情、动作、语气、特效或音效标签时，必须同步更新 `spec/vocab/*.json` 与 `runtimes/godot-player/vocab/`。
3. **隐私闸门与离线可测性**：
   - 严禁绕过 `n2s.llm` 的 `PrivacyBlocked` 检查或硬编码 API Key。
   - 所有单元与集成测试必须保持 100% 离线确定性运行（测执行器与播放器时直接输入构造好的结构化标注，禁止为离线单测在下游写中文剧情正则）。
4. **分层防火墙、缓存版本与多端一致性**：
   - `stages/det/` 与双端播放器只消费结构化字段，禁止新增匹配中文原文词句的剧情正则。
   - 修改 S2/S4/S5/S6 产物语义时，同步评估 [cache.py](python/n2s/pipeline/cache.py) 的 `*_REVISION` 版本号及 `overrides.json` 兼容。
   - 修改舞台指令、可见性或 `extensions` 时，保持 Godot 画布、`story_runner.gd`、[stage_state.py](python/n2s/core/stage_state.py) 与 Web [player.html](python/n2s/player/static/player.html) 行为一致。

## 3. 按修改目标找代码

| 要改的行为 | 实现入口 |
| --- | --- |
| 从某章或某一阶段开始构建 | [构建入口](python/n2s/pipeline/runner.py)安排顺序，[源稿范围](python/n2s/pipeline/source.py)决定复用哪些章节，[缓存](python/n2s/pipeline/cache.py)判断是否重新计算或只重放人工修正。每个阶段的读写在 [steps](python/n2s/pipeline/steps)。 |
| 人物别名、身份揭晓、对白归属 | [人物归并](python/n2s/stages/ai/s2_merge.py)生成角色表。[说话人判读](python/n2s/stages/ai/dialogue.py)调度初判与复核，[证据检查](python/n2s/stages/ai/speaker_evidence.py)定位引文，[复核](python/n2s/stages/ai/speaker_review.py)处理有争议的对白。 |
| 进退场、镜头、音乐与停顿 | [舞台状态](python/n2s/stages/det/stage_tracker.py)跟踪角色位置，[跨场调度](python/n2s/stages/det/s5_staging.py)处理场景切换。[导演入口](python/n2s/stages/ai/s6_direction.py)组合规则、模型窗口和章节节奏。 |
| 台词如何进入成品、如何回到原文 | [场景编译](python/n2s/stages/det/compile_scene.py)按原文顺序组织块，[文本输出](python/n2s/stages/det/scene_text.py)处理旁白合并、对白、原文引用和字符偏移。[组包](python/n2s/stages/det/s8_assemble.py)写出成品，[校验](python/n2s/core/validation)检查引用、分支、演出和资产。 |
| 工作室与播放 | [StudioService](python/n2s/studio/service.py)保留 HTTP 服务和本地调用方使用的入口，具体操作在 [operations](python/n2s/studio/operations)。Python 的播放、跳转预览共用[舞台状态](python/n2s/core/stage_state.py)。Godot 的交互与自动播放共用[分支条件](runtimes/godot-player/scripts/core/story_conditions.gd)。 |

## 4. 离线回归

在项目根目录用开发环境运行 `python eval/tools/regression.py --out build/regression-before`。入口运行 Ruff、Schema、参考包、pytest 和 12 个文学样本。重构后改用新的输出目录，并传入 `--baseline build/regression-before/summary.json` 比较逐个作品的成品指纹与说话人指标。两次使用相同选项。`--gutenberg` 可指定本地 `pg23962.txt`，抽取《西游记》18 回样本，分别一次构建和分两批追加。`--godot` 可指定 Godot 可执行文件验证两版完播。两次都启用 Godot 时，回归也会比较播放记录中的每个事件。

本轮重构的样本范围、缓存兼容性和复现命令见[验收记录](eval/reports/core_refactor.md)。

### 分项执行

```powershell
.\.venv\Scripts\ruff check python
.\.venv\Scripts\ruff format --check python
.\.venv\Scripts\n2s schema check
.\.venv\Scripts\n2s validate examples/minimal --strict
.\.venv\Scripts\n2s validate examples/effects-showcase --strict
.\.venv\Scripts\n2s validate examples/kongyiji --strict --public
.\.venv\Scripts\pytest
```
