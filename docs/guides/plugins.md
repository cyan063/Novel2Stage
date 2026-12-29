# 插件与自定义扩展开发指南

Novel2Stage 采用模块化设计，支持扩展自定义资产解析器（Asset Resolver）与受控演出词表。

## 1. 编写自定义 Asset Resolver

资产解析器位于 `python/n2s/resolvers/`，只需接收 `AssetRequest` 并返回生成的资产文件与许可证记录：

1. 参考 `python/n2s/resolvers/local_library.py` 或 `placeholder.py`；
2. 根据 `AssetRequest`（包含 `kind`、`character`、`variant`、`expression`、`location`、`time_of_day`、`weather`、`tag`）定位或生成目标图片/音频；
3. 将资产复制到故事包的 `assets/` 子目录，计算 SHA-256，并在 `LicensesFile` 中登记对应的 `LicenseEntry`；
4. 在 `ResolverChain`（`n2s.toml` 的 `[assets].chain`）中注册你的解析器名称。

## 2. 扩展受控演出词表

若需新增表情（`expressions`）、角色微动作（`actions`）或舞台特效（`effects`）：
1. 编辑 `spec/vocab/*.json` 对应词表文件（并同步复制到 `runtimes/godot-player/vocab/`）；
2. 在 `python/n2s/player/static/player.html` 与 `runtimes/godot-player/scripts/` 中补充对应的动画或粒子实现；
3. 为新特效配置 `fallback` 降级目标，确保旧版播放器遇到该特效时可平滑降级；
4. 运行 `.\.venv\Scripts\pytest` 与 `.\.venv\Scripts\n2s validate examples/effects-showcase --strict` 验证。

## 3. 使用通用探索地图

Godot 从本地 `plugins/addons/exploration_map/` 加载探索地图。各作品共用同一个插件。在「素材 → 探索地图」勾选地点、生成并应用底图，在「演出 → 地图入口候选」确认前后文并配置人物对话。也可以用命令查看已生成工程的候选。

```powershell
.\.venv\Scripts\n2s exploration-candidates .\workspaces\your-story.n2s
```

候选来自当前时空内的时间跳跃和有明确休息安排的分场边界。工坊把确认过的入口组装成地图场景，各拜访场景结束后接回地图。「结束探索」接回原著下一幕。手工制作故事包或 Mod 时也可用以下 `choice` 约定。替换示例 ID，并让 `sc_visit` 的 `next` 指回该地图所在场景。

```json
{
  "extensions": {
    "presentation": "exploration_map",
    "continue_option_id": "explore_continue",
    "free_roam": true
  },
  "options": [
    {
      "id": "explore_continue",
      "text": "继续原著",
      "lineage": "canon",
      "to": "sc_next"
    },
    {
      "id": "explore_visit",
      "text": "去见等候的朋友",
      "to": "sc_visit",
      "condition": "!explore_visit",
      "extensions": {
        "location_id": "loc_ferry",
        "character_id": "char_friend",
        "completed_variable": "explore_visit"
      }
    }
  ]
}
```

选择块需要一个无条件可用的继续选项和至少一个探索选项。点位使用目标场景的地点 ID。场景内选项等没有目标地点时可以填写 `extensions.location_id`。拜访场景通过 `next` 指回接续场景。内容也可以放在作品 Mod 的 `scenes/` 里，用 `scene_patches.json` 的 `insert_blocks_after` 插入带 `type: "choice"` 和独立 ID 的选择块。关闭地图插件后仍可通过普通选项探索。Web 播放器也读取故事包中的地图底图和地点坐标。

到探索节点时，Godot 直接打开地图。「素材 → 探索地图」按所选地点、地理关系和作品背景画风生成一整张鸟瞰场景。成图后进入「校准落点」，选中一个或多个地点并点击实际地标，再点击「应用到故事包」。同一栋建筑内的多个地点可以共用一个落点。坐标跟随当前底图，播放器按地点 ID 绑定地名与头像，尚未校准的拜访可从列表进入。探索选项可以通过 `extensions.character_ids` 写明该地点当前可拜访的人物；未指定时按目标场景的登场人物推断。

如果入口和接续段落在同一幕，可以用选项的 `blocks` 播放短插曲，并让继续选项只设置一个标记，从当前段落向下播放。需要独立拜访场景时，可先在接续段落处分场，再使用场景跳转。

### 地点很多时如何整理

打开「素材 → 探索地图」。首次打开没有底图的区域时，工坊按拜访次数和场景出现次数推荐前 12 项，并保留所有有拜访的地点与子地图入口。可以继续勾选更多地点。搜索支持地点、别称、所属区域和场景标题。筛选时，全选、清空和反选只改变可见项，生成底图使用全部已勾选项。

生成作品时，文本模型随地点提取记录原文明示的区域和建筑。超过 12 个地点时，共享上级区域的地点会自动分区。已有归属和已选底图中的地点保持原样。独立试玩章节不会改写作品分区。旧作品缺少地理信息时，工坊也能识别“区域 / 街道 / 地点”这类名称，其余未归类地点留在总图。

在总图点「智能整理地图」查看分区建议。勾选「只看待确认地点」可以批量处理归属未定的地点。想手动调整时，在当前筛选结果中勾选地点，再选择新建子地图、移动、合并或拆出。相同别称和同一建筑的建议需要确认。共用地标会优先采用组内第一个已定位地点的坐标，保留各自的剧情 ID 和原始坐标。整理面板支持撤销上一次整理，撤销自动分区后，可从该面板重新应用。点击「应用到故事包」更新游戏。

Godot 默认收起已完成事件，密集地点会聚合，数字表示当前可拜访的事件数。点击聚合标记后，选项在地图中央打开。点击右上角「收起」、点击弹窗外、按右键或按 Esc 都能收起列表，焦点回到刚才的标记。收起列表不会结束探索。

「仅看可互动」隐藏没有事件的地点，「显示全部」可查看已完成项。在搜索框输入人物、地点或事件，在「拜访一览」中选择结果即可跨区域定位。只有一个结果时按回车可直接定位，再次确认才进入对话。

### 让一次拜访开启后续

《学生时代》的 `MapCfg.floors` 描述楼层，`InteractCfg` 把人物、地点和对话关联起来。本地 `EvtCfg` 中的社交事件 2206 引用了事件 2205，并设为仅触发一次。安装包的 `StreamingAssets/changelog.txt` 第 248 行还记录了跨楼层预览行动的改进。原作的概率、年月和好感条件服务于校园养成。小说读者可以先看此刻能见谁，再让谈过的话决定下次能问什么。入场时机沿用原文留出的空档。[开发者更新公告](https://steamcommunity.com/games/1991040/announcements/detail/529838719730974755)

在「演出 → 地图入口候选 → 编辑地图入口」添加一个人物话题。「开启条件」默认允许直接交谈，也可选择本次入口的其他话题或先前入口的拜访。改标题、移动地点和调整行序会保留拜访标识。删除被引用的话题前，先调整后续话题的开启条件。

工作区 `exploration.json` 的每条拜访可填写稳定的 `id`，如 `visit_lamp_knot`。后续拜访写入 `"after_visit": "visit_lamp_knot"`。省略两项的旧数据仍使用原锚点、人物与地点生成的标识。单次地图用选项标识记录本次已读，离开时清理。作品 Mod 可在普通 `condition` 中读取 `seen_visit_lamp_knot`，知道这份存档里玩家曾经选过该话题。未编入选章包或原文已变化的前置拜访，会使其后续一起退出本次组装。

[《渡口留灯》示例](../../examples/ferry-lantern/manifest.json)展示了两条可独立阅读的线索。

| 在雨后读到的内容 | 地图上的变化 |
| --- | --- |
| 在灯铺向阿禾问起灯罩里的线结 | 东埠的柳婶可以聊起那个结。谈过这段往事，次日就能回灯铺试着转灯。 |
| 在栈桥听柳婶讲桨声 | 次日在栈桥听到回应。可以单独走这条支线，也可以两条都读。 |
| 直接结束第一次探索 | 次日照常等雾散，随后直接进入原文结尾。 |

```powershell
.\.venv\Scripts\n2s play examples/ferry-lantern --godot
.\.venv\Scripts\n2s play examples/ferry-lantern --web
```

## 4. 制作界面主题（零代码）

客户端 UI 的配色、字体、形态与组件样式都由 	heme.json 驱动，社区作者无需写代码即可制作并分享主题。详见 [主题制作指南](theme_authoring.md)。

