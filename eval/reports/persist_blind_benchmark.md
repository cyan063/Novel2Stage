# 跨题材盲标诊断与舞台对账

2026-12-27 · 本地离线 · `codex/eval-bench` · 生产代码基点 `21ed96d` · 评测工具 `4d46854`

**新增 12 篇的 242 句对白中，28 句唯一匹配（11.57%），19 句错归（7.85%），195 句未知（80.58%）。** 19 句错归均未标记复核，其中 14 句涉及同职衔异人，5 句涉及同人异名。舞台另有一项可复现的残留问题。回忆或想象结束后，如果同地返回现实并发生时间跳跃，缺少切镜证据时旧角色会在空镜中重现。

[样本和标签入口](../dialogue_cases/README.md#跨题材难例) · [判定规范](../GUIDELINES.md) · [对白评分](../tools/dialogue_cases.py) · [舞台对账](../tools/reconcile_stages.py) · [复现命令](#复现命令)

## 读数范围

- 新篇均为原创，正文和逐句标签由同一助手在预测前写定。S0 按 `normalized_sha256` 和引语顺序校验，分仓间无重复正文。构建只接触原文与篇名，生成故事包后才比对答案。22 篇均为 `reviewed=false`，尚待独立人工盲审。结果只用于诊断。
- 原始 6 篇开发、4 篇保留样本维持原路径、原标签和 301 句分母。新增样本各 6 篇，存于各仓 `hard/`。先冻结再跑保留集。补充同职衔直接署名的两个对照后重新冻结，前 20 篇逐句结果一致。归档后再次全跑，22 篇逐句结果一致。保留集已经用于诊断。
- 22 个新建工程均通过严格故事包校验。HTTP 请求、缓存命中、人工覆盖条目、缺段、规则回退和漏编对白均为 0。没有调用在线模型。离线基线不代表接入模型后的能力。

## 对白与引语

对白以人物卡的显示名和别名对齐。参考身份只能匹配一张卡，且卡 ID 与成品发言人一致，才计正确。已给出具体 ID 但未通过核对计错归。`char_unknown` 或未编成对白计未知。本轮所有未知都保留了对白类型。正确率分母包括未知。

| 分组 | 篇数 | 对白 | 正确 | 错归 | 未知 | 正确率 |
|---|---:|---:|---:|---:|---:|---:|
| 原开发集 | 6 | 181 | 75 | 0 | 106 | 41.44% |
| 原保留集 | 4 | 120 | 43 | 0 | 77 | 35.83% |
| 原始合计 | 10 | 301 | 118 | 0 | 183 | 39.20% |
| 新开发集 | 6 | 121 | 16 | 10 | 95 | 13.22% |
| 新保留集 | 6 | 121 | 12 | 9 | 100 | 9.92% |
| 新增合计 | 12 | 242 | 28 | 19 | 195 | 11.57% |
| 全部 | 22 | 543 | 146 | 19 | 378 | 26.89% |

下表每格依次为**正确 / 错归 / 未知**。新旧样本难度不同，两组分数之差不能解释为引擎版本退步。

| 难点 | 开发篇 | 保留篇 | 合计 |
|---|---|---|---|
| 仙侠两派同称，受话人与说话人切换 | `tide_bell` 4 / 0 / 16 | `ember_relay` 2 / 0 / 16 | 6 / 0 / 32 |
| 同一职衔直接署名，跨章或同席换人 | `bronze_map` 1 / 8 / 5 | `pearl_feast` 2 / 6 / 9 | 3 / 14 / 14 |
| 化名潜伏与首次揭名 | `glass_negative` 2 / 2 / 16 | `ferry_stamp` 1 / 3 / 15 | 3 / 5 / 31 |
| 职场与剧团，多人插话及齐答 | `night_press` 5 / 0 / 18 | `understudy` 2 / 0 / 21 | 7 / 0 / 39 |
| 书信、告示、嵌引词、心声与口头复述 | `dead_letter` 2 / 0 / 10 | `blackboard` 3 / 0 / 9 | 5 / 0 / 19 |
| 长轮次无署名及同人续说 | `last_orbit` 2 / 0 / 30 | `half_board` 2 / 0 / 30 | 4 / 0 / 60 |

### 错误最早出现的位置

**S2 人物表**　按篇统计新增样本的 40 个发言身份。`20_entities.json` 中 26 个有唯一对应卡，12 个缺卡，2 个关联多张卡。逐句核查 `40_annotations.json` 的 `needs_review`，195 句未知全部标记复核，19 句错归都没有标记。47 句给出具体身份的对白中，仅 28 句唯一匹配。

| 参考身份在成品中的对应情况 | 对白 | 正确 | 错归 | 未知 |
|---|---:|---:|---:|---:|
| 唯一卡 | 175 | 28 | 0 | 147 |
| 未找到卡 | 49 | 0 | 14 | 35 |
| 多张卡 | 18 | 0 | 5 | 13 |

- **同称异人**　`bronze_map` 和 `pearl_feast` 的 `20_entities.raw.json` 各保留一张职衔卡，均未建立两个组织各自的具名持有人。按篇内对白从 1 编号，前篇第 2、4、7、9、12、13、14 句和后篇第 2、4、6、8、9、13 句共 13 句，原始 S4 均以 `explicit_tag` 绑定各篇的职衔卡。前篇第 6 句 `p_000010.s02` 在原始 S4 仍为未知，`41_speaker_memory.json` 再以 `delivery_beat` 补到 `char_tangzhu`。共 14 句错归。
- **同人异名**　两篇潜伏样本分别保留 `char_xiaopu` 与 `char_luting`、`char_tangqi` 与 `char_xueyan`，合并决定均为空。5 句 `alias_conflicts` 已计入错归。按引语起点，首次真名出现前受保护的引语分别有 15 和 11 句，提前亮名 0 句。首次揭名所在的 `p_000022.s02` 和 `p_000017.s02` 名牌均为「？？？」。前者底层已有具体 ID，后者仍为未知。
- **S4 归属**　147/195 句未知已有唯一对应卡。两篇长对话各只认出开头两句，最长连续 24 轮与 26 轮无署名对白全部未知。两篇群像里 4 句齐答识别 2 句。不能用单纯补卡解释这些缺口。
- **S4 类型**　22 篇共有 560 条引语，含 543 句对白、6 句有视角人物的心声、6 条书面引文和 5 个嵌引词。新增的 4 句心声和 6 条书面引文在 `40_annotations.raw.json` 已全部变成未知发言人的对白，两篇各 5 条 `false_dialogue`。书面引文只检查类型，心声才检查人物。原样本 2 句心声均判对。5 个嵌引词均保留为旁白。
- **S8 旁白合并**　如 `dead_letter/p_000001.s02` 的区间 `[27,31)` 被同段 `p_000001.s01` 的 `[0,34)` 完整包含。评分器检查同段的 `source_refs` 覆盖范围，避免把合并后的嵌引词误报为丢失。邻段重文或部分覆盖不算匹配。

### 名牌、同框和跨章追加

`alias_overlaps` 只对答案中明确合并的称呼查同框，按身份与文本块计数，不重复扣对白分。`glass_negative` 第三场在 `p_000020.s01` 显示化名卡，`p_000022.s02` 又显示真名卡。成品从 `sc_0003/b_84975d7d` 起有 11 个文本块同时显示两张卡，Godot 轨迹也能看到。`ferry_stamp` 虽有身份拆分，同框为 0。匿名卡仍物理可见。

| 作品 | 旧章原始标注保留 | 两版都错且同 ID | 两版都未知 | 两版各自同框块数 |
|---|---:|---:|---:|---:|
| `glass_negative` | 9/9 | 2 | 16 | 11 |
| `ferry_stamp` | 17/17 | 3 | 15 | 0 |
| `bronze_map` | 14/14 | 8 | 5 | 0 |

三篇各取前两章建工程，追加余章后与一次性整书构建对照。发言 ID、名牌、对白集合和 `stage_differences` 的差异均为空，六份成品均可逐字还原，仍共同错归 13 句。追加版不计入样本总数。

## 舞台与现实账本

**自然样本**　22 篇共 33 场，`--strict` 全部通过。覆盖 162 条已知普通人物的在场对白、77 个尚无人物锚点的开场节拍、4 次定位、3 次同地连续切镜和 17 个现实账本引用。开场节拍是基于标注的计数，不能当成人工认定的纯景物句数。这组没有结构化门廊进出、时间跳跃或非现实场景，相关边界另用[结构化用例](../tests/test_reconcile_stages.py)验证。

**受控输入**　由 S0 产生片段与偏移，显式提供 S3 场景和 S4 事件，调用真实 S5、账本投影和 S8。对账只依据结构、可见状态与引用来源，不按中文词句推断走位。

| 边界 | 正常结果 | 反例与诊断 |
|---|---|---|
| 空镜与错时登场 | 左右镜像各 3 场、13 个文本块。开场前 3 块无人，随后按 1 人、2 人登场 | 把命令提前一拍，或提前显示第二人后又按时重复显示，`premature_shows` 仍可检出。缺失原锚点另报 `missed_entrances` |
| 同侧门廊与离场 | 每组 4 次进入、2 次退出。连续切镜沿用同一入口方向，跳时后可换边 | 出口反向、侧翼与方向矛盾、缺少隐藏、延迟到段末，分别检查 `portal_mismatches`、`exits_without_hide`、`mistimed_exits` |
| 连续切镜与跳时 | 切镜核对上一场来源、可见角色、站位、朝向、横向与纵深。跳时有新证据可重新登场 | 缺人、来源错误或姿态漂移进入 `continuity_breaks`。旧角色无论有无继承标记都检查 `time_jump_leaks` |
| 回忆与想象 | 现实门廊不沿用插叙方向。事实、情绪、人物档案保留现实来源。第三章只回溯第一章，改第二章为现实后改引第二章 | 两种非现实时线各注入 7 处错误引用，均由 `ledger_leaks` 找到。悬空或错类型引用报 `unmapped_ledger_refs`。手工固定档案和排除清单不当作新证据 |

**引擎残留，未注入故障**　同地的现实场景先有 A，回忆或想象中只有 B，返回现实时给定 `continuity=time_jump`，先空镜，下一段才有 B。下表用相同输入切换 `boundary_evidence`，运行未修改的 S5、S8 与播放器。

| 中间时线 | 跳时切镜证据 | 第三场首块 | 下一块 | 对账 |
|---|---|---|---|---|
| 回忆 / 想象，各 1 例 | 有 | 无人 | B | 2/2 通过 |
| 回忆 / 想象，各 1 例 | 空 | A | A、B | 2/2 同时触发提前登场和跳时残留 |

最早的异常在 [S5 恢复暂存画面](../../python/n2s/stages/det/s5_staging.py)。离开非现实时线时，恢复条件按地点选择旧帧，缺少边界证据时未按当前场过滤。`p_000003` 的初始命令已经出现 `show char_a`，成品和 Godot 在 `sc_0003/b_d11acce1` 都显示 A。这是同一次误演的两项诊断。立即返回且未跳时的对照允许恢复 A。这里只测给定结构的执行结果，未测自然文本触发该组合的频率。

**回放**　Godot 4.7.2 无头自动播放与 Python 默认路径逐块比较场景、块 ID、类型、发言人、焦点、空镜标记、内心遮罩和可见角色集合。34 次均完播，71 场、1,147 块无端间差异。其中基准 22 次 871 块、整书和追加 6 次 234 块、镜像 2 次 26 块、跳时返回 4 次 16 块。两端仍可重现同一处上游错误。回放差异与角色归属独立计数。

## 复现命令

### 冻结、评分与回归

从主仓库根目录开始，在同一 Windows PowerShell 会话中顺序执行。`$out` 每次生成新目录，包含故事包、逐句 `result.json`、诊断轨迹和测试临时文件。生产指纹覆盖 `python/n2s` 与提示词，语料指纹覆盖两仓相对路径、正文和标签。工具版本另见页首。

~~~powershell
$root = (Get-Location).Path
$wt = Join-Path $root 'build\worktrees\eval-bench'
$py = Join-Path $root '.venv\Scripts\python.exe'
Set-Location -LiteralPath $wt
$env:PYTHONPATH = "$wt\python"
$ErrorActionPreference = "Stop"
if ((Get-Location).Path -ne $wt -or (git branch --show-current) -ne "codex/eval-bench") { throw "worktree" }
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONIOENCODING = "utf-8"
$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
& $py -c "import n2s, pathlib; print(n2s.__file__); assert pathlib.Path(n2s.__file__).resolve().is_relative_to(pathlib.Path('python/n2s').resolve())"
if ($LASTEXITCODE) { throw "n2s" }
$out = "eval/build/r$([guid]::NewGuid().ToString('N').Substring(0,8))"
New-Item -ItemType Directory -Path $out | Out-Null
$env:TEMP = $env:TMP = "$wt\$out"
$env:HYPOTHESIS_STORAGE_DIRECTORY = "$wt\$out\hypothesis"
$env:RUFF_NO_CACHE = "true"
Write-Output $out
$engine = "f7c29af83e0b0c7d1244422ede19997caa3054a3c716e67ee245fa72bb6e98a4"
$corpus = "65b16d505bba960eb3293e7ecae05492f81b27a8104c682b4e4a739ba64317a3"
foreach ($split in @("dev","holdout")) {
    & $py eval/tools/dialogue_cases.py --split $split --frozen-hash $engine --frozen-corpus $corpus --out $out
    if ($LASTEXITCODE -ne 0) { throw "Failed $split" }
}
$files = @("eval/tools/dialogue_cases.py","eval/tools/cast_quality.py","eval/tools/long_dialogue.py","eval/tools/reconcile_stages.py","eval/tests")
& $py -m ruff check $files
if ($LASTEXITCODE) { throw "ruff" }
& $py -m ruff format --check $files
if ($LASTEXITCODE) { throw "format" }
$unit = @("dialogue_benchmarks","cast_quality","dialogue_groups","gold_dialogue","s5_staging","story_ledger") |
    ForEach-Object { "python/tests/unit/test_$_.py" }
& $py -m pytest -q -p no:cacheprovider --basetemp "$out/tests" eval/tests $unit
if ($LASTEXITCODE) { throw "pytest" }
& $py -m n2s.cli.main schema check
if ($LASTEXITCODE) { throw "schema" }
& $py -m n2s.cli.main validate examples/minimal --strict
if ($LASTEXITCODE) { throw "minimal" }
~~~

### 按篇核对与跨章追加

逐篇输出的八列依次为对白、正确、错归、未知、无复核标记的错归、别称冲突、误编对白、同框块数。单篇可用 `& $py eval/tools/cast_quality.py "$out/dev/glass_negative"` 查看人物卡及逐句复核标记。`--strict` 遇到对账异常或缺少账本返回 1。默认诊断保留对旧工程的支持，须查看 `ledger_checked`。

~~~powershell
@'
import json, sys
from collections import Counter
from pathlib import Path
from eval.tools.cast_quality import package
from eval.tools.dialogue_cases import case_folders, corpus_state, fingerprint
from eval.tools.long_dialogue import benchmark
from eval.tools.reconcile_stages import read_artifacts, reconcile

root = Path(sys.argv[1])
fields = ("dialogue", "correct", "wrong", "unknown", "silent_wrong", "alias_conflicts")
scenes, counts = 0, Counter()
for split in ("dev", "holdout"):
    for slug, folder in case_folders(split).items():
        run = root / split / slug
        r = json.loads((run / "result.json").read_bytes())
        assert r["pipeline_hash"] == fingerprint() and r["corpus_hash"] == corpus_state(split)[0]
        c = package(run)
        print(split, slug, *(c[k] for k in fields), r["false_dialogue"], len(r["alias_overlaps"]))
        a = reconcile(*read_artifacts(run / "work.n2s"))
        assert a["ok"] and a["ledger_checked"]
        scenes += a["scenes"]
        counts.update(a["counts"])
        if slug in {"glass_negative", "ferry_stamp", "bronze_map"}:
            dest = root / "append" / split / slug
            dest.mkdir(parents=True)
            assert benchmark(folder / "source.txt", dest, case=folder)
            for mode in (False, True):
                check = package(dest, append=mode)
                print(slug, mode, *(check[k] for k in fields))
print(scenes, counts)
'@ | & $py - $out
if ($LASTEXITCODE) { throw "audit" }
& $py eval/tools/reconcile_stages.py "$out/dev/bronze_map/work.n2s" --strict
if ($LASTEXITCODE) { throw "reconcile" }
~~~

### 跳时返回对照

这里不修改 S5 的任何输出。两种时线都应能复现无证据时的 `unanchored_actor`，给出切镜证据后两项均为空。

~~~powershell
@'
from pathlib import Path
import sys
from eval.tests.test_reconcile_stages import _return_probe
from eval.tools.reconcile_stages import reconcile
from n2s.core.models_internal import SceneDirection, SceneDirectionDocument
from n2s.stages.det.s5_staging import stage_all_scenes
from n2s.stages.det.s8_assemble import assemble_package

for timeline in ("flashback", "imagined"):
    for evidence in (False, True):
        args = _return_probe(timeline, "time_jump")
        doc, _, plans, _ = args
        if evidence:
            plans.scenes[-1].boundary_evidence = doc.paragraphs[2].text
        stage = stage_all_scenes(*args)
        result = reconcile(*args, stage)
        print(timeline, evidence, result["time_jump_leaks"], result["premature_shows"])
        dest = Path(sys.argv[1]) / "controls" / f"{timeline}-{int(evidence)}"
        direction = SceneDirectionDocument(scenes=[SceneDirection(scene_key=p.scene_key) for p in plans.scenes])
        assemble_package(*args, dest, staged_doc=stage, direction_doc=direction)
'@ | & $py - $out
if ($LASTEXITCODE) { throw "controls" }
~~~

### Godot 默认路径

用已跟踪的播放器文件在输出目录中导入副本，不写运行时源码目录。同时运行上面的 pytest 才能取得两份镜像测试包。最后一行统计应为 `34 71 1147`。对比只覆盖默认自动播放路径。

~~~powershell
$g = "$wt\.tools\godot\Godot_v4.7.2-stable_win64_console.exe"
$qa = "$wt\$out\godot"
$player = "$qa\player"
$env:APPDATA = $env:LOCALAPPDATA = "$qa\profile"
$env:XDG_DATA_HOME = $env:XDG_CONFIG_HOME = $env:XDG_CACHE_HOME = $env:APPDATA
New-Item -ItemType Directory -Path $player,$env:APPDATA | Out-Null
$src = "runtimes/godot-player/"
foreach ($path in (git ls-files -- $src)) {
    $dest = Join-Path $player $path.Substring($src.Length)
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest)) | Out-Null
    Copy-Item -LiteralPath $path -Destination $dest
}
& $g --headless --path $player --import --log-file "$qa\import.log"
if ($LASTEXITCODE) { throw "import" }
@'
from pathlib import Path
from subprocess import run
import sys
from n2s.core.loader import load_package
from eval.tools.reconcile_stages import compare_trace

root, godot = map(Path, sys.argv[1:])
qa = root / "godot"
packs = [p for split in ("dev", "holdout") for p in sorted((root / split).glob("*/work.n2s/build/*.storypack"))]
packs += sorted(root.glob("append/*/*/*.n2s/build/*.storypack"))
packs += sorted(root.glob("tests/test_staggered*/pack")) + sorted(root.glob("controls/*"))
assert len(packs) == 34
scenes = blocks = 0
for i, p in enumerate(packs):
    log, trace = qa / f"run-{i}.log", qa / f"run-{i}.jsonl"
    run([godot, "--headless", "--path", (qa/"player").resolve(), "--log-file", log.resolve(),
         "--", "--package", p.resolve(), "--autoplay", "--trace", trace.resolve()],
        check=True, capture_output=True, timeout=60)
    pkg = load_package(p)
    result = compare_trace(pkg, trace)
    assert result["ok"] and b"ERROR:" not in log.read_bytes(), (p, result)
    scenes += len(pkg.scenes)
    blocks += result["trace_blocks"]
    print(i, p)
print(len(packs), scenes, blocks)
'@ | & $py - $out $g
if ($LASTEXITCODE) { throw "trace" }
~~~

在这次冻结的排序中，`run-4.jsonl` 对应 `glass_negative`。`--trace` 从工程中读取唯一的 `build/*.storypack` 并核对 S0 原文指纹。末条完播记录缺失或逐块不一致时，`--strict` 返回 1。另用无头交互画布在第三场停在首块，观察 `INTERACTIVE_OK` 中的 `chars`，四次依次为 1、0、1、0。

~~~powershell
& $py eval/tools/reconcile_stages.py "$out/dev/glass_negative/work.n2s" --strict --trace "$qa\run-4.jsonl"
if ($LASTEXITCODE) { throw "trace" }
foreach ($name in @("flashback-0","flashback-1","imagined-0","imagined-1")) {
    $pkg = "$wt\$out\controls\$name"
    & $g --headless --path $player --log-file "$qa\ui-$name.log" -- --package $pkg --scene sc_0003 --test-interactive --steps 0
    if ($LASTEXITCODE) { throw $name }
}
~~~

如需直接查看潜伏身份的同框现象，可在同一会话打开第三场。

~~~powershell
& "$wt\.tools\godot\Godot_v4.7.2-stable_win64.exe" --path $player -- --package "$wt\$out\dev\glass_negative\work.n2s\build\source.storypack" --scene sc_0003
~~~

## 验收与限制

- 相关离线回归 260 项通过。Ruff 检查、格式检查、schema 检查和最小示例严格校验通过。仅见第三方 `pypinyin` 的两条 `codecs.open` 弃用警告。测试注入故障用于检验探针，表中的 S5 跳时残留单独使用原始输出复测。
- 对账依赖上游给出的时线、事件和证据指针。缺失的语义不能靠下游推回。`--trace` 只核对记录字段与默认路径，不覆盖全部选项、实际图像像素或网页端。
- 未读取本地 EPUB，未接入远程模型，未修改识别、调度或播放器实现。独立复标与线上验收仍待进行。
