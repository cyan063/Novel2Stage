# 主题制作指南（UITheme v2）

本指南面向社区作者：不写代码，只写一个 `theme.json`，就能改变 Novel2Stage 客户端的配色、字体、圆角、按钮形状、对话框与选项的排布形态。协议细节见 `docs/PROJECT_DESIGN.md` 6.9.11。

## 1. 最小主题

在 `plugins/themes/my_theme/theme.json` 写入：

```json
{
  "schema_version": 2,
  "id": "my_theme",
  "name": "我的主题",
  "license": "CC0-1.0",
  "extends": "default_ink_dark",
  "colors": { "accent": "#7DD3FC" }
}
```

- `id` 只能含小写字母、数字、下划线。
- `extends` 继承任一内置或社区主题，只写与父主题不同的字段即可，继承链最多 4 层。
- 放进 `plugins/themes/` 后，在游戏的“模组与扩展 → 舞台界面皮肤”里选择；与内置主题同 `id` 时，你的版本会覆盖内置版本。

可在 `runtimes/godot-player/themes/` 参考三套内置主题，分别是 `default_ink_dark`（墨韵鎏金）、`xuanzhi_light`（宣纸朱砂）和 `liuli_glass`（琉璃）。

## 2. 可以改什么

| 字段 | 作用 | 示例 |
|---|---|---|
| `colors` | 语义色：`bg_primary` `bg_panel` `bg_elevated` `text_primary` `text_muted` `accent` `accent_hover` `border` `dialogue_bg` `success` `warning` `danger` `info` `seal` `overlay` `shadow` | `"accent": "#E6B46A"`，格式 `#RRGGBB` 或 `#RRGGBBAA` |
| `metrics` | `corner_radius` `ui_scale` `dialogue_opacity` `spacing_unit` `border_width` `shadow_size` `icon_size` 与 `font_size_*` | `"corner_radius": 18` |
| `layout` | 形态：名牌、选项排布、继续提示、HUD、按钮外形、边框语言、面板质感等 | `"choice_layout": "cards"` |
| `motion` | `duration_fast/normal/slow`（秒）与 `easing` | `"duration_normal": 0.3` |
| `fonts` | `body` `title` `name` `mono`：`builtin:sans`、`builtin:serif` 或主题内 `.ttf/.otf` | `"title": "fonts/brush.ttf"` |
| `icons` | 用你自己的 PNG 整体替换图标（白色字形、透明底，运行时自动着色） | `"play": "icons/play.png"` |
| `components` | 按“样式选择器”逐个覆盖组件外观 | 见第 3 节 |
| `assets` | 九宫格贴图 `dialogue_box` `name_plate` `choice_button` `title_button`，以及 `title_bg` `logo` `preview` 与 `sfx_*` 音效 | `"dialogue_box": "ui/box.png"` |

`layout` 的取值范围：

| 键 | 取值 |
|---|---|
| `name_plate_style` | `side`（默认，左栏） `attached` `inline` `floating` `none` |
| `dialogue_align` | `left` `center` |
| `choice_layout` | `list` `cards` `bookmarks` |
| `continue_indicator` | `none` `arrow` `dot` `seal` |
| `hud_style` | `dock` `text` `icons`（同时决定功能栏与右上角状态挂件的样子） |
| `button_shape` | `rounded` `square` `pill` |
| `border_style` | `none` `thin` `double` `ornate`（`ornate` 需配九宫格贴图）。全屏旁白始终无框，使用不透明的 `bg_primary` 和阅读字体。 |
| `panel_texture` | `none` `paper` `glass` |
| 数值 | `dialogue_max_width` 640–2400，`typewriter_cps` 0–240，`vignette` 0–1，`grain` 0–1 |

> `layout` 令牌已在舞台界面生效：名牌样式、对话对齐、选项排布、继续提示、HUD 样式、暗角与颗粒都会随主题改变。设置、存档、命运轨迹、人物志、模组管理等弹窗也统一读取同一套令牌与 `components` 覆盖。

## 3. 样式选择器

`components` 的键是 `<组件>.<变体>[:<状态>]`：

- 组件：`button` `panel` `modal` `chip` `input` `segment` `toast`
- 变体：按钮有 `primary` `secondary` `ghost` `danger` `icon` `link`；面板有 `card` `elevated` `inset` `plain`；标签有 `neutral` `accent` `success` `warning` `danger` `info`
- 状态：`hover` `pressed` `disabled` `focus` `selected`

可写属性（全部可选）：`bg` `border` `border_width` `radius` `shadow` `shadow_size` `pad_h` `pad_v` `texture`（填 `assets` 里的键名）`texture_margin` `text` `font_size` `opacity`。

```json
"components": {
  "button.primary": { "radius": 2, "bg": "#8C3A2B33" },
  "button.primary:hover": { "bg": "#8C3A2B55" },
  "modal": { "radius": 24, "border": "#7DD3FC66" }
}
```

状态未定义时依次回退：`button.primary:hover` → `button.primary` → `button.secondary` → `button`。

探索地图的地名牌使用 `map.place`（静态地标）、`map.landmark`（可交谈）和 `map.region`（区域入口）。人物卡用 `map.visit` 和 `map.done` 区分可拜访与已交谈，`map.portrait` 控制头像框的底色、描边和圆角。播放器从作品立绘截取头像，优先使用作者已有的 `stage_anchors.head`。人物尚未具名时显示匿名身份和通用头像。

地图背景、底图边框、提示圆点、返回与结束探索分别使用 `map.backdrop`、`map.frame`、`map.notice`、`map.nav` 和 `map.exit`。Godot 和 Web 共用这些选择器，作品可以随故事包提供覆盖样式。

## 4. 校验与预览

```powershell
# 无头截图：一屏展示全部组件，发布主题前请附上这张图
Godot_v4.7.2-stable_win64.exe --path runtimes/godot-player -- --test-interactive --shot-mode ui_gallery --theme my_theme --screenshot my_theme.png
```

- 画廊右上角显示该主题产生的警告数量，控制台会逐条输出 `UI_GALLERY_WARN`。
- 主题卡预览图：`theme_preview` 模式按该主题的形态令牌渲染一张 1920×1080 的“舞台一角”卡（名牌 + 对话框 + 选项 + HUD），输出前缩放到 960×540：

```powershell
Godot_v4.7.2-stable_win64.exe --path runtimes/godot-player -- --shot-mode theme_preview --theme my_theme --screenshot preview.png
```

  把结果放到主题目录的 `preview.png`，并在 `theme.json` 写 `"assets": {"preview": "preview.png"}`，Mod 管理器的主题卡会显示这张缩略图。`preview` 与其他 `assets` 一样受路径白名单约束，导出预设的 `include_filter` 已包含 `themes/*/preview.png`。
- Studio 的主题列表由 `GET /api/studio/plugins` 提供，每个主题带有 `valid`、`errors`、`warnings`。
- 编辑器补全：`spec/schema/theme.schema.json` 是主题清单的 JSON Schema，可在 VS Code 的 `json.schemas` 中映射到 `**/themes/*/theme.json`。

校验规则：

- **错误（主题不会被加载）**：路径含 `..` 或为绝对路径；扩展名不在 `.png .jpg .jpeg .webp .ttf .otf .ogg .wav .mp3` 内（图标只允许 `.png`）；引用的文件不存在。不允许 `.gd`、`.py`、`.exe`、`.dll`、`.pck`、`.svg`。
- **警告（仍会加载，缺失处回退默认）**：颜色格式不对；未知字段或枚举值；数值超出范围（会被夹取）；`extends` 的父主题不存在；`text_primary` 对 `bg_panel` 对比度低于 4.5:1，或 `text_muted` 低于 3:1；主题附带字体、贴图或音效却没有填写 `license`。

## 5. 字体与许可

- 内置字体是 Noto Sans SC 与 Noto Serif SC 的子集（SIL OFL 1.1），覆盖 GB2312 一、二级汉字与常用符号，缺字自动回退到系统字体。
- 自带字体时请确认其许可允许再分发，并在 `license` 中写明 SPDX 标识；字体文件会随作品一起打包，体积较大时建议先做子集化（参考 `tools/subset_fonts.py`）。

## 6. 随作品打包

导出独立作品时选择你的主题，Studio 会把主题（含 `extends` 继承来的文件）封入 `game.storypack`，写入 `manifest.extensions.ui_theme`，玩家无需另行安装。

## 7. 需要写代码的扩展

本地受信的 addon 可以通过 `StagePluginAPI` 注册动态样式与图标：

```gdscript
func register(api: RefCounted) -> void:
    api.register_style_provider("night_mode", func(selector: String, props: Dictionary) -> Dictionary:
        if selector.begins_with("button."):
            return {"radius": 0}
        return {})
    api.register_ui_icon("my_icon", preload("res://addons/my_addon/icon.png"))
    api.show_ui_toast("已启用夜间模式", "success")
```

样式提供者只存在于内存中，不会写入故事包，也不能执行故事包里的脚本。
