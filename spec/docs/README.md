# Novel2Stage StoryPackage 0.1.0 规范与字段参考

本文档是 Novel2Stage（`n2s`）对外故事包（`.storypack` / 目录）规范 `0.1.0` 的权威字段与词表参考。
机器可读的 JSON Schema 位于 `spec/schema/*.schema.json`，受控词表位于 `spec/vocab/*.json`。

---

## 1. 故事包目录结构

```text
<pack-name>.storypack/
├── manifest.json                 # 包级元数据、入口场景、词表版本与哈希摘要
├── story/
│   ├── characters.json           # 角色列表、别名、表情集合、时期外观 variants 与立绘资产绑定
│   ├── locations.json            # 地点列表、标签与背景资产绑定
│   ├── chapters.json             # 章节与包含的场景 ID 列表
│   ├── assets.json               # 资产清单、SHA-256、AssetRequest 与 Resolver 来源
│   └── scenes/
│       └── sc_0001.json          # 单个场景的舞台命令块、对白/心理/旁白块、特效块与跳转边
├── provenance/
│   ├── sources.json              # 原文文件哈希、规范化器版本、字数与内嵌路径
│   └── generation-runs.json      # 各阶段运行耗时、模型、Prompt 版本、token 用量与缓存命中率
├── licenses/
│   └── assets.json               # 资产许可证声明（SPDX、作者、来源 URL、用户确认状态）
└── assets/                       # 实际图片与音频文件（如 placeholder/*.png）
```

---

## 2. 核心 Schema 字段说明

### 2.1 `manifest.json` (`spec/schema/manifest.schema.json`)

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `spec_version` | `string` | 是 | 规范版本号，当前为 `"0.1.0-draft"` / `"0.1.0"` |
| `package_id` | `string` | 是 | 故事包唯一标识（`pkg_<slug>`） |
| `title` | `string` | 是 | 作品标题 |
| `authors` | `string[]` | 否 | 原著作者列表 |
| `language` | `string` | 否 | 语言代码，默认 `"zh-CN"` |
| `visibility` | `"private" \| "public"` | 否 | 发布可见性；`public` 包要求所有资产许可证均已确认 |
| `source_license` | `SourceLicenseInfo` | 是 | 原文版权声明（`spdx`、`note`） |
| `entry_scene` | `string` | 是 | 入口场景 ID（如 `"sc_0001"`） |
| `vocab_versions` | `object` | 是 | 各受限词表版本号映射 |
| `runtime_requirements` | `object` | 是 | 目标播放器版本要求（如 `{"reference_player": ">=0.1.0"}`） |
| `generator` | `GeneratorInfo` | 是 | 生成器名称与版本（`{"name": "n2s", "version": "0.1.0"}`） |
| `created_at` | `string` | 是 | ISO-8601 UTC 生成时间 |
| `Content_hashes` | `dict[str, str]` | 否 | 打包 `.storypack` 时写入的包内 JSON 文件 SHA-256 映射 |

### 2.2 `story/characters.json` (`spec/schema/characters.schema.json`)

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | `string` | 是 | 稳定角色 ID（`char_<slug>`） |
| `display_name` | `string` | 是 | 对话框默认显示的角色名称 |
| `aliases` | `string[]` | 否 | 原文中出现的其他称呼/别名 |
| `description` | `string` | 否 | 角色简介 |
| `default_expression` | `string` | 否 | 默认表情，默认 `"neutral"` |
| `expressions` | `string[]` | 否 | 该角色用到的受控表情列表 |
| `variants` | `string[]` | 否 | 角色时期/外观状态列表（如 `["default", "youth", "middle_aged"]`） |
| `name_color` | `string` | 否 | 角色名颜色（`#RRGGBB`） |
| `is_narrator` | `boolean` | 否 | 是否为第一人称叙述者角色 |
| `asset_ids` | `dict[str, str]` | 否 | 表情或 `variant.expression` 到资产 ID 的映射 |

### 2.3 `story/locations.json` (`spec/schema/locations.schema.json`)

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | `string` | 是 | 稳定地点 ID（`loc_<slug>`） |
| `display_name` | `string` | 是 | 地点显示名 |
| `description` | `string` | 否 | 地点环境描述 |
| `tags` | `string[]` | 否 | 环境标签（用于素材库打分匹配） |
| `asset_ids` | `dict[str, str]` | 否 | `<time_of_day>.<weather>` 到背景资产 ID 的映射 |

### 2.4 `story/scenes/<scene_id>.json` (`spec/schema/scene.schema.json`)

- **场景级元数据**：`id`、`chapter_id`、`title`、`type`（`"linear"`）、`location_id`、`timeline`（`"present"` | `"flashback"` | `"imagined"`）、`time_of_day`、`weather`、`mood`、`character_variants`、`source_span`（`from` / `to` 段落 ID）、`blocks`、`next`。
- **内容与舞台块（`blocks[]`）**：
  - `narration`：旁白块（`id`、`text`、`presentation`、`source_refs`、`actor`、`target`、`expression`、`action`、`event_summary`、`layout`）。
  - `dialogue` / `thought`：对白与心理块（`id`、`speaker`、`target`、`expression`、`action`、`delivery`、`display_name_override`、`text`、`presentation`、`source_refs`、`confidence`）。
  - `command`：舞台调度指令（`background`、`show`、`hide`、`expression`、`act`、`move`、`music`、`ambient`、`sfx`、`wait`，支持 `position`、`from_position`、`to_position`、`facing`、`variant`、`backstage`、`action`、`transition`）。
  - `effect`：视觉特效块（`effect`、`action`: `"start" | "stop" | "trigger"`、`params`）。

### 2.5 `overrides.json` (`spec/schema/overrides.schema.json`)

工程目录中的人工修改补丁按 `OverrideOp` 分类。
- **实体类（6 种）**：`rename_character`、`merge_characters`、`split_character`、`set_alias`、`set_character_field`、`add_character`
- **场景类（3 种）**：`split_scene`、`merge_scene_with_next`、`set_scene_field`
- **片段标注与记忆**　`set_speaker`、`set_block_type`、`set_block_field`、`set_presentation`、`edit_text`、`suppress_memory`。最后一项使用 `anchor.segment` 排除该片段的记忆，原文仍正常播放。
- **演出与资产**　`add_effect`、`remove_effect`、`set_effect_param`、`set_asset`、`set_music_cue`、`set_scene_beat`、`set_event_cg`（片段锚点，`turns` 1～6 条对白，0 移除）
- **选项**　`insert_choice`、`update_choice`、`remove_choice`

---

## 3. 受限词表（`spec/vocab/*.json`）

| 词表文件 | 用途 | 核心枚举值示例 |
|---|---|---|
| `expressions.json` | 角色立绘表情与头顶情绪气泡 | `neutral`, `happy`, `sad`, `angry`, `surprised`, `afraid`, `shy`, `thinking`, `awkward`, `gloomy`, `serious`, `doubt`, `bitter`, `hurt`, `proud` |
| `actions.json` | 角色受控舞台微动作与显式出入场 | `none`, `nod`, `shake_head`, `bow`, `step_forward`, `step_back`, `turn_away`, `tremble`, `jump`, `fall`, `give`, `take`, `sit`, `stand`, `look`, `enter`, `rush_in`, `leave`, `flee` |
| `deliveries.json` | 说话语气力度（驱动打字机速率与字号样式） | `normal`, `whisper`, `shout`, `hesitant`, `cold`, `monotone` |
| `timelines.json` | 叙事时空（驱动画面滤镜与转场） | `present`, `flashback`, `imagined` |
| `effects.json` | [通用舞台特效库](../../docs/guides/quickstart.md#通用舞台特效库) | `rain`、`meteor` 等持续效果，`tribulation`、`glitch`、`camera_push` 等瞬时效果 |
| `moods.json` | 场景情绪氛围 | `calm`, `joyful`, `melancholy`, `tense`, `mysterious`, `fearful`, `solemn`, `comic`, `warm`, `lonely` |
| `time_weather.json` | 时间段与天气 | 时间：`dawn`, `morning`, `noon`, `afternoon`, `dusk`, `night`, `unknown`；天气：`clear`, `overcast`, `rain`, `heavy_rain`, `snow`, `fog`, `storm`, `unknown` |
| `music_tags.json` / `sfx_tags.json` | BGM 与即时音效标签 | `bgm.*` / `sfx.footsteps`, `sfx.door_open`, `sfx.sword_clash`, `sfx.punch.v2`, `sfx.coin_drop` 等 |
| `transitions_positions.json` | 舞台转场与《活侠传》7 槽 + 台外槽坐标 | 转场：`instant`, `slide`, `drop`, `cut`, `fade`, `fade_black`, `fade_white`, `dissolve`, `wipe_lr`, `wipe_rl`；站位：`L3`, `L2`, `L1`, `M`, `R1`, `R2`, `R3`, `SL`, `SR`（兼容旧别名 `far_left`..`offscreen_right`） |

---

## 4. 版本兼容承诺

1. **次版本向后兼容**：在 `0.1.x` 补丁周期内，不删除现有必填字段或枚举值；新增可选字段均提供安全默认值。
2. **运行时降级保障**：当目标播放器不支持某项高级特效时，验证器与播放器自动沿着 `effects.json` 中的 `fallback` 链降级，绝不中断播放。
