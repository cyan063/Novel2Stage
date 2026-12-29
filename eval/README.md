# 评测集与评测流程

## 人物与对白质量

[跨题材盲标诊断与舞台对账](reports/persist_blind_benchmark.md)分列原始 301 句与新增 242 句对白，复测同称、化名、多人插话、引语类型和无署名长对话。报告附带冻结指纹、跳时残留对照、账本隔离和 Godot 逐块回放命令。标签待独立人工复核。

[Phase 1 人物与对白评测](reports/phase1_quality.md)分别检查成品对白、长篇身份延续、人物表和播放。各组的样本与判分方式不同，保留各自的分母。冒烟测试只验证流程，追加版与整书使用同一份原文，不当作新增样本。

### 核对成品

[成品检查工具](tools/cast_quality.py)读取单篇评测的 `result.json` 和同目录构建工程，按原文片段关联成品得分、有效标注和人物表。遇到原文或标注指纹变化、引语未对齐、标注和成品发言人不一致时停止。它只读取本地数据。

~~~powershell
python -X utf8 eval/tools/cast_quality.py <单篇结果目录>
python -X utf8 eval/tools/cast_quality.py <长篇结果目录> --append
~~~

按作品分别核对发言身份与人物卡。一个参考身份查不到卡、查到多张卡，以及多个参考身份共用一张卡，分别记在 `identities.missing`、`multiple` 和 `shared`。同称异人或同人异名都可能影响结果。没有对白的角色不能据此判错。逐句查看 `diagnostics`，其中 `needs_review` 表示有效标注中的复核标记。`silent_wrong` 只数没有复核标记的错绑或身份冲突。没有揭名标注的样本，`early_nameplates` 留空。

### 核对长篇

[长篇检查工具](tools/quote_probe.py)只执行人物提取、身份归并和引语归属，便于对照进入对白阶段前后的人物表。原文可用[清单](quote_probe/manifest.json)中 `pg` 对应的 Project Gutenberg UTF-8 原版，或同一版本预处理后的七回文本。程序先校验原始文件或处理后文件，再核验规范化指纹、章节总数、标注指纹和引语 ID。生成模型只接收原文及正常的流水线上下文。

~~~powershell
python -X utf8 eval/tools/quote_probe.py <作品键> <文本路径> --out <新目录>
python -X utf8 eval/tools/quote_probe.py <作品键> <文本路径> --out <新目录> --model <模型名> --cache <该作品的缓存目录>
~~~

第一条使用离线规则。第二条只读缓存，联网另加 `--allow-remote --max-requests N`，上限包括重试。模型请求缺失或发生回退时保留诊断，不输出有效分数。输出截断时记录原失败，使用 `--chunk-chars` 更改目标块长的补测必须另列。用 `http.json` 核对请求、缓存和用量。

每份 TSV 按片段 ID 保存两套独立模型标注。标注时只给编号和原文，同一章每批至多 45 段，前后各带至多 1,050 和 850 个字符。不同称呼用 `/` 分隔，`-` 为非对白，`?` 为不确定。两套标注均未看系统答案，未经过独立人工复标。重新标注时另存版本，禁止根据预测补写参考称呼。

在 `scores.json` 中先看可比段数 `named`。两个模型对称呼有交集且原文可查才进入分母，统一的第一人称和群体标签例外。把 `unique` 与 `multiple` 相加得到称呼命中数，后者命中多张卡。另列称呼不同、未知、类型错误、共同判断为非对白及未取得共同判断的片段。对同一作品内只有一个共同称呼且多次命中的片段，`repeated_names` 给出实际发言 ID 与次数。结合原文和 `s2.json`、`final.json` 排查重卡及误合并。称呼匹配率不能代替身份准确率。

## 目录

```
eval/
├── GUIDELINES.md            标注规范（改判定标准时提升 guideline_version）
├── gold/<work_id>/          source.txt、meta.json、00_source.json、gold.draft.json、gold.json
├── reports/                 S4 评测报告
└── tools/fetch_wikisource.py  从维基文库取公版原文（繁转简），可复现
```

| work_id | 篇目 | 引号片段 | 用途 |
|---|---|---|---|
| `guxiang` | 故乡 | 41 | 主评测 |
| `zhufu` | 祝福 | 84 | 主评测 |
| `kongyiji` | 孔乙己（开头节选） | 6 | 冒烟 |

另有[跨题材对白回归集](dialogue_cases/README.md)和独立的古典小说诊断集。《西游记》第一回和《红楼梦》第三回节选用于逐句检查，《西游记》前 18 回用于离线整书、尾部追加与 Godot 完播测试。它们与上表三篇分别统计，见[实测记录](reports/phase01_dialogue.md)。

网文连载有四篇原创样本，先生成前两章，再追加剩余章节，检查角色归并、插话和旧章名牌。新增[《去月亮的船》](dialogue_cases/webnovel/moon_ferry/source.txt)单独计分，见[复现命令](dialogue_cases/README.md#网文连载)与[P0.3.4 复测](reports/phase034_dialogue.md)。

## 常用命令

```bash
# 0. 配置：项目根目录放 .env（API_KEY、BASE_URL、N2S_MODEL），n2s.toml 里定义端点
python eval/tools/list_models.py          # 确认网关上有哪些模型

# 1. 先看窗口和 token 估算，不花钱
n2s eval predict eval/gold/guxiang/00_source.json --dry-run

# 2. 用 LLM 跑 S4（.env 里的 N2S_ALLOW_REMOTE=true 已替代 --allow-remote）
n2s eval predict eval/gold/guxiang/00_source.json --endpoint deepseek \
    --limit-windows 2 --max-cost 0.5 -o eval/reports/guxiang_s4_smoke.json

# 3. 全量预测与评测
n2s eval predict eval/gold/guxiang/00_source.json --endpoint deepseek \
    --max-cost 2.0 -o eval/reports/guxiang_s4_pred.json
n2s eval run eval/gold/guxiang --predictions eval/reports/guxiang_s4_pred.json \
    -o eval/reports/guxiang_s4.json

# 4. 离线复现（缓存命中，不再发请求）
n2s eval predict eval/gold/guxiang/00_source.json --endpoint deepseek --offline
```

`.env` 与 `n2s.toml` 都在 `.gitignore` 里：前者放 Key，后者放端点、价格和预算，
两者都不提交。命令行参数优先级最高，其次 `n2s.toml`，最后是 `.env` 的 `BASE_URL`。

## 本地人工选段

使用 [long_dialogue.py](tools/long_dialogue.py) 的 `--gold-dir` 入口，目录放在被 Git 忽略的 `workspaces/` 下。输入为无章标题的连续正文 `source.txt`、人工确认的 `gold.json` 和含 `normalized_sha256` 的 `meta.json`。若元数据含 `gold_sha256`，运行前还会校验金标内容。可在 `crowd_scope` 中按原始片段 ID 记录已知群体的 `members`，值为完整的金标人物 ID 列表。成员名单不确定时只评群体身份。

下列命令分别使用本地规则和已有模型响应。将 `<选段目录>`、`<缓存目录>` 替换为本机路径，每次指定新的输出目录。回放需要缓存完整，禁止将请求缺失或回退的结果当作模型实测。

~~~powershell
python -X utf8 eval/tools/long_dialogue.py --gold-dir "<选段目录>" --out build/gold-local
python -X utf8 eval/tools/long_dialogue.py --gold-dir "<选段目录>" --out build/gold-replay --speakers-only --identity-review --model deepseek-v4.1-flash --cache "<缓存目录>"
~~~

联网需另加 `--allow-remote --max-requests N`，只用于已获准发送至配置端点的选段。整段、首批、追加和重试共用本次上限。中断后按 `http.json` 扣除已用次数再续跑。原文、金标、缓存和逐句输出留在本地私有目录，模型只接收构建所需的选段和提示。

分章副本在段数中点切开，两版使用相同正文和标题。核对 `freeze.json` 后，查看 `result.json` 的 `full.sample`、`after_append.sample` 和其中的 `diagnostics`。主指标按金标对白计分。跨批次比较用 `gold_id_agreement`，另保留按成品对白并集计算的 `known_id_agreement`。联网追加若把首批片段列为目标，评测会在发送前中止。只读上下文允许包含旧章。

心声按两种口径单列。`thought_type` 只核对块类型，`thought` 同时核对类型与人物，两者均给出正确数和总数。`false_dialogue` 统计误编成对白的所有非对白引语。群体身份看 `crowd`，明确列出成员的句子另看 `crowd_members`。详见 [P0.4 复测](reports/phase04_quotes.md)。

`early_nameplates` 核对成品名牌。若显示的称呼是金标人物的姓名或别名，却未在当前引语结束前出现，计为一次提前揭名。紧接这句的后置署名视为当句揭名。该项排除群体，以首次字面出现为准，无法判断同名者或剧情中的伪装。参见[首轮基线](reports/phase03_baseline.md)和[人物身份复测](reports/phase033_identity.md)。

## 判定口径

- 说话人准确率只统计金标为 `dialogue` / `thought` 的片段；说话人为空算错。
- `explicit` / `implicit` 由程序按“相邻叙述里有没有说话标记”判定，金标和预测用同一套规则。
- 原文哈希不一致时 `n2s eval run` 直接报错，说明金标过期，需要重跑 `n2s eval draft --force`。
