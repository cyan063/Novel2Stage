extends Panel
## 大厅（设计文档 6.16.2）：资源管理器风格主界面（多视图切换 + 排序过滤 + 单击右侧属性编辑 + 双击进入工坊 + 居中删除确认弹窗）。
## 菜单来自 HomeRegistry（内置与 addon 同路径），作品数据来自守护进程的项目摘要；
## 大厅不判断管线阶段，只展示后端给出的 status_text / next_action / progress。

signal action_requested(action: String, payload: Dictionary)
signal project_opened(project_id: String)
signal project_play_requested(pack_dir: String)
signal web_play_requested(project_id: String)
signal project_delete_requested(project_id: String)
signal project_meta_saved(project_id: String, patch: Dictionary)
signal project_cover_picked(project_id: String, source_path: String)

const DEMO_EDITIONS := {
	"wenjiu-painterly": "观看写实版",
	"wenjiu": "观看卡通版",
	"wenjiu-pixel": "观看像素版",
}
const LIST_COLUMNS: Array[Dictionary] = [
	{"label": "作品名称", "width": 230, "minimum": 96},
	{"label": "规模（章 / 字）", "width": 200, "minimum": 96},
	{"label": "角色 / 场景", "width": 192, "minimum": 96},
	{"label": "状态", "width": 112, "minimum": 64},
	{"label": "操作", "width": 112, "minimum": 88},
]

const HomeRegistryScript = preload("res://scripts/home/home_registry.gd")
const LoadingView = preload("res://scripts/ui/ui_workshop_loading.gd")
const ReadingTracks = preload("res://scripts/core/reading_tracks.gd")

const BRAND_TITLE: String = "Novel2Stage"
const BRAND_SUB: String = "视觉小说创作工坊"
const SORT_OPTIONS: Array = [
	{"id": "recent", "label": "按最近修改"},
	{"id": "title", "label": "按名称排序"},
	{"id": "progress", "label": "按完成进度"},
	{"id": "chars", "label": "按字数规模"},
]
const TIER_LIST: Array = [
	{"id": "fast", "label": "快速试水"},
	{"id": "balanced", "label": "均衡"},
	{"id": "fine", "label": "精细"},
]

var registry: RefCounted
var status_engine: UIChip
var status_model: UIChip
var status_cost: UIChip
var menu_box: VBoxContainer
var search_edit: LineEdit
var sort_opt: OptionButton
var view_seg: UISegmented
var table_header: HBoxContainer
var project_box: HFlowContainer
var project_list_box: VBoxContainer
var _project_scroll: ScrollContainer
var _catalog_loading: LoadingView
var _list_header_wrap: MarginContainer
var _list_header_scroll: ScrollContainer
var _list_column_widths: Array[float] = []
var _list_rows: Array[HBoxContainer] = []
var _dragged_column: int = -1
var _column_drag_start_x: float = 0.0
var _column_drag_start_width: float = 0.0

var detail_panel: UIPanel
var next_panel: UIPanel
var next_title: Label
var next_desc: Label
var next_play_btn: UIButton
var next_web_btn: UIButton
var next_btn: UIButton
var prop_cover_rect: TextureRect
var prop_cover_btn: UIButton
var prop_title_edit: LineEdit
var prop_reading: OptionButton
var prop_plan_btn: UIButton
var prop_local_chk: UIToggle
var prop_save_btn: UIButton
var prop_del_btn: UIButton
var prop_status_lbl: Label
var cover_dialog: FileDialog
var _cover_textures: Dictionary = {}
var _cover_zoom: float = 1.0

var empty_state: UIEmptyState
var _showcase := VBoxContainer.new()
var _demo_cards := HBoxContainer.new()
var _demo_links := HFlowContainer.new()
var _project_fields: VBoxContainer
var _hint_footer: Label
var context_menu: PopupMenu
var delete_modal: UIModal
var delete_modal_lbl: Label

var engine_ok: bool = false
var model_ok: bool = false
var cost_text: String = ""
var _projects: Array[Dictionary] = []
var _recent_id: String = ""
var _layout_mode: String = "grid"
var _sort_mode: String = "recent"
var _search_query: String = ""
var _ctx_project: Dictionary = {}
var _pending_delete_id: String = ""
var _bg: ColorRect
var _scene_wash: ColorRect
var _workshop_loading: ColorRect
var _workshop_loading_card: UIPanel
var _workshop_loading_title: Label
var _workshop_loading_project: Label
var _workshop_loading_progress: UIProgress
var _workshop_loading_dismiss: UIButton


func _init() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	registry = HomeRegistryScript.new()
	UITheme.ensure_initialized()
	_build_layout()
	_build_workshop_loading()
	_register_core_entries()
	_render_menu()
	_render_projects()
	_update_next_card()
	refresh_theme()


var _resize_queued: bool = false


func _ready() -> void:
	var vp: Viewport = get_viewport()
	if vp != null and not vp.size_changed.is_connected(_queue_home_resize):
		vp.size_changed.connect(_queue_home_resize)


func _queue_home_resize() -> void:
	if _resize_queued or not is_inside_tree():
		return
	_resize_queued = true
	await get_tree().create_timer(0.12).timeout
	_resize_queued = false
	if is_inside_tree() and get_viewport() != null:
		var view_size: Vector2 = get_viewport().get_visible_rect().size
		if detail_panel != null:
			detail_panel.visible = view_size.x >= 920.0
		_fit_workshop_loading(view_size)


func _build_workshop_loading() -> void:
	_workshop_loading = ColorRect.new()
	_workshop_loading.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_workshop_loading.mouse_filter = Control.MOUSE_FILTER_STOP
	_workshop_loading.focus_mode = Control.FOCUS_ALL
	_workshop_loading.hide()
	add_child(_workshop_loading)

	var center: CenterContainer = CenterContainer.new()
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_workshop_loading.add_child(center)
	_workshop_loading_card = UIPanel.new("elevated", func() -> Dictionary:
		return {"pad_h": UITheme.space(8), "pad_v": UITheme.space(7)}
	)
	center.add_child(_workshop_loading_card)
	var content: VBoxContainer = VBoxContainer.new()
	content.alignment = BoxContainer.ALIGNMENT_CENTER
	content.add_theme_constant_override("separation", UITheme.space(4))
	_workshop_loading_card.add_child(content)

	_workshop_loading_title = Label.new()
	_workshop_loading_title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_workshop_loading_title.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	content.add_child(_workshop_loading_title)
	_workshop_loading_project = Label.new()
	_workshop_loading_project.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_workshop_loading_project.clip_text = true
	_workshop_loading_project.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	content.add_child(_workshop_loading_project)
	_workshop_loading_progress = UIProgress.new()
	content.add_child(_workshop_loading_progress)
	_workshop_loading_dismiss = UIButton.new("返回大厅", "secondary")
	_workshop_loading_dismiss.size_flags_horizontal = Control.SIZE_SHRINK_END
	_workshop_loading_dismiss.pressed.connect(_workshop_loading.hide)
	content.add_child(_workshop_loading_dismiss)


func _fit_workshop_loading(view_size: Vector2) -> void:
	var margin: int = UITheme.px(40)
	_workshop_loading_card.custom_minimum_size = Vector2(
		minf(UITheme.px(560), maxf(0.0, view_size.x - margin)),
		minf(UITheme.px(220), maxf(0.0, view_size.y - margin)),
	)


func begin_workshop_loading(project_id: String) -> void:
	_workshop_loading_title.text = "正在打开作品工坊"
	_workshop_loading_project.text = ""
	for project in _projects:
		if str(project.get("project_id", "")) == project_id:
			_workshop_loading_project.text = str(project.get("title", ""))
			break
	_workshop_loading_project.visible = not _workshop_loading_project.text.is_empty()
	_fit_workshop_loading(size)
	_workshop_loading_dismiss.hide()
	_workshop_loading_progress.show()
	_workshop_loading_progress.indeterminate = true
	_workshop_loading.move_to_front()
	_workshop_loading.show()
	_workshop_loading.grab_focus()


func finish_workshop_loading(opened: bool) -> void:
	_workshop_loading_progress.indeterminate = false
	_workshop_loading_progress.hide()
	if opened:
		_workshop_loading.hide()
	else:
		_workshop_loading_title.text = "暂时无法打开作品工坊"
		_workshop_loading_dismiss.show()
		_workshop_loading_dismiss.grab_focus()


func _build_layout() -> void:
	add_to_group(UITheme.GROUP)
	_bg = ColorRect.new()
	_bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_bg.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_bg)

	_scene_wash = ColorRect.new()
	_scene_wash.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_scene_wash.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_scene_wash)

	var viewport_scroll: ScrollContainer = ScrollContainer.new()
	viewport_scroll.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	viewport_scroll.offset_left = UITheme.space(5)
	viewport_scroll.offset_right = -UITheme.space(5)
	viewport_scroll.offset_top = UITheme.space(4)
	viewport_scroll.offset_bottom = -UITheme.space(4)
	viewport_scroll.follow_focus = true
	add_child(viewport_scroll)
	var root: HBoxContainer = HBoxContainer.new()
	root.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	root.size_flags_vertical = Control.SIZE_EXPAND_FILL
	root.add_theme_constant_override("separation", UITheme.space(4))
	viewport_scroll.add_child(root)

	# ---------------- 左栏：主导航菜单 ----------------
	var menu_col: VBoxContainer = VBoxContainer.new()
	menu_col.custom_minimum_size = Vector2(UITheme.px(218), 0)
	menu_col.add_theme_constant_override("separation", UITheme.space(1))
	root.add_child(menu_col)

	var logo: VBoxContainer = VBoxContainer.new()
	logo.add_theme_constant_override("separation", UITheme.space(0.5))
	menu_col.add_child(logo)
	var title: Label = UITheme.label(BRAND_TITLE, "text_primary", "font_size_dialogue", true, "title")
	logo.add_child(title)
	logo.add_child(UITheme.label(BRAND_SUB, "text_muted", "font_size_hud"))
	var gap: Control = Control.new()
	gap.custom_minimum_size = Vector2(0, UITheme.px(12))
	logo.add_child(gap)

	menu_box = VBoxContainer.new()
	menu_box.add_theme_constant_override("separation", 0)
	menu_col.add_child(menu_box)

	var spacer: Control = Control.new()
	spacer.size_flags_vertical = Control.SIZE_EXPAND_FILL
	menu_col.add_child(spacer)
	if UITheme.has_asset("logo"):
		var logo_tex: TextureRect = TextureRect.new()
		logo_tex.texture = UITheme.asset_texture("logo")
		logo_tex.expand_mode = TextureRect.EXPAND_FIT_WIDTH_PROPORTIONAL
		logo_tex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		logo_tex.mouse_filter = Control.MOUSE_FILTER_IGNORE
		logo_tex.custom_minimum_size = Vector2(0, UITheme.px(48))
		menu_col.add_child(logo_tex)

	# ---------------- 中+右：资源管理器工作区 ----------------
	var right: VBoxContainer = VBoxContainer.new()
	right.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right.add_theme_constant_override("separation", UITheme.space(3))
	root.add_child(right)

	# 顶部工具栏（搜索 + 排序 + 视图切换 + 模型状态）
	var top_bar: HFlowContainer = HFlowContainer.new()
	top_bar.add_theme_constant_override("h_separation", UITheme.space(2.5))
	top_bar.add_theme_constant_override("v_separation", UITheme.space(1.5))
	right.add_child(top_bar)
	var sec_lbl: Label = UITheme.label("作品资源管理器", "text_primary", "font_size_base", true, "title")
	top_bar.add_child(sec_lbl)

	search_edit = UIField.line("搜索作品名称…")
	search_edit.custom_minimum_size = Vector2(UITheme.px(200), 0)
	search_edit.size_flags_horizontal = Control.SIZE_FILL
	search_edit.text_changed.connect(func(txt: String) -> void:
		_search_query = txt.strip_edges().to_lower()
		_render_projects()
	)
	top_bar.add_child(search_edit)

	sort_opt = OptionButton.new()
	for s_item in SORT_OPTIONS:
		sort_opt.add_item(str(s_item["label"]))
	sort_opt.item_selected.connect(func(idx: int) -> void:
		if idx >= 0 and idx < SORT_OPTIONS.size():
			_sort_mode = str(SORT_OPTIONS[idx]["id"])
			_render_projects()
	)
	top_bar.add_child(sort_opt)

	view_seg = UISegmented.new([
		{"id": "grid", "label": "大卡片", "icon": "layout-dashboard"},
		{"id": "tiles", "label": "平铺", "icon": "book-open"},
		{"id": "list", "label": "详细列表", "icon": "list-checks"},
	], 0)
	view_seg.selected.connect(func(mode_id: String, _idx: int) -> void:
		_layout_mode = mode_id
		_render_projects()
	)
	top_bar.add_child(view_seg)

	var top_spacer: Control = Control.new()
	top_spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	top_bar.add_child(top_spacer)

	status_engine = UIChip.new("引擎未连接", "danger", "alert-triangle")
	status_engine.visible = false
	status_model = UIChip.new("模型未配置", "warning", "cpu")
	status_cost = UIChip.new("", "neutral", "wallet")
	status_cost.visible = false
	for chip in [status_engine, status_model, status_cost]:
		chip.mouse_filter = Control.MOUSE_FILTER_STOP
		chip.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		chip.gui_input.connect(func(event: InputEvent) -> void:
			if event is InputEventMouseButton and event.pressed and event.button_index == MOUSE_BUTTON_LEFT:
				UITheme.play_sfx("ui_click")
				action_requested.emit("settings", {"section": "text"} if chip == status_model else {})
		)
		top_bar.add_child(chip)

	# 主体分栏：左侧作品区 + 右侧属性预览与操作面板
	var body_split: HBoxContainer = HBoxContainer.new()
	body_split.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body_split.add_theme_constant_override("separation", UITheme.space(3))
	right.add_child(body_split)

	var center_col: VBoxContainer = VBoxContainer.new()
	center_col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	center_col.size_flags_vertical = Control.SIZE_EXPAND_FILL
	center_col.add_theme_constant_override("separation", UITheme.space(1.5))
	body_split.add_child(center_col)

	_build_list_header()
	center_col.add_child(_list_header_wrap)

	_catalog_loading = LoadingView.new("library", LoadingView.Layout.BOOKS)
	center_col.add_child(_catalog_loading)

	_project_scroll = ScrollContainer.new()
	_project_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_project_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	var vertical_bar: VScrollBar = _project_scroll.get_v_scroll_bar()
	var sync_header_gutter: Callable = func() -> void:
		_list_header_wrap.add_theme_constant_override("margin_right", int(vertical_bar.get_combined_minimum_size().x) if vertical_bar.visible else 0)
	vertical_bar.visibility_changed.connect(sync_header_gutter)
	vertical_bar.minimum_size_changed.connect(sync_header_gutter)
	_project_scroll.get_h_scroll_bar().value_changed.connect(func(value: float) -> void:
		_list_header_scroll.scroll_horizontal = int(value)
	)
	_list_header_scroll.get_h_scroll_bar().changed.connect(func() -> void:
		_list_header_scroll.scroll_horizontal = _project_scroll.scroll_horizontal
	)
	center_col.add_child(_project_scroll)
	var list_holder: VBoxContainer = VBoxContainer.new()
	list_holder.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	list_holder.size_flags_vertical = Control.SIZE_EXPAND_FILL
	list_holder.add_theme_constant_override("separation", UITheme.space(2))
	_project_scroll.add_child(list_holder)

	project_box = HFlowContainer.new()
	project_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	project_box.add_theme_constant_override("h_separation", UITheme.space(3))
	project_box.add_theme_constant_override("v_separation", UITheme.space(3))
	list_holder.add_child(project_box)

	project_list_box = VBoxContainer.new()
	project_list_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	project_list_box.add_theme_constant_override("separation", UITheme.space(1.5))
	project_list_box.visible = false
	list_holder.add_child(project_list_box)

	_build_showcase()
	list_holder.add_child(_showcase)
	center_col.add_child(_demo_links)

	_hint_footer = UITheme.label(
		"单击作品在右侧查看与修改属性 · 双击直接进入作品工坊 · 右键更多操作",
		"text_muted", "font_size_hud"
	)
	_hint_footer.clip_text = true
	_hint_footer.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	center_col.add_child(_hint_footer)

	# 右侧：Windows 资源管理器风格作品详情与属性编辑栏
	detail_panel = UIPanel.new("card", {"pad_h": float(UITheme.space(4)), "pad_v": float(UITheme.space(3))})
	detail_panel.custom_minimum_size = Vector2(UITheme.px(360), 0)
	body_split.add_child(detail_panel)
	next_panel = detail_panel
	var detail_layout := VBoxContainer.new()
	detail_layout.add_theme_constant_override("separation", UITheme.space(2))
	detail_panel.add_child(detail_layout)
	var properties := ScrollContainer.new()
	properties.follow_focus = true
	properties.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	properties.size_flags_vertical = Control.SIZE_EXPAND_FILL
	properties.custom_minimum_size.y = UITheme.px(170)
	detail_layout.add_child(properties)
	var d_col: VBoxContainer = VBoxContainer.new()
	d_col.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	d_col.add_theme_constant_override("separation", UITheme.space(2.5))
	properties.add_child(d_col)

	var d_head: HBoxContainer = HBoxContainer.new()
	d_head.add_theme_constant_override("separation", UITheme.space(2))
	d_col.add_child(d_head)
	d_head.add_child(UIIcon.new("book-open", "accent", 22))
	next_title = UITheme.label("未选择作品", "text_primary", "font_size_base", true, "title")
	next_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	next_title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	d_head.add_child(next_title)

	next_desc = UITheme.label("", "text_muted", "font_size_hud")
	next_desc.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	d_col.add_child(next_desc)

	_project_fields = VBoxContainer.new()
	_project_fields.add_theme_constant_override("separation", UITheme.space(2.5))
	d_col.add_child(_project_fields)
	d_col = _project_fields
	var cov_row: HBoxContainer = HBoxContainer.new()
	cov_row.add_theme_constant_override("separation", UITheme.space(3))
	d_col.add_child(cov_row)
	var cov_box: UIPanel = UIPanel.new("inset", {"pad_h": 4.0, "pad_v": 4.0})
	cov_box.custom_minimum_size = Vector2(UITheme.px(84), UITheme.px(108))
	cov_box.clip_contents = true
	prop_cover_rect = TextureRect.new()
	prop_cover_rect.custom_minimum_size = Vector2(UITheme.px(76), UITheme.px(100))
	prop_cover_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	prop_cover_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	prop_cover_rect.tooltip_text = "滚轮可缩放预览 · 双击还原"
	prop_cover_rect.gui_input.connect(func(ev: InputEvent) -> void:
		if ev is InputEventMouseButton and ev.pressed:
			if ev.button_index == MOUSE_BUTTON_WHEEL_UP:
				_cover_zoom = clampf(_cover_zoom + 0.15, 0.7, 2.2)
				prop_cover_rect.pivot_offset = prop_cover_rect.size * 0.5
				prop_cover_rect.scale = Vector2(_cover_zoom, _cover_zoom)
			elif ev.button_index == MOUSE_BUTTON_WHEEL_DOWN:
				_cover_zoom = clampf(_cover_zoom - 0.15, 0.7, 2.2)
				prop_cover_rect.pivot_offset = prop_cover_rect.size * 0.5
				prop_cover_rect.scale = Vector2(_cover_zoom, _cover_zoom)
			elif ev.button_index == MOUSE_BUTTON_LEFT and ev.double_click:
				_cover_zoom = 1.0
				prop_cover_rect.scale = Vector2.ONE
	)
	cov_box.add_child(prop_cover_rect)
	cov_row.add_child(cov_box)

	var cov_meta: VBoxContainer = VBoxContainer.new()
	cov_meta.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cov_meta.alignment = BoxContainer.ALIGNMENT_CENTER
	cov_meta.add_theme_constant_override("separation", UITheme.space(1.5))
	cov_row.add_child(cov_meta)
	prop_cover_btn = UIButton.new("更换封面图片…", "secondary", "image")
	prop_cover_btn.font_key = "font_size_hud"
	prop_cover_btn.pressed.connect(func() -> void:
		if _recent_id != "":
			cover_dialog.popup_centered_ratio(0.6)
	)
	cov_meta.add_child(prop_cover_btn)
	var cov_hint: Label = UITheme.label("支持 PNG/JPG/WEBP；滚轮可局部缩放。", "text_muted", "font_size_hud")
	cov_hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	cov_meta.add_child(cov_hint)

	prop_title_edit = UIField.line("修改作品标题…")
	d_col.add_child(UIField.new("作品标题", prop_title_edit))
	prop_reading = ReadingTracks.selector()
	d_col.add_child(UIField.new("默认阅读模式", prop_reading))
	if WorkshopPages.work_plan_enabled():
		prop_plan_btn = UIButton.new("作品方案", "secondary", "layers")
		prop_plan_btn.tooltip_text = "进入本作品的工坊，设置题材预设、风格和素材来源"
		prop_plan_btn.pressed.connect(func() -> void: action_requested.emit("plan", {"project_id": _recent_id}))
		d_col.add_child(prop_plan_btn)

	var loc_row: HBoxContainer = HBoxContainer.new()
	loc_row.add_theme_constant_override("separation", UITheme.space(2))
	var loc_lbl: Label = UITheme.label("仅限本地处理（不发送至远程）", "text_primary", "font_size_hud")
	loc_lbl.clip_text = true
	loc_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	loc_row.add_child(loc_lbl)
	prop_local_chk = UIToggle.new(false)
	loc_row.add_child(prop_local_chk)
	d_col.add_child(loc_row)

	var save_row: HFlowContainer = HFlowContainer.new()
	save_row.add_theme_constant_override("h_separation", UITheme.space(2))
	save_row.add_theme_constant_override("v_separation", UITheme.space(2))
	prop_save_btn = UIButton.new("保存属性修改", "secondary", "save")
	prop_save_btn.font_key = "font_size_hud"
	prop_save_btn.pressed.connect(_on_save_project_props)
	save_row.add_child(prop_save_btn)
	prop_del_btn = UIButton.new("删除作品", "ghost", "trash-2")
	prop_del_btn.font_key = "font_size_hud"
	prop_del_btn.pressed.connect(func() -> void:
		if _recent_id != "":
			_open_delete_modal(_recent_id, next_title.text)
	)
	save_row.add_child(prop_del_btn)
	d_col.add_child(save_row)

	prop_status_lbl = UITheme.label("", "success", "font_size_hud")
	prop_status_lbl.visible = false
	d_col.add_child(prop_status_lbl)

	# 右下角行动按钮区
	var act_row: HBoxContainer = HBoxContainer.new()
	act_row.alignment = BoxContainer.ALIGNMENT_END
	act_row.add_theme_constant_override("separation", UITheme.space(2))
	detail_layout.add_child(act_row)
	next_play_btn = UIButton.new("桌面试玩", "secondary", "monitor")
	next_play_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	next_play_btn.visible = false
	next_play_btn.pressed.connect(func() -> void:
		var pdir: String = str(next_panel.get_meta("pack_dir", ""))
		if pdir != "":
			project_play_requested.emit(pdir)
	)
	act_row.add_child(next_play_btn)
	next_web_btn = UIButton.new("网页试玩", "secondary", "external-link")
	next_web_btn.visible = false
	next_web_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	next_web_btn.pressed.connect(func() -> void: web_play_requested.emit(_recent_id))
	act_row.add_child(next_web_btn)
	next_btn = UIButton.new("进入工坊", "primary", "chevron-right")
	next_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	next_btn.pressed.connect(func() -> void:
		if _recent_id != "":
			project_opened.emit(_recent_id)
		else:
			action_requested.emit("import", {})
	)
	detail_layout.add_child(next_btn)

	context_menu = PopupMenu.new()
	context_menu.id_pressed.connect(_on_context_menu_id_pressed)
	add_child(context_menu)

	# 屏幕正中央删除确认弹窗
	delete_modal = UIModal.new("确认删除作品", "删除后工程目录与生成的故事包将从磁盘移除，无法恢复", "trash-2", Vector2(500, 250))
	delete_modal_lbl = UITheme.label("", "text_primary", "font_size_base")
	delete_modal_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	delete_modal.body.add_child(delete_modal_lbl)
	var confirm_del_btn: UIButton = delete_modal.add_footer_button("确认永久删除", "danger", "trash-2")
	confirm_del_btn.pressed.connect(func() -> void:
		var del_id: String = _pending_delete_id
		_pending_delete_id = ""
		delete_modal.close()
		if del_id != "":
			project_delete_requested.emit(del_id)
	)
	add_child(delete_modal)

	cover_dialog = FileDialog.new()
	cover_dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILE
	cover_dialog.access = FileDialog.ACCESS_FILESYSTEM
	cover_dialog.use_native_dialog = true
	cover_dialog.filters = PackedStringArray(["*.png, *.jpg, *.jpeg, *.webp ; 图片文件"])
	cover_dialog.file_selected.connect(func(p: String) -> void:
		if _recent_id != "":
			project_cover_picked.emit(_recent_id, p)
	)
	add_child(cover_dialog)

	if UITheme.has_asset("title_bg"):
		var bg_tex: TextureRect = TextureRect.new()
		bg_tex.texture = UITheme.asset_texture("title_bg")
		bg_tex.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		bg_tex.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		bg_tex.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
		bg_tex.mouse_filter = Control.MOUSE_FILTER_IGNORE
		add_child(bg_tex)
		move_child(bg_tex, 0)


func _build_list_header() -> void:
	_list_header_wrap = MarginContainer.new()
	_list_header_wrap.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_list_header_scroll = ScrollContainer.new()
	_list_header_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_SHOW_NEVER
	_list_header_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_list_header_scroll.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_list_header_wrap.add_child(_list_header_scroll)
	var panel: UIPanel = UIPanel.new("inset", func() -> Dictionary:
		return {"pad_h": UITheme.px(14), "pad_v": UITheme.space(1.5)}
	)
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_list_header_scroll.add_child(panel)

	table_header = HBoxContainer.new()
	table_header.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.add_child(table_header)
	for column in LIST_COLUMNS.size():
		var spec: Dictionary = LIST_COLUMNS[column]
		_list_column_widths.append(float(spec["width"]))
		var cell: HBoxContainer = HBoxContainer.new()
		cell.add_theme_constant_override("separation", 0)
		cell.mouse_filter = Control.MOUSE_FILTER_IGNORE
		table_header.add_child(cell)

		var label: Label = Label.new()
		label.text = str(spec["label"])
		label.clip_text = true
		label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		if column >= 3:
			label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
		cell.add_child(label)

		var grip: Control = Control.new()
		grip.mouse_default_cursor_shape = Control.CURSOR_HSIZE
		grip.tooltip_text = "拖动调整列宽"
		cell.add_child(grip)
		grip.gui_input.connect(_resize_list_column.bind(column, grip))

		var divider: ColorRect = ColorRect.new()
		divider.mouse_filter = Control.MOUSE_FILTER_IGNORE
		grip.add_child(divider)
		divider.anchor_left = 0.5
		divider.anchor_right = 0.5
		divider.anchor_bottom = 1.0
		grip.mouse_entered.connect(func() -> void: divider.color = UITheme.col("accent"))
		grip.mouse_exited.connect(func() -> void: divider.color = UITheme.col("text_muted", 0.55))


func _refresh_list_header() -> void:
	table_header.add_theme_constant_override("separation", UITheme.space(2))
	for column in LIST_COLUMNS.size():
		var cell: HBoxContainer = table_header.get_child(column) as HBoxContainer
		var label: Label = cell.get_child(0) as Label
		UITheme.style_label(label, "text_muted", "font_size_hud", true)
		cell.custom_minimum_size.x = UITheme.px(_list_column_widths[column])
		var grip: Control = cell.get_child(1) as Control
		grip.custom_minimum_size.x = UITheme.px(10)
		var divider: ColorRect = grip.get_child(0) as ColorRect
		divider.offset_left = 0.0
		divider.offset_right = UITheme.px(1)
		divider.offset_top = UITheme.px(2)
		divider.offset_bottom = -UITheme.px(2)
		divider.color = UITheme.col("text_muted", 0.55)


func _resize_list_column(event: InputEvent, column: int, grip: Control) -> void:
	if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT:
		_dragged_column = column if event.pressed else -1
		_column_drag_start_x = (grip.get_global_transform_with_canvas() * event.position).x
		_column_drag_start_width = _list_column_widths[column]
	elif event is InputEventMouseMotion and _dragged_column == column and (event.button_mask & MOUSE_BUTTON_MASK_LEFT) != 0:
		var mouse_x: float = (grip.get_global_transform_with_canvas() * event.position).x
		var delta: float = (mouse_x - _column_drag_start_x) / UITheme.scale()
		_set_list_column_width(column, _column_drag_start_width + delta)


func _set_list_column_width(column: int, requested_width: float) -> void:
	var minimum: float = float(LIST_COLUMNS[column]["minimum"])
	if not _list_rows.is_empty():
		var cell: Control = _list_rows[0].get_child(column) as Control
		minimum = maxf(minimum, cell.get_minimum_size().x / UITheme.scale())
	_list_column_widths[column] = maxf(minimum, requested_width)
	var width: int = UITheme.px(_list_column_widths[column])
	(table_header.get_child(column) as Control).custom_minimum_size.x = width
	for row in _list_rows:
		(row.get_child(column) as Control).custom_minimum_size.x = width


func _build_showcase() -> void:
	var folder := OS.get_executable_path().get_base_dir().path_join("examples")
	if OS.has_feature("editor"):
		folder = ProjectSettings.globalize_path("res://").path_join("../../examples").simplify_path()
	_showcase.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_showcase.alignment = BoxContainer.ALIGNMENT_CENTER
	_showcase.add_theme_constant_override("separation", UITheme.space(3))
	var title := UITheme.label("三国演义 · 温酒斩华雄", "text_primary", "font_size_dialogue", true, "title")
	title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_showcase.add_child(title)
	var intro := UITheme.label("两员猛将接连败亡。帐下，一名马弓手请战。", "text_muted")
	intro.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	intro.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_showcase.add_child(intro)
	_demo_cards.add_theme_constant_override("separation", UITheme.space(3))
	_showcase.add_child(_demo_cards)
	var hint := UITheme.label("V 切换阅读模式 · Shift + V 对照原著", "text_muted", "font_size_hud")
	hint.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_showcase.add_child(hint)
	_demo_links.add_theme_constant_override("h_separation", UITheme.space(2))
	var caption := UITheme.label("示例 · 温酒斩华雄", "text_muted", "font_size_hud")
	caption.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_demo_links.add_child(caption)
	for edition: String in DEMO_EDITIONS:
		var base := folder.path_join(edition)
		var path := base + ".storypack"
		if not FileAccess.file_exists(path):
			continue
		var poster: Texture2D
		if FileAccess.file_exists(base + ".webp"):
			var img := Image.load_from_file(base + ".webp")
			if img != null and not img.is_empty():
				poster = ImageTexture.create_from_image(img)
		var play := func() -> void: project_play_requested.emit(path)
		var card := UIEmptyState.new("book-open", "", "", DEMO_EDITIONS[edition], poster)
		card._action.font_key = "font_size_hud"
		card.action_pressed.connect(play)
		_demo_cards.add_child(card)
		var link := UIButton.new(DEMO_EDITIONS[edition], "link", "play")
		link.font_key = "font_size_hud"
		link.pressed.connect(play)
		_demo_links.add_child(link)


func _register_core_entries() -> void:
	registry.register({"id": "continue", "label": "继续创作", "icon": "play", "action": "continue", "section": HomeRegistryScript.SECTION_MAIN, "order": 10, "hint": "进入当前选中作品"})
	registry.register({"id": "import", "label": "导入小说", "icon": "file-plus", "action": "import", "section": HomeRegistryScript.SECTION_MAIN, "order": 20})
	registry.register({"id": "play_pack", "label": "导入故事包", "icon": "folder-open", "action": "play_pack", "section": HomeRegistryScript.SECTION_MAIN, "order": 40, "hint": "选择 .storypack 文件直接阅读"})
	registry.register({"id": "library", "label": "素材库", "icon": "library", "action": "library", "section": HomeRegistryScript.SECTION_LIBRARY, "order": 10, "hint": "导入和预览图像、音频，浏览内置舞台特效"})
	registry.register({"id": "mods", "label": "主题与扩展", "icon": "package", "action": "mods", "section": HomeRegistryScript.SECTION_LIBRARY, "order": 20, "hint": "管理界面主题、特效扩展和功能插件"})
	registry.register({"id": "settings", "label": "设置", "icon": "settings", "action": "settings", "section": HomeRegistryScript.SECTION_SYSTEM, "order": 10})
	registry.register({"id": "quit", "label": "退出", "icon": "log-out", "action": "quit", "section": HomeRegistryScript.SECTION_SYSTEM, "order": 90})


func register_extension_entries(items: Array, owner: String) -> void:
	registry.unregister_owner(owner)
	for item in items:
		if typeof(item) == TYPE_DICTIONARY:
			registry.register(item, owner)
	_render_menu()


func set_engine_state(ok: bool, detail: String = "") -> void:
	engine_ok = ok
	# 正常连接时隐藏冗余的“引擎就绪”，仅在引擎未连接时显示红色警告
	status_engine.visible = not ok
	status_engine.text = "引擎就绪" if ok else "本地引擎未连接"
	status_engine.tone = "success" if ok else "danger"
	status_engine.set_icon("check-circle" if ok else "alert-triangle")
	if detail != "":
		status_engine.tooltip_text = detail


func set_model_state(ok: bool, detail: String = "") -> void:
	model_ok = ok
	status_model.text = detail if not detail.is_empty() else ("模型已配置" if ok else "模型未配置")
	if not ok:
		status_model.text += " · 去设置"
	status_model.tone = "success" if ok else "warning"
	status_model.set_icon("cpu")
	status_model.tooltip_text = detail if ok else "可离线使用。要用远程模型，请在文本模型设置中开启「允许远程文本分析」并保存。"
	var entry: Dictionary = registry.get_entry("settings")
	if not entry.is_empty():
		registry.update_entry("settings", {"badge": 0 if ok else 1})
	_render_menu()


func set_cost_text(text: String) -> void:
	cost_text = text
	status_cost.visible = text != ""
	status_cost.text = text


func set_projects(projects: Array) -> void:
	_projects.clear()
	for p in projects:
		if typeof(p) == TYPE_DICTIONARY:
			_projects.append(p)
	_render_projects()
	_update_next_card()


func set_catalog_status(message: String, loading: bool = false) -> void:
	var was_visible: bool = _catalog_loading.visible
	_catalog_loading.set_message(message, loading)
	_project_scroll.visible = not _catalog_loading.visible
	if was_visible != _catalog_loading.visible:
		_render_projects()


func projects_count() -> int:
	return _projects.size()


func set_recent(project_id: String) -> void:
	_recent_id = project_id
	if prop_status_lbl != null:
		prop_status_lbl.visible = false
	_update_next_card()


func show_prop_saved(msg: String = "作品属性已保存") -> void:
	if prop_status_lbl != null:
		prop_status_lbl.text = msg
		prop_status_lbl.visible = true


func set_cover_texture(pid: String, tex: Texture2D) -> void:
	if tex == null:
		return
	_cover_textures[pid] = tex
	if pid == _recent_id and prop_cover_rect != null:
		prop_cover_rect.texture = tex
	_render_projects()


func _on_save_project_props() -> void:
	if _recent_id == "":
		return
	var patch: Dictionary = {
		"title": prop_title_edit.text.strip_edges(),
		"adaptation_mode": ReadingTracks.MODES[maxi(0, prop_reading.selected)],
		"local_only": prop_local_chk.button_pressed,
	}
	project_meta_saved.emit(_recent_id, patch)


func _open_delete_modal(pid: String, title_txt: String) -> void:
	_pending_delete_id = pid
	delete_modal_lbl.text = "确定要永久删除作品 %s（工程目录：%s.n2s）吗？" % [title_txt, pid]
	delete_modal.open()


func _update_next_card() -> void:
	var target: Dictionary = {}
	for p in _projects:
		if str(p.get("project_id", "")) == _recent_id:
			target = p
			break
	if target.is_empty() and not _projects.is_empty():
		target = _projects[0]
	var has_target: bool = not target.is_empty()
	_project_fields.visible = has_target
	_hint_footer.visible = has_target
	if not has_target:
		_recent_id = ""
		next_title.text = "制作第一部作品"
		next_title.tooltip_text = ""
		next_desc.text = "导入 TXT、EPUB 或粘贴原文，先在本机分章。\n\n导入后，在概览点「快速试玩」体验开篇，或到章节页勾选章节，再点「完整生成」。\n\n没有模型密钥也能离线体验。"
		prop_title_edit.text = ""
		next_btn.text = "导入我的小说"
		next_play_btn.visible = false
		next_web_btn.visible = false
		next_panel.set_meta("pack_dir", "")
		return
	next_play_btn.text = "桌面试玩"
	_recent_id = str(target.get("project_id", ""))
	var pending: int = int(target.get("pending_count", 0))
	next_title.text = "《%s》" % str(target.get("title", _recent_id))
	var stats: Dictionary = target.get("source_stats", {}) if typeof(target.get("source_stats")) == TYPE_DICTIONARY else {}
	var chapters: int = int(stats.get("chapters", 0))
	var chars: int = int(stats.get("char_count", 0))
	var quotes: int = int(stats.get("quotes", 0))
	next_desc.text = "工程 ID：%s\n当前状态：%s（%.0f%%）\n规模：%d 章 · %d 字 · %d 句对白\n已提取：%d 位角色 · %d 幕场景" % [
		_recent_id, str(target.get("status_text", "")), float(target.get("progress", 0.0)) * 100.0,
		chapters, chars, quotes, int(target.get("characters_count", 0)), int(target.get("scenes_count", 0)),
	]
	prop_title_edit.text = str(target.get("title", ""))
	prop_reading.select(maxi(0, ReadingTracks.MODES.find(str(target.get("adaptation_mode", "")))))
	if prop_cover_rect != null:
		_cover_zoom = 1.0
		prop_cover_rect.scale = Vector2.ONE
		prop_cover_rect.texture = _cover_textures.get(_recent_id, null)
	prop_local_chk.button_pressed = bool(target.get("local_only", false))
	next_btn.text = ("处理待确认 (%d)" % pending) if pending > 0 else "进入工坊"
	next_play_btn.visible = bool(target.get("playable", false))
	next_web_btn.visible = next_play_btn.visible
	next_title.tooltip_text = next_title.text
	next_panel.set_meta("pack_dir", str(target.get("pack_dir", "")))


func _popup_project_menu(p: Dictionary, global_pos: Vector2) -> void:
	_ctx_project = p
	context_menu.clear()
	context_menu.add_item("进入作品工坊", 0)
	if bool(p.get("playable", false)):
		context_menu.add_item("桌面试玩", 1)
		context_menu.add_item("网页试玩", 4)
	context_menu.add_item("打开工程所在文件夹", 2)
	context_menu.add_separator()
	context_menu.add_item("删除该作品…", 3)
	context_menu.position = Vector2i(int(global_pos.x), int(global_pos.y))
	context_menu.popup()


func _on_context_menu_id_pressed(id: int) -> void:
	if _ctx_project.is_empty():
		return
	var pid: String = str(_ctx_project.get("project_id", ""))
	match id:
		0:
			project_opened.emit(pid)
		1:
			var pdir: String = str(_ctx_project.get("pack_dir", ""))
			if pdir != "":
				project_play_requested.emit(pdir)
		2:
			var wdir: String = str(_ctx_project.get("workspace_dir", ""))
			if wdir != "":
				OS.shell_open(wdir)
		3:
			_open_delete_modal(pid, "《%s》" % str(_ctx_project.get("title", pid)))
		4:
			web_play_requested.emit(pid)


func _filtered_and_sorted_projects() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for p in _projects:
		var t: String = str(p.get("title", "")).to_lower()
		var pid: String = str(p.get("project_id", "")).to_lower()
		if _search_query == "" or _search_query in t or _search_query in pid:
			out.append(p)
	out.sort_custom(func(a: Dictionary, b: Dictionary) -> bool:
		match _sort_mode:
			"title":
				return str(a.get("title", "")) < str(b.get("title", ""))
			"progress":
				return float(a.get("progress", 0.0)) > float(b.get("progress", 0.0))
			"chars":
				var ca: int = int((a.get("source_stats", {}) as Dictionary).get("char_count", 0))
				var cb: int = int((b.get("source_stats", {}) as Dictionary).get("char_count", 0))
				return ca > cb
			_:
				return float(a.get("updated_at", 0.0)) > float(b.get("updated_at", 0.0))
	)
	return out


func _render_projects() -> void:
	var has_demos := _demo_cards.get_child_count() > 0
	_showcase.visible = has_demos and _projects.is_empty()
	_demo_links.visible = has_demos and not _projects.is_empty()
	_hint_footer.visible = not _projects.is_empty()
	if _catalog_loading.visible:
		_catalog_loading.set_layout(LoadingView.Layout.MEDIA_LIST if _layout_mode == "list" else LoadingView.Layout.BOOKS)
		_list_header_wrap.hide()
		return
	for child in project_box.get_children():
		child.queue_free()
	for child in project_list_box.get_children():
		child.queue_free()
	_list_rows.clear()
	if empty_state != null and is_instance_valid(empty_state):
		empty_state.queue_free()
		empty_state = null
	var items: Array[Dictionary] = _filtered_and_sorted_projects()
	var is_list: bool = _layout_mode == "list" and not items.is_empty()
	project_box.visible = not is_list
	project_list_box.visible = is_list
	_list_header_wrap.visible = is_list
	_project_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO if is_list else ScrollContainer.SCROLL_MODE_DISABLED
	if items.is_empty():
		if _showcase.visible:
			return
		if _projects.is_empty():
			empty_state = UIEmptyState.new("library", "从一章小说开始", "先离线生成和试玩，再到设置中配置 AI 服务。", "导入我的小说")
		else:
			empty_state = UIEmptyState.new("library", "没有匹配的作品", "可点击左侧「导入小说」新建作品，或清空搜索框。", "导入小说")
		empty_state.action_pressed.connect(func() -> void: action_requested.emit("import", {}))
		project_box.get_parent().add_child(empty_state)
		return
	for p in items:
		var pid: String = str(p.get("project_id", ""))
		if is_list:
			project_list_box.add_child(_make_list_row(p, pid))
		else:
			var is_compact: bool = (_layout_mode == "tiles")
			var card: UIBookCard = UIBookCard.new(
				str(p.get("title", "")),
				str(p.get("status_text", "")),
				str(p.get("status_tone", "neutral")),
				float(p.get("progress", 0.0)),
				is_compact,
			)
			card.selected = (pid == _recent_id)
			if _cover_textures.has(pid) and _cover_textures[pid] is Texture2D:
				card.cover_texture = _cover_textures[pid]
			card.custom_minimum_size = Vector2(UITheme.px(256 if is_compact else 348), UITheme.px(80 if is_compact else 114))
			card.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
			card.tooltip_text = "单击查看/修改属性 · 双击进入作品工坊 · 右键菜单"
			card.pressed.connect(func() -> void:
				set_recent(pid)
				_render_projects()
			)
			card.gui_input.connect(func(event: InputEvent) -> void:
				if event is InputEventMouseButton and event.pressed:
					if event.button_index == MOUSE_BUTTON_LEFT and event.double_click:
						set_recent(pid)
						project_opened.emit(pid)
					elif event.button_index == MOUSE_BUTTON_RIGHT:
						set_recent(pid)
						_render_projects()
						_popup_project_menu(p, card.get_global_mouse_position())
			)
			project_box.add_child(card)
	if is_list:
		for column in LIST_COLUMNS.size():
			_set_list_column_width(column, _list_column_widths[column])


func _make_list_row(p: Dictionary, pid: String) -> Control:
	var sel: bool = (pid == _recent_id)
	var panel: UIPanel = UIPanel.new("card", {
		"pad_h": float(UITheme.px(14)), "pad_v": float(UITheme.space(2.5)),
		"bw_left": 3 if sel else 1,
		"border": UITheme.col("accent") if sel else UITheme.col("border"),
	})
	panel.custom_minimum_size = Vector2(0, UITheme.px(54))
	panel.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	panel.tooltip_text = "单击查看/修改右侧属性 · 双击进入作品工坊 · 右键更多操作"
	panel.gui_input.connect(func(event: InputEvent) -> void:
		if event is InputEventMouseButton and event.pressed:
			if event.button_index == MOUSE_BUTTON_LEFT:
				UITheme.play_sfx("ui_click")
				set_recent(pid)
				if event.double_click:
					project_opened.emit(pid)
				else:
					_render_projects()
			elif event.button_index == MOUSE_BUTTON_RIGHT:
				set_recent(pid)
				_render_projects()
				_popup_project_menu(p, panel.get_global_mouse_position())
	)
	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", UITheme.space(2))
	row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.add_child(row)

	var col_name: HBoxContainer = HBoxContainer.new()
	col_name.add_theme_constant_override("separation", UITheme.space(2))
	col_name.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(col_name)
	var ic: UIIcon = UIIcon.new("book-open", "accent" if sel else "muted", 16)
	ic.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	col_name.add_child(ic)
	var title_lbl: Label = UITheme.label("《%s》" % str(p.get("title", pid)), "text_primary", "font_size_base", sel, "title")
	title_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	title_lbl.clip_text = true
	title_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	title_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	col_name.add_child(title_lbl)

	var stats: Dictionary = p.get("source_stats", {}) if typeof(p.get("source_stats")) == TYPE_DICTIONARY else {}
	var scale_lbl: Label = UITheme.label("%d 章 · %d 字" % [int(stats.get("chapters", 0)), int(stats.get("char_count", 0))], "text_primary", "font_size_base")
	scale_lbl.clip_text = true
	scale_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	scale_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(scale_lbl)

	var cast_lbl: Label = UITheme.label("%d 位角色 · %d 幕场景" % [int(p.get("characters_count", 0)), int(p.get("scenes_count", 0))], "text_primary", "font_size_base")
	cast_lbl.clip_text = true
	cast_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	cast_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(cast_lbl)

	var st_wrap: Control = Control.new()
	st_wrap.clip_contents = true
	st_wrap.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(st_wrap)
	var st_content: HBoxContainer = HBoxContainer.new()
	st_content.alignment = BoxContainer.ALIGNMENT_END
	st_content.mouse_filter = Control.MOUSE_FILTER_IGNORE
	st_wrap.add_child(st_content)
	st_content.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	st_content.add_child(UIChip.new(str(p.get("status_text", "")), str(p.get("status_tone", "neutral"))))

	var act_wrap: HBoxContainer = HBoxContainer.new()
	act_wrap.alignment = BoxContainer.ALIGNMENT_END
	act_wrap.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var open_btn: UIButton = UIButton.new("进入", "ghost", "chevron-right")
	open_btn.font_key = "font_size_hud"
	open_btn.pressed.connect(func() -> void:
		set_recent(pid)
		project_opened.emit(pid)
	)
	act_wrap.add_child(open_btn)
	row.add_child(act_wrap)
	_list_rows.append(row)
	return panel


func _render_menu() -> void:
	for child in menu_box.get_children():
		child.queue_free()
	for section in HomeRegistryScript.SECTIONS:
		var entries: Array[Dictionary] = registry.entries_in(section)
		if entries.is_empty():
			continue
		if section != HomeRegistryScript.SECTION_MAIN:
			var gap: Control = Control.new()
			gap.custom_minimum_size = Vector2(0, UITheme.px(12))
			menu_box.add_child(gap)
		for entry in entries:
			menu_box.add_child(_make_menu_button(entry))


func _make_menu_button(entry: Dictionary) -> Control:
	var btn: Button = Button.new()
	btn.custom_minimum_size = Vector2(0, UITheme.px(38))
	btn.focus_mode = Control.FOCUS_ALL
	btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
	btn.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	btn.add_to_group(UITheme.GROUP)
	btn.disabled = not bool(entry["enabled"])
	btn.tooltip_text = str(entry["hint"])
	var row: HBoxContainer = HBoxContainer.new()
	row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	row.offset_left = UITheme.space(3)
	row.offset_right = -UITheme.space(3)
	row.add_theme_constant_override("separation", UITheme.space(2.5))
	row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	btn.add_child(row)
	var icon: UIIcon = UIIcon.new(str(entry["icon"]), "muted", 18)
	icon.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(icon)
	var lbl: Label = UITheme.label(str(entry["label"]), "text_primary" if bool(entry["enabled"]) else "text_muted", "font_size_base")
	lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	lbl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(lbl)
	var badge: int = int(entry["badge"])
	if badge > 0:
		var chip: UIChip = UIChip.new(str(badge), "accent")
		chip.mouse_filter = Control.MOUSE_FILTER_IGNORE
		chip.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		row.add_child(chip)
	var action: String = str(entry["action"])
	var entry_id: String = str(entry["id"])
	btn.pressed.connect(func() -> void: action_requested.emit(action, {"entry_id": entry_id}))
	btn.set_meta("entry_id", entry_id)

	var base: Dictionary = {"bg": Color.TRANSPARENT, "border": Color.TRANSPARENT, "border_width": 0.0,
		"bw_left": 2, "radius": 0.0, "pad_h": 0.0, "pad_v": 0.0}
	var hover: Dictionary = base.duplicate()
	hover["bg"] = UITheme.col("accent", 0.10)
	hover["border"] = UITheme.col("accent")
	btn.add_theme_stylebox_override("normal", UITheme.style_with("panel.plain", base))
	btn.add_theme_stylebox_override("hover", UITheme.style_with("panel.plain", hover))
	btn.add_theme_stylebox_override("pressed", UITheme.style_with("panel.plain", hover))
	btn.add_theme_stylebox_override("focus", UITheme.style_with("panel.plain", hover))
	btn.add_theme_stylebox_override("disabled", UITheme.style_with("panel.plain", base))
	btn.mouse_entered.connect(func() -> void: UITheme.play_sfx("ui_hover"))
	return btn


func refresh_theme() -> void:
	if _bg == null:
		return
	_bg.color = UITheme.col("bg_primary")
	_scene_wash.color = UITheme.col("accent", 0.06)
	if _workshop_loading != null:
		_workshop_loading.color = UITheme.col("overlay")
		UITheme.style_label(_workshop_loading_title, "text_primary", "font_size_name", true, "title")
		UITheme.style_label(_workshop_loading_project, "text_muted", "font_size_base")
		_workshop_loading_progress.custom_minimum_size.y = UITheme.px(12)
		_fit_workshop_loading(size)
	if search_edit != null:
		UIInputStyle.apply(search_edit)
	if sort_opt != null:
		UIInputStyle.apply(sort_opt)
	if prop_title_edit != null:
		UIInputStyle.apply(prop_title_edit)
		UIInputStyle.apply(prop_reading)
	_refresh_list_header()
	_render_menu()
	_render_projects()
	_update_next_card()
