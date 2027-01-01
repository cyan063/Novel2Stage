class_name StudioConnectionCenter
extends UIModal
## 连接中心（设计文档 6.16.4）：文本模型、立绘/背景生图、音乐生成、配音(TTS)、预算与隐私。
## 表单由守护进程 `/api/studio/backends` 的声明驱动：新增后端或 Mod 声明的后端无需改本文件。
## 兼容：保留旧 StudioSettingsDialog 的 save_requested / probe_requested / status_label /
## load_from_dict / collect_patch / set_status 接口，供旧冒烟测试与截图脚本继续使用。
## 前向兼容：未知字段类型按 string 渲染，未知能力被忽略，缺失字段取声明默认值。

signal save_requested(patch: Dictionary)
signal probe_requested(patch: Dictionary)
signal backend_test_requested(capability: String, override: Dictionary)
signal confirm_remote_requested(capability: String, backend_id: String, confirmed: bool, values: Dictionary)
signal fetch_models_requested(override: Dictionary)
signal sync_image_from_text_requested(override: Dictionary)
signal fetch_image_models_requested(override: Dictionary)
signal image_sandbox_requested(payload: Dictionary)
signal portrait_cases_requested(initial_case: String)

const SANDBOX_PRESETS: Array = [
	{
		"label": "女剑客 167",
		"height_cm": 167,
		"text": "二十岁清冷女剑客，微侧身松弛站姿，右手两指轻搭腰侧剑穗，穿玄青交领劲装与深色窄袖护腕及长裙",
	},
	{
		"label": "白大褂 168",
		"height_cm": 168,
		"text": "二十九岁冷峻女法医，利落低发髻带耳侧细碎发丝，无框细眼镜，敞穿纯白医疗大褂内搭黑色高领毛衣与深灰西裤至膝上，手夹记录板在腰侧",
	},
	{
		"label": "双辫少女 156",
		"height_cm": 156,
		"text": "十六岁娇小元气女高中生，头顶翘起细碎呆毛与双麻花辫，穿浅蓝白拼色校服外套配深蓝百褶裙与过膝袜，单手轻扶背包带",
	},
]

const CAPABILITY_ORDER: Array[String] = ["text", "image", "music", "voice"]
const CAPABILITY_META: Dictionary = {
	"text": {"title": "文本模型", "icon": "cpu", "desc": "理解剧情、人物与演出编排"},
	"image": {"title": "立绘与背景生成", "icon": "image", "desc": "生成立绘、背景；缺失项回退到素材库与占位"},
	"music": {"title": "音乐生成", "icon": "music", "desc": "按“主题曲目”生成，要求可循环"},
	"voice": {"title": "人物配音", "icon": "mic", "desc": "台词会发送到所选服务，默认关闭"},
}
const SECRET_TYPES: Array[String] = ["secret"]
const TIER_OPTIONS: Array = [
	{"id": "fast", "label": "轻量（省流）"},
	{"id": "balanced", "label": "标准（均衡）"},
	{"id": "fine", "label": "精修（深度）"},
]
const RESOLUTION_OPTIONS: Array = [
	{"id": "maximized", "label": "窗口最大化（自适应桌面）"},
	{"id": "fullscreen", "label": "无边框全屏"},
	{"id": "3840x2160", "label": "3840 × 2160 (4K UHD)"},
	{"id": "3440x1440", "label": "3440 × 1440 (21:9 超宽带鱼屏)"},
	{"id": "2560x1600", "label": "2560 × 1600 (2.5K 16:10)"},
	{"id": "2560x1440", "label": "2560 × 1440 (2K QHD)"},
	{"id": "1920x1200", "label": "1920 × 1200 (16:10)"},
	{"id": "1920x1080", "label": "1920 × 1080 (1080p FHD)"},
	{"id": "1600x900", "label": "1600 × 900"},
	{"id": "1440x900", "label": "1440 × 900"},
	{"id": "1280x720", "label": "1280 × 720 (720p)"},
]
const UI_SCALE_OPTIONS: Array = [
	{"id": "0.75", "label": "75%（超紧凑）", "val": 0.75},
	{"id": "0.85", "label": "85%（紧凑）", "val": 0.85},
	{"id": "1.0", "label": "100%（标准 1080p）", "val": 1.0},
	{"id": "1.15", "label": "115%（舒适）", "val": 1.15},
	{"id": "1.25", "label": "125%（大字）", "val": 1.25},
	{"id": "1.5", "label": "150%（2K 屏幕推荐）", "val": 1.5},
	{"id": "1.75", "label": "175%（高分屏大字）", "val": 1.75},
	{"id": "2.0", "label": "200%（4K 屏幕推荐）", "val": 2.0},
]
const PRICE_UNITS: Dictionary = {"text": "元/百万字", "image": "元/张", "music": "元/首", "voice": "元/句"}
const TOKEN_RATES := {"price_per_mtok_in": "模型输入", "price_per_mtok_out": "模型输出"}

var status_label: Label
var base_url_edit: LineEdit
var model_edit: LineEdit
var api_key_edit: LineEdit
var allow_remote_chk: UIToggle
var player_exe_edit: LineEdit

var tier_seg: UISegmented
var resolution_opt: OptionButton
var _display_changes: Dictionary = {}
var scale_opt: OptionButton
var _text_test_lbl: Label
var _status_seq: int = 0
var demo_toggle: UIToggle
var budget_edit: LineEdit
var price_edits: Dictionary = {}
var library_dirs_edit: TextEdit

var _catalog: Dictionary = {}
var _selected: Dictionary = {}
var _backend_values: Dictionary = {}
var _remote_buttons: Dictionary = {}
var _backend_edits: Dictionary = {}
var _backend_pickers: Dictionary = {}
var _test_labels: Dictionary = {}
const TABLE_SECTIONS: Array = [
	{"id": "display", "title": "界面显示", "icon": "layout-dashboard"},
	{"id": "audio", "title": "声音", "icon": "volume-2"},
	{"id": "text", "title": "文本模型", "icon": "cpu"},
	{"id": "image", "title": "立绘生图", "icon": "image"},
	{"id": "music", "title": "音乐生成", "icon": "music"},
	{"id": "voice", "title": "人物配音", "icon": "mic"},
	{"id": "budget", "title": "预算与素材库", "icon": "folder"},
	{"id": "global", "title": "全局隐私", "icon": "shield"},
]
const OVERVIEW_WIDTH: float = 0.32
const TABLE_COLUMNS: Array[float] = [0.0, 0.38, 0.68, 1.0]

var _table_header: Panel
var _table_box: VBoxContainer
var _section_picker: OptionButton
var _detail_scroll: ScrollContainer
var _text_grid: GridContainer
var _text_model_row: BoxContainer
var _price_grid: GridContainer
var _table_rows: Dictionary = {}
var _active_sec: String = "text"
var _model_options: Array = []
var _manual_model: UIField
var text_request_id: int = 0
var _model_picker: OptionButton
var _model_price_lbl: Label
var _image_model_options: Array = []
var _image_model_row: BoxContainer
var image_request_id: int = 0
var _image_model_picker: OptionButton
var _image_concurrency: OptionButton
var _concurrency_field: UIField
var _sandbox_tex_rect: TextureRect
var _sandbox_bg_rect: ColorRect
var _sandbox_status_lbl: Label
var _sandbox_progress: UIProgress
var _sandbox_running: bool = false
var _sandbox_status_text: String = ""
var _sandbox_run_btn: UIButton
var _sandbox_preview_btn: Button
var _sandbox_split: BoxContainer
var _sandbox_tex_cache: Texture2D = null
var _sandbox_case_id: String = ""
var _sandbox_bg_mode: String = "dark"
var _show_all_cards: bool = false
var _probe_state: Dictionary = {}
var _cards_box: VBoxContainer
var _status_icon: UIIcon
var _budget_label: Label
var _fields: Array[UIField] = []
var _all_edits: Array[Control] = []
var _loaded: Dictionary = {}


func _init() -> void:
	super._init("设置", "界面、声音、模型服务与隐私配置", "settings", Vector2(1560, 920))
	_build_ui()


func _build_ui() -> void:
	_section_picker = OptionButton.new()
	_section_picker.fit_to_longest_item = false
	_section_picker.clip_text = true
	_section_picker.tooltip_text = "设置模块"
	for section in TABLE_SECTIONS:
		_section_picker.add_item(str(section["title"]))
	_section_picker.item_selected.connect(func(index: int) -> void:
		select_section(str(TABLE_SECTIONS[index]["id"]))
	)
	UIInputStyle.apply(_section_picker)
	_section_picker.hide()
	body.add_child(_section_picker)

	var split: Control = Control.new()
	split.size_flags_vertical = Control.SIZE_EXPAND_FILL
	split.custom_minimum_size.y = UITheme.px(140)
	body.add_child(split)

	var overview: UIPanel = UIPanel.new("inset", {"pad_h": 0.0, "pad_v": 0.0})
	overview.clip_contents = true
	split.add_child(overview)
	overview.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	overview.anchor_right = OVERVIEW_WIDTH
	overview.offset_right = -float(UITheme.space(2))

	var table_scroll: ScrollContainer = ScrollContainer.new()
	table_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	table_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	table_scroll.follow_focus = true
	overview.add_child(table_scroll)
	_table_box = VBoxContainer.new()
	_table_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_table_box.add_theme_constant_override("separation", 0)
	table_scroll.add_child(_table_box)
	_build_overview_table()
	table_scroll.resized.connect(_fit_table_rows.bind(table_scroll))

	var detail: UIPanel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(4))})
	detail.clip_contents = true
	split.add_child(detail)
	detail.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	detail.anchor_left = OVERVIEW_WIDTH
	detail.offset_left = float(UITheme.space(2))
	_detail_scroll = ScrollContainer.new()
	_detail_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	_detail_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_RESERVE
	_detail_scroll.follow_focus = true
	detail.add_child(_detail_scroll)
	split.resized.connect(func() -> void:
		var compact: bool = _body_scroll.size.x < UITheme.px(845)
		overview.visible = not compact
		_section_picker.visible = compact
		detail.anchor_left = 0.0 if compact else OVERVIEW_WIDTH
		detail.offset_left = 0.0 if compact else float(UITheme.space(2))
	)
	_detail_scroll.resized.connect(_fit_forms)
	_cards_box = VBoxContainer.new()
	_cards_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_cards_box.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_cards_box.add_theme_constant_override("separation", UITheme.space(3))
	_detail_scroll.add_child(_cards_box)

	footer.visible = true
	footer.custom_minimum_size = Vector2(0, UITheme.px(44))
	var status_row: HBoxContainer = HBoxContainer.new()
	status_row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	status_row.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	status_row.add_theme_constant_override("separation", UITheme.space(2))
	_status_icon = UIIcon.new("info", "muted", 18)
	_status_icon.visible = false
	status_row.add_child(_status_icon)
	status_label = UITheme.label("", "text_muted", "font_size_hud")
	status_label.clip_text = true
	status_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	status_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	status_row.add_child(status_label)
	footer.add_child(status_row)

	var save_btn: UIButton = add_footer_button("保存设置", "primary", "save")
	save_btn.pressed.connect(func() -> void:
		if model_edit.text.strip_edges().is_empty() and not str(_loaded.get("model", "")).is_empty():
			select_section("text")
			set_status("请先检测并选择文本模型，或手动填写模型 ID", "danger")
			return
		if not _check_prices():
			return
		var patch := collect_patch()
		var key := "image/" + str(patch.backends.get("image", ""))
		var image: Dictionary = patch.backend_config.get(key, {})
		if image.get("model") == "" and _backend_values.get(key, {}).get("model", "") != "":
			select_section("image")
			set_status("请先检测并选择生图模型，或手动填写模型 ID", "danger")
			return
		save_requested.emit(patch)
	)
	rebuild({})


## 以守护进程返回的目录重建全部卡片；catalog 为空时只渲染文本模型卡与全局区，保证旧环境可用。
func set_catalog(catalog: Dictionary) -> void:
	_catalog = catalog if typeof(catalog) == TYPE_DICTIONARY else {}
	var sel: Variant = _catalog.get("selected", {})
	_selected = (sel as Dictionary).duplicate() if typeof(sel) == TYPE_DICTIONARY else {}
	rebuild(_loaded)


func rebuild(data: Dictionary) -> void:
	for child in _cards_box.get_children():
		_cards_box.remove_child(child)
		child.queue_free()
	image_request_id += 1
	_fields.clear()
	_all_edits.clear()
	_backend_edits.clear()
	_backend_pickers.clear()
	_test_labels.clear()
	price_edits.clear()
	_backend_values = {}
	var cfg: Variant = data.get("backend_config", {})
	if typeof(cfg) == TYPE_DICTIONARY:
		_backend_values = (cfg as Dictionary).duplicate(true)

	var c_prv: Control = _build_privacy_card(data)
	c_prv.set_meta("sec_id", "privacy")
	_cards_box.add_child(c_prv)
	var c_text: Control = _build_text_card(data)
	c_text.set_meta("sec_id", "text")
	_cards_box.add_child(c_text)
	var caps: Variant = _catalog.get("capabilities", {})
	if typeof(caps) == TYPE_DICTIONARY:
		for cap in CAPABILITY_ORDER:
			if cap == "text":
				continue
			var specs: Variant = (caps as Dictionary).get(cap, [])
			if typeof(specs) == TYPE_ARRAY and not (specs as Array).is_empty():
				var c_cap: Control = _build_capability_card(cap, specs)
				c_cap.set_meta("sec_id", cap)
				_cards_box.add_child(c_cap)
	var c_bud: Control = _build_budget_card(data)
	c_bud.set_meta("sec_id", "budget")
	_cards_box.add_child(c_bud)
	var c_lib: Control = _build_library_card(data)
	c_lib.set_meta("sec_id", "budget")
	_cards_box.add_child(c_lib)
	var c_fonts: Control = _build_font_card()
	c_fonts.set_meta("sec_id", "display")
	_cards_box.add_child(c_fonts)
	var c_disp: Control = _build_display_card(data)
	c_disp.set_meta("sec_id", "display")
	_cards_box.add_child(c_disp)
	var c_audio: Control = _build_audio_card()
	c_audio.set_meta("sec_id", "audio")
	_cards_box.add_child(c_audio)
	var c_glb: Control = _build_global_card(data)
	c_glb.set_meta("sec_id", "global")
	_cards_box.add_child(c_glb)
	_rebuild_overview_table(data)
	_apply_section_filter()
	_refresh_inputs()
	_fit_forms()


func _card_shell(title: String, icon_name: String, desc: String) -> Array:
	var col: VBoxContainer = VBoxContainer.new()
	col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	col.add_theme_constant_override("separation", UITheme.space(2.5))
	var head: HBoxContainer = HBoxContainer.new()
	head.add_theme_constant_override("separation", UITheme.space(2))
	col.add_child(head)
	head.add_child(UIIcon.new(icon_name, "accent", 22))
	var tcol: VBoxContainer = VBoxContainer.new()
	tcol.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	tcol.add_theme_constant_override("separation", 2)
	head.add_child(tcol)
	var title_label := UITheme.label(title, "text_primary", "font_size_base", true, "title")
	title_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	tcol.add_child(title_label)
	if desc != "":
		var description := UITheme.label(desc, "text_muted", "font_size_hud")
		description.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		tcol.add_child(description)
	col.add_child(HSeparator.new())
	return [col, col, head]


func _line(placeholder: String, text: String, secret: bool = false) -> LineEdit:
	var edit: LineEdit = UIField.line(placeholder, text)
	edit.secret = secret
	_all_edits.append(edit)
	return edit


func _field(label_txt: String, ctrl: Control, hint: String = "") -> UIField:
	var f: UIField = UIField.new(label_txt, ctrl, hint)
	_fields.append(f)
	return f


func _build_display_card(data: Dictionary) -> Control:
	var parts: Array = _card_shell("界面显示与分辨率", "layout-dashboard", "")
	var col: VBoxContainer = parts[1]
	resolution_opt = OptionButton.new()
	resolution_opt.fit_to_longest_item = false
	resolution_opt.clip_text = true
	resolution_opt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_all_edits.append(resolution_opt)
	var res_id: String = str(data.get("window_resolution", "1920x1080"))
	var res_sel: int = 7
	for i in range(RESOLUTION_OPTIONS.size()):
		resolution_opt.add_item(str(RESOLUTION_OPTIONS[i]["label"]))
		if str(RESOLUTION_OPTIONS[i]["id"]) == res_id:
			res_sel = i
	resolution_opt.select(res_sel)
	_display_changes.clear()
	resolution_opt.allow_reselect = true
	resolution_opt.item_selected.connect(func(i: int) -> void:
		_display_changes.window_resolution = RESOLUTION_OPTIONS[i].id
		_rebuild_overview_table(_loaded)
	)
	col.add_child(_field("窗口分辨率与显示模式（含 2K / 4K / 带鱼屏）", resolution_opt, "点击右下角「保存设置」后立即切换窗口尺寸或最大化/全屏状态。"))

	scale_opt = OptionButton.new()
	scale_opt.fit_to_longest_item = false
	scale_opt.clip_text = true
	scale_opt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_all_edits.append(scale_opt)
	var cur_sc: float = float(data.get("ui_scale", 1.0))
	var sc_sel: int = 2
	for i in range(UI_SCALE_OPTIONS.size()):
		scale_opt.add_item(str(UI_SCALE_OPTIONS[i]["label"]))
		if absf(float(UI_SCALE_OPTIONS[i]["val"]) - cur_sc) < 0.05:
			sc_sel = i
	scale_opt.select(sc_sel)
	scale_opt.item_selected.connect(func(i: int) -> void:
		_display_changes.ui_scale = UI_SCALE_OPTIONS[i].val
		_rebuild_overview_table(_loaded)
	)
	col.add_child(_field("界面缩放（75% ~ 200%）", scale_opt, "等比缩放界面文字和控件。"))
	return parts[0]


func _build_font_card() -> Control:
	var parts: Array = _card_shell("界面字体", "type", "应用于主界面、作品工坊和游戏菜单，修改后立即保存。")
	var col: VBoxContainer = parts[1]
	var options: UIFontSettings = UIFontSettings.new()
	options.set_values(UITheme.interface_font_scale, UITheme.interface_font_family, UITheme.interface_font_color)
	options.preferences_changed.connect(func(font_scale: float, family: String, color: String) -> void:
		if UITheme.set_interface_font_preferences(font_scale, family, color) != OK:
			options.set_values(UITheme.interface_font_scale, UITheme.interface_font_family, UITheme.interface_font_color)
			set_status("界面字体保存失败", "danger")
	)
	col.add_child(options)
	return parts[0]


func _build_audio_card() -> Control:
	var parts: Array = _card_shell("声音", "volume-2", "")
	var col: VBoxContainer = parts[1]
	var options: UISegmented = UISegmented.new(["开启", "关闭"], 0 if UITheme.studio_interaction_sfx_enabled else 1)
	options.selected.connect(func(_id: String, idx: int) -> void:
		if UITheme.set_interaction_sfx_preferences(idx == 0, UITheme.game_interaction_sfx_enabled) != OK:
			options.select(0 if UITheme.studio_interaction_sfx_enabled else 1)
			set_status("声音设置保存失败", "danger")
			return
		_rebuild_overview_table(_loaded)
		set_status("声音设置已保存", "success")
	)
	col.add_child(_field("游戏外操作音效", options, "控制主界面和创作工坊的点击与悬停提示音。切换后立即保存。"))
	return parts[0]


func _build_global_card(data: Dictionary) -> Control:
	var parts: Array = _card_shell("生成深度与演示模式", "gauge", "决定默认生成窗口密度与无模型本地演示开关")
	var col: VBoxContainer = parts[1]
	tier_seg = UISegmented.new(TIER_OPTIONS, 1)
	var tier_id: String = str(data.get("quality_tier", "balanced"))
	for i in range(TIER_OPTIONS.size()):
		if str(TIER_OPTIONS[i]["id"]) == tier_id:
			tier_seg.select(i, false)
	col.add_child(_field("全局默认生成深度", tier_seg, "轻量：大窗口合并请求（省约45%调用）；标准：默认均衡；精修：小窗口高密度上下文与微表情。"))
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(3))
	col.add_child(row)
	var txt: VBoxContainer = VBoxContainer.new()
	txt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	txt.add_child(UITheme.label("无模型演示模式", "text_primary", "font_size_base", true))
	var hint: Label = UITheme.label("规则切分 + 占位素材，没有 API Key 也能走通整条流程。", "text_muted", "font_size_hud")
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	txt.add_child(hint)
	row.add_child(txt)
	demo_toggle = UIToggle.new(bool(data.get("demo_mode", false)))
	demo_toggle.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(demo_toggle)
	return parts[0]


func _build_text_card(data: Dictionary) -> Control:
	var meta: Dictionary = CAPABILITY_META["text"]
	var parts: Array = _card_shell(str(meta["title"]), str(meta["icon"]), str(meta["desc"]))
	var col: VBoxContainer = parts[1]
	base_url_edit = _line("https://api.deepseek.com/v1", str(data.get("base_url", "")))
	text_request_id += 1
	_probe_state.erase("text")
	_model_options.clear()
	model_edit = _line("输入服务商提供的模型 ID", str(data.get("model", "")))
	model_edit.text_changed.connect(func(_t: String) -> void:
		_fill_model_picker(_model_picker, _model_options, model_edit)
		_reset_text_test()
	)
	var masked: Variant = data.get("api_key", null)
	api_key_edit = _line("输入 API Key", str(masked) if masked != null else "", true)
	player_exe_edit = _line("可选：导出独立作品时复用的播放器 .exe 路径", str(data.get("player_executable", "") if data.get("player_executable") != null else ""))
	_text_grid = GridContainer.new()
	_text_grid.add_theme_constant_override("h_separation", UITheme.space(4))
	_text_grid.add_theme_constant_override("v_separation", UITheme.space(2))
	col.add_child(_text_grid)
	_text_grid.add_child(_field("接口地址 (Base URL)", base_url_edit))
	_text_grid.add_child(_field("API 密钥 (API Key)", api_key_edit, "仅保存在本机，已配置环境变量可留空。"))
	for edit: LineEdit in [base_url_edit, api_key_edit]:
		edit.text_changed.connect(func(_t: String) -> void:
			_model_options.clear()
			model_edit.clear()
			_fill_model_picker(_model_picker, _model_options, model_edit)
			_reset_text_test()
		)

	_model_picker = OptionButton.new()
	_manual_model = _field("手动填写模型 ID", model_edit)
	_text_model_row = _model_controls(_model_picker, _manual_model, model_edit, func() -> void:
		var url := base_url_edit.text.strip_edges()
		if url.is_empty():
			set_status("请先填写接口地址", "danger")
			return
		text_request_id += 1
		set_status("正在检测可用模型…", "info")
		fetch_models_requested.emit({"base_url": url, "api_key": api_key_edit.text.strip_edges()})
	)
	_fill_model_picker(_model_picker, _model_options, model_edit)
	_model_picker.item_selected.connect(_on_model_picker_selected)
	col.add_child(_field("选择文本模型", _text_model_row))
	col.add_child(_manual_model)

	_model_price_lbl = UITheme.label("", "accent", "font_size_hud")
	_model_price_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	col.add_child(_model_price_lbl)
	_update_model_price_hint()

	col.add_child(_field("独立客户端壳路径", player_exe_edit, "导出独立作品时复用的播放器可执行文件。"))

	var test_row: HBoxContainer = HBoxContainer.new()
	test_row.add_theme_constant_override("separation", UITheme.space(3))
	var test_btn: UIButton = UIButton.new("测试文本模型连接", "secondary", "zap")
	test_btn.pressed.connect(func() -> void:
		if data.get("locality", "remote") == "remote" and not allow_remote_chk.button_pressed:
			_detail_scroll.scroll_vertical = 0
			allow_remote_chk.grab_focus()
			set_status("测试远程模型需要先开启「允许远程文本分析」。离线生成无需开启。", "warning")
			return
		if model_edit.text.strip_edges().is_empty():
			set_status("请先选择模型，或手动填写模型 ID", "danger")
			return
		text_request_id += 1
		if _text_test_lbl != null and is_instance_valid(_text_test_lbl):
			_text_test_lbl.text = "正在测试模型连通性…"
			_text_test_lbl.add_theme_color_override("font_color", UITheme.col("text_muted"))
		set_status("正在测试模型连通性…", "info")
		probe_requested.emit(collect_patch())
	)
	test_row.add_child(test_btn)
	_text_test_lbl = UITheme.label("", "text_muted", "font_size_hud")
	_text_test_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_text_test_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	test_row.add_child(_text_test_lbl)
	col.add_child(test_row)
	return parts[0]


func _fit_forms() -> void:
	if not is_instance_valid(_text_grid):
		return
	var width: float = _detail_scroll.size.x
	var narrow: bool = width < UITheme.px(440)
	_text_grid.columns = 1 if narrow else 2
	_text_model_row.vertical = width < UITheme.px(540)
	if is_instance_valid(_image_model_row):
		_image_model_row.vertical = _text_model_row.vertical
	if is_instance_valid(_price_grid):
		_price_grid.columns = 4 if width >= UITheme.px(650) else (2 if width >= UITheme.px(365) else 1)
	if is_instance_valid(_sandbox_split):
		_sandbox_split.vertical = width < UITheme.px(615)
		_sandbox_preview_btn.custom_minimum_size.y = clampf(_detail_scroll.size.y * 0.84, UITheme.px(44), UITheme.px(290))


func _selected_for(cap: String, specs: Array) -> String:
	var want: String = str(_selected.get(cap, "none"))
	for spec in specs:
		if typeof(spec) == TYPE_DICTIONARY and str(spec.get("id", "")) == want:
			return want
	return str((specs[0] as Dictionary).get("id", "none")) if not specs.is_empty() and typeof(specs[0]) == TYPE_DICTIONARY else "none"


func _build_capability_card(cap: String, specs: Array) -> Control:
	var meta: Dictionary = CAPABILITY_META.get(cap, {"title": cap, "icon": "package", "desc": ""})
	var parts: Array = _card_shell(str(meta["title"]), str(meta["icon"]), str(meta["desc"]))
	var col: VBoxContainer = parts[1]
	var picker := OptionButton.new()
	picker.fit_to_longest_item = false
	picker.clip_text = true
	picker.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_all_edits.append(picker)
	var current: String = _selected_for(cap, specs)
	for spec in specs:
		if typeof(spec) == TYPE_DICTIONARY:
			var id: String = str(spec.get("id", ""))
			picker.add_item(str(spec.get("label", id)))
			var index: int = picker.item_count - 1
			picker.set_item_metadata(index, id)
			if id == current:
				picker.select(index)
	_backend_pickers[cap] = picker
	col.add_child(picker)
	if cap == "image":
		_image_concurrency = OptionButton.new()
		for n in range(1, 9):
			_image_concurrency.add_item("1（串行）" if n == 1 else str(n), n)
		_image_concurrency.select(int(_loaded.get("image_concurrency", 4)) - 1)
		_all_edits.append(_image_concurrency)
		_concurrency_field = _field("生图并发数", _image_concurrency, "每批同时请求的图片数，默认 4。遇到限流或显存不足时可调低。")
		col.add_child(_concurrency_field)
		var examples := UIButton.new("查看定妆照案例", "secondary", "image")
		examples.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		examples.pressed.connect(func() -> void: portrait_cases_requested.emit(""))
		parts[2].add_child(examples)
	var form: VBoxContainer = VBoxContainer.new()
	form.add_theme_constant_override("separation", UITheme.space(2))
	col.add_child(form)
	picker.item_selected.connect(func(index: int) -> void:
		_selected[cap] = str(picker.get_item_metadata(index))
		_probe_state.erase(cap)
		_render_backend_form(cap, specs, form)
		_rebuild_overview_table(_loaded)
	)
	_render_backend_form(cap, specs, form)
	return parts[0]


func _spec_by_id(specs: Array, backend_id: String) -> Dictionary:
	for spec in specs:
		if typeof(spec) == TYPE_DICTIONARY and str(spec.get("id", "")) == backend_id:
			return spec
	return {}


func _render_backend_form(cap: String, specs: Array, form: VBoxContainer) -> void:
	if cap == "image":
		image_request_id += 1
		_image_model_options.clear()
	for child in form.get_children():
		form.remove_child(child)
		child.queue_free()
	var backend_id: String = _selected_for(cap, specs)
	var spec: Dictionary = _spec_by_id(specs, backend_id)
	if spec.is_empty():
		return
	var testable := bool(spec.get("testable", backend_id not in ["none", "debug_placeholder"]))
	var remote := str(spec.get("locality", "remote")) == "remote" and backend_id != "none"
	if cap == "image":
		_concurrency_field.visible = testable
	var desc: String = str(spec.get("description", ""))
	if desc != "":
		var d: Label = UITheme.label(desc, "text_muted", "font_size_hud")
		d.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		form.add_child(d)
	var key: String = "%s/%s" % [cap, backend_id]
	var stored: Dictionary = _backend_values.get(key, {}) if typeof(_backend_values.get(key)) == TYPE_DICTIONARY else {}
	var edits: Dictionary = {}
	var fields: Variant = spec.get("fields", [])
	if typeof(fields) == TYPE_ARRAY:
		for f in fields:
			if typeof(f) != TYPE_DICTIONARY:
				continue
			var fname: String = str(f.get("name", ""))
			if fname == "":
				continue
			var ftype: String = str(f.get("type", "string"))
			var is_secret: bool = SECRET_TYPES.has(ftype)
			var raw: Variant = stored.get(fname, f.get("default", ""))
			var shown: String = "" if is_secret else str(raw if raw != null else "")
			var edit: LineEdit = _line(str(f.get("hint", "")), shown, is_secret)
			if is_secret and bool(stored.get(fname + "_configured", false)):
				edit.placeholder_text = "已配置（留空表示保持不变）"
			edit.set_meta("clear_secret", false)
			edits[fname] = edit
			if cap == "image" and spec.get("locality") == "remote" and fname == "model" and edits.has_all(["base_url", "api_key"]):
				_add_image_model_picker(form, edits)
				continue
			var label_txt: String = str(f.get("label", fname)) + (" *" if bool(f.get("required", false)) else "")
			form.add_child(_field(label_txt, edit, str(f.get("hint", "")) if ftype != "secret" else "仅保存在本机用户配置目录。"))
	_backend_edits[cap] = edits
	if cap == "image" and backend_id != "none":
		_inject_image_convenience_controls(spec, edits, form)
	if bool(spec.get("requires_license_declaration", false)):
		var lic_row: HBoxContainer = HBoxContainer.new()
		lic_row.add_theme_constant_override("separation", UITheme.space(1.5))
		form.add_child(lic_row)
		var lic: Label = UITheme.label("正式制作前请按服务条款填写模型许可。调试许可仅适用于本地试演。", "text_muted", "font_size_hud")
		lic.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		lic.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		lic_row.add_child(lic)
		if edits.has("model_license"):
			var quick_lic: UIButton = UIButton.new("填入调试许可", "ghost")
			quick_lic.pressed.connect(func() -> void:
				var le: LineEdit = edits["model_license"]
				if is_instance_valid(le) and le.text.strip_edges() == "":
					le.text = "Proprietary-Eval"
			)
			lic_row.add_child(quick_lic)
	if remote:
		var hint := "确认后，当前服务可接收制作所需内容。更换服务地址需重新确认。"
		if cap == "image":
			hint = "① 填写地址与密钥或复用网关，选择模型。② 核对服务后授权发送提示词和参考图。③ 试生 1 张确认效果，再到作品中生成。"
		var rm: Label = UITheme.label(hint, "text_muted", "font_size_hud")
		rm.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		form.add_child(rm)
	var action_row := HFlowContainer.new()
	action_row.visible = testable or remote
	action_row.add_theme_constant_override("h_separation", UITheme.space(2))
	action_row.add_theme_constant_override("v_separation", UITheme.space(2))
	form.add_child(action_row)
	var test: UIButton = UIButton.new("检查地址可达性", "secondary", "plug-zap" if UITheme.has_icon("plug-zap") else "zap")
	test.tooltip_text = "仅检查 HTTP 地址，未验证密钥和模型，不会提交作品或生成图片。"
	test.visible = testable
	test.pressed.connect(func() -> void:
		_set_test_text(cap, "正在检测…", "info")
		backend_test_requested.emit(cap, {"backend": backend_id, "values": _collect_backend_values(cap)})
	)
	action_row.add_child(test)
	if remote:
		var confirm: UIButton = UIButton.new("", "ghost", "shield")
		_remote_buttons[key] = confirm
		confirm.pressed.connect(func() -> void:
			var values := _collect_backend_values(cap)
			var enable := not _authorized(key, values)
			if enable and str(values.get("base_url", "")).strip_edges().is_empty():
				set_status("请先填写服务地址", "danger")
				return
			confirm.disabled = true
			confirm_remote_requested.emit(cap, backend_id, enable, values)
		)
		if edits.has("base_url"):
			edits.base_url.text_changed.connect(func(_url: String) -> void: _refresh_remote(cap, key))
		action_row.add_child(confirm)
		_refresh_remote(cap, key)
	var tl: Label = UITheme.label("", "text_muted", "font_size_hud")
	tl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	tl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	action_row.add_child(tl)
	_test_labels[cap] = tl
	if cap == "image" and backend_id != "none":
		_build_image_sandbox_panel(backend_id, form)
	_refresh_inputs()


func _build_library_card(data: Dictionary) -> Control:
	var parts: Array = _card_shell("素材库目录", "folder-open", "每行一个本地目录，按 bg/ · ch/角色/ · bgm/ 约定识别")
	var col: VBoxContainer = parts[1]
	library_dirs_edit = TextEdit.new()
	library_dirs_edit.custom_minimum_size = Vector2(0, UITheme.px(64))
	library_dirs_edit.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	library_dirs_edit.placeholder_text = "例如 D:/assets/jianghu"
	var dirs: Variant = data.get("library_dirs", [])
	if typeof(dirs) == TYPE_ARRAY:
		var lines: PackedStringArray = PackedStringArray()
		for d in dirs:
			lines.append(str(d))
		library_dirs_edit.text = "\n".join(lines)
	_all_edits.append(library_dirs_edit)
	col.add_child(_field("目录列表", library_dirs_edit))
	return parts[0]


func _build_budget_card(data: Dictionary) -> Control:
	var parts: Array = _card_shell("预算与单价", "wallet", "生图按手填单价估算，收到人民币回执后以回执为准。未填单价且无回执的图片不计入金额。设置预算上限后，生图前需先填单价。")
	var col: VBoxContainer = parts[1]
	var limit: Variant = data.get("monthly_budget_cny", null)
	budget_edit = _line("留空表示不限", "" if limit == null else str(limit))
	col.add_child(_field("全局月预算（元）", budget_edit, "提交前按字数粗估文本费用。填齐输入与输出单价后，工坊按接口返回的 token 用量估算消耗。缺少单价或用量时，预算可能低估实际花费。"))
	var prices: Variant = data.get("unit_prices", {})
	_price_grid = GridContainer.new()
	_price_grid.add_theme_constant_override("h_separation", UITheme.space(3))
	_price_grid.add_theme_constant_override("v_separation", UITheme.space(2))
	col.add_child(_price_grid)
	for cap in CAPABILITY_ORDER:
		var val: String = ""
		if typeof(prices) == TYPE_DICTIONARY and (prices as Dictionary).has(cap):
			val = str((prices as Dictionary)[cap])
		var edit: LineEdit = _line("留空表示未知" if cap == "image" else "默认", val)
		price_edits[cap] = edit
		_price_grid.add_child(_field("%s（%s）" % [str(CAPABILITY_META[cap]["title"]), str(PRICE_UNITS[cap])], edit))
	for key in TOKEN_RATES:
		var rate: Variant = data.get(key)
		var edit := _line("留空表示未知", "" if rate == null else str(rate))
		price_edits[key] = edit
		_price_grid.add_child(_field("%s（元/百万 token）" % TOKEN_RATES[key], edit))
	_budget_label = UITheme.label("", "text_muted", "font_size_hud")
	_budget_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_budget_label.visible = false
	col.add_child(_budget_label)
	return parts[0]


func _authorized(key: String, values: Dictionary) -> bool:
	var stored: Dictionary = _backend_values.get(key, {})
	return bool(_loaded.get("remote_confirmed", {}).get(key, false)) and str(values.get("base_url", "")).trim_suffix("/") == str(stored.get("base_url", "")).trim_suffix("/")


func _refresh_remote(cap: String, key: String) -> void:
	var btn: UIButton = _remote_buttons.get(key)
	if is_instance_valid(btn):
		btn.text = "已授权 · 撤销授权" if _authorized(key, _collect_backend_values(cap)) else "保存并授权此服务"


func remote_result(cap: String, backend_id: String, result: Dictionary) -> void:
	var key := cap + "/" + backend_id
	var btn: UIButton = _remote_buttons.get(key)
	if is_instance_valid(btn):
		btn.disabled = false
	if int(result.get("_status", 0)) != 200:
		set_status("授权设置失败：" + str(result.get("error", "请重试")), "danger")
		return
	_loaded.remote_confirmed = result.get("remote_confirmed", {})
	_backend_values[key] = result.get("backend_config", {}).get(key, {})
	_refresh_remote(cap, key)
	_rebuild_overview_table(_loaded)
	set_status("已保存并授权此服务" if _loaded.remote_confirmed.get(key, false) else "已撤销授权", "success")


func _build_privacy_card(data: Dictionary) -> Control:
	var parts: Array = _card_shell("远程调用", "shield", "")
	var col: VBoxContainer = parts[1]
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(3))
	col.add_child(row)
	var txt: VBoxContainer = VBoxContainer.new()
	txt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var title := UITheme.label("允许远程文本分析", "text_primary", "font_size_base", true)
	title.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	txt.add_child(title)
	var hint: Label = UITheme.label("使用远程模型需开启并保存，分析时会向该服务发送小说内容。导入和离线生成无需开启。仅本地作品仍受保护，生图、音乐和配音需单独授权。", "text_muted", "font_size_hud")
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	txt.add_child(hint)
	row.add_child(txt)
	allow_remote_chk = UIToggle.new(bool(data.get("allow_remote", false)))
	allow_remote_chk.accessibility_name = "允许远程文本分析"
	allow_remote_chk.toggled.connect(_reset_text_test.unbind(1))
	allow_remote_chk.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(allow_remote_chk)
	return parts[0]


func refresh_theme() -> void:
	super.refresh_theme()
	UIInputStyle.apply(_section_picker)
	_fit_forms()
	_refresh_inputs()
	_refresh_sandbox_backdrop()
	_rebuild_overview_table(_loaded)


func _refresh_inputs() -> void:
	for ctrl in _all_edits:
		if is_instance_valid(ctrl):
			UIInputStyle.apply(ctrl)


func set_status(text: String, tone: String = "info") -> void:
	_status_seq += 1
	var my_seq: int = _status_seq
	status_label.text = text
	_status_icon.visible = text != ""
	_status_icon.icon_name = {"success": "check-circle", "danger": "alert-circle", "info": "loader"}.get(tone, "info")
	_status_icon.tone = tone
	var key: String = {"success": "success", "danger": "danger"}.get(tone, "text_muted")
	status_label.add_theme_color_override("font_color", UITheme.col(key))
	if "连通成功" in text:
		_probe_state["text"] = ["已接通", "success"]
		if _text_test_lbl != null and is_instance_valid(_text_test_lbl):
			_text_test_lbl.text = text
			_text_test_lbl.add_theme_color_override("font_color", UITheme.col("success"))
		_rebuild_overview_table(_loaded)
	elif "连通失败" in text:
		_probe_state["text"] = ["未接通", "danger"]
		if _text_test_lbl != null and is_instance_valid(_text_test_lbl):
			_text_test_lbl.text = text
			_text_test_lbl.add_theme_color_override("font_color", UITheme.col("danger"))
		_rebuild_overview_table(_loaded)
	if text != "" and is_inside_tree():
		await get_tree().create_timer(3.5).timeout
		if is_instance_valid(status_label) and _status_seq == my_seq:
			status_label.text = ""
			_status_icon.visible = false


func _set_test_text(cap: String, text: String, tone: String) -> void:
	var lbl: Variant = _test_labels.get(cap)
	if lbl == null or not is_instance_valid(lbl):
		return
	(lbl as Label).text = text
	var key: String = {"success": "success", "danger": "danger"}.get(tone, "text_muted")
	(lbl as Label).add_theme_color_override("font_color", UITheme.col(key))


func show_backend_test_result(cap: String, res: Dictionary) -> void:
	if bool(res.get("ok", false)):
		var detail: String = str(res.get("detail", "已连通"))
		var lat: int = int(res.get("latency_ms", 0))
		_set_test_text(cap, detail + (" · %d ms" % lat if lat > 0 else ""), "success")
		_probe_state[cap] = ["地址可达", "info"]
	else:
		_set_test_text(cap, "[%s] %s" % [str(res.get("error_type", "Error")), str(res.get("error", ""))], "danger")
		_probe_state[cap] = ["未接通", "danger"]
	_rebuild_overview_table(_loaded)


func show_budget_status(st: Dictionary) -> void:
	if _budget_label == null or not is_instance_valid(_budget_label):
		return
	var limit: Variant = st.get("monthly_budget", null)
	_budget_label.visible = true
	_budget_label.text = "本月已记账 %.4f 元（含估算）%s" % [float(st.get("month_spent", 0.0)), "" if limit == null else " / 预算 %.2f 元" % float(limit)]
	var unpriced := int(st.get("month_unpriced_images", 0))
	if unpriced:
		_budget_label.text += "，另有 %d 张图片费用未知" % unpriced


func load_from_dict(data: Dictionary) -> void:
	_loaded = data.duplicate(true)
	rebuild(_loaded)
	set_status("", "info")


func _collect_backend_values(cap: String) -> Dictionary:
	var out: Dictionary = {}
	var edits: Variant = _backend_edits.get(cap, {})
	if typeof(edits) != TYPE_DICTIONARY:
		return out
	for fname in (edits as Dictionary).keys():
		var edit: Variant = edits[fname]
		if edit is LineEdit and is_instance_valid(edit):
			var value: String = (edit as LineEdit).text.strip_edges()
			if (edit as LineEdit).secret and value == "" and not bool(edit.get_meta("clear_secret", false)):
				out[fname] = null
			else:
				out[fname] = value
	return out


static func _parse_number(text: String) -> Variant:
	var t: String = text.strip_edges()
	if t == "" or not t.is_valid_float():
		return null
	var v: float = t.to_float()
	return v if is_finite(v) and v >= 0.0 else null


func _check_prices() -> bool:
	for field: LineEdit in [budget_edit] + price_edits.values():
		if not field.text.strip_edges().is_empty() and _parse_number(field.text) == null:
			select_section("budget")
			field.grab_focus()
			set_status("预算和单价请填非负数字，或留空使用默认设置。", "danger")
			return false
	return true


func collect_patch() -> Dictionary:
	var patch: Dictionary = {
		"base_url": base_url_edit.text.strip_edges(),
		"model": model_edit.text.strip_edges(),
		"api_key": api_key_edit.text.strip_edges(),
		"allow_remote": allow_remote_chk.button_pressed,
		"player_executable": player_exe_edit.text.strip_edges() if player_exe_edit.text.strip_edges() != "" else null,
		"demo_mode": demo_toggle.button_pressed,
		"monthly_budget_cny": _parse_number(budget_edit.text),
	}
	if tier_seg != null and tier_seg.current_index >= 0:
		patch["quality_tier"] = str(TIER_OPTIONS[tier_seg.current_index]["id"])
	if is_instance_valid(_image_concurrency):
		patch["image_concurrency"] = _image_concurrency.get_selected_id()
	patch.merge(_display_changes)
	var prices: Dictionary = {}
	for cap in price_edits.keys():
		var parsed: Variant = _parse_number((price_edits[cap] as LineEdit).text)
		if TOKEN_RATES.has(cap):
			patch[cap] = parsed
		elif parsed != null:
			prices[cap] = parsed
	patch["unit_prices"] = prices
	var backends: Dictionary = {}
	var cfg: Dictionary = {}
	for cap in _backend_pickers.keys():
		var specs: Array = (_catalog.get("capabilities", {}) as Dictionary).get(cap, [])
		var backend_id: String = _selected_for(cap, specs)
		backends[cap] = backend_id
		var values: Dictionary = _collect_backend_values(cap)
		if not values.is_empty():
			cfg["%s/%s" % [cap, backend_id]] = values
	patch["backends"] = backends
	patch["backend_config"] = cfg
	var dirs: PackedStringArray = PackedStringArray()
	for line in library_dirs_edit.text.split("\n"):
		var s: String = line.strip_edges()
		if s != "":
			dirs.append(s)
	patch["library_dirs"] = Array(dirs)
	return patch


func _model_controls(picker: OptionButton, manual: UIField, edit: LineEdit, fetch: Callable) -> BoxContainer:
	var row := BoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(2))
	picker.fit_to_longest_item = false
	picker.clip_text = true
	picker.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	picker.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_all_edits.append(picker)
	var fetch_btn := UIButton.new("检测可用模型", "secondary", "refresh-cw")
	fetch_btn.font_key = "font_size_hud"
	fetch_btn.pressed.connect(fetch)
	row.add_child(fetch_btn)
	row.add_child(picker)
	manual.hide()
	var manual_btn := UIButton.new("手动填写", "ghost")
	manual_btn.font_key = "font_size_hud"
	manual_btn.pressed.connect(func() -> void:
		manual.visible = not manual.visible
		if manual.visible:
			edit.grab_focus()
	)
	row.add_child(manual_btn)
	return row


func _fill_model_picker(picker: OptionButton, options: Array, edit: LineEdit) -> void:
	picker.clear()
	var current := edit.text.strip_edges()
	var selected := -1
	for i in range(options.size()):
		var item: Dictionary = options[i]
		var mid := str(item.get("id", ""))
		var price := str(item.get("price_label", "")).replace("（请以实际为准）", "").replace("参考 ", "")
		picker.add_item(mid if price.is_empty() else "%s  —  %s" % [mid, price])
		if mid == current:
			selected = i
	picker.disabled = options.is_empty()
	picker.select(selected)
	if selected < 0:
		picker.text = "请先检测可用模型" if options.is_empty() else "请选择模型"
		if current != "":
			picker.text = ("当前 · " if options.is_empty() else "列表外 · ") + current


func _reset_text_test() -> void:
	text_request_id += 1
	_probe_state.erase("text")
	_text_test_lbl.text = ""
	set_status("")
	_update_model_price_hint()
	_rebuild_overview_table(_loaded)


func _on_model_picker_selected(idx: int) -> void:
	if idx < 0 or idx >= _model_options.size():
		return
	var item: Dictionary = _model_options[idx]
	var mid: String = str(item.get("id", ""))
	if model_edit != null and is_instance_valid(model_edit):
		model_edit.text = mid
	_update_model_price_hint()
	_manual_model.hide()
	_reset_text_test()


func _update_model_price_hint() -> void:
	if _model_price_lbl == null or not is_instance_valid(_model_price_lbl):
		return
	var cur_m: String = model_edit.text.strip_edges() if model_edit != null and is_instance_valid(model_edit) else ""
	_model_price_lbl.text = "检测仅列出接口返回的候选，选定后请测试连接。"
	var matched_lbl: String = ""
	for item in _model_options:
		if typeof(item) == TYPE_DICTIONARY and str(item.get("id", "")) == cur_m:
			matched_lbl = str(item.get("price_label", matched_lbl))
			break
	if matched_lbl == "":
		return
	_model_price_lbl.text = "参考 %s。切换模型后，请在「预算与素材库」核对手填单价和输入、输出费率。" % matched_lbl.replace("（请以实际为准）", "")


func set_available_models(resp: Dictionary) -> void:
	var raw: Variant = resp.get("models", [])
	_model_options = raw if raw is Array and resp.get("ok", false) else []
	_fill_model_picker(_model_picker, _model_options, model_edit)
	_update_model_price_hint()
	if _model_options.is_empty():
		var reason := str(resp.get("error", ""))
		_model_price_lbl.text = ("检测失败：" + reason if reason != "" else "接口未返回文本模型") + "，可手动填写模型 ID。"
		set_status(_model_price_lbl.text, "danger")
	else:
		set_status("检测到 %d 个候选，请选择并测试连接" % _model_options.size(), "success")


func _section_summary(sec_id: String, data: Dictionary) -> Array:
	if sec_id == "budget":
		var limit: Variant = data.get("monthly_budget_cny")
		return ["不限月预算" if limit == null else "¥%.2f / 月" % float(limit), "", ""]
	if sec_id == "audio":
		return ["已开启" if UITheme.studio_interaction_sfx_enabled else "已关闭", "", ""]
	if sec_id == "display":
		var r_txt: String = str(data.get("window_resolution", "1920x1080"))
		if resolution_opt != null and is_instance_valid(resolution_opt) and resolution_opt.selected >= 0:
			r_txt = str(RESOLUTION_OPTIONS[resolution_opt.selected]["id"])
		var s_val: float = float(data.get("ui_scale", 1.0))
		if scale_opt != null and is_instance_valid(scale_opt) and scale_opt.selected >= 0:
			s_val = float(UI_SCALE_OPTIONS[scale_opt.selected]["val"])
		var r_disp: String = {"maximized": "最大化", "fullscreen": "全屏"}.get(r_txt, r_txt.replace("x", "×"))
		return ["%s · %d%%" % [r_disp, int(round(s_val * 100.0))], "", ""]
	var allow_r: bool = allow_remote_chk.button_pressed if is_instance_valid(allow_remote_chk) else bool(data.get("allow_remote", false))
	var demo_on: bool = demo_toggle.button_pressed if is_instance_valid(demo_toggle) else bool(data.get("demo_mode", false))
	if sec_id == "text":
		var m: String = model_edit.text.strip_edges() if model_edit != null and is_instance_valid(model_edit) else str(data.get("model", ""))
		var key_ok: bool = bool(data.get("api_key_configured", false)) or (api_key_edit != null and is_instance_valid(api_key_edit) and api_key_edit.text.strip_edges() != "")
		if demo_on:
			return ["演示模式", "离线", "info"]
		if data.get("locality", "remote") == "remote" and not allow_r:
			return [m if not m.is_empty() else "远程分析", "待授权", "warning"]
		if _probe_state.has("text"):
			return [m if m != "" else "未填模型", _probe_state["text"][0], _probe_state["text"][1]]
		if m == "":
			return ["待选模型", "待选择", "warning"]
		if key_ok:
			return [m, "已配置", "success"]
		return [m if m != "" else "未配置", "待配密钥", "warning"]
	if sec_id in ["image", "music", "voice"]:
		var caps: Dictionary = _catalog.get("capabilities", {}) if typeof(_catalog.get("capabilities")) == TYPE_DICTIONARY else {}
		var specs: Array = caps.get(sec_id, []) if typeof(caps.get(sec_id)) == TYPE_ARRAY else []
		var bid: String = _selected_for(sec_id, specs)
		var spec: Dictionary = _spec_by_id(specs, bid)
		var label_s: String = str(spec.get("label", bid))
		if bid == "none":
			return [label_s, "仅占位", "neutral"]
		if bid == "debug_placeholder":
			return [label_s, "已启用", "success"]
		if spec.get("locality") == "remote" and not _authorized(sec_id + "/" + bid, _collect_backend_values(sec_id)):
			return [label_s, "待授权", "warning"]
		if _probe_state.has(sec_id):
			return [label_s, _probe_state[sec_id][0], _probe_state[sec_id][1]]
		return [label_s, "已启用", "info"]
	var tier_lbl: String = "标准"
	if tier_seg != null and tier_seg.current_index >= 0 and tier_seg.current_index < TIER_OPTIONS.size():
		tier_lbl = str(TIER_OPTIONS[tier_seg.current_index]["label"]).split("（")[0]
	if demo_on:
		return ["%s · 演示模式" % tier_lbl, "仅本地", "info"]
	return ["%s · %s" % [tier_lbl, "允许远程" if allow_r else "仅限本地"], "已授权" if allow_r else "受限", "success" if allow_r else "warning"]


func _table_cell(row: Control, index: int) -> Control:
	var cell: Control = Control.new()
	cell.clip_contents = true
	cell.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(cell)
	cell.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	cell.anchor_left = TABLE_COLUMNS[index]
	cell.anchor_right = TABLE_COLUMNS[index + 1]
	cell.offset_left = UITheme.px([12, 6, 2][index])
	cell.offset_right = -UITheme.px([6, 6, 10][index])
	return cell


func _table_label(cell: Control, label_text: String = "", align_right: bool = false) -> Label:
	var label: Label = UITheme.label(label_text, "text_muted", "font_size_hud")
	label.clip_text = true
	label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT if align_right else HORIZONTAL_ALIGNMENT_LEFT
	label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	cell.add_child(label)
	label.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	return label


func _build_overview_table() -> void:
	_table_header = Panel.new()
	_table_header.custom_minimum_size.y = UITheme.px(44)
	_table_box.add_child(_table_header)
	for i in range(3):
		_table_label(_table_cell(_table_header, i), ["设置模块", "当前配置", "状态"][i], i == 2)

	for sec in TABLE_SECTIONS:
		var sid: String = str(sec["id"])
		var row: Button = Button.new()
		row.custom_minimum_size.y = UITheme.px(56)
		row.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		row.pressed.connect(select_section.bind(sid))
		_table_box.add_child(row)

		var first: Control = _table_cell(row, 0)
		var title: HBoxContainer = HBoxContainer.new()
		title.add_theme_constant_override("separation", UITheme.space(2))
		title.mouse_filter = Control.MOUSE_FILTER_IGNORE
		first.add_child(title)
		title.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		var icon: UIIcon = UIIcon.new(str(sec["icon"]), "muted", 17)
		icon.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		title.add_child(icon)
		var name_label: Label = UITheme.label(str(sec["title"]), "text_primary", "font_size_hud", true)
		name_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		name_label.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		name_label.clip_text = true
		name_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		name_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
		title.add_child(name_label)

		var summary: Label = _table_label(_table_cell(row, 1))
		var last: Control = _table_cell(row, 2)
		var status_box: HBoxContainer = HBoxContainer.new()
		status_box.alignment = BoxContainer.ALIGNMENT_END
		status_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
		last.add_child(status_box)
		status_box.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		var status: UIChip = UIChip.new()
		status.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		status_box.add_child(status)
		_table_rows[sid] = {"row": row, "icon": icon, "summary": summary, "status": status}


func _fit_table_rows(view: ScrollContainer) -> void:
	if _table_rows.is_empty():
		return
	var room: float = view.size.y - _table_header.custom_minimum_size.y
	var height: float = clampf(floorf(room / _table_rows.size()), UITheme.px(38), UITheme.px(56))
	for entry in _table_rows.values():
		var row: Button = entry["row"]
		row.custom_minimum_size.y = height


func _rebuild_overview_table(data: Dictionary) -> void:
	if _table_header == null:
		return
	_table_header.add_theme_stylebox_override("panel", UITheme.style_with("panel.plain", {
		"bg": UITheme.col("bg_elevated"), "border": UITheme.col("border"),
		"border_width": 0.0, "bw_bottom": 1, "radius": 0.0,
	}))
	for sid in _table_rows:
		var row_data: Dictionary = _table_rows[sid]
		var on: bool = sid == _active_sec and not _show_all_cards
		var row: Button = row_data["row"]
		var icon: UIIcon = row_data["icon"]
		icon.tone = "accent" if on else "muted"
		var base: Dictionary = {
			"bg": UITheme.col("accent", 0.14) if on else Color.TRANSPARENT,
			"border": UITheme.col("accent", 0.52) if on else UITheme.col("border", 0.62),
			"border_width": 0.0, "bw_left": 3 if on else 0, "bw_bottom": 1,
			"radius": 0.0, "pad_h": 0.0, "pad_v": 0.0,
		}
		row.add_theme_stylebox_override("normal", UITheme.style_with("panel.plain", base))
		row.add_theme_stylebox_override("pressed", UITheme.style_with("panel.plain", base))
		var hover: Dictionary = base.duplicate()
		hover["bg"] = UITheme.col("accent", 0.2) if on else UITheme.col("bg_elevated")
		row.add_theme_stylebox_override("hover", UITheme.style_with("panel.plain", hover))
		var values: Array = _section_summary(sid, data)
		var summary: Label = row_data["summary"]
		summary.text = str(values[0])
		summary.add_theme_color_override("font_color", UITheme.col("text_primary" if on else "text_muted"))
		row.tooltip_text = summary.text
		var status: UIChip = row_data["status"]
		status.text = str(values[1])
		status.visible = not status.text.is_empty()
		status.tone = str(values[2]) if status.visible else "neutral"


func select_section(section: String) -> void:
	_detail_scroll.scroll_vertical = 0
	_active_sec = section
	_show_all_cards = false
	_apply_section_filter()
	_rebuild_overview_table(_loaded)


func _apply_section_filter() -> void:
	if _cards_box == null:
		return
	for index in range(TABLE_SECTIONS.size()):
		if TABLE_SECTIONS[index]["id"] == _active_sec:
			_section_picker.select(index)
			break
	for child in _cards_box.get_children():
		if child is Control:
			var c_sec: String = str(child.get_meta("sec_id", ""))
			var privacy: bool = c_sec == "privacy" and (_active_sec == "global" or (_active_sec == "text" and _loaded.get("locality", "remote") == "remote"))
			child.visible = _show_all_cards or c_sec == "" or c_sec == _active_sec or privacy


func _inject_image_convenience_controls(spec: Dictionary, edits: Dictionary, form: VBoxContainer) -> void:
	var mat_st: Dictionary = _loaded.get("matting_status", {}) if typeof(_loaded.get("matting_status")) == TYPE_DICTIONARY else {}
	var neural_ok: bool = bool(mat_st.get("neural_ready", false))
	var top_bar: HFlowContainer = HFlowContainer.new()
	top_bar.add_theme_constant_override("h_separation", UITheme.space(2))
	top_bar.add_theme_constant_override("v_separation", UITheme.space(1))
	form.add_child(top_bar)
	form.move_child(top_bar, 0)
	var chip_txt: String = "抠图：isnet-anime 已就绪" if neural_ok else "抠图：内置色幕"
	top_bar.add_child(UIChip.new(chip_txt, "success" if neural_ok else "info"))
	var sp_t: Control = Control.new()
	sp_t.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	top_bar.add_child(sp_t)

	if str(spec.get("locality", "")) == "remote":
		var sync_btn: UIButton = UIButton.new("复用文本网关与密钥", "secondary", "zap")
		sync_btn.tooltip_text = "复制文本模型的地址与密钥，生图服务需单独授权。"
		sync_btn.pressed.connect(func() -> void:
			var ov: Dictionary = {
				"base_url": base_url_edit.text.strip_edges() if base_url_edit != null and is_instance_valid(base_url_edit) else "",
				"api_key": api_key_edit.text.strip_edges() if api_key_edit != null and is_instance_valid(api_key_edit) else "",
				"image_model": (edits["model"] as LineEdit).text.strip_edges() if edits.has("model") else "",
			}
			sync_image_from_text_requested.emit(ov)
		)
		top_bar.add_child(sync_btn)


func _add_image_model_picker(form: VBoxContainer, edits: Dictionary) -> void:
	var edit: LineEdit = edits["model"]
	edit.placeholder_text = "输入服务商提供的模型 ID"
	var manual := _field("手动填写模型 ID", edit)
	_image_model_picker = OptionButton.new()
	_image_model_row = _model_controls(_image_model_picker, manual, edit, func() -> void:
		var values := _collect_backend_values("image")
		if str(values.get("base_url", "")).is_empty():
			set_status("请先填写接口地址", "danger")
			return
		image_request_id += 1
		set_status("正在检测可用模型…", "info")
		fetch_image_models_requested.emit(values)
	)
	_image_model_row.vertical = _text_model_row.vertical
	form.add_child(_field("选择生图模型", _image_model_row))
	form.add_child(manual)
	_fill_model_picker(_image_model_picker, _image_model_options, edit)
	_image_model_picker.item_selected.connect(func(idx: int) -> void:
		if idx < 0 or idx >= _image_model_options.size():
			return
		edit.text = str(_image_model_options[idx]["id"])
		manual.hide()
		_reset_image_test()
	)
	edit.text_changed.connect(func(_value: String) -> void:
		_fill_model_picker(_image_model_picker, _image_model_options, edit)
		_reset_image_test()
	)
	for field: LineEdit in [edits["base_url"], edits["api_key"]]:
		field.text_changed.connect(func(_value: String) -> void:
			_image_model_options.clear()
			edit.clear()
			_fill_model_picker(_image_model_picker, _image_model_options, edit)
			_reset_image_test()
		)


func _reset_image_test() -> void:
	image_request_id += 1
	_probe_state.erase("image")
	_set_test_text("image", "", "info")
	set_status("")
	_rebuild_overview_table(_loaded)


func set_available_image_models(resp: Dictionary) -> void:
	var raw: Variant = resp.get("models", [])
	_image_model_options = raw if raw is Array and resp.get("ok", false) else []
	_fill_model_picker(_image_model_picker, _image_model_options, _backend_edits["image"]["model"])
	if _image_model_options.is_empty():
		var reason := str(resp.get("error", ""))
		var message := ("检测失败：" + reason if reason != "" else "接口未返回兼容的生图模型") + "，可手动填写模型 ID。"
		_set_test_text("image", message, "danger")
		set_status(message, "danger")
	else:
		_set_test_text("image", "", "info")
		set_status("检测到 %d 个生图候选，请选择模型" % _image_model_options.size(), "success")


func _build_image_sandbox_panel(backend_id: String, form: VBoxContainer) -> void:
	var box: UIPanel = UIPanel.new("inset", {"pad_h": float(UITheme.space(3)), "pad_v": float(UITheme.space(2.5))})
	form.add_child(box)
	var v: VBoxContainer = VBoxContainer.new()
	v.add_theme_constant_override("separation", UITheme.space(2))
	box.add_child(v)

	var head_h: HBoxContainer = HBoxContainer.new()
	head_h.add_theme_constant_override("separation", UITheme.space(1.5))
	v.add_child(head_h)
	head_h.add_child(UIIcon.new("sparkles", "accent", 16))
	head_h.add_child(UITheme.label("定妆照试生", "text_primary", "font_size_hud", true))

	var split_h := BoxContainer.new()
	_sandbox_split = split_h
	split_h.add_theme_constant_override("separation", UITheme.space(3))
	v.add_child(split_h)

	var ctrl_col: VBoxContainer = VBoxContainer.new()
	ctrl_col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	ctrl_col.add_theme_constant_override("separation", UITheme.space(1.5))
	split_h.add_child(ctrl_col)

	var p_input: TextEdit = TextEdit.new()
	p_input.text = str(SANDBOX_PRESETS[0]["text"])
	p_input.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	p_input.custom_minimum_size.y = UITheme.px(160)
	p_input.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_all_edits.append(p_input)

	var h_spin: SpinBox = SpinBox.new()
	h_spin.min_value = 130
	h_spin.max_value = 205
	h_spin.step = 1
	h_spin.value = 167
	h_spin.suffix = " cm"

	var preset_row: HFlowContainer = HFlowContainer.new()
	preset_row.add_theme_constant_override("h_separation", UITheme.space(1))
	preset_row.add_theme_constant_override("v_separation", UITheme.space(1))
	ctrl_col.add_child(preset_row)
	for pr in SANDBOX_PRESETS:
		var pb: UIButton = UIButton.new(str(pr["label"]), "ghost")
		var p_txt: String = str(pr["text"])
		var p_cm: int = int(pr["height_cm"])
		pb.pressed.connect(func() -> void:
			p_input.text = p_txt
			h_spin.value = p_cm
		)
		preset_row.add_child(pb)

	ctrl_col.add_child(p_input)

	var run_row: HFlowContainer = HFlowContainer.new()
	run_row.add_theme_constant_override("h_separation", UITheme.space(2))
	run_row.add_theme_constant_override("v_separation", UITheme.space(1))
	ctrl_col.add_child(run_row)
	var stature: HBoxContainer = HBoxContainer.new()
	stature.add_theme_constant_override("separation", UITheme.space(1))
	stature.add_child(UITheme.label("身高", "text_muted", "font_size_hud"))
	stature.add_child(h_spin)
	run_row.add_child(stature)
	var price: Variant = 0.0 if backend_id == "debug_placeholder" else _catalog.get("image_unit_price")
	var text := "试生 1 张 · 费用未知" if price == null else "试生 1 张 · 约 ¥%.4f" % price
	_sandbox_run_btn = UIButton.new(text, "primary", "sparkles")
	_sandbox_run_btn.disabled = _sandbox_running
	_sandbox_run_btn.pressed.connect(func() -> void:
		var cur_vals: Dictionary = _collect_backend_values("image")
		if cur_vals.has("model") and str(cur_vals.model).strip_edges().is_empty():
			set_status("请先选择或填写生图模型", "danger")
			return
		cur_vals["unit_price"] = price
		update_sandbox_progress("正在提交试生任务")
		cur_vals["backend"] = backend_id
		cur_vals["appearance"] = p_input.text.strip_edges()
		cur_vals["height_cm"] = int(h_spin.value)
		cur_vals["seed"] = int(Time.get_ticks_msec() % 100000)
		for preset in SANDBOX_PRESETS:
			if cur_vals["appearance"] == str(preset["text"]):
				cur_vals["title"] = str(preset["label"])
				break
		image_sandbox_requested.emit(cur_vals)
	)
	run_row.add_child(_sandbox_run_btn)

	var sandbox_status: String = _sandbox_status_text if not _sandbox_status_text.is_empty() else "试生使用上方模型。请按服务商和模型在「预算与单价」核对每张价格，切换模型不会自动更新单价。"
	_sandbox_status_lbl = UITheme.label(sandbox_status, "text_muted", "font_size_hud")
	_sandbox_status_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	ctrl_col.add_child(_sandbox_status_lbl)
	_sandbox_progress = UIProgress.new()
	_sandbox_progress.custom_minimum_size.y = UITheme.px(6)
	_sandbox_progress.modulate.a = 1.0 if _sandbox_running else 0.0
	_sandbox_progress.indeterminate = _sandbox_running
	ctrl_col.add_child(_sandbox_progress)

	var prev_col: VBoxContainer = VBoxContainer.new()
	prev_col.custom_minimum_size = Vector2(UITheme.px(196), 0)
	prev_col.add_theme_constant_override("separation", UITheme.space(1))
	split_h.add_child(prev_col)

	var bg_bar: HBoxContainer = HBoxContainer.new()
	bg_bar.add_theme_constant_override("separation", UITheme.space(1))
	prev_col.add_child(bg_bar)
	for bm in [["dark", "深色底"], ["light", "浅色底"]]:
		var b_mode: String = bm[0]
		var bb: UIButton = UIButton.new(bm[1], "ghost")
		bb.pressed.connect(func() -> void:
			_sandbox_bg_mode = b_mode
			_refresh_sandbox_backdrop()
		)
		bg_bar.add_child(bb)

	var frame := Button.new()
	frame.custom_minimum_size = Vector2(UITheme.px(196), UITheme.px(290))
	frame.clip_contents = true
	frame.tooltip_text = "打开大图"
	frame.disabled = _sandbox_tex_cache == null
	frame.pressed.connect(func() -> void: portrait_cases_requested.emit(_sandbox_case_id))
	prev_col.add_child(frame)
	_sandbox_preview_btn = frame
	_sandbox_bg_rect = ColorRect.new()
	_sandbox_bg_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_sandbox_bg_rect.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	frame.add_child(_sandbox_bg_rect)
	_sandbox_tex_rect = TextureRect.new()
	_sandbox_tex_rect.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_sandbox_tex_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_sandbox_tex_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	_sandbox_tex_rect.texture = _sandbox_tex_cache
	_sandbox_tex_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	frame.add_child(_sandbox_tex_rect)

	var dlg_line: ColorRect = ColorRect.new()
	dlg_line.anchor_left = 0.0
	dlg_line.anchor_right = 1.0
	dlg_line.anchor_top = 0.75
	dlg_line.anchor_bottom = 1.0
	dlg_line.color = UITheme.col("overlay", 0.52)
	dlg_line.mouse_filter = Control.MOUSE_FILTER_IGNORE
	frame.add_child(dlg_line)
	var enlarge := UIIcon.new("zoom-in", "text", 19)
	frame.add_child(enlarge)
	enlarge.set_anchors_and_offsets_preset(Control.PRESET_TOP_RIGHT, Control.PRESET_MODE_KEEP_SIZE, UITheme.px(10))
	_refresh_sandbox_backdrop()
	_fit_forms()


func _refresh_sandbox_backdrop() -> void:
	if _sandbox_bg_rect == null or not is_instance_valid(_sandbox_bg_rect):
		return
	_sandbox_bg_rect.color = UITheme.preview_backdrop(_sandbox_bg_mode)


func update_sandbox_progress(message: String, progress: float = 0.0, indeterminate: bool = true) -> void:
	_sandbox_running = true
	_sandbox_status_text = message
	if is_instance_valid(_sandbox_run_btn):
		_sandbox_run_btn.disabled = true
	if is_instance_valid(_sandbox_status_lbl):
		_sandbox_status_lbl.text = message
	if is_instance_valid(_sandbox_progress):
		_sandbox_progress.modulate.a = 1.0
		_sandbox_progress.indeterminate = indeterminate
		_sandbox_progress.value = progress


func show_sandbox_result(res: Dictionary, tex: Texture2D) -> void:
	_sandbox_running = false
	if _sandbox_run_btn != null and is_instance_valid(_sandbox_run_btn):
		_sandbox_run_btn.disabled = false
	if is_instance_valid(_sandbox_progress):
		_sandbox_progress.indeterminate = false
		_sandbox_progress.modulate.a = 0.0
	if bool(res.get("ok", false)):
		_sandbox_tex_cache = tex
		_sandbox_case_id = str(res.get("case_id", ""))
		if is_instance_valid(_sandbox_preview_btn):
			_sandbox_preview_btn.disabled = tex == null
		if _sandbox_tex_rect != null and is_instance_valid(_sandbox_tex_rect):
			_sandbox_tex_rect.texture = tex
		var m: Dictionary = res.get("metrics", {}) if typeof(res.get("metrics")) == TYPE_DICTIONARY else {}
		var top_pct: float = float(m.get("bbox_top", 0.0)) * 100.0
		_sandbox_status_text = "试生成功：%s · %s · 耗时 %.1fs · 头顶留白 %.1f%%（底栏阴影区表示舞台对话框遮挡位）" % [
			str(res.get("model", "")),
			str(res.get("matting_engine", "")),
			float(res.get("latency_ms", 0)) / 1000.0,
			top_pct,
		]
	else:
		_sandbox_status_text = "试生失败：" + str(res.get("error", "未收到有效的试生结果"))
	_sandbox_status_text += preload("res://scripts/workshop/art_plan.gd").receipt_text([res.get("receipt", {})])
	if is_instance_valid(_sandbox_status_lbl):
		_sandbox_status_lbl.text = _sandbox_status_text

